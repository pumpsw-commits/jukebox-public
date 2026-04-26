# -*- coding: utf-8 -*-
"""
================================================================================
[SYSTEM] JUKEBOX ADMIN BLUEPRINT (routes/desktop.py)
[CORE] jukebox_core.db.DatabaseManager 사용 / Blueprint 통합 구조
[ENTRY] 진입점: jukebox_server.py (포트 5000, /admin prefix)
================================================================================
관리자(PC) 기능 Blueprint 입니다.
- DB: jukebox_core/db.py 의 DatabaseManager 사용 (공용 DB)
- 설정 파일: 프로젝트 루트의 jukebox_path_config.json
- 스캔/검색: songs 테이블 (SQLite DB) 기반
================================================================================
"""

import os
import socket
import json
import multiprocessing
import threading
import tempfile
import string
import sys
import traceback
import shutil
import io
import re
import datetime
import time
import platform
import ctypes
import random
import sqlite3
import base64
from flask import Blueprint, render_template, jsonify, request, Response, send_file, current_app, stream_with_context
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed

# [jukebox_core] 공용 DB 매니저 및 설정 사용
from jukebox_core.db import DatabaseManager
from jukebox_core.config import DB_PATH

# [V58.0] Blueprint Setup (Fixed Path)
desktop_bp = Blueprint('desktop', __name__, template_folder='../templates', static_folder='../static')

# 공용 DB 매니저 인스턴스 (jukebox_core.db.DatabaseManager 사용)
db_mgr = DatabaseManager()

# file_index 테이블 초기화 (스캔/검색/플레이리스트 전용)
def _init_file_index():
    with db_mgr.get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS file_index (
                file_path TEXT PRIMARY KEY,
                mtime     REAL
            )
        """)
        conn.commit()
    print("[file_index] 테이블 초기화 완료")

_init_file_index()

# ------------------------------------------------------------------------------
# [COMPAT] 구버전 save_asset / get_asset 호환 래퍼
# 내부적으로 신버전 save_entity_asset / get_asset 을 호출합니다.
# ------------------------------------------------------------------------------
def _save_asset(file_path, asset_type, lang, content, overwrite=True):
    """구버전 db_mgr.save_asset() 호환 래퍼"""
    result = db_mgr.save_entity_asset(file_path, 'song', asset_type, lang, content, overwrite=overwrite)
    if result:
        try:
            with db_mgr.get_conn() as conn:
                row = conn.execute("SELECT song_master_id FROM songs WHERE file_path=?", (file_path,)).fetchone()
                if row and row['song_master_id']:
                    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    _payload = _sync_mod.build_asset_payload(
                        conn, "song", row['song_master_id'],
                        asset_type, lang, None, content, now_str)
                    if _payload:
                        _sync_mod.pusher.push(_payload)
        except Exception:
            pass
    return result

def _get_asset_content(file_path, asset_type, lang):
    """구버전 db_mgr.get_asset() 호환 래퍼 - 문자열 content만 반환"""
    result = db_mgr.get_asset(file_path, asset_type, lang)
    if result and isinstance(result, dict):
        return result.get('raw')
    return result

def _merge_legacy_assets():
    """구형 assets 테이블 → song_assets 마이그레이션"""
    count = 0
    try:
        with db_mgr.get_conn() as conn:
            try:
                cols = [r['name'] for r in conn.execute("PRAGMA table_info(assets)").fetchall()]
                if not cols: return 0
            except: return 0
            path_col = 'file_path' if 'file_path' in cols else ('path' if 'path' in cols else None)
            if not path_col: return 0
            print(f"[MIGRATION] Merging 'assets' → 'song_assets'...")
            rows = conn.execute(f"SELECT {path_col}, asset_type, lang, content FROM assets").fetchall()
            for r in rows:
                fp, a_type, lg, ct = r[path_col], r['asset_type'], r['lang'], r['content']
                db_mgr.save_entity_asset(fp, 'song', a_type, lg, ct, overwrite=False)
                count += 1
            print(f"[MIGRATION] Done. {count} items processed.")
    except Exception as e:
        print(f"[MIGRATION ERROR] {e}")
    return count

# ── [SYNC] 이벤트 드리븐 DB 싱크 초기화 ──────────────────────────────────
try:
    import sys, os as _os
    _routes_dir = _os.path.dirname(_os.path.abspath(__file__))
    if _routes_dir not in sys.path:
        sys.path.insert(0, _routes_dir)
    import jukebox_sync as _sync_mod
    _sync_cfg = _sync_mod.load_config()
    _sync_key = _sync_cfg.get("api_key", "")
    if _sync_key:
        desktop_bp.register_blueprint(_sync_mod.create_sync_blueprint(_sync_key))
        _sync_mod.pusher.start()
        print("[SYNC] 이벤트 드리븐 싱크 초기화 완료", flush=True)
    else:
        print("[SYNC] api_key 미설정. jukebox_sync_config.json을 확인하세요.", flush=True)
except ImportError:
    print("[SYNC] jukebox_sync.py 없음. 싱크 기능 비활성화.", flush=True)
    class _sync_mod: pusher = type('P', (), {'push': staticmethod(lambda p: None), 'started': False})()
except Exception as _e:
    print(f"[SYNC] 초기화 실패: {_e}", flush=True)
    class _sync_mod: pusher = type('P', (), {'push': staticmethod(lambda p: None), 'started': False})()
# ─────────────────────────────────────────────────────────────────────────

# ------------------------------------------------------------------------------
# [DEPENDENCY CHECK]
# ------------------------------------------------------------------------------
try:
    import requests
    from bs4 import BeautifulSoup
    HAS_SCRAPER = True
except ImportError:
    HAS_SCRAPER = False
    print("!! 경고: requests, beautifulsoup4 없음")

try:
    import mutagen
    from mutagen.easyid3 import EasyID3
    HAS_TAG_READER = True
except ImportError:
    HAS_TAG_READER = False
    print("!! 경고: mutagen 없음")

# ------------------------------------------------------------------------------
# [AI SETUP]
# ------------------------------------------------------------------------------
HAS_AI = False
SELECTED_MODEL_NAME = ""

try:
    from google import genai
    from google.genai import types

    # 선생님 API 키
    GOOGLE_API_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    client = genai.Client(api_key=GOOGLE_API_KEY)
    
    print("[SYSTEM] PC용 AI 모델 탐색 중...")
    valid_models = []
    try:
        models = list(client.models.list())
        valid_models = [m.name for m in models]
        
        # 우선순위: 1.5 Pro -> 1.5 Flash -> 아무거나
        for m in valid_models:
            if "gemini-1.5-pro" in m: SELECTED_MODEL_NAME = m; break
        if not SELECTED_MODEL_NAME:
            for m in valid_models:
                if "gemini-1.5-flash" in m: SELECTED_MODEL_NAME = m; break
        if not SELECTED_MODEL_NAME and valid_models:
            SELECTED_MODEL_NAME = valid_models[0]
            
        if SELECTED_MODEL_NAME:
            HAS_AI = True
            print(f"✅ [PC] AI 모델 확정: {SELECTED_MODEL_NAME}")
        else:
            print("!! [경고] 사용 가능한 AI 모델이 없습니다.")
            
    except Exception as e:
        print(f"!! [오류] AI 초기화 실패: {e}")

except ImportError:
    print("!! google-genai 모듈이 필요합니다.")


# [V58.0] Blueprint Setup (Desktop/Admin is the Host)
# [Duplicate Blueprint Defintion Removed]
# desktop_bp = Blueprint('desktop', __name__)
app = desktop_bp # [Magic Alias] Redirects all @app.route to @desktop_bp.route


# ==============================================================================
# [MODULE 6] BATCH UPDATE (MULTI-CORE ENGINE)
# ==============================================================================

def batch_worker(worker_id, file_chunk, db_path):
    # 각 프로세스에서 독립 수행
    local_mgr = DatabaseManager(db_path)
    logs = []
    processed = 0
    success = 0
    skipped = 0
    failed = 0
    
    # [통계] 테이블별 입력 건수
    stats_total = {"artists": 0, "masters": 0, "songs": 0, "albums": 0, "lyrics": 0}
    
    current_processing = ""
    
    for file_path in file_chunk:
        try:
            current_processing = os.path.basename(file_path)
            
            # 1. DB 등록 (AI Fallback 포함)
            art, tit, alb = get_metadata_with_ai_fallback(file_path)
            
            # 리턴받은 통계 합산
            meta_stats = local_mgr.save_song_metadata(file_path, art, tit, alb)
            if meta_stats:
                for k, v in meta_stats.items():
                    stats_total[k] += v
            # [SYNC] 메타 변경 push
            try:
                if art and art != "Unknown" and tit:
                    _sync_mod.pusher.push(_sync_mod.build_meta_payload(art, tit, alb or "Unknown", ""))
            except Exception:
                pass
            
            # 2. 가사 확인
            exist_result = local_mgr.get_asset(file_path, 'lyrics', '')
            exist = exist_result.get('raw') if isinstance(exist_result, dict) else exist_result
            if exist:
                skipped += 1
                continue
                
            # 3. 가사 검색
            lrc, src = search_lrc_simple(art, tit)
            if lrc:
                inserted = local_mgr.save_entity_asset(file_path, 'song', 'lyrics', '', lrc, overwrite=True)
                if inserted: stats_total["lyrics"] += 1
                
                logs.append(f"[C{worker_id}] ✅ Saved: {art} - {tit}")
                success += 1
            else:
                logs.append(f"[C{worker_id}] ❌ Not found: {art} - {tit}")
                failed += 1
            
            processed += 1
            
        except Exception as e:
            logs.append(f"[C{worker_id}] Error: {e}")
            failed += 1
            
    return worker_id, processed, success, skipped, failed, logs, stats_total

batch_lock = threading.Lock()
batch_status = {
    "is_running": False, "total": 0, "current": 0, "success": 0, "skipped": 0, "failed": 0, 
    "log": [], "core_status": [],
    "db_stats": {"artists": 0, "masters": 0, "songs": 0, "albums": 0, "lyrics": 0}
}

def run_batch_engine(target_path):
    global batch_status
    import multiprocessing
    SYSTEM_CORES = max(1, multiprocessing.cpu_count())
    
    # [Fix] 시작하자마자 상태를 Running으로 설정 (클라이언트 폴링 타이밍 이슈 방지)
    with batch_lock:
        batch_status.update({
            "is_running": True, 
            "total": 0, "current": 0, 
            "success": 0, "skipped": 0, "failed": 0, 
            "log": ["Initializing scan..."],
            "core_status": ["Scanning..."] * SYSTEM_CORES,
            "db_stats": {"artists": 0, "masters": 0, "songs": 0, "albums": 0, "lyrics": 0}
        })
    
    # ... (파일 수집 로직은 그대로 유지) ...
    file_list = []
    
    # [DEBUG] DB 스키마 확인 (songs 테이블)
    try:
        with sqlite3.connect(db_mgr.db_path) as conn:
            cur = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='songs'")
            row = cur.fetchone()
            # if row: print(f"[DEBUG] songs table schema:\n{row[0]}")
    except: pass

    scan_target = target_path if target_path else current_storage_root
    add_batch_log(f"Target: {scan_target}")
    
    # [V213 Logic Fix] "기준 파일은 모두 플레이리스트 파일"
    # 폴더 지정 시: 내부의 모든 .m3u 파일을 찾아서 파싱
    # 파일 지정 시: 해당 .m3u 파일을 파싱
    
    def parse_playlist_internal(path):
        found_songs = []
        try:
            lines = []
            # 다국어 인코딩 자동 감지 (utf-8 → cp949 → shift-jis → gb2312 → latin-1)
            encodings = ['utf-8-sig', 'utf-8', 'cp949', 'shift-jis', 'gb2312', 'latin-1']
            lines = []
            for enc in encodings:
                try:
                    with open(path, 'r', encoding=enc, errors='strict') as f:
                        lines = f.readlines()
                    break
                except (UnicodeDecodeError, UnicodeError):
                    continue
                except: break
            
            pl_dir = os.path.dirname(path)
            for line in lines:
                line = line.strip()
                if not line or line.startswith('#'): continue
                
                full_path = line
                if not os.path.isabs(line):
                    full_path = os.path.normpath(os.path.join(pl_dir, line))
                
                if os.path.exists(full_path):
                    ext = os.path.splitext(full_path)[1].lower()
                    if ext in MUSIC_EXTS:
                        found_songs.append(full_path)
        except Exception as e:
            add_batch_log(f"Error parsing {os.path.basename(path)}: {e}")
        return found_songs

    if os.path.isfile(scan_target):
        if scan_target.lower().endswith(('.m3u', '.m3u8')):
            add_batch_log(f"Reading Playlist: {os.path.basename(scan_target)}")
            songs = parse_playlist_internal(scan_target)
            file_list.extend(songs)
            add_batch_log(f"Parsed: {len(songs)} songs.")
        else:
            # 단일 파일 선택 시 (플레이리스트가 아니더라도 허용)
            file_list.append(scan_target)
            
    elif os.path.isdir(scan_target):
        add_batch_log("Scanning directory for Playlists (.m3u)...")
        count = 0
        pl_found_count = 0
        for root, dirs, files in os.walk(scan_target):
            for f in files:
                if f.lower().endswith(('.m3u', '.m3u8')):
                    pl_path = os.path.join(root, f)
                    songs = parse_playlist_internal(pl_path)
                    if songs:
                        file_list.extend(songs)
                        pl_found_count += 1
                        add_batch_log(f"Found Playlist: {f} ({len(songs)} songs)")
            
            count += 1
            if count % 50 == 0: 
                current_folder = os.path.basename(root)
                if len(current_folder) > 20: current_folder = current_folder[:17] + "..."
                add_batch_log(f"Scanning... {count} folders.")
                
        if pl_found_count == 0:
            add_batch_log("⚠️ Warning: No playlists found in this directory.")

    before_dedup = len(file_list)
    file_list = list(set(file_list))
    
    total_files = len(file_list)
    add_batch_log(f"Found {total_files} files. Distributing to {SYSTEM_CORES} cores...")
    
    with batch_lock:
        batch_status["total"] = total_files
        batch_status["core_status"] = ["Starting..."] * SYSTEM_CORES

    if total_files == 0:
        add_batch_log("No files found to process.")
        with batch_lock: batch_status["is_running"] = False
        return

    # 2. 청크 분할
    chunk_size = (total_files // SYSTEM_CORES) + 1
    chunks = [file_list[i:i + chunk_size] for i in range(0, total_files, chunk_size)]
    
    # 3. 병렬 실행 (Thread)
    futures = []
    with ThreadPoolExecutor(max_workers=SYSTEM_CORES) as executor:
        for i, chunk in enumerate(chunks):
            if i >= SYSTEM_CORES: pass
            futures.append(executor.submit(batch_worker, i, chunk, db_mgr.db_path))
            
        for future in as_completed(futures):
            if not batch_status["is_running"]: break
            try:
                # 리턴값 받기 (stats_total 추가됨)
                wid, proc, suc, skip, fail, logs, stats_total = future.result()
                with batch_lock:
                    batch_status["current"] += proc
                    batch_status["success"] += suc
                    batch_status["skipped"] += skip
                    batch_status["failed"] += fail
                    
                    # 통계 합산
                    for k, v in stats_total.items():
                        batch_status["db_stats"][k] += v
                        
                    if logs: batch_status["log"].extend(logs[-5:])
                    if wid < len(batch_status["core_status"]):
                        batch_status["core_status"][wid] = "Done"
            except Exception as e:
                add_batch_log(f"Thread Error: {e}")

    add_batch_log("All batch jobs completed.")
    with batch_lock: batch_status["is_running"] = False

# ==============================================================================
# [MODULE 1] SYSTEM CONFIG
# ==============================================================================

def get_sys_specs():
    try: return multiprocessing.cpu_count(), platform.system(), platform.node()
    except: return 4, "Windows", "LocalHost"

SYSTEM_CORES, SYSTEM_OS, SYSTEM_NODE = get_sys_specs()

BASE_PATH = os.path.dirname(os.path.abspath(__file__))
MASTER_CONFIG = os.path.join(os.path.dirname(BASE_PATH), "jukebox_path_config.json")

MUSIC_EXTS = {'.mp3', '.flac', '.wav', '.wma', '.m4a', '.aac', '.ogg', '.ape', '.alac', '.aiff', '.dsd', '.dff', '.mp2', '.m4p', '.mpc', '.tta', '.wv', '.opus', '.webm'}

# [V214 Fix] Flask 업로드 용량 제한 해제 (200MB)
desktop_bp.config = {'MAX_CONTENT_LENGTH': 200 * 1024 * 1024}

current_storage_root = ""
current_nav_path = ""

metrics = {
    "is_running": False, "is_finished": False, "total_scanned": 0, "new_added": 0, "skipped_count": 0, 
    "processed_size": 0, "total_target_size": 0, "elapsed_time": "00:00:00",
    "core_details": ["IDLE" for _ in range(SYSTEM_CORES)], "progress_pct": 0, "target_info": "Standby"
}
metrics_lock = threading.Lock()

# ==============================================================================
# [MODULE 2] LYRICS & AI ENGINE
# ==============================================================================

def sanitize_text(text):
    if not text: return ""
    try: return text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace').strip()
    except: return str(text).strip()

def has_korean(text):
    return bool(re.search('[가-힣]', text))

def read_text_file_multi_encoding(path):
    """다국어 텍스트 파일을 인코딩 자동 감지로 읽기
    시도 순서: utf-8-sig → utf-8 → cp949(한국) → shift-jis(일본) → gb2312(중국) → latin-1(범용)
    """
    encodings = ['utf-8-sig', 'utf-8', 'cp949', 'shift-jis', 'gb2312', 'latin-1']
    for enc in encodings:
        try:
            with open(path, 'r', encoding=enc, errors='strict') as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except Exception as e:
            print(f"[Read Error] {path}: {e}")
            break
    # 최후 수단: utf-8 + replace
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    except:
        return None

def get_metadata_query(path):
    if not HAS_TAG_READER: return None
    try:
        audio = mutagen.File(path, easy=True)
        if audio:
            artist = audio.get('artist', [''])[0]
            title = audio.get('title', [''])[0]
            if title: return f"{artist} {title}".strip()
    except: pass
    return None

def clean_filename(filename):
    base = os.path.splitext(filename)[0]
    base = re.sub(r'^[\(\[\s]*\d+[\)\]\.\-\s]*', '', base)
    base = re.sub(r'\((official|video|audio|lyrics|mv|pv).*?\)', '', base, flags=re.IGNORECASE)
    base = re.sub(r'\[.*?\]', '', base)
    base = re.sub(r'[^\w\s\-]', ' ', base)
    base = re.sub(r'\s+', ' ', base).strip()
    return base

def crawl_lyrics_naver(query):
    if not HAS_SCRAPER: return None
    print(f"[NAVER] 검색: {query}")
    try:
        url = f"https://search.naver.com/search.naver?where=nexearch&sm=top_hty&fbm=0&ie=utf8&query={query} 가사"
        headers = {'User-Agent': 'Mozilla/5.0'}
        res = requests.get(url, headers=headers, timeout=3)
        soup = BeautifulSoup(res.text, 'html.parser')
        lyrics_div = soup.find('div', class_='intro_box')
        if not lyrics_div: lyrics_div = soup.find('div', class_='lyrics_txt')
        if lyrics_div: return lyrics_div.get_text(separator='\n').strip()
    except: pass
    return None

def crawl_lyrics_google(query):
    if not HAS_SCRAPER: return None
    print(f"[GOOGLE] 검색: {query}")
    try:
        url = f"https://www.google.com/search?q={query} lyrics"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9,ko;q=0.8,pt;q=0.7'
        }
        res = requests.get(url, headers=headers, timeout=4)
        soup = BeautifulSoup(res.text, 'html.parser')
        text_blocks = soup.find_all('div', class_='BNeawe tAd8D AP7Wnd')
        if text_blocks: return text_blocks[0].get_text(separator='\n').strip()
        snippets = soup.find_all('div', class_='BNeawe s3v9rd AP7Wnd')
        candidate = ""
        for s in snippets:
            txt = s.get_text(separator='\n')
            if len(txt) > 50: candidate += txt + "\n\n"
        if len(candidate) > 100: return candidate
    except: pass
    return None

def run_background_insight(artist, title, file_path):
    if not HAS_AI or not SELECTED_MODEL_NAME: return
    try:
        print(f"[AI Background] Insight generating for: {artist} - {title}")
        prompt = f"""
        '{artist}'의 곡 '{title}'에 대해 분석해 주세요.
        
        [중요 지침]
        1. 팩트 체크: 정확한 앨범/연도를 모르면 추측하지 마세요.
        2. 커버 곡 확인: 원곡자가 따로 있다면 언급하고 비교해 주세요.
        3. 내용 포함:
           - 앨범명 및 발매 연도 (확실한 경우만)
           - 장르 및 분위기
           - 가사의 의미
           - 대중적 반응 / 차트 기록 (있는 경우)
        
        상세한 음악적 해설을 '한국어'로 작성해 주세요.
        
        형식:
        [🎵 곡 정보]
        아티스트: {artist}
        곡명: {title}
        (원곡자: ... 해당시)
        
        [📝 해설]
        (여기에 한국어로 작성하세요. 전문적이고 유익하게.)
        """
        response = client.models.generate_content(
            model=SELECTED_MODEL_NAME,
            contents=prompt
        )
        insight_text = response.text.strip()
        
        # DB 저장 (데스크탑은 DB 매니저가 전역이 아닐 수 있어서 직접 연결)
        # 하지만 desktop.py는 db_mgr이 전역에 있음
        _save_asset(file_path, 'insight', 'ko', insight_text)
        print(f"[AI Background] Insight saved for: {file_path}")
        
    except Exception as e:
        print(f"[AI Background Error] {e}")

def run_ai_listening_lrc(file_path, user_instruction=None):
    if not HAS_AI or not SELECTED_MODEL_NAME: return "AI 모델을 찾지 못했습니다."
    
    print(f"[AI] PC 전송 시작 ({SELECTED_MODEL_NAME}): {os.path.basename(file_path)}")
    try:
        # [V214 Fix] MIME 타입 동적 감지 및 대기 로직 추가
        ext = os.path.splitext(file_path)[1].lower()
        mime_map = {
            '.mp3': 'audio/mpeg',
            '.wav': 'audio/wav',
            '.flac': 'audio/flac',
            '.m4a': 'audio/mp4',
            '.ogg': 'audio/ogg',
            '.opus': 'audio/opus',
            '.webm': 'audio/webm'
        }
        mtype = mime_map.get(ext, 'audio/mpeg')

        with open(file_path, "rb") as f:
            uploaded_file = client.files.upload(file=f, config=dict(mime_type=mtype))

        # [CRITICAL Fix] 파일이 ACTIVE 상태가 될 때까지 대기 (최대 60초)
        print(f"[AI] 파일 처리 대기 중... ({mtype})")
        wait_count = 0
        while uploaded_file.state.name == "PROCESSING" and wait_count < 30:
            time.sleep(2)
            uploaded_file = client.files.get(name=uploaded_file.name)
            wait_count += 1
            print(f"...", end="", flush=True)

        if uploaded_file.state.name != "ACTIVE":
            return f"AI 파일 처리 실패: 상태 {uploaded_file.state.name}"

        print("\n[AI] 분석 시작...")
        prompt_text = """YOU ARE AN EXPERT MUSIC TRANSCRIBER.
        
        STEP 1: IDENTIFY THE SONG (Artist & Title).
        STEP 2: TRANSCRIBE LYRICS (Synchronized).
        
        DO NOT WRITE INSIGHT OR COMMENTARY NOW. FOCUS ON LYRICS.
        
        CRITICAL OUTPUT FORMAT:
        ---METADATA---
        Artist: (Name)
        Title: (Title)
        ---LYRICS---
        [mm:ss.xx] (Lyrics...)
        """
        
        if user_instruction:
            prompt_text = f"USER EXPLICIT INSTRUCTION: {user_instruction}\n" + prompt_text
        
        response = client.models.generate_content(
            model=SELECTED_MODEL_NAME,
            contents=[
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_uri(
                            file_uri=uploaded_file.uri,
                            mime_type=uploaded_file.mime_type),
                        types.Part.from_text(text=prompt_text)
                    ]
                )
            ]
        )
        full_text = response.text.strip()
        
        lrc_text = ""
        artist = "Unknown"
        title = "Unknown"
        
        if "---LYRICS---" in full_text:
            parts = full_text.split("---LYRICS---")
            meta_part = parts[0]
            lrc_text = parts[1].strip()
            
            # 메타데이터 추출
            for line in meta_part.split('\n'):
                if "Artist:" in line: artist = line.split("Artist:")[1].strip()
                if "Title:" in line: title = line.split("Title:")[1].strip()
        else:
            lrc_text = full_text

        lrc_text = re.sub(r'^```[a-zA-Z]*\n', '', lrc_text)
        lrc_text = re.sub(r'\n```$', '', lrc_text).strip()
        
        # 백그라운드 해설 생성 시작
        if artist != "Unknown" and title != "Unknown":
            threading.Thread(target=run_background_insight, args=(artist, title, file_path)).start()
            
        return lrc_text
        
    except Exception as e:
        print(f"[AI] 오류 발생: {e}")
        return None

# ==============================================================================
# [MODULE 3] STORAGE & SCANNER
# ==============================================================================

def load_config():
    global current_storage_root, current_nav_path
    root = None
    if os.path.exists(MASTER_CONFIG):
        try:
            with open(MASTER_CONFIG, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
                p = cfg.get("playlist_root", "")
                if os.path.exists(p): root = p
        except: pass
    if not root:
        default_p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "my_playlists")
        if not os.path.exists(default_p):
            try: os.makedirs(default_p, exist_ok=True)
            except: pass
        root = default_p
    current_storage_root = root
    if not current_nav_path or not os.path.isdir(current_nav_path):
        current_nav_path = current_storage_root
    return True

def save_config(path):
    global current_storage_root, current_nav_path
    if os.path.exists(path):
        current_storage_root = path; current_nav_path = path
        with open(MASTER_CONFIG, 'w', encoding='utf-8') as f: json.dump({"playlist_root": path}, f)
        return True
    return False

def get_drive_info(path):
    try:
        if platform.system() == 'Windows':
            drive = os.path.splitdrive(os.path.abspath(path))[0] or path
            free, total, tfree = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
            ctypes.windll.kernel32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(drive), ctypes.byref(free), ctypes.byref(total), ctypes.byref(tfree))
            return total.value, total.value - tfree.value
        return 0, 0
    except: return 0, 0

def run_integrity_purge():
    """file_index에서 디스크에 없는 파일 삭제"""
    deleted = 0
    try:
        with db_mgr.get_conn() as conn:
            rows = conn.execute("SELECT file_path FROM file_index").fetchall()
            for row in rows:
                if not os.path.exists(row['file_path']):
                    conn.execute("DELETE FROM file_index WHERE file_path=?", (row['file_path'],))
                    deleted += 1
            conn.commit()
        print(f"[Purge] {deleted}개 삭제 완료")
    except Exception as e:
        print(f"[Purge Error] {e}")

def _read_file_meta(file_path):
    """파일 경로에서 ID3 태그 읽기. 없으면 파일명으로 대체."""
    base_name = os.path.splitext(os.path.basename(file_path))[0]
    if not HAS_TAG_READER:
        return "", base_name, ""
    try:
        audio = mutagen.File(file_path, easy=True)
        if audio:
            art = sanitize_text(audio.get('artist', [''])[0])
            tit = sanitize_text(audio.get('title',  [base_name])[0])
            alb = sanitize_text(audio.get('album',  [''])[0])
            return art, tit, alb
    except: pass
    return "", base_name, ""

# 스캔에서 제외할 폴더 키워드 (대소문자 무관)
SCAN_EXCLUDE_DIRS = {
    'windows', 'program files', 'program files (x86)', 'programdata',
    'appdata', 'node_modules', '.git', '__pycache__', 'system volume information',
    '$recycle.bin', 'recovery', 'boot', 'efi'
}

def scan_worker(worker_id, folder_p, ext_set):
    """폴더 하나를 스캔해서 음악 파일 정보 반환"""
    local_batch = []; size = 0
    try:
        # 시스템/개발 폴더 스킵
        folder_lower = folder_p.lower()
        for excl in SCAN_EXCLUDE_DIRS:
            if excl in folder_lower:
                return [], sanitize_text(folder_p), 0

        display = sanitize_text(folder_p)  # 콘솔 표시용만 sanitize
        with os.scandir(folder_p) as it:
            for entry in it:
                if entry.is_file():
                    stat = entry.stat(); size += stat.st_size
                    if os.path.splitext(entry.name)[1].lower() in ext_set:
                        local_batch.append({
                            'path': entry.path,   # 원본 경로 그대로 저장 (다국어 경로 보존)
                            'name': entry.name,   # 원본 파일명 그대로 저장
                            'size': stat.st_size,
                            'mtime': stat.st_mtime,
                        })
        return local_batch, display, size
    except: return [], "Denied", 0

def _collect_scan_results(target, ext_set):
    """멀티스레드로 디렉토리 스캔 후 파일 목록 수집."""
    tot_b, used_b = get_drive_info(target)
    with metrics_lock:
        metrics["processed_size"] = 0
        metrics["total_target_size"] = used_b or 1

    all_items = []
    w_id = 0
    QUEUE_MAX = SYSTEM_CORES * 4  # 동시에 유지할 최대 future 수

    with ThreadPoolExecutor(max_workers=SYSTEM_CORES) as executor:
        active = {}  # future → core_id

        def _drain(wait=False):
            """완료된 future 처리"""
            done_list = [f for f in list(active) if wait or f.done()]
            for done in done_list:
                core_id = active.pop(done)
                try:
                    batch, disp, sz = done.result()
                    all_items.extend(batch)
                    with metrics_lock:
                        metrics["total_scanned"] += len(batch)
                        metrics["processed_size"] += sz
                        metrics["progress_pct"] = min(99, round(
                            metrics["processed_size"] / metrics["total_target_size"] * 100))
                        metrics["elapsed_time"] = time.strftime(
                            "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
                        if disp and disp != "Denied":
                            metrics["core_details"][core_id % SYSTEM_CORES] = disp
                except Exception as e:
                    print(f"[Scan Worker Error] {e}")

        for root, dirs, files in os.walk(target):
            if not metrics["is_running"]: break

            # os.walk dirs를 제외 목록 기준으로 가지치기 (하위 폴더 진입 방지)
            root_lower = root.lower()
            dirs[:] = [d for d in dirs
                       if not any(excl in os.path.join(root_lower, d.lower())
                                  for excl in SCAN_EXCLUDE_DIRS)]

            fut = executor.submit(scan_worker, w_id % SYSTEM_CORES, root, ext_set)
            active[fut] = w_id % SYSTEM_CORES
            w_id += 1

            # 큐가 가득 차면 완료된 것들 처리
            if len(active) >= QUEUE_MAX:
                _drain(wait=False)
                # 그래도 가득 차면 하나 기다림
                if len(active) >= QUEUE_MAX:
                    done = next(as_completed(active))
                    core_id = active.pop(done)
                    try:
                        batch, disp, sz = done.result()
                        all_items.extend(batch)
                        with metrics_lock:
                            metrics["total_scanned"] += len(batch)
                            metrics["processed_size"] += sz
                            metrics["progress_pct"] = min(99, round(
                                metrics["processed_size"] / metrics["total_target_size"] * 100))
                            metrics["elapsed_time"] = time.strftime(
                                "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
                            if disp and disp != "Denied":
                                metrics["core_details"][core_id % SYSTEM_CORES] = disp
                    except Exception as e:
                        print(f"[Scan Worker Error] {e}")

        # 나머지 처리
        for done in as_completed(active):
            core_id = active[done]
            try:
                batch, disp, sz = done.result()
                all_items.extend(batch)
                with metrics_lock:
                    metrics["total_scanned"] += len(batch)
                    metrics["processed_size"] += sz
                    metrics["elapsed_time"] = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
                    if disp and disp != "Denied":
                        metrics["core_details"][core_id % SYSTEM_CORES] = disp
            except Exception as e:
                print(f"[Scan Worker Error] {e}")

    return all_items


def run_engine(target):
    """증분 스캔: songs 테이블 기준으로 신규 추가 / 메타 업데이트 / 삭제된 파일 제거"""
    global metrics
    with metrics_lock:
        metrics.update({
            "is_running": True, "is_finished": False, "start_time": time.time(),
            "total_scanned": 0, "new_added": 0, "updated": 0, "deleted": 0, "skipped_count": 0,
            "processed_size": 0, "total_target_size": 1,
            "target_info": target, "progress_pct": 0,
            "elapsed_time": "00:00:00",
            "error": "",
            "scan_log": [],
            "phase": "scan",        # scan → tag → db → done
            "phase_current": 0,     # 현재 단계 처리 수
            "phase_total": 0,       # 현재 단계 전체 수
        })
    try:
        # 1. file_index에서 대상 경로의 기존 파일 목록 로드
        with db_mgr.get_conn() as conn:
            rows = conn.execute(
                "SELECT file_path, mtime FROM file_index WHERE file_path LIKE ?",
                (target.rstrip('\\') + '%',)
            ).fetchall()
        db_paths = {r['file_path']: r['mtime'] for r in rows}

        # 2. 디스크 스캔
        with metrics_lock:
            metrics["scan_log"].append("📂 디스크 스캔 시작...")
            metrics["phase"] = "scan"
            metrics["phase_current"] = 0
            metrics["phase_total"] = 0
        scanned = _collect_scan_results(target, MUSIC_EXTS)
        with metrics_lock: metrics["scan_log"].append(f"📂 스캔 완료: {len(scanned)}개 파일 발견")
        scanned_paths = {item['path'] for item in scanned}

        with metrics_lock: metrics["scan_log"].append(f"🔍 기존 DB 경로: {len(db_paths)}개 비교 중...")
        # 3. 삭제된 파일 제거 (file_index에 있는데 디스크에 없는 것)
        deleted = 0
        with db_mgr.get_conn() as conn:
            for db_path in db_paths:
                if db_path not in scanned_paths:
                    conn.execute("DELETE FROM file_index WHERE file_path=?", (db_path,))
                    deleted += 1
            conn.commit()

        # 4. 신규 / 변경 / 스킵 분류 후 file_index 배치 저장
        new_rows = []   # (file_path, mtime)
        upd_rows = []
        for item in scanned:
            fp = item['path']
            # surrogate 문자 포함 경로 정리
            try:
                fp = fp.encode('utf-8', 'surrogatepass').decode('utf-8', 'replace')
            except: pass
            if fp not in db_paths:
                new_rows.append((fp, item['mtime']))
            else:
                db_mtime = db_paths[fp] or 0
                if item['mtime'] > db_mtime + 1:
                    upd_rows.append((fp, item['mtime']))
                else:
                    with metrics_lock: metrics["skipped_count"] += 1

        total_to_save = len(new_rows) + len(upd_rows)
        with metrics_lock:
            metrics["scan_log"].append(f"💾 DB 저장 중... 신규:{len(new_rows)} 업데이트:{len(upd_rows)}")
            metrics["phase"]         = "db"
            metrics["phase_current"] = 0
            metrics["phase_total"]   = total_to_save

        # 5. file_index 배치 INSERT (청크로 나눠서 진행률 표시)
        CHUNK = 5000
        added = 0; updated = 0
        with db_mgr.get_conn() as conn:
            for i in range(0, len(new_rows), CHUNK):
                chunk = new_rows[i:i+CHUNK]
                conn.executemany(
                    "INSERT OR IGNORE INTO file_index (file_path, mtime) VALUES (?,?)", chunk)
                added += len(chunk)
                conn.commit()
                with metrics_lock:
                    metrics["phase_current"] = added + updated
                    metrics["new_added"]     = added
                    metrics["elapsed_time"]  = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
            for i in range(0, len(upd_rows), CHUNK):
                chunk = upd_rows[i:i+CHUNK]
                conn.executemany(
                    "INSERT OR REPLACE INTO file_index (file_path, mtime) VALUES (?,?)", chunk)
                updated += len(chunk)
                conn.commit()
                with metrics_lock:
                    metrics["phase_current"] = added + updated
                    metrics["updated"]       = updated
                    metrics["elapsed_time"]  = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))

        # 6. file_index에 배치 INSERT (청크로 나눠서 진행률 표시)
        # new_rows, upd_rows = (file_path, mtime) 튜플 리스트
        CHUNK = 5000
        added = 0; updated = 0
        with metrics_lock:
            metrics["phase_total"]   = len(new_rows) + len(upd_rows)
            metrics["phase_current"] = 0

        with db_mgr.get_conn() as conn:
            for i in range(0, len(new_rows), CHUNK):
                chunk = new_rows[i:i+CHUNK]
                conn.executemany(
                    "INSERT OR IGNORE INTO file_index (file_path, mtime) VALUES (?,?)", chunk)
                added += len(chunk)
                conn.commit()
                with metrics_lock:
                    metrics["phase_current"] = added + updated
                    metrics["new_added"]     = added
                    metrics["elapsed_time"]  = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
            for i in range(0, len(upd_rows), CHUNK):
                chunk = upd_rows[i:i+CHUNK]
                conn.executemany(
                    "INSERT OR REPLACE INTO file_index (file_path, mtime) VALUES (?,?)", chunk)
                updated += len(chunk)
                conn.commit()
                with metrics_lock:
                    metrics["phase_current"] = added + updated
                    metrics["updated"]       = updated
                    metrics["elapsed_time"]  = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))

        with metrics_lock:
            metrics["new_added"]    = added
            metrics["updated"]      = updated
            metrics["deleted"]      = deleted
            metrics["elapsed_time"] = time.strftime(
                "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
            metrics["scan_log"].append(f"✅ 완료 — 추가:{added} 업데이트:{updated} 삭제:{deleted}")
            metrics["phase"] = "done"
            metrics["phase_current"] = added + updated
            metrics["phase_total"] = added + updated
        print(f"[Scan] 완료 — 추가:{added} 업데이트:{updated} 삭제:{deleted}")

    except Exception as e:
        err_msg = str(e)
        print(f"[Scan Engine Error] {err_msg}")
        import traceback; traceback.print_exc()
        with metrics_lock:
            metrics["error"] = err_msg
    finally:
        with metrics_lock:
            metrics["is_running"] = False; metrics["is_finished"] = True; metrics["progress_pct"] = 100

def run_rebuild(target):
    """전체 재구축: 대상 경로의 songs 데이터 삭제 후 전체 재스캔"""
    global metrics
    with metrics_lock:
        metrics.update({
            "is_running": True, "is_finished": False, "start_time": time.time(),
            "total_scanned": 0, "new_added": 0, "skipped_count": 0,
            "processed_size": 0, "total_target_size": 1,
            "target_info": f"[재구축] {target}", "progress_pct": 0,
            "elapsed_time": "00:00:00",
            "error": "",
            "scan_log": [],
        })
    try:
        # 1. 대상 경로 file_index 삭제
        with db_mgr.get_conn() as conn:
            if target:
                conn.execute("DELETE FROM file_index WHERE file_path LIKE ?", (target.rstrip('\\') + '%',))
            else:
                conn.execute("DELETE FROM file_index")
            conn.commit()
        print(f"[Rebuild] 기존 데이터 삭제 완료")

        # 2. 전체 스캔
        scanned = _collect_scan_results(target, MUSIC_EXTS)

        # 3. 전부 INSERT
        added = 0
        # file_index에 배치 INSERT
        mtime_map = {item['path']: item['mtime'] for item in scanned}
        rows = [(fp, mtime_map.get(fp, 0)) for fp in mtime_map]

        CHUNK = 5000
        added = 0
        with db_mgr.get_conn() as conn:
            for i in range(0, len(rows), CHUNK):
                chunk = rows[i:i+CHUNK]
                conn.executemany(
                    "INSERT OR REPLACE INTO file_index (file_path, mtime) VALUES (?,?)",
                    chunk
                )
                conn.commit()
                added += len(chunk)
                with metrics_lock:
                    metrics["new_added"] = added
                    metrics["elapsed_time"] = time.strftime(
                        "%H:%M:%S", time.gmtime(time.time() - metrics.get("start_time", time.time())))
                print(f"[Rebuild] {added}/{len(rows)}건 저장 완료...")

        with metrics_lock:
            metrics["new_added"] = added
            metrics["updated"] = 0
            metrics["deleted"] = 0
        print(f"[Rebuild] 완료 — {added}곡 등록")

    except Exception as e:
        err_msg = str(e)
        print(f"[Rebuild Engine Error] {err_msg}")
        import traceback; traceback.print_exc()
        with metrics_lock:
            metrics["error"] = err_msg
    finally:
        with metrics_lock:
            metrics["is_running"] = False; metrics["is_finished"] = True; metrics["progress_pct"] = 100

# ==============================================================================
# [V213 추가 로직] 비파괴적 마이그레이션 도구
# ==============================================================================

def get_metadata_info_v213(path):
    artist, title, album = "Unknown", os.path.basename(path), "Unknown"
    if HAS_TAG_READER:
        try:
            audio = EasyID3(path)
            artist = audio.get('artist', ['Unknown'])[0]
            title = audio.get('title', [os.path.basename(path)])[0]
            album = audio.get('album', ['Unknown'])[0]
        except: pass
    return artist, title, album

@app.route('/api/tools/migrate_db', methods=['POST'])
def api_migrate_db():
    count = 0
    # 현재 탐색 중인 폴더 및 하위 폴더 스캔
    for root, dirs, files in os.walk(current_nav_path):
        for f in files:
            full_p = os.path.join(root, f)
            ext = os.path.splitext(f)[1].lower()
            
            # 1. 음악 파일이면 DB 등록
            if ext in MUSIC_EXTS:
                art, tit, alb = get_metadata_info_v213(full_p)
                db_mgr.save_song_metadata(full_p, art, tit, alb)
                count += 1
            
            # 2. 가사/해설 파일이면 내용 수집
            elif ext in ['.lrc', '.txt']:
                asset_type = 'lyrics'
                lang = ''
                if '.insight' in f: asset_type = 'insight'
                elif '.album_info' in f: asset_type = 'album_info'
                
                lang_match = re.search(r'\.(ko|en|ja|es|pt)\.', f)
                if lang_match: lang = lang_match.group(1)
                
                try:
                    text = read_text_file_multi_encoding(full_p)
                    if text:
                        # 확장자를 .mp3로 가정한 경로를 키로 사용 (모바일 연동용)
                        music_key = os.path.splitext(full_p)[0] + ".mp3"
                        _save_asset(music_key, asset_type, lang, text)
                except: pass
                
    return jsonify({"status": "ok", "processed": count})


# ==============================================================================
# [MODULE 7] DB ADMIN CONSOLE (ADDED V213)
# ==============================================================================

@app.route('/db')
def admin_db_view():
    return render_template('admin_db.html')

@app.route('/api/admin/tables')
def api_admin_tables():
    try:
        with db_mgr.get_conn() as conn:
            cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            tables = [r[0] for r in cur.fetchall()]
        return jsonify(tables)
    except Exception as e: return jsonify([])

@app.route('/api/admin/query', methods=['POST'])
def api_admin_query():
    sql = request.json.get('sql', '').strip()
    if not sql.lower().startswith('select'):
        return jsonify({"error": "Only SELECT queries are allowed for safety."})
    
    try:
        with db_mgr.get_conn() as conn:
            cur = conn.execute(sql)
            # [Fix] datetime 등 비-JSON 객체를 문자열로 변환
            rows = []
            for row in cur.fetchall():
                row_dict = dict(row)
                for k, v in row_dict.items():
                    if v is not None:
                        row_dict[k] = str(v)
                rows.append(row_dict)
            return jsonify({"rows": rows})
    except Exception as e:
        print(f"[Admin Query Error] {e}")
        return jsonify({"error": str(e)})

# ==============================================================================
# [MODULE 5] API ROUTES (V212 원본 유지)
# ==============================================================================

@app.route('/api/cancel_job')
def api_cancel_job():
    # temp_web.py는 동기식 처리가 많아 실제 중단은 어렵지만,
    # 프론트엔드 요청에 응답하여 UI 탈출을 돕습니다.
    return jsonify({"success": True})

def get_sample_rate(file_path, ffmpeg_cmd):
    # ffprobe가 없으면 기본값 44100 반환
    probe_cmd = ffmpeg_cmd.replace('ffmpeg.exe', 'ffprobe.exe')
    if not os.path.exists(probe_cmd): return 44100
    
    try:
        cmd = [
            probe_cmd, 
            '-v', 'error', 
            '-select_streams', 'a:0', 
            '-show_entries', 'stream=sample_rate', 
            '-of', 'default=noprint_wrappers=1:nokey=1', 
            file_path
        ]
        res = subprocess.check_output(cmd, stderr=subprocess.DEVNULL)
        return int(res.strip())
    except:
        return 44100

@app.route('/stream_music')
def stream_music():
    file_path = request.args.get('path')
    pitch = request.args.get('pitch', '0') # 키 조절 값
    
    # [Fix] 경로 정규화
    if file_path: file_path = os.path.normpath(file_path)
    if not file_path or not os.path.exists(file_path): 
        print(f"[Stream 404] File not found: {file_path}")
        return "File not found", 404
    
    if pitch == '0' or pitch == '': return send_file(file_path)

    # FFmpeg 경로 찾기 (강력한 버전)
    ffmpeg_cmd = "ffmpeg"
    
    # 1. 프로젝트 루트 (routes 폴더의 부모)
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local_ffmpeg_1 = os.path.join(root_dir, 'ffmpeg.exe')
    
    # 2. 현재 작업 디렉토리 (CWD)
    local_ffmpeg_2 = os.path.join(os.getcwd(), 'ffmpeg.exe')
    
    if os.path.exists(local_ffmpeg_1): ffmpeg_cmd = local_ffmpeg_1
    elif os.path.exists(local_ffmpeg_2): ffmpeg_cmd = local_ffmpeg_2
    else:
        # 시스템 경로에서도 못 찾으면 에러 처리
        try:
            subprocess.check_output("ffmpeg -version", shell=True)
        except:
             print("[Stream Pitch] ffmpeg not found in project or system path.")
             # 개발 환경이 아니면 여기서 send_file로 빠짐
             return send_file(file_path)

    try:
        pitch_float = float(pitch)
        if pitch_float == 0: return send_file(file_path)

        # 1. 원본 샘플링 레이트 확인 (ffprobe)
        origin_rate = get_sample_rate(file_path, ffmpeg_cmd)

        # 2. 정밀 피치 조절 로직
        factor = 2 ** (pitch_float / 12.0)
        new_rate = int(origin_rate * factor)
        
        # 3. atempo 체이닝
        tempo_factor = 1.0 / factor
        filter_parts = [f"asetrate={new_rate}"]
        
        while tempo_factor < 0.5:
            filter_parts.append("atempo=0.5")
            tempo_factor /= 0.5
        while tempo_factor > 2.0:
            filter_parts.append("atempo=2.0")
            tempo_factor /= 2.0
            
        if abs(tempo_factor - 1.0) > 0.01:
            filter_parts.append(f"atempo={tempo_factor}")
            
        # 4. 최종 리샘플링 (중요: 이걸 해야 싱크가 덜 밀림)
        filter_parts.append(f"aresample={origin_rate}")
        
        filter_str = ",".join(filter_parts)
        
        cmd = [ffmpeg_cmd, '-i', file_path, '-af', filter_str, '-f', 'mp3', '-']
        # [V214 Fix] stderr를 DEVNULL로 보내어 버퍼 풀(Buffer Full)로 인한 행 방지
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        def generate():
            try:
                # [V214 Fix] 버퍼 크기를 64KB로 증설하여 대용량 파일 처리 성능 향상
                while True:
                    data = process.stdout.read(65536)
                    if not data: break
                    yield data
            finally:
                if process.poll() is None:
                    process.kill()
                process.stdout.close()

        return Response(stream_with_context(generate()), mimetype="audio/mp3")

    except Exception as e:
        import traceback
        print(f"[Stream Pitch Error] {e}")
        traceback.print_exc()
        return send_file(file_path)

@app.route('/get_lyrics')
def get_lyrics():
    music_path = request.args.get('path')
    force_ai = request.args.get('force_ai')
    user_instruction = request.args.get('instruction', '')
    
    if not music_path: return jsonify({'lyrics': '경로 없음', 'type': 'none'})
    
    # [V213 DB 우선 조회]
    _db_result = db_mgr.get_asset(music_path, 'lyrics', '')
    db_content = _db_result.get('raw') if isinstance(_db_result, dict) else _db_result
    if db_content and force_ai != 'true':
        return jsonify({'lyrics': db_content, 'type': 'lrc' if '[' in db_content else 'text'})

    base = os.path.splitext(music_path)[0]
    
    # 1. Force AI (강제 요청 -> 생성/덮어쓰기)
    if force_ai == 'true':
        print(f"[FORCE] AI LRC 요청: {os.path.basename(music_path)}")
        ai_result = run_ai_listening_lrc(music_path, user_instruction)
        
        if ai_result:
            try:
                lrc_save_path = base + ".lrc"
                with open(lrc_save_path, "w", encoding="utf-8") as f: 
                    f.write(ai_result)
                _save_asset(music_path, 'lyrics', '', ai_result)
                print(f"💾 [저장] LRC 파일 및 DB 덮어쓰기 완료: {os.path.basename(lrc_save_path)}")

            except Exception as e:
                print(f"!! 파일 저장 실패: {e}")

            if "[" in ai_result and "]" in ai_result and ":" in ai_result:
                return jsonify({'lyrics': ai_result, 'type': 'lrc'}) 
            else:
                return jsonify({'lyrics': f"[🤖 AI 결과 (싱크 없음)]\n\n{ai_result}", 'type': 'text'})
        else:
            return jsonify({'lyrics': "AI 듣기 실패", 'type': 'text'})

    # 2. [최우선] 로컬 파일 (.lrc)
    if os.path.exists(base + '.lrc'):
        try:
            with open(base + '.lrc', 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
                _save_asset(music_path, 'lyrics', '', content)
                return jsonify({'lyrics': content, 'type': 'lrc'})
        except: pass
    if os.path.exists(base + '.txt'):
        try:
            with open(base + '.txt', 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
                return jsonify({'lyrics': content, 'type': 'text'})
        except: pass
    
    # 3. Web Search
    search_query = get_metadata_query(music_path)
    if not search_query: search_query = clean_filename(os.path.basename(music_path))

    lyrics = None
    if len(search_query) > 1:
        is_korean = has_korean(search_query)
        if is_korean:
            lyrics = crawl_lyrics_naver(search_query)
            if not lyrics: lyrics = crawl_lyrics_google(search_query)
        else:
            lyrics = crawl_lyrics_google(search_query)
            if not lyrics: lyrics = crawl_lyrics_naver(search_query)

    if lyrics:
        return jsonify({'lyrics': f"[Web 검색: {search_query}]\n\n{lyrics}", 'type': 'text'})
    
    # 4. AI Fallback (자동 실행 -> 저장)
    print("[FAIL] 검색 실패 -> AI 자동 실행")
    ai_result = run_ai_listening_lrc(music_path, user_instruction)
    
    if ai_result:
        try:
            lrc_save_path = base + ".lrc"
            with open(lrc_save_path, "w", encoding="utf-8") as f: f.write(ai_result)
            _save_asset(music_path, 'lyrics', '', ai_result)
        except: pass

        if "[" in ai_result and "]" in ai_result and ":" in ai_result:
            return jsonify({'lyrics': ai_result, 'type': 'lrc'})
        else:
            return jsonify({'lyrics': f"[🤖 AI 받아쓰기 결과]\n\n{ai_result}", 'type': 'text'})
    else:
        link = f"https://www.google.com/search?q={search_query}+lyrics"
        return jsonify({'lyrics': f"검색 및 AI 실패.\n\n링크:\n{link}", 'type': 'text'})

@app.route('/api/win/auto-gen-smart-flat-classic', methods=['POST'])
def api_autogen_smart_flat_classic():
    load_config()
    data = request.get_json(silent=True) or {}
    raw_path = (data.get('path') or '').strip()
    source_root = os.path.normpath(raw_path.replace('/', os.sep)) if raw_path else ''
    count = 0
    if not source_root or not os.path.isdir(source_root):
        return jsonify({"count": 0, "msg": "소스 경로가 없거나 폴더가 아닙니다."})

    def collect_songs_from_dir(d_p):
        try:
            return [os.path.join(d_p, f) for f in sorted(os.listdir(d_p))
                    if (os.path.splitext(f)[1] or '').lower() in MUSIC_EXTS]
        except Exception:
            return []

    def write_playlist_final(name, dest_p, songs):
        pl_path = os.path.join(dest_p, name + ".m3u")
        existing = []
        if os.path.exists(pl_path):
            try:
                with open(pl_path, 'r', encoding='utf-8-sig') as f:
                    existing = [l.strip() for l in f if l.strip() and not l.startswith("#")]
            except Exception:
                pass
        combined = list(dict.fromkeys(existing + songs))
        with open(pl_path, 'w', encoding='utf-8-sig') as f:
            f.write("#EXTM3U\n" + "\n".join(combined))

    def write_playlist_final_current(src_p, dest_p):
        nonlocal count
        songs = collect_songs_from_dir(src_p)
        if songs:
            write_playlist_final(os.path.basename(src_p.rstrip("\\/")), dest_p, songs)
            count += 1

    def recurse_when_has_subfolders(src_dir, dest_base):
        """같은 원칙을 모든 계층에 적용: 서브 없으면 플레이리스트만, 서브 있으면 폴더 만들고 그 안에 플레이리스트/하위 폴더."""
        nonlocal count
        items = os.listdir(src_dir)
        all_subs = [n for n in items if os.path.isdir(os.path.join(src_dir, n))]
        disk_subs = [n for n in all_subs if n.lower().startswith(('disk', 'disc', 'cd'))]
        normal_subs = [n for n in all_subs if n not in disk_subs]
        write_playlist_final_current(src_dir, dest_base)
        for d_name in sorted(disk_subs):
            sub_path = os.path.join(src_dir, d_name)
            sub_items = os.listdir(sub_path)
            sub_all = [n for n in sub_items if os.path.isdir(os.path.join(sub_path, n))]
            sub_has_subfolders = bool(sub_all)
            if not sub_has_subfolders:
                sub_songs = collect_songs_from_dir(sub_path)
                if sub_songs:
                    write_playlist_final(d_name, dest_base, sub_songs)
                    count += 1
            else:
                new_dest = os.path.join(dest_base, d_name)
                os.makedirs(new_dest, exist_ok=True)
                recurse_when_has_subfolders(sub_path, new_dest)
        for sub_n in normal_subs:
            sub_path = os.path.join(src_dir, sub_n)
            sub_items = os.listdir(sub_path)
            sub_all = [n for n in sub_items if os.path.isdir(os.path.join(sub_path, n))]
            sub_has_subfolders = bool(sub_all)
            if not sub_has_subfolders:
                sub_songs = collect_songs_from_dir(sub_path)
                if sub_songs:
                    write_playlist_final(sub_n, dest_base, sub_songs)
                    count += 1
            else:
                new_dest = os.path.join(dest_base, sub_n)
                os.makedirs(new_dest, exist_ok=True)
                recurse_when_has_subfolders(sub_path, new_dest)

    start_folder_name = os.path.basename(source_root.rstrip("\\/"))
    dest_base = current_nav_path if (current_nav_path and os.path.isdir(current_nav_path)) else current_storage_root
    if not dest_base:
        return jsonify({"count": 0, "msg": "보관소 경로가 설정되지 않았습니다. 경로 변경에서 폴더를 지정하세요."})

    items = os.listdir(source_root)
    all_subs = [n for n in items if os.path.isdir(os.path.join(source_root, n))]
    disk_subs = [n for n in all_subs if n.lower().startswith(('disk', 'disc', 'cd'))]
    normal_subs = [n for n in all_subs if n not in disk_subs]
    has_subfolders = bool(disk_subs or normal_subs)

    created_folder = None
    err_msg = None

    if not has_subfolders:
        songs = collect_songs_from_dir(source_root)
        if songs:
            write_playlist_final(start_folder_name, dest_base, songs)
            count = 1
    else:
        target_root_dir = os.path.join(dest_base, start_folder_name)
        os.makedirs(target_root_dir, exist_ok=True)
        created_folder = start_folder_name
        try:
            recurse_when_has_subfolders(source_root, target_root_dir)
        except Exception as e:
            err_msg = str(e)
            print("[auto-gen] recurse_when_has_subfolders error: %s" % e, flush=True)

    top_items = 0
    top_music = 0
    try:
        top_items = len(os.listdir(source_root))
        top_music = len(collect_songs_from_dir(source_root))
    except Exception:
        pass
    debug = {"source_root": source_root, "top_items": top_items, "top_music": top_music}
    if err_msg:
        return jsonify({"count": count, "created_folder": created_folder, "dest_base": dest_base, "msg": "오류: " + err_msg, "debug": debug})
    return jsonify({"count": count, "created_folder": created_folder, "dest_base": dest_base, "debug": debug})

@app.route('/api/win/new-folder', methods=['POST'])
def api_newfolder():
    try: os.makedirs(os.path.join(current_nav_path, request.json.get('name')), exist_ok=True); return jsonify({"status":"ok"})
    except: return jsonify({"status":"err"})

@app.route('/api/win/delete', methods=['POST'])
def api_delete():
    p = request.json.get('path')
    t = request.json.get('type')
    try:
        # songs 테이블에서 먼저 제거
        if t == 'DIR':
            # 폴더 삭제 → 해당 경로 아래 모든 파일 songs에서 제거
            try:
                with db_mgr.get_conn() as conn:
                    conn.execute(
                        "DELETE FROM file_index WHERE file_path LIKE ?",
                        (p.rstrip('\\') + '\\%',)
                    )
                    conn.commit()
            except Exception as e:
                print(f"[Delete DB Error] {e}")
            shutil.rmtree(p)
        else:
            # 파일 삭제
            if p.lower().endswith('.m3u') or p.lower().endswith('.m3u8'):
                # 플레이리스트 삭제 → 그 안의 경로들을 songs에서 제거
                try:
                    pl_songs = []
                    try:
                        with open(p, 'r', encoding='utf-8-sig') as f:
                            pl_songs = [l.strip() for l in f if l.strip() and not l.startswith("#")]
                    except:
                        with open(p, 'r', encoding='utf-16') as f:
                            pl_songs = [l.strip() for l in f if l.strip() and not l.startswith("#")]
                    if pl_songs:
                        with db_mgr.get_conn() as conn:
                            for fp in pl_songs:
                                conn.execute("DELETE FROM file_index WHERE file_path=?", (fp,))
                            conn.commit()
                        print(f"[Playlist Delete] songs 테이블에서 {len(pl_songs)}곡 제거")
                except Exception as e:
                    print(f"[Playlist Delete DB Error] {e}")
            os.remove(p)
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"status": "err", "msg": str(e)})

@app.route('/api/explorer/drives')
def api_drives(): return jsonify([f"{l}:\\" for l in string.ascii_uppercase if os.path.exists(f"{l}:\\")])

@app.route('/api/explorer/list')
def api_explist():
    raw = (request.args.get('path') or '').strip()
    p = os.path.normpath(raw.replace('/', os.sep)) if raw else ''
    f_d, f_f = [], []
    try:
        if p and os.path.isdir(p):
            for n in sorted(os.listdir(p)):
                fp = os.path.join(p, n)
                if os.path.isdir(fp): f_d.append({"name": n, "path": fp})
                else: f_f.append({"name": n, "path": fp})
    except Exception as e:
        print("[explorer/list] path=%r error: %s" % (p, e), flush=True)
    return jsonify({"folders": f_d, "files": [f for f in f_f if (os.path.splitext(f['name'])[1] or '').lower() in MUSIC_EXTS]})

@app.route('/api/config/get')
def api_getcfg():
    load_config()
    return jsonify({"path": current_storage_root})

@app.route('/api/config/set', methods=['POST'])
def api_setcfg():
    if save_config(request.json.get('path')): return jsonify({"status":"ok"})
    return jsonify({"status":"err"}), 400

@app.route('/api/tools/purge', methods=['POST'])
def api_purge(): run_integrity_purge(); return jsonify({"status":"ok"})

@app.route('/api/scan/duplicates')
def api_scan_duplicates():
    """중복 파일 검사: 파일명 + 바로 상위 폴더명 기준으로 그룹핑"""
    from collections import defaultdict
    results = {'by_file': [], 'total_a': 0}
    try:
        with db_mgr.get_conn() as conn:
            all_paths = [r['file_path'] for r in
                         conn.execute("SELECT file_path FROM file_index").fetchall()]

        # 파일명 + 상위폴더명 기준으로 그룹핑
        groups = defaultdict(list)
        for fp in all_paths:
            filename  = os.path.basename(fp)
            parent    = os.path.basename(os.path.dirname(fp))
            key       = f"{parent}\\{filename}".lower()
            groups[key].append(fp)

        for key, paths in groups.items():
            if len(paths) < 2:
                continue
            results['by_file'].append({
                'key':   key,
                'count': len(paths),
                'paths': sorted(paths)
            })

        results['by_file'].sort(key=lambda x: -x['count'])
        results['by_file'] = results['by_file'][:500]
        results['total_a'] = len(results['by_file'])

    except Exception as e:
        print(f"[Duplicates Error] {e}")
        import traceback; traceback.print_exc()
        return jsonify({'error': str(e)})

    return jsonify(results)

@app.route('/api/search')
def api_search():
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify([])
    like = f'%{q}%'
    try:
        with db_mgr.get_conn() as conn:
            cur = conn.execute("""
                SELECT file_path,
                       REPLACE(file_path, '\', '/') AS display_name
                FROM file_index
                WHERE file_path LIKE ? COLLATE NOCASE
                ORDER BY file_path
                LIMIT 800
            """, (like,))
            res = [{"name": os.path.basename(r['file_path']), "path": r['file_path']}
                   for r in cur.fetchall()]
        return jsonify(res)
    except Exception as e:
        print(f"[Search Error] {e}")
        return jsonify([])

@app.route('/api/scan/status')
def api_status(): return jsonify(metrics)

@app.route('/api/scan/start', methods=['POST'])
def api_ignite():
    t = request.json.get('path', '')
    # 즉시 초기화 (이전 스캔 결과가 남아있으면 JS가 오인)
    with metrics_lock:
        metrics["is_running"]  = True
        metrics["is_finished"] = False
        metrics["progress_pct"] = 0
        metrics["total_scanned"] = 0
        metrics["new_added"] = 0
        metrics["updated"] = 0
        metrics["deleted"] = 0
        metrics["skipped_count"] = 0
        metrics["elapsed_time"] = "00:00:00"
        metrics["target_info"] = t
        metrics["error"] = ""
        metrics["scan_log"] = []
        metrics["phase"] = "scan"
        metrics["phase_current"] = 0
        metrics["phase_total"] = 0
    threading.Thread(target=run_engine, args=(t,), daemon=True).start()
    return jsonify({"status": "ignited"})

@app.route('/api/scan/rebuild', methods=['POST'])
def api_rebuild():
    """라이브러리 전체 재구축 (songs 테이블 초기화 후 전체 재스캔)"""
    with metrics_lock:
        if metrics.get("is_running"):
            return jsonify({"status": "error", "msg": "이미 스캔 중입니다."})
    t = request.json.get('path', '')
    threading.Thread(target=run_rebuild, args=(t,), daemon=True).start()
    return jsonify({"status": "rebuilding"})

@app.route('/api/storage/list')
def api_stlist():
    load_config()
    global current_nav_path; items_d, items_f = [], []
    if not current_nav_path or not os.path.isdir(current_nav_path):
        return jsonify({"items": [], "is_sub": False, "parent": ""})
    is_sub = (current_nav_path.strip('\\').lower() != current_storage_root.strip('\\').lower())
    parent = os.path.dirname(current_nav_path.rstrip('\\')) if is_sub else ""
    items = []
    try:
        for n in sorted(os.listdir(current_nav_path)):
            fp = os.path.join(current_nav_path, n)
            if os.path.isdir(fp): items_d.append({"name":n,"path":fp,"type":"DIR"})
            else: items_f.append({"name":n,"path":fp,"type":"FILE"})
        m3u_only = [f for f in items_f if f['name'].lower().endswith('.m3u')]
        items_d.sort(key=lambda x: x['name'].lower())
        m3u_only.sort(key=lambda x: x['name'].lower())
        items = items_d + m3u_only
    except Exception:
        pass
    return jsonify({"items": items, "is_sub": is_sub, "parent": parent})

@app.route('/api/storage/nav', methods=['POST'])
def api_stnav():
    global current_nav_path
    data = request.get_json(silent=True) or {}
    raw = (data.get('path') or '').strip()
    if raw:
        current_nav_path = os.path.normpath(raw.replace('/', os.sep))
        if not os.path.isdir(current_nav_path):
            current_nav_path = raw
    return jsonify({"status": "ok"})

@app.route('/api/playlist/load')
def api_loadpl():
    p = request.args.get('path')
    songs = []
    if not p:
        return jsonify({"songs": []})
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8-sig') as f:
                songs = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        except:
            try:
                with open(p, 'r', encoding='utf-16') as f:
                    songs = [l.strip() for l in f if l.strip() and not l.startswith("#")]
            except: pass

    # 플레이리스트의 파일 경로들을 file_index에 등록 (없는 것만)
    if songs:
        def _register():
            rows = []
            for fp in songs:
                if not fp or not os.path.exists(fp): continue
                try:
                    rows.append((fp, os.path.getmtime(fp)))
                except: pass
            if rows:
                try:
                    with db_mgr.get_conn() as conn:
                        conn.executemany(
                            "INSERT OR IGNORE INTO file_index (file_path, mtime) VALUES (?,?)",
                            rows
                        )
                        conn.commit()
                except Exception as e:
                    print(f"[Playlist Register Error] {e}")
        threading.Thread(target=_register, daemon=True).start()

    return jsonify({"songs": songs})

@app.route('/api/playlist/save', methods=['POST'])
def api_save():
    d = request.json
    input_p = d.get('full_path')
    songs = d.get('songs', [])
    over = d.get('overwrite')
    try:
        target_path = input_p if (over and os.path.isabs(input_p)) else os.path.join(current_nav_path, input_p)
        with open(target_path, 'w', encoding='utf-8-sig') as f:
            f.write("#EXTM3U\n" + "\n".join(songs))

        # 저장된 플레이리스트의 파일들을 file_index에 등록 (없는 것만)
        if songs:
            def _register():
                rows = []
                for fp in songs:
                    if not fp or not os.path.exists(fp): continue
                    try:
                        rows.append((fp, os.path.getmtime(fp)))
                    except: pass
                if rows:
                    try:
                        with db_mgr.get_conn() as conn:
                            conn.executemany(
                                "INSERT OR IGNORE INTO file_index (file_path, mtime) VALUES (?,?)",
                                rows
                            )
                            conn.commit()
                    except Exception as e:
                        print(f"[Playlist Save Register Error] {e}")
            threading.Thread(target=_register, daemon=True).start()

        return jsonify({
            "status": "ok",
            "saved_name": os.path.basename(target_path),
            "saved_full_path": os.path.abspath(target_path)
        })
    except Exception as e:
        return jsonify({"status": "err", "msg": str(e)})

@desktop_bp.route('/')
def index(): return render_template_v213()

def render_template_v213():
    return render_template('desktop.html', system_cores=SYSTEM_CORES)

# ==============================================================================
# [MODULE 6] BATCH UPDATE - 보조 함수
# ==============================================================================

def add_batch_log(msg):
    timestamp = datetime.datetime.now().strftime('%H:%M:%S')
    entry = f"[{timestamp}] {msg}"
    print(entry)
    with batch_lock:
        batch_status['log'].append(entry)
        if len(batch_status['log']) > 100: batch_status['log'].pop(0)

def search_lrc_simple(artist, title):
    clean_artist = re.sub(r'[^\w\s]', '', artist).strip()
    clean_title = re.sub(r'[^\w\s]', '', title).strip()
    
    # 1. LRCLIB (Synced LRC 우선)
    try:
        url = "https://lrclib.net/api/search"
        params = {"artist_name": clean_artist, "track_name": clean_title}
        resp = requests.get(url, params=params, timeout=4)
        if resp.status_code == 200:
            for item in resp.json():
                if item.get("syncedLyrics"): return item["syncedLyrics"], "LRCLIB"
    except: pass

    # 2. Google Search (Text) - 외국곡 포함 커버리지 높음
    text_lrc = crawl_lyrics_google(f"{artist} {title}")
    if text_lrc: return text_lrc, "Google(Text)"

    # 3. Naver Search (Text) - 한국곡 백업
    text_lrc = crawl_lyrics_naver(f"{artist} {title}")
    if text_lrc: return text_lrc, "Naver(Text)"
    
    return None, None

def get_metadata_with_ai_fallback(file_path):
    # 1. 파일 태그 시도
    art, tit, alb = get_metadata_info_v213(file_path)
    
    # 2. 검증 (Unknown이거나 너무 짧으면 AI 요청)
    is_bad = False
    if art.lower() in ["unknown", "artist", ""] or tit.lower() in ["track", "title", "unknown", ""]:
        is_bad = True
    
    # 태그가 정상이면 바로 리턴
    if not is_bad:
        return art, tit, alb
        
    # 3. AI에게 파일명으로 추론 요청 (2차 시도)
    if not HAS_AI or not SELECTED_MODEL_NAME:
        return art, tit, alb # AI 없으면 그냥 불량 데이터라도 씀
        
    try:
        filename = os.path.basename(file_path)
        # [V213 Batch] AI에게 파일명 분석 요청 (Flash 모델 사용)
        prompt = f"""
        Analyze this filename: "{filename}"
        Extract Artist and Title.
        Format: Artist|Title|Album
        If album is unknown, use 'Unknown'.
        """
        res = client.models.generate_content(
            model=SELECTED_MODEL_NAME,
            contents=prompt
        )
        text = res.text.strip()
        if '|' in text:
            parts = text.split('|')
            if len(parts) >= 2:
                n_art = parts[0].strip()
                n_tit = parts[1].strip()
                n_alb = parts[2].strip() if len(parts) > 2 else "Unknown"
                if n_art and n_tit:
                    print(f"[AI Fixed] {filename} -> {n_art} - {n_tit}")
                    return n_art, n_tit, n_alb
    except: pass
    
    return art, tit, alb


@app.route('/api/tools/merge_assets', methods=['POST'])
def api_merge_assets():
    count = _merge_legacy_assets()
    return jsonify({"success": True, "count": count})

@app.route('/api/tools/batch_start', methods=['POST'])
def api_batch_start():
    with batch_lock:
        if batch_status['is_running']: return jsonify({"success": False, "msg": "Running"})
    
    path = request.json.get('path', '')
    if path and not os.path.exists(path): return jsonify({"success": False, "msg": "Invalid Path"})
    
    t = threading.Thread(target=run_batch_engine, args=(path,))
    t.daemon = True
    t.start()
    return jsonify({"success": True})

@app.route('/api/tools/batch_stop')
def api_batch_stop():
    with batch_lock: batch_status['is_running'] = False
    return jsonify({"success": True})

@app.route('/api/tools/batch_status')
def api_batch_status():
    return jsonify(batch_status)

# [NOTE] 서버 실행은 jukebox_server.py 가 담당합니다. (Blueprint 모드)
