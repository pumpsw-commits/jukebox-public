
# -*- coding: utf-8 -*-
"""
================================================================================
[V52.1] REFINED REFRESH & CHAT POLICY
[NEW] Refresh (🔄) button now correctly clears existing data before recreating
[NEW] Chat prompts are always appended to existing history
[FIX] Strict asset_type filtering to prevent lyrics/insight mix-up
[FIX] Removed confusing physical file sync logic from info routes
================================================================================
"""

import os
import socket
import urllib.parse
import re
import threading
import json
import sqlite3
import multiprocessing
import time
import sys
import io
from datetime import datetime
import io
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
import queue as queue_module
from difflib import SequenceMatcher

# [인코딩 해결] -> jukebox_server.py에서 통합 관리
# if sys.platform == 'win32':
#    # write_through=True enables immediate flushing of logs
#    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', write_through=True)
#    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', write_through=True)

# 외부 라이브러리
import subprocess

try:
    import requests
except ImportError:
    requests = None

try:
    import syncedlyrics
except ImportError:
    print("[Mobile] syncedlyrics module not found. Installing...", flush=True)
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "syncedlyrics"])
        import syncedlyrics
        print("[Mobile] syncedlyrics installed successfully.", flush=True)
    except Exception as e:
        print(f"[Mobile] Failed to install syncedlyrics: {e}", flush=True)
        syncedlyrics = None

try:
    from tinytag import TinyTag
except ImportError:
    TinyTag = None

try:
    from jukebox_core.acrcloud import acrcloud_identify
except ImportError:
    acrcloud_identify = None

try:
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4
    HAS_MUTAGEN = True
except ImportError:
    HAS_MUTAGEN = False

from flask import Blueprint, render_template, render_template_string, request, send_file, redirect, url_for, jsonify, Response, stream_with_context, send_from_directory
import hashlib
import glob as glob_module

# [V58.0] Blueprint Setup (Mobile Extension)
mobile_bp = Blueprint('mobile', __name__, template_folder='../templates', static_folder='../static')
app = mobile_bp # [Magic Alias] Redirects all @app.route to @mobile_bp.route

# YouTube 다운로드 임시 파일 (token -> 절대경로). 곡 전환/닫기 시 삭제용.
_yt_temp_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'yt_temp')
_yt_temp_files = {}
_yt_temp_lock = threading.Lock()

# -------------------------------------------------------------------------
# [V99.9] MP3 Converter (ffmpeg required in root)
# -------------------------------------------------------------------------
@app.route('/convert_to_mp3', methods=['POST'])
def convert_to_mp3():
    try:
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': 'No file part'}), 400
            
        file = request.files['file']
        if file.filename == '':
            return jsonify({'success': False, 'error': 'No selected file'}), 400

        # 1. Save upload (WebM or other source)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        temp_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp_convert")
        if not os.path.exists(temp_dir): os.makedirs(temp_dir)
        
        # [V214 Fix] 클라이언트가 보낸 원본 파일명에서 확장자 추출
        orig_ext = os.path.splitext(file.filename)[1].lower() if file.filename else ".webm"
        if not orig_ext: orig_ext = ".webm"
        
        input_filename = f"rec_{timestamp}{orig_ext}"
        input_path = os.path.join(temp_dir, input_filename)
        file.save(input_path)
        
        # 업로드된 파일이 비어 있거나 너무 짧으면 변환 불가
        if not os.path.exists(input_path) or os.path.getsize(input_path) < 256:
            try: os.remove(input_path)
            except: pass
            return jsonify({'success': False, 'error': '업로드된 파일이 비어 있거나 너무 짧습니다. 녹음을 조금 더 하신 뒤 다시 시도해 주세요.'}), 400
        
        # 2. Convert to MP3
        output_filename = f"recording_{timestamp}.mp3"
        output_path = os.path.join(temp_dir, output_filename)
        
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # 프로젝트 폴더: ffmpeg.exe 또는 ffmpeg (확장자 없음) 둘 다 확인
        tried = []
        ffmpeg_exe = os.path.join(project_root, "ffmpeg.exe")
        tried.append(ffmpeg_exe + (" (있음)" if os.path.exists(ffmpeg_exe) else " (없음)"))
        if not os.path.exists(ffmpeg_exe):
            ffmpeg_exe = os.path.join(project_root, "ffmpeg")
            tried.append(ffmpeg_exe + (" (있음)" if os.path.exists(ffmpeg_exe) else " (없음)"))
        if not os.path.exists(ffmpeg_exe):
            ffmpeg_exe = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
            tried.append("PATH의 ffmpeg: " + (ffmpeg_exe if ffmpeg_exe else "없음"))
        if not ffmpeg_exe or not os.path.exists(ffmpeg_exe):
            err = "ffmpeg를 찾을 수 없습니다. 프로젝트 폴더: %s\n시도한 경로: %s\n\n해당 폴더에 ffmpeg.exe(또는 ffmpeg)를 넣거나, PC에 ffmpeg를 설치해 주세요." % (project_root, ", ".join(tried))
            return jsonify({'success': False, 'error': err}), 500

        # [V214 Fix] FFmpeg: 손상/불완전 헤더 허용. M4A/MP4만 포맷 명시(mov), WebM은 자동 감지
        cmd = [ffmpeg_exe, "-y", "-fflags", "+genpts+igndts", "-err_detect", "ignore_err"]
        if orig_ext in (".m4a", ".mp4", ".3gp"):
            cmd.extend(["-f", "mov"])
        cmd.extend(["-i", input_path, "-acodec", "libmp3lame", "-q:a", "2", output_path])
        
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            stdout, stderr = proc.communicate()
            err_msg = stderr.decode('utf-8', errors='ignore')
            
            # WebM인데 실패 시: 재뮤깅(-c copy) 후 재시도 (조각난 WebM 대응)
            if proc.returncode != 0 and orig_ext in (".webm", ".weba") and ("Invalid data" in err_msg or "Error opening input" in err_msg):
                fixed_path = os.path.join(temp_dir, f"rec_fixed_{timestamp}.webm")
                remux = [ffmpeg_exe, "-y", "-err_detect", "ignore_err", "-i", input_path, "-c", "copy", fixed_path]
                p2 = subprocess.Popen(remux, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                p2.communicate()
                if p2.returncode == 0 and os.path.exists(fixed_path) and os.path.getsize(fixed_path) > 0:
                    try: os.remove(input_path)
                    except Exception: pass
                    input_path = fixed_path
                    cmd2 = [ffmpeg_exe, "-y", "-i", input_path, "-acodec", "libmp3lame", "-q:a", "2", output_path]
                    proc = subprocess.Popen(cmd2, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    stdout, stderr = proc.communicate()
                    err_msg = stderr.decode('utf-8', errors='ignore')
                try:
                    if os.path.exists(fixed_path): os.remove(fixed_path)
                except Exception: pass
            
            if proc.returncode != 0:
                print(f"[FFmpeg Error] {err_msg}")
                size_hint = ""
                try:
                    sz = os.path.getsize(input_path)
                    size_hint = " (업로드 파일 크기: %d 바이트)" % sz
                except Exception:
                    pass
                # 마지막 몇 줄만 전달 (전체 버전 정보 제외)
                lines = [l for l in err_msg.strip().splitlines() if l.strip() and "Copyright" not in l and "configuration:" not in l and "libav" not in l]
                short_err = "\n".join(lines[-8:]) if lines else err_msg[-500:]
                return jsonify({'success': False, 'error': 'FFmpeg 변환 실패%s\n%s' % (size_hint, short_err)}), 500
                
        except Exception as e:
            print(f"[CONVERT PROC ERROR] {e}")
            return jsonify({'success': False, 'error': str(e)}), 500
        
        # 3. Clean input
        try: 
            if os.path.exists(input_path): os.remove(input_path)
        except: pass
        
        # 4. Return file with slightly delayed cleanup
        # [V214 Fix] 전송 안정성을 위해 2분 뒤 삭제로 연장
        def delayed_delete(path):
            time.sleep(120) 
            try: 
                if os.path.exists(path): os.remove(path)
            except: pass
        
        threading.Thread(target=delayed_delete, args=(output_path,)).start()
        
        # [V214 Fix] 파일 존재 여부 최종 확인
        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            return jsonify({'success': False, 'error': 'Resulting MP3 file is empty or missing'}), 500

        return send_file(output_path, as_attachment=True, download_name=output_filename, mimetype="audio/mpeg")

    except Exception as e:
        print(f"[CONVERT ERROR] {e}")
        return jsonify({'success': False, 'error': str(e)}), 500




# -------------------------------------------------------------------------
# [SYSTEM CONFIGURATION]
# -------------------------------------------------------------------------
ENABLE_ACTION_LOGGING = True  # 개발 단계: 모든 데이터 변경/삭제를 action_logs에 기록
# [V2.0] CodeBackupManager → jukebox_core/utils.py 로 이전
# 프로젝트 전체 멀티파일 백업은 jukebox_server.py 시작 시 자동 실행됨

HAS_AI = False
SELECTED_MODEL_NAME = ""
client = None

LANG_MAP = {
    'ko': 'Korean', 'en': 'English', 'ja': 'Japanese', 'zh': 'Chinese',
    'fr': 'French', 'de': 'German', 'it': 'Italian', 'es': 'Spanish',
    'pt': 'Portuguese'
}

try:
    from google import genai
    GOOGLE_API_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    client = genai.Client(api_key=GOOGLE_API_KEY)
    
    models = list(client.models.list())
    valid_model_names = [m.name for m in models]
    
    # [V57.2] 모델 분리: 정밀 작업(Pro) vs 일반 작업(Flash)
    MODEL_PRO = ""
    MODEL_FLASH = ""
    
    # 1. Pro 모델 찾기 (음악 분석용)
    for m in valid_model_names:
        if "pro" in m.lower():
            MODEL_PRO = m
            break
    
    # 2. Flash 모델 찾기 (번역/해설/채팅용)
    flash_priority = ["gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-flash-8b"]
    for target in flash_priority:
        for m in valid_model_names:
            if target in m:
                MODEL_FLASH = m
                break
        if MODEL_FLASH: break
    
    # Fallback
    if not MODEL_FLASH: MODEL_FLASH = MODEL_PRO
    if not MODEL_PRO: MODEL_PRO = MODEL_FLASH
    
    SELECTED_MODEL_NAME = MODEL_FLASH # 기본은 Flash
    if SELECTED_MODEL_NAME:
        HAS_AI = True
except Exception as e:
    print(f"[AI CONFIG ERROR] {e}")

# -------------------------------------------------------------------------
# [DATABASE MANAGER]
# -------------------------------------------------------------------------
class DatabaseManager:
    def __init__(self, db_path=None):
        if db_path is None:
            # [V80.95] DB 경로를 프로젝트 루트로 명확히 고정 (경로 혼동 방지)
            root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            self.db_path = os.path.join(root_dir, "jukebox_master_new.db")
        else:
            self.db_path = db_path
            
        self.init_db()
        self.executor = ThreadPoolExecutor(max_workers=multiprocessing.cpu_count() * 2)
        # [V80.95] 시작 시 WAL 체크포인트 실행 (파일 업데이트 반영)
        self.checkpoint()

    def checkpoint(self):
        try:
            with self.get_conn() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            print("[DB] WAL Checkpoint executed (Data synced to main file).")
        except Exception as e:
            print(f"[DB] Checkpoint failed: {e}")

    def merge_assets_table(self):
        """
        [Migration] temp_web.py의 'assets' 테이블 데이터를 temp.py의 'song_assets'로 통합
        """
        count = 0
        try:
            with self.get_conn() as conn:
                # 1. assets 테이블 존재 확인
                try: conn.execute("SELECT count(*) FROM assets")
                except: return 0 # assets 테이블 없으면 스킵

                print("[MIGRATION] Merging 'assets' into 'song_assets'...")
                
                # 2. assets 데이터 조회
                rows = conn.execute("SELECT file_path, asset_type, lang, content FROM assets").fetchall()
                
                for r in rows:
                    file_path, a_type, lang, content = r['file_path'], r['asset_type'], r['lang'], r['content']
                    
                    # 3. song_master_id 찾기
                    song_row = conn.execute("SELECT song_master_id, artist_id, album_id FROM songs WHERE file_path = ?", (file_path,)).fetchone()
                    if not song_row: continue
                    
                    master_id, artist_id, album_id = song_row['song_master_id'], song_row['artist_id'], song_row['album_id']
                    
                    # 4. 타겟 결정 (song, album, artist)
                    target_id = master_id
                    if a_type == 'album_info' and album_id: target_id = album_id
                    elif a_type == 'artist_info' and artist_id: target_id = artist_id
                    
                    table_map = {"lyrics": "song_assets", "insight": "song_assets", "album_info": "album_assets", "artist_info": "artist_assets"}
                    id_col_map = {"lyrics": "song_master_id", "insight": "song_master_id", "album_info": "album_id", "artist_info": "artist_id"}
                    
                    if a_type not in table_map: continue
                    target_table = table_map[a_type]
                    id_col = id_col_map[a_type]
                    
                    # 5. song_assets(등)에 저장 (이미 있으면 건너뜀 OR 최신이면 덮어쓰기?)
                    # 여기서는 INSERT OR IGNORE로 없는 것만 채워넣기
                    conn.execute(f"""
                        INSERT OR IGNORE INTO {target_table} ({id_col}, asset_type, lang, content, created_at)
                        VALUES (?, ?, ?, ?, ?)
                    """, (target_id, a_type, lang, content, datetime.now()))
                    count += 1
                
                conn.commit()
                print(f"[MIGRATION] Done. {count} items processed.")
        except Exception as e:
            print(f"[MIGRATION ERROR] {e}")
        return count

    def get_youtube_embed_html(self, artist, title):
        # [V59.2] 유튜브 예외 처리를 위한 수동 검색 링크 추가
        clean_artist = re.sub(r'^\d+\s*[-_.]\s*', '', artist).strip()
        clean_title = re.sub(r'^\d+\s*[-_.]\s*', '', title).strip()
        
        search_query_lyrics = urllib.parse.quote(f"{clean_artist} {clean_title} lyrics")
        search_query_normal = urllib.parse.quote(f"{clean_artist} {clean_title}")
        
        youtube_url = f"https://www.youtube.com/results?search_query={search_query_lyrics}"
        
        embed_html = f"""
        <div style="width:100%; height:100%; display:flex; flex-direction:column; background:#000;">
            <div style="padding:10px; background:#1f1f1f; display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #333;">
                <span style="color:#ff0000; font-weight:bold;">YouTube Music Video</span>
                <button onclick="closeYoutube()" style="background:none; border:none; color:#fff; font-size:1.5rem; cursor:pointer;">&times;</button>
            </div>
            <div style="flex:1; position:relative; width:100%; padding-top:56.25%; background:#111;">
                <iframe style="position:absolute; top:0; left:0; width:100%; height:100%;"
                    src="https://www.youtube.com/embed?listType=search&list={search_query_lyrics}" 
                    frameborder="0" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" 
                    allowfullscreen>
                </iframe>
            </div>
            <div style="padding:20px; text-align:center; background:#1a1a1a;">
                <div style="color:#888; font-size:0.85rem; margin-bottom:15px;">
                    영상이 나오지 않거나 다른 영상을 찾으시나요?
                </div>
                <div style="display:flex; gap:10px; justify-content:center;">
                    <a href="{youtube_url}" target="_blank" 
                       style="display:inline-block; padding:10px 20px; background:#cc0000; color:#fff; text-decoration:none; border-radius:25px; font-size:0.9rem; font-weight:bold; box-shadow:0 4px 10px rgba(204,0,0,0.3);">
                       🔴 YouTube에서 직접 찾기
                    </a>
                </div>
                <div style="margin-top:15px; color:#555; font-size:0.75rem;">
                    {clean_artist} - {clean_title}
                </div>
            </div>
        </div>
        """
        return embed_html

    def get_conn(self):
        # [V56.6] Optimized connection with retry-friendly timeout and WAL
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL") # Faster writes, less locking
        conn.row_factory = sqlite3.Row
        return conn

    def safe_execute(self, query, params=(), retries=5):
        # [V56.6] Global helper to handle "database is locked" with retries
        for i in range(retries):
            try:
                with self.get_conn() as conn:
                    cur = conn.execute(query, params)
                    conn.commit()
                    return cur
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and i < retries - 1:
                    time.sleep(0.2 * (i + 1)) # Exponential backoff
                    continue
                raise e
            except Exception as e:
                raise e

    def normalize_title(self, title):
        clean = re.sub(r'\s*[\(\[][^)\]]*(?:Remaster|Edition|Live|Mix|Version|Anniversary|Deluxe|Digital|Bonus)[^)\]]*[\)\]]', '', title, flags=re.IGNORECASE)
        clean = re.sub(r'\s*-\s*(?:\d{4}|.*(?:Remaster|Mix|Ver)).*$', '', clean, flags=re.IGNORECASE)
        return clean.strip()

    def init_db(self):
        with self.get_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS artists (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, is_standardized INTEGER DEFAULT 0)")
            conn.execute("CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY AUTOINCREMENT, artist_id INTEGER, title TEXT, is_standardized INTEGER DEFAULT 0, UNIQUE(artist_id, title))")
            conn.execute("CREATE TABLE IF NOT EXISTS songs_master (id INTEGER PRIMARY KEY AUTOINCREMENT, artist_id INTEGER, title TEXT, original_lang TEXT, is_standardized INTEGER DEFAULT 0, UNIQUE(artist_id, title))")
            conn.execute("CREATE TABLE IF NOT EXISTS song_aliases (artist_id INTEGER, alias_name TEXT, standard_name TEXT, original_lang TEXT, PRIMARY KEY(artist_id, alias_name))")
            
            # [V56.0] Comprehensive Schema Update
            cursor = conn.cursor()
            updates = {
                'artists': [('is_standardized', 'INTEGER DEFAULT 0')],
                'albums': [('is_standardized', 'INTEGER DEFAULT 0')],
                'songs_master': [('original_lang', 'TEXT'), ('is_standardized', 'INTEGER DEFAULT 0'), ('play_count', 'INTEGER DEFAULT 0')],  # [TOP100] 재생 횟수
                'song_aliases': [('original_lang', 'TEXT')],
                'songs': [('leveling_gain', 'REAL')],  # [V100] 볼륨 레벨링 결과 (별도 테이블 없이 songs에서 바로)
            'song_assets': [('file_path', 'TEXT')]
            }
            for table, cols in updates.items():
                cursor.execute(f"PRAGMA table_info({table})")
                existing = [info[1] for info in cursor.fetchall()]
                for col_name, col_type in cols:
                    if col_name not in existing:
                        print(f"[DB SCHEMA] Adding '{col_name}' to {table}")
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")

            conn.execute("CREATE TABLE IF NOT EXISTS album_tracks (album_id INTEGER, song_master_id INTEGER, track_num INTEGER, PRIMARY KEY(album_id, song_master_id))")
            conn.execute("CREATE TABLE IF NOT EXISTS artist_aliases (alias_name TEXT PRIMARY KEY, standard_name TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS album_aliases (artist_id INTEGER, alias_name TEXT, standard_name TEXT, PRIMARY KEY(artist_id, alias_name))")
            conn.execute("CREATE TABLE IF NOT EXISTS song_aliases (artist_id INTEGER, alias_name TEXT, standard_name TEXT, original_lang TEXT, PRIMARY KEY(artist_id, alias_name))")
            conn.execute("CREATE TABLE IF NOT EXISTS songs (file_path TEXT PRIMARY KEY, song_master_id INTEGER, artist_id INTEGER, album_id INTEGER, clean_name TEXT, base_name TEXT, title TEXT, artist TEXT, album TEXT, last_played DATETIME, leveling_gain REAL)")
            conn.execute("CREATE TABLE IF NOT EXISTS artist_assets (id INTEGER PRIMARY KEY AUTOINCREMENT, artist_id INTEGER, asset_type TEXT, lang TEXT, user_prompt TEXT, content TEXT, created_at DATETIME)")
            conn.execute("CREATE TABLE IF NOT EXISTS album_assets (id INTEGER PRIMARY KEY AUTOINCREMENT, album_id INTEGER, asset_type TEXT, lang TEXT, user_prompt TEXT, content TEXT, created_at DATETIME)")
            conn.execute("CREATE TABLE IF NOT EXISTS song_assets (id INTEGER PRIMARY KEY AUTOINCREMENT, song_master_id INTEGER, file_path TEXT, asset_type TEXT, lang TEXT, user_prompt TEXT, content TEXT, created_at DATETIME)")
            # [V52.5] Action Logs for Backup & Debugging
            conn.execute("CREATE TABLE IF NOT EXISTS action_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, action_type TEXT, entity_type TEXT, entity_id TEXT, asset_type TEXT, lang TEXT, old_content TEXT, new_content TEXT, timestamp DATETIME)")
            # [V52.6] Code Edit Logs (Traceability)
            conn.execute("CREATE TABLE IF NOT EXISTS code_edit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, filepath TEXT, start_line INTEGER, end_line INTEGER, old_code TEXT, new_code TEXT, user_request TEXT, timestamp DATETIME)")
            # [V100] 기존 leveling_cache가 있으면 songs.leveling_gain으로 이전 후 제거
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='leveling_cache'")
            if cursor.fetchone():
                for row in conn.execute("SELECT file_path, gain FROM leveling_cache WHERE gain IS NOT NULL").fetchall():
                    try:
                        conn.execute("UPDATE songs SET leveling_gain = ? WHERE LOWER(file_path) = LOWER(?)", (float(row['gain']), row['file_path']))
                    except Exception:
                        pass
                conn.execute("DROP TABLE leveling_cache")
                print("[DB] leveling_cache 데이터를 songs.leveling_gain으로 이전 후 테이블 제거", flush=True)
            conn.commit()

    def normalize_artist_with_ai(self, name, bypass_cache=False):
        if not name or name == "Unknown": return "Unknown"
        name = name.strip()
        try:
            if not bypass_cache:
                with self.get_conn() as conn:
                    # [V54.5] Only trust if is_standardized is 1
                    res = conn.execute("SELECT name FROM artists WHERE name = ? AND is_standardized = 1", (name,)).fetchone()
                    if res: return res['name']
                    
                    res = conn.execute("SELECT standard_name FROM artist_aliases WHERE alias_name = ?", (name,)).fetchone()
                    if res: return res['standard_name']
        except: pass
        
        if HAS_AI and client:
            try:
                prompt = f"Identify the standard primary professional name for this artist: '{name}'. Output ONLY the standard English/Official name. If unsure, return the input as is."
                res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
                std = res.text.strip().replace("'", "").replace("\"", "")
                
                with self.get_conn() as conn:
                    conn.execute("INSERT OR REPLACE INTO artist_aliases (alias_name, standard_name) VALUES (?, ?)", (name, std))
                    # Mark as standardized in the master table
                    conn.execute("INSERT OR IGNORE INTO artists (name, is_standardized) VALUES (?, 1)", (std,))
                    conn.execute("UPDATE artists SET is_standardized = 1 WHERE name = ?", (std,))
                    conn.commit()
                return std
            except: pass
        return name

    def normalize_album_with_ai(self, artist_name, album_name, bypass_cache=False):
        if not album_name or album_name == "Unknown": return "Unknown"
        album_name = album_name.strip()
        try:
            if not bypass_cache:
                with self.get_conn() as conn:
                    # [V54.5] Check master table first
                    res = conn.execute("""
                        SELECT a.title FROM albums a 
                        JOIN artists r ON a.artist_id = r.id 
                        WHERE r.name = ? AND a.title = ? AND a.is_standardized = 1
                    """, (artist_name, album_name)).fetchone()
                    if res: return res['title']

                    res = conn.execute("SELECT standard_name FROM album_aliases a JOIN artists r ON a.artist_id = r.id WHERE r.name = ? AND a.alias_name = ?", (artist_name, album_name)).fetchone()
                    if res: return res['standard_name']
        except: pass
        
        if HAS_AI and client:
            try:
                prompt = f"Identify the standard original album title for '{album_name}' by '{artist_name}'. Output ONLY the clean original title. If unsure, return the input as is."
                res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
                std = res.text.strip().replace("'", "").replace("\"", "")
                
                with self.get_conn() as conn:
                    row = conn.execute("SELECT id FROM artists WHERE name = ?", (artist_name,)).fetchone()
                    if row:
                        conn.execute("INSERT OR REPLACE INTO album_aliases (artist_id, alias_name, standard_name) VALUES (?, ?, ?)", (row['id'], album_name, std))
                        conn.execute("INSERT OR IGNORE INTO albums (artist_id, title, is_standardized) VALUES (?, ?, 1)", (row['id'], std))
                        conn.execute("UPDATE albums SET is_standardized = 1 WHERE artist_id = ? AND title = ?", (row['id'], std))
                        conn.commit()
                return std
            except: pass
        return album_name

    def normalize_song_with_ai(self, artist_name, song_title, bypass_cache=False):
        if not song_title or song_title == "Unknown": return "Unknown", "en"
        song_title = song_title.strip()
        try:
            if not bypass_cache:
                with self.get_conn() as conn:
                    # [V54.5] Check master table for standardized flag
                    res = conn.execute("""
                        SELECT sm.title, sm.original_lang FROM songs_master sm 
                        JOIN artists r ON sm.artist_id = r.id 
                        WHERE r.name = ? AND sm.title = ? AND sm.is_standardized = 1
                    """, (artist_name, song_title)).fetchone()
                    if res: return res['title'], res['original_lang']

                    res = conn.execute("SELECT standard_name, original_lang FROM song_aliases a JOIN artists r ON a.artist_id = r.id WHERE r.name = ? AND a.alias_name = ?", (artist_name, song_title)).fetchone()
                    if res: return res['standard_name'], res['original_lang']
        except: pass
        
        if HAS_AI and client:
            try:
                prompt = (
                    f"Identify the standard original song title and the PRIMARY LANGUAGE OF THE LYRICS (not the title) for '{song_title}' by '{artist_name}'. "
                    "Return Format: Standard Title | ISO Language Code. Output ONLY this line. "
                    "CRITICAL: Use the language the lyrics are SUNG in. Italian lyrics -> 'it', Spanish -> 'es', French -> 'fr', German -> 'de', Japanese -> 'ja', Korean -> 'ko'. "
                    "Use 'en' ONLY if the lyrics are primarily in English. If unsure, return 'UNKNOWN | en'."
                )
                res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
                parts = res.text.strip().split('|')
                std = parts[0].strip()
                lang = parts[1].strip().lower() if len(parts) > 1 else "en"
                
                if "UNKNOWN" not in std.upper():
                    with self.get_conn() as conn:
                        row = conn.execute("SELECT id FROM artists WHERE name = ?", (artist_name,)).fetchone()
                        if row:
                            conn.execute("INSERT OR REPLACE INTO song_aliases (artist_id, alias_name, standard_name, original_lang) VALUES (?, ?, ?, ?)", (row['id'], song_title, std, lang))
                            conn.execute("INSERT OR IGNORE INTO songs_master (artist_id, title, original_lang, is_standardized) VALUES (?, ?, ?, 1)", (row['id'], std, lang))
                            conn.execute("UPDATE songs_master SET is_standardized = 1, original_lang = ? WHERE artist_id = ? AND title = ?", (lang, row['id'], std))
                            conn.commit()
                    return std, lang
            except: pass
        return song_title, "en"

    def detect_lang(self, text, path=None):
        # [V54.0] Prefer content-based detection so DB wrong original_lang (e.g. Italian stored as 'en') is overridden
        if text and len(text.strip()) > 20:
            sample = (text.strip() + " ")[:1200].lower()
            if re.search(r'[가-힣]', sample): return 'ko'
            # Italian: common words/suffixes in lyrics (è, degli, delle, nell' 등으로 정확도 향상)
            if re.search(r"\b(che|dell'|l'amore|cos'è|questa|sempre|ancora|nostra|vita|amore|cuore|mai|bene|dove|come|solo|fino|senza|male|e lacrime|degli|delle|nell'|nell |sono|questa)\b", sample) or re.search(r"\b(di |e |la |il |per |non |una |del |gli |le |con )\b", sample) or re.search(r" è |\bè\b", sample):
                return 'it'
            # Portuguese
            if re.search(r"\b(não|é|os|as|do|da|dos|das|no|na|nos|nas|em|com|um|uma|você|eu|ele|ela|meu|minha|tua)\b", sample):
                return 'pt'
            # Spanish
            if re.search(r"\b(que |los |las |del |al |porque|como|donde|noche|vida|amor|corazón|siempre|nada|todo|esta|puede|qué)\b", sample):
                return 'es'
            # French
            if re.search(r"\b(les |des |une |que |qui |dans |pas |est |nous |avec |pour |mais|être|avec|amour)\b", sample):
                return 'fr'
            # German
            if re.search(r"\b(der |die |das |und |ist |nicht |auf |mit |für |sich |auch |wenn |sind |haben |kann |werden)\b", sample):
                return 'de'
            # Japanese (hiragana/katakana)
            if re.search(r'[\u3040-\u309f\u30a0-\u30ff]', sample): return 'ja'
            # Chinese
            if re.search(r'[\u4e00-\u9fff]', sample): return 'zh'
        # [V54.0] Fallback to DB-stored original_lang when no text or no pattern matched
        if path:
            try:
                row = self.get_song_metadata(path)
                if row:
                    with self.get_conn() as conn:
                        res = conn.execute("SELECT original_lang FROM songs_master WHERE id = ?", (row['song_master_id'],)).fetchone()
                        if res and res['original_lang']: return res['original_lang']
            except: pass
        if not text: return 'en'
        return 'en'

    def log_action(self, action_type, entity_type, entity_id, asset_type, lang, old_content=None, new_content=None):
        if not ENABLE_ACTION_LOGGING: return
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            with self.get_conn() as conn:
                conn.execute("INSERT INTO action_logs (action_type, entity_type, entity_id, asset_type, lang, old_content, new_content, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (action_type, entity_type, str(entity_id), asset_type, lang, old_content, new_content, now))
                conn.commit()
        except Exception as e:
            print(f"[LOG ERROR] Failed to record {action_type}: {e}")

    def log_code_edit(self, filepath, start_line, end_line, old_code, new_code, user_request):
        if not ENABLE_ACTION_LOGGING: return
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            with self.get_conn() as conn:
                conn.execute("INSERT INTO code_edit_logs (filepath, start_line, end_line, old_code, new_code, user_request, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (filepath, start_line, end_line, old_code, new_code, user_request, now))
                conn.commit()
            print(f"[CODE_LOG] Edit recorded for {filepath} (Lines {start_line}-{end_line})")
        except Exception as e:
            print(f"[CODE_LOG ERROR] {e}")

    def merge_songs_master(self, conn, old_id, new_id):
        """
        [FIX] songs_master 병합: old_id(잘못된 메타) → new_id(올바른 메타)로 흡수 후 old_id 삭제.

        핵심 원칙:
          old_id는 잘못된 메타로 등록된 행이므로 딸린 데이터도 신뢰 불가.
          new_id가 올바른 행이므로 new_id 데이터가 항상 우선.
          사용자가 지금 직접 수정 저장 중이므로 가사도 새 데이터로 덮어쓰인다.

        테이블별 처리:
          songs        : song_master_id를 new_id로 재연결 (파일 자체는 유효)
          album_tracks : PK(album_id, song_master_id) 충돌 → INSERT OR IGNORE 후 old 삭제
          song_assets  : 타입 불문 전부 삭제 (잘못된 메타 컨텍스트에서 생성된 것)
          action_logs  : entity_id를 new_id로 업데이트 (감사 로그 정합성)
          songs_master : old_id 행 삭제
        """
        print(f"[MERGE] songs_master {old_id}(잘못됨) → {new_id}(올바름) 병합 시작", flush=True)

        # 1. songs: 파일 경로 재연결
        affected = conn.execute(
            "UPDATE songs SET song_master_id = ? WHERE song_master_id = ?", (new_id, old_id)
        ).rowcount
        print(f"[MERGE]   songs: {affected}개 파일 재연결", flush=True)

        # 2. album_tracks: PK(album_id, song_master_id) 충돌 방지
        old_tracks = conn.execute(
            "SELECT album_id, track_num FROM album_tracks WHERE song_master_id = ?", (old_id,)
        ).fetchall()
        for t in old_tracks:
            conn.execute(
                "INSERT OR IGNORE INTO album_tracks (album_id, song_master_id, track_num) VALUES (?, ?, ?)",
                (t["album_id"], new_id, t["track_num"])
            )
        conn.execute("DELETE FROM album_tracks WHERE song_master_id = ?", (old_id,))
        print(f"[MERGE]   album_tracks: {len(old_tracks)}개 처리", flush=True)

        # 3. song_assets: 타입 불문 전부 삭제
        #    잘못된 메타 컨텍스트에서 만들어진 것이고,
        #    사용자가 지금 직접 수정 저장 중이므로 새 데이터로 덮어쓰인다.
        deleted = conn.execute(
            "DELETE FROM song_assets WHERE song_master_id = ?", (old_id,)
        ).rowcount
        print(f"[MERGE]   song_assets: {deleted}개 삭제 (old_id={old_id}는 잘못된 메타)", flush=True)

        # 4. action_logs: 감사 로그 정합성
        conn.execute(
            "UPDATE action_logs SET entity_id = ? WHERE entity_type = 'song' AND entity_id = ?",
            (str(new_id), str(old_id))
        )

        # 5. songs_master: old_id 삭제
        conn.execute("DELETE FROM songs_master WHERE id = ?", (old_id,))
        print(f"[MERGE] 완료: old songs_master {old_id} 삭제. 이후 new_id={new_id} 사용", flush=True)
        return new_id

    def save_entity_asset(self, entity_id, entity_type, asset_type, lang, content, user_prompt, overwrite=False):
        # [V56.9] Transaction-level retry loop to defeat "database is locked"
        max_retries = 10
        for attempt in range(max_retries):
            try:
                table_map = {"artist": "artist_assets", "album": "album_assets", "song": "song_assets"}
                id_col_map = {"artist": "artist_id", "album": "album_id", "song": "song_master_id"}
                table_name, id_col = table_map.get(entity_type), id_col_map.get(entity_type)
                if not table_name: return False
                
                target_id = entity_id
                file_path = None
                if entity_type == 'song':
                    if isinstance(entity_id, str):
                        file_path = os.path.normpath(urllib.parse.unquote(entity_id))
                        row = self.get_song_metadata(file_path)
                        if row: target_id = row['song_master_id']
                        else: return False
                    else:
                        target_id = entity_id

                now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                
                with self.get_conn() as conn:
                    if overwrite:
                        conn.execute("INSERT INTO action_logs (action_type, entity_type, entity_id, asset_type, lang, old_content, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                     ("OVERWRITE_DELETE", entity_type, str(entity_id), asset_type, lang, "FULL_WIPE", now_str))
                        conn.execute(f"DELETE FROM {table_name} WHERE {id_col} = ? AND asset_type = ? AND lang = ?", (target_id, asset_type, lang))
                    
                    conn.execute("INSERT INTO action_logs (action_type, entity_type, entity_id, asset_type, lang, new_content, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                 ("SAVE", entity_type, str(entity_id), asset_type, lang, content[:100] + "...", now_str))

                    if asset_type in ('lyrics', 'insight') and file_path:
                        conn.execute(f"INSERT INTO {table_name} ({id_col}, file_path, asset_type, lang, user_prompt, content, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", 
                                     (target_id, file_path, asset_type, lang, user_prompt, content, now_str))
                    else:
                        conn.execute(f"INSERT INTO {table_name} ({id_col}, asset_type, lang, user_prompt, content, created_at) VALUES (?, ?, ?, ?, ?, ?)", 
                                     (target_id, asset_type, lang, user_prompt, content, now_str))
                    conn.commit()
                    print(f"[DB SUCCESS] Asset saved for {entity_type} {target_id}", flush=True)
                    # [SYNC] 저장 성공 즉시 상대방에 push
                    try:
                        _payload = _sync_mod.build_asset_payload(
                            conn, entity_type, target_id,
                            asset_type, lang, user_prompt, content, now_str)
                        if _payload:
                            _sync_mod.pusher.push(_payload)
                    except Exception:
                        pass
                    return True
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < max_retries - 1:
                    print(f"[DB LOCKED] Retry {attempt+1}/{max_retries}...", flush=True)
                    time.sleep(0.5)
                    continue
                print(f"[DB SAVE ERROR] {e}", flush=True); return False
            except Exception as e:
                print(f"[DB SAVE ERROR] {e}", flush=True); return False
        return False

    def get_entity_assets_combined(self, entity_id, entity_type, asset_type, lang, file_path=None):
        max_retries = 5
        for attempt in range(max_retries):
            try:
                table_map = {"artist": "artist_assets", "album": "album_assets", "song": "song_assets"}
                id_col_map = {"artist": "artist_id", "album": "album_id", "song": "song_master_id"}
                table_name, id_col = table_map.get(entity_type), id_col_map.get(entity_type)
                
                query = f"SELECT id, user_prompt, content, lang, created_at FROM {table_name} WHERE {id_col} = ? AND asset_type = ? AND lang = ?"
                params = [entity_id, asset_type, lang]
                
                if asset_type in ('lyrics', 'insight') and file_path:
                    query += " AND (file_path = ? OR file_path IS NULL OR file_path = '')"
                    params.append(file_path)
                
                query += " ORDER BY created_at ASC"

                with self.get_conn() as conn:
                    cur = conn.execute(query, tuple(params))
                    rows = cur.fetchall()
                    
                    if not rows and file_path:
                        try:
                            cur2 = conn.execute("SELECT content FROM assets WHERE file_path = ? AND asset_type = ? AND lang = ?", (file_path, asset_type, lang))
                            row2 = cur2.fetchone()
                            if row2:
                                rows = [{'id': 0, 'user_prompt': None, 'content': row2['content'], 'lang': lang, 'created_at': None}]
                        except: pass

                    if not rows: return None
                    
                    assets = []
                    full_text_for_ai = ""
                    for r in rows:
                        content_html = r['content'].replace('\n', '<br>')
                        db_id = r['id']
                        
                        if r['user_prompt']: 
                            display_id = db_id
                            block = f'<div style="margin-bottom:20px; border-left:3px solid #00d2ff; padding-left:12px; position:relative;">'
                            block += f'<div style="position:absolute; right:0; top:-5px; font-size:0.7rem; color:#555;">ID: {display_id}</div>'
                            block += f'<div style="color:#00d2ff; font-size:0.85rem; font-weight:bold; margin-bottom:8px;">Q: {r["user_prompt"]}</div>'
                            block += f'<div style="color:#eee; line-height:1.7;">{content_html}</div></div>'
                            full_text_for_ai += f"\n[ID:{display_id}] USER: {r['user_prompt']}\nAI: {r['content']}\n"
                        else: 
                            display_id = 0
                            block = f'<div style="line-height:1.7; margin-bottom:20px; color:#eee; border-bottom:1px solid #333; padding-bottom:10px; position:relative;">'
                            block += f'<div style="position:absolute; right:0; top:-5px; font-size:0.7rem; color:#555;">ID: {display_id} (Base)</div>'
                            block += f'{content_html}</div>'
                            full_text_for_ai += f"\n[ID:{display_id}] (Base Content):\n{r['content']}\n"
                        assets.append(block)
                    
                    return {
                        "full": "".join(assets), 
                        "raw": rows[-1]['content'], 
                        "ai_context": full_text_for_ai.strip(),
                        "source_lang": rows[0]['lang'], 
                        "lang": rows[0]['lang'],
                        "count": len(rows)
                    }
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < max_retries - 1:
                    print(f"[DB READ LOCKED] Retry {attempt+1}/{max_retries}...", flush=True)
                    time.sleep(0.2)
                    continue
                print(f"[DB GET ERROR] {e}"); return None
            except Exception as e:
                print(f"[DB GET ERROR] {e}"); return None
        return None

    def save_song_metadata(self, file_path, artist, title, album, force_re_normalize=False, skip_ai=False):
        try:
            base = os.path.basename(file_path)
            if not force_re_normalize:
                existing = self.get_song_metadata(file_path)
                if existing:
                    with self.get_conn() as conn:
                        conn.execute("UPDATE songs SET last_played = ? WHERE file_path = ?", (datetime.now(), file_path))
                        conn.commit()
                    print(f"[DB SAVE] 기존 레코드 유지 (last_played만 갱신, 메타 변경 없음): {base}", flush=True)
                    return existing['clean_name']
            print(f"[DB SAVE] 메타 저장/갱신 시도: {base} → {artist} - {title}", flush=True)

            clean_artist = artist
            clean_album = album
            clean_title = title
            original_lang = "en"
            
            pre_clean_title = self.normalize_title(title)
            pre_clean_album = self.normalize_title(album)

            if not skip_ai:
                # [V55.5] Robust AI normalization with fallbacks
                try:
                    clean_artist = self.normalize_artist_with_ai(artist, bypass_cache=force_re_normalize)
                except: clean_artist = artist if artist else "Unknown"
                
                try:
                    clean_album = self.normalize_album_with_ai(clean_artist, pre_clean_album, bypass_cache=force_re_normalize)
                except: clean_album = pre_clean_album if pre_clean_album else "Unknown"
                
                try:
                    clean_title, original_lang = self.normalize_song_with_ai(clean_artist, pre_clean_title, bypass_cache=force_re_normalize)
                except: clean_title, original_lang = pre_clean_title, "en"
            else:
                print(f"[DB SAVE] Fast mode (AI 스킵): {base}", flush=True)
                clean_artist = artist if artist else "Unknown"
                clean_title = pre_clean_title if pre_clean_title else "Unknown"
                clean_album = pre_clean_album if pre_clean_album else "Unknown"

            with self.get_conn() as conn:
                conn.execute("INSERT OR IGNORE INTO artists (name) VALUES (?)", (clean_artist,))
                artist_id = conn.execute("SELECT id FROM artists WHERE name = ?", (clean_artist,)).fetchone()[0]
                
                print(f"[DB SAVE] 정규화됨: {clean_artist} - {clean_title} ({original_lang})", flush=True)
                
                conn.execute("INSERT OR IGNORE INTO albums (artist_id, title) VALUES (?, ?)", (artist_id, clean_album))
                album_id = conn.execute("SELECT id FROM albums WHERE artist_id = ? AND title = ?", (artist_id, clean_album)).fetchone()[0]
                conn.execute("INSERT OR IGNORE INTO songs_master (artist_id, title, original_lang) VALUES (?, ?, ?)", (artist_id, clean_title, original_lang))
                conn.execute("UPDATE songs_master SET original_lang = ? WHERE artist_id = ? AND title = ?", (original_lang, artist_id, clean_title))
                
                song_master_id = conn.execute("SELECT id FROM songs_master WHERE artist_id = ? AND title = ?", (artist_id, clean_title)).fetchone()[0]
                conn.execute("INSERT OR IGNORE INTO album_tracks (album_id, song_master_id) VALUES (?, ?)", (album_id, song_master_id))
                display_name = f"{clean_artist} - {clean_title}"
                old = conn.execute("SELECT leveling_gain FROM songs WHERE LOWER(file_path) = LOWER(?)", (file_path,)).fetchone()
                leveling_gain = old["leveling_gain"] if (old and old["leveling_gain"] is not None) else None
                conn.execute("INSERT OR REPLACE INTO songs (file_path, song_master_id, artist_id, album_id, clean_name, base_name, title, artist, album, last_played, leveling_gain) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", 
                             (file_path, song_master_id, artist_id, album_id, display_name, os.path.basename(file_path), title, artist, album, datetime.now(), leveling_gain))
                conn.commit()
                
                self.import_local_lrc_to_db(file_path, song_master_id)
                print(f"[DB SAVE] 완료 (DB 갱신됨): {display_name}", flush=True)
                # [SYNC] 메타 변경 즉시 상대방에 push
                try:
                    _sync_mod.pusher.push(_sync_mod.build_meta_payload(
                        clean_artist, clean_title, clean_album, original_lang))
                except Exception:
                    pass
                return display_name
        except Exception as e:
            print(f"[DB METADATA SAVE ERROR] {e}")
            import traceback
            traceback.print_exc() # 상세 에러 스택 출력
            return f"{artist} - {title}"

    def import_local_lrc_to_db(self, file_path, master_id):
        # Check if lyrics already exist in DB
        with self.get_conn() as conn:
            if conn.execute("SELECT 1 FROM song_assets WHERE song_master_id = ? AND asset_type = 'lyrics' LIMIT 1", (master_id,)).fetchone():
                return
        
        base_no_ext = os.path.splitext(file_path)[0]
        for lp in [base_no_ext + ".lrc", file_path + ".lrc"]:
            if os.path.exists(lp):
                lines = read_lines_safe(lp)
                if lines:
                    content = "\n".join(lines)
                    # Save as original (lang='')
                    self.save_entity_asset(master_id, 'song', 'lyrics', '', content, "Imported from local file", overwrite=True)
                    print(f"[IMPORT] Local lyrics migrated to DB for: {os.path.basename(file_path)}")
                    break

    def get_song_metadata(self, file_path):
        try:
            # [V55.8] Normalize path for lookup
            norm_path = os.path.normpath(file_path)
            
            def to_dict(r):
                if not r: return None
                return dict(r)

            with self.get_conn() as conn:
                # Case-insensitive path lookup
                row = conn.execute("SELECT * FROM songs WHERE LOWER(file_path) = LOWER(?)", (norm_path,)).fetchone()
                if row: return to_dict(row)
                
                # Try with forward slashes just in case
                alt_path = norm_path.replace('\\', '/')
                row = conn.execute("SELECT * FROM songs WHERE LOWER(file_path) = LOWER(?)", (alt_path,)).fetchone()
                return to_dict(row)
        except: return None

    def get_leveling_gain(self, file_path):
        """[V100] 저장된 볼륨 레벨링 gain 조회. songs 테이블에서 바로 (곡 로딩 시 이미 쓰는 테이블)."""
        try:
            row = self.get_song_metadata(file_path)
            if not row or row.get('leveling_gain') is None:
                return None
            return float(row['leveling_gain'])
        except Exception:
            return None

    def save_leveling_gain(self, file_path, gain):
        """[V100] 볼륨 레벨링 gain 저장. 0 < gain <= 2 (조용한 곡은 최대 2배까지 보정 허용)."""
        try:
            g = float(gain)
            if g <= 0 or g > 2:
                return
            norm_path = os.path.normpath(file_path)
            with self.get_conn() as conn:
                conn.execute("UPDATE songs SET leveling_gain = ? WHERE LOWER(file_path) = LOWER(?)", (g, norm_path))
                conn.commit()
        except Exception:
            pass

    def get_asset_by_id(self, master_id, asset_type, lang=''):
        """[V82.0] master_id로 자산 직접 조회 (경로 의존성 제거)"""
        # [V100.0] mobile.py의 get_entity_assets_combined를 활용하여 일관성 유지 (file_path 없이 조회)
        entity_type = 'song'
        if asset_type == 'album_info': entity_type = 'album'
        elif asset_type == 'artist_info': entity_type = 'artist'
        
        return self.get_entity_assets_combined(master_id, entity_type, asset_type, lang)

    def get_asset(self, key, asset_type, lang):
        path = os.path.normpath(urllib.parse.unquote(key))
        row = self.get_song_metadata(path)
        if not row: return None
        master_id, album_id, artist_id = row['song_master_id'], row['album_id'], row['artist_id']
        
        # [V53.2] Strict asset type to table mapping
        if asset_type == 'lyrics' or asset_type == 'insight':
            return self.get_entity_assets_combined(master_id, 'song', asset_type, lang, file_path=path)
        elif asset_type == 'album_info':
            # Album info should always be tied to album_id if possible
            return self.get_entity_assets_combined(album_id if album_id else master_id, 'album' if album_id else 'song', asset_type, lang)
        elif asset_type == 'artist_info':
            return self.get_entity_assets_combined(artist_id if artist_id else master_id, 'artist' if artist_id else 'song', asset_type, lang)
        return None

    def get_any_asset_source(self, key, asset_type):
        src = self.get_asset(key, asset_type, '')
        if src and src.get('full'): return src['full']
        path = os.path.normpath(urllib.parse.unquote(key))
        row = self.get_song_metadata(path)
        if not row: return None
        if asset_type == 'artist_info': e_type, e_id = 'artist', row['artist_id']
        elif asset_type == 'album_info': e_type, e_id = 'album', row['album_id']
        else: e_type, e_id = 'song', row['song_master_id']
        table_map = {"artist": "artist_assets", "album": "album_assets", "song": "song_assets"}
        id_col_map = {"artist": "artist_id", "album": "album_id", "song": "song_master_id"}
        table_name, id_col = table_map[e_type], id_col_map[e_type]
        try:
            with self.get_conn() as conn:
                res = conn.execute(f"SELECT content FROM {table_name} WHERE {id_col} = ? AND asset_type = ? AND lang != '' ORDER BY created_at DESC LIMIT 1", (e_id, asset_type)).fetchone()
                if res: return res['content']
        except: pass
        return None

    def get_album_tracks(self, album_id):
        try:
            with self.get_conn() as conn:
                query = """SELECT sm.id as master_id, sm.title, s.file_path, s.clean_name FROM album_tracks at JOIN songs_master sm ON at.song_master_id = sm.id LEFT JOIN songs s ON s.song_master_id = sm.id WHERE at.album_id = ? GROUP BY sm.id ORDER BY at.track_num ASC, sm.title ASC"""
                return [dict(row) for row in conn.execute(query, (album_id,)).fetchall()]
        except: return []

    def get_other_versions(self, song_master_id, exclude_file_path):
        try:
            with self.get_conn() as conn:
                query = "SELECT file_path, clean_name, title, album FROM songs WHERE song_master_id = ? AND file_path != ?"
                return [dict(row) for row in conn.execute(query, (song_master_id, exclude_file_path)).fetchall()]
        except: return []

    def log_play(self, file_path):
        """[TOP100] songs_master.play_count +1. file_path → song_master_id 경유."""
        try:
            with self.get_conn() as conn:
                row = conn.execute(
                    "SELECT song_master_id FROM songs WHERE file_path = ?", (file_path,)
                ).fetchone()
                if row and row['song_master_id']:
                    conn.execute(
                        "UPDATE songs_master SET play_count = COALESCE(play_count, 0) + 1 WHERE id = ?",
                        (row['song_master_id'],)
                    )
                    # last_played는 기존대로 songs 테이블에 유지
                    conn.execute(
                        "UPDATE songs SET last_played = ? WHERE file_path = ?",
                        (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), file_path)
                    )
                    conn.commit()
        except Exception as e:
            print(f"[TOP100] log_play error: {e}", flush=True)

    def get_top100_paths(self):
        """[TOP100] songs_master.play_count 상위 100곡의 대표 file_path 반환.
        동일 곡의 여러 파일이 있을 경우 가장 최근 재생된 파일을 대표로 선택."""
        try:
            with self.get_conn() as conn:
                rows = conn.execute("""
                    SELECT s.file_path
                    FROM songs_master sm
                    JOIN songs s ON s.song_master_id = sm.id
                    WHERE sm.play_count > 0
                    GROUP BY sm.id
                    HAVING s.last_played = MAX(s.last_played)
                    ORDER BY sm.play_count DESC
                    LIMIT 100
                """).fetchall()
                return [row['file_path'] for row in rows]
        except Exception as e:
            print(f"[TOP100] get_top100_paths error: {e}", flush=True)
            return []

db_mgr = DatabaseManager()
# app = Flask(__name__) # Removed for Blueprint integration (Mobile Extension)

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
        mobile_bp.register_blueprint(_sync_mod.create_sync_blueprint(_sync_key))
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

cpu_executor = ThreadPoolExecutor(max_workers=multiprocessing.cpu_count() * 2)

# 메타 백그라운드 갱신 상태 (path_key -> { running, total, done }) — 완료 시 프론트에서 알림용
meta_refresh_jobs = {}
meta_refresh_lock = threading.Lock()

# ACR 등으로 곡별 메타 갱신 시 실시간 화면 반영용 (SSE 구독자에게 브로드캐스트)
meta_update_listeners = set()
meta_update_listeners_lock = threading.Lock()


def broadcast_meta_update(file_path, display_name):
    """한 곡의 메타가 갱신되면 SSE 구독 중인 클라이언트에 (url_path, display_name) 전달."""
    url_path = urllib.parse.quote(file_path)
    msg = json.dumps({"url_path": url_path, "name": display_name})
    with meta_update_listeners_lock:
        listeners = list(meta_update_listeners)
    for q in listeners:
        try:
            q.put_nowait(msg)
        except Exception:
            pass


# [V58.1] Dynamic Path Configuration
# Load path from jukebox_path_config.json if available, otherwise fallback to default
config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "jukebox_path_config.json")
default_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "my_playlists")
start_path = default_path

try:
    if os.path.exists(config_path):
        with open(config_path, 'r', encoding='utf-8') as f:
            saved_config = json.load(f)
            if 'path' in saved_config and os.path.exists(saved_config['path']):
                start_path = saved_config['path']
                print(f"[Mobile] Loaded start path from config: {start_path}")
            else:
                print(f"[Mobile] Config path not found or invalid, using default: {default_path}")
except Exception as e:
    print(f"[Mobile] Failed to load config: {e}")

if not os.path.exists(start_path):
    start_path = os.path.dirname(os.path.abspath(__file__))
    print(f"[Mobile] Default path missing, falling back to current dir: {start_path}")

# -------------------------------------------------------------------------
# [TOP100] 시스템 자동 생성 플레이리스트: 최다 재생 TOP 100
# -------------------------------------------------------------------------
TOP100_FOLDER_NAME = "!!!TOP100_최다재생"
TOP100_PLAYLIST_FILENAME = "!!!TOP100_최다재생.m3u8"

def generate_top100_playlist():
    """
    DB의 play_count 기준 상위 100곡으로 .m3u8 파일을 TOP100 전용 폴더에 생성/갱신.
    폴더가 없으면 자동 생성. 루트 진입 시 호출되어 항상 최신 순위 반영.
    """
    try:
        paths = db_mgr.get_top100_paths()
        folder_path = os.path.join(start_path, TOP100_FOLDER_NAME)
        os.makedirs(folder_path, exist_ok=True)
        playlist_path = os.path.join(folder_path, TOP100_PLAYLIST_FILENAME)
        with open(playlist_path, 'w', encoding='utf-8') as f:
            f.write("#EXTM3U\n")
            f.write(f"# [자동 생성] 최다 재생 TOP {len(paths)} — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            for p in paths:
                f.write(p + '\n')
        print(f"[TOP100] 플레이리스트 생성 완료: {len(paths)}곡 → {playlist_path}", flush=True)
    except Exception as e:
        print(f"[TOP100] generate_top100_playlist error: {e}", flush=True)

# 서버 로딩 시 TOP100 플레이리스트 즉시 생성
try:
    generate_top100_playlist()
except Exception as _e:
    print(f"[TOP100] 초기 생성 실패 (무시): {_e}", flush=True)


# -------------------------------------------------------------------------
# [공유] 단일 곡 공유용 플레이리스트 자동 생성 폴더
# -------------------------------------------------------------------------
SHARED_FOLDER_NAME = "~공유"  # start_path 안에 생기는 공유용 서브폴더 (정렬상 맨 아래)

def create_share_playlist(song_path):
    """
    단일 곡을 위한 임시 .m3u8 플레이리스트를 ~공유 폴더에 생성하고 그 경로를 반환.
    파일명: 'YYYYMMDD-HHMMSS-fff - <곡명>.m3u8' (시간순 정렬 + 사람이 읽기 쉽게)
    동일 시각 충돌 시 밀리초까지 사용해 실제 충돌 거의 없음.
    """
    import re
    if not song_path or not os.path.exists(song_path):
        return None
    try:
        shared_dir = os.path.join(start_path, SHARED_FOLDER_NAME)
        os.makedirs(shared_dir, exist_ok=True)

        # 파일명 안전화 (Windows 금지문자 제거)
        base = os.path.splitext(os.path.basename(song_path))[0]
        safe_title = re.sub(r'[\\/:*?"<>|]', '_', base)[:80]  # 너무 길면 자름
        ts = datetime.now().strftime('%Y%m%d-%H%M%S-') + f"{datetime.now().microsecond // 1000:03d}"
        pl_name = f"{ts} - {safe_title}.m3u8"
        pl_path = os.path.join(shared_dir, pl_name)

        with open(pl_path, 'w', encoding='utf-8') as f:
            f.write("#EXTM3U\n")
            f.write(f"# 공유용 단일 곡 플레이리스트 (생성: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')})\n")
            f.write(song_path + "\n")

        print(f"[공유] 단일 곡 플레이리스트 생성: {pl_name}", flush=True)
        return pl_path
    except Exception as e:
        print(f"[공유] create_share_playlist error: {e}", flush=True)
        return None


@app.route('/api/create_share_playlist', methods=['POST'])
def api_create_share_playlist():
    """단일 곡 공유용 플레이리스트 생성 API. 생성된 파일 경로(URL-인코딩)를 반환."""
    data = request.get_json(silent=True) or {}
    raw_path = (data.get('song_path') or '').strip()
    if not raw_path:
        return jsonify({'error': 'song_path required'}), 400

    # 디코딩 (이중 인코딩 방어)
    path = urllib.parse.unquote(raw_path)
    if '%' in path:
        try: path = urllib.parse.unquote(path)
        except Exception: pass
    path = os.path.normpath(path)

    if not os.path.exists(path):
        return jsonify({'error': f'song not found: {path[:80]}'}), 404

    pl_path = create_share_playlist(path)
    if not pl_path:
        return jsonify({'error': 'failed to create playlist'}), 500

    return jsonify({'playlist_path': urllib.parse.quote(pl_path)})


ai_lrc_jobs = {}
ai_lrc_results = {} # [V97.0] AI 결과 임시 저장소 (즉시 반환용)
ai_lrc_timestamps = {}
 # [V81.8] 작업 시작 시간 추적용
ai_lrc_lock = threading.Lock()

def get_ai_lrc_status(master_id, lang):
    with ai_lrc_lock:
        key = (master_id, lang)
        msg = ai_lrc_jobs.get(key)
        
        # [V81.8] 타임아웃 체크 (60초 이상 경과 시 좀비로 간주하고 제거)
        if msg and key in ai_lrc_timestamps:
            elapsed = time.time() - ai_lrc_timestamps[key]
            if elapsed > 60:
                print(f"[JOB TIMEOUT] Removing zombie job for {master_id} (Elapsed: {elapsed:.1f}s)")
                del ai_lrc_jobs[key]
                del ai_lrc_timestamps[key]
                return None # 타임아웃 되면 상태 없음(=종료)으로 처리
                
        return msg

def run_background_insight(artist, title, file_path):
    if not HAS_AI or not client: return
    try:
        print(f"[AI Background] Insight generating for: {artist} - {title}", flush=True)
        
        # 1. 기존 데이터 확인 (Smart Append)
        existing_data = db_mgr.get_asset(file_path, 'insight', 'ko')
        existing_text = ""
        if existing_data:
            if isinstance(existing_data, dict): existing_text = existing_data.get('content', '')
            elif isinstance(existing_data, str): existing_text = existing_data
            
        prompt = ""
        is_append_mode = False
        
        if len(existing_text) > 50:
            # [Append Mode] 기존 내용이 충실하면, 추가 정보만 요청
            is_append_mode = True
            print("[AI Background] Existing insight found. Appending mode.", flush=True)
            prompt = f"""
            You are a music historian.
            Here is an existing commentary on "{title}" by "{artist}":
            ---
            {existing_text[:1500]}... (truncated)
            ---
            
            Task: Write a "Supplementary Report" (additional insights).
            1. Do NOT repeat what is already written above.
            2. Focus on: Cover song info (Original artist?), Trivia, Critical Reception, or Historical Context that is MISSING in the text above.
            3. Write in Korean. Keep it concise but interesting.
            
            Format:
            [💡 AI 추가 노트]
            (Write here...)
            """
        else:
            # [Overwrite Mode] 기존 내용이 없거나 부실하면, 전체 다시 작성 (Fact-Check 강화)
            print("[AI Background] No existing insight (or too short). Starting full generation.", flush=True)
            prompt = f"""
            Analyze the song "{title}" by "{artist}".
            
            [CRITICAL INSTRUCTION]
            1. FACT CHECK: Do NOT hallucinate.
            2. COVER CHECK: Is this a cover song? Mention the original artist.
            3. CONTENT: Album, Release Year, Genre, Mood, Meaning.
            
            Write a detailed musical insight in Korean.
            
            Format:
            [🎵 곡 정보]
            아티스트: {artist}
            곡명: {title}
            
            [📝 해설]
            (Write here...)
            """

        result = client.models.generate_content(model=MODEL_PRO, contents=prompt)
        new_text = result.text.strip()
        
        final_text = new_text
        if is_append_mode:
            timestamp = datetime.now().strftime('%Y-%m-%d')
            final_text = existing_text + f"\n\n\n{new_text}"
        
        # DB 저장
        # [V91.0] 구형 save_asset -> 신형 save_entity_asset 교체
        row = db_mgr.get_song_metadata(file_path)
        if row:
            master_id = row['song_master_id']
            db_mgr.save_entity_asset(master_id, 'song', 'insight', 'ko', final_text, "AI Background Insight", overwrite=True)
            print(f"[AI Background] Insight saved/updated for: {file_path}", flush=True)
        else:
            print(f"[AI Background Error] Metadata not found for: {file_path}", flush=True)
        
    except Exception as e:
        print(f"[AI Background Error] {e}", flush=True)


# 청크 설정
FIRST_CHUNK_DURATION = 120   # 첫 청크: 2분 (Flash로 빠르게)
MAIN_CHUNK_DURATION  = 1200  # 나머지: 20분 (Pro로 정확하게)
MAX_PARALLEL_CHUNKS  = 5     # 최대 동시 처리


def _get_ffmpeg():
    """ffmpeg 실행 경로 반환"""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for candidate in [
        os.path.join(project_root, "ffmpeg.exe"),
        os.path.join(project_root, "ffmpeg"),
        shutil.which("ffmpeg"),
        shutil.which("ffmpeg.exe"),
    ]:
        if candidate and os.path.exists(candidate):
            return candidate
    return "ffmpeg"


def _get_audio_duration(file_path):
    """ffmpeg로 오디오 길이(초) 추출"""
    ffmpeg = _get_ffmpeg()
    try:
        result = subprocess.run(
            [ffmpeg, "-i", file_path, "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=30
        )
        stderr_text = result.stderr.decode('utf-8', errors='ignore')
        for line in stderr_text.splitlines():
            if "Duration:" in line:
                t = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = t.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception as e:
        print(f"[AI Chunked] Duration 추출 실패: {e}", flush=True)
    return 0


def _extract_chunk_bytes(file_path, start, duration):
    """ffmpeg 파이프로 특정 구간을 메모리로 추출 (디스크 저장 없음)"""
    ffmpeg = _get_ffmpeg()
    import tempfile
    tmp_path = os.path.join(tempfile.gettempdir(), f"chunk_{int(start)}_{int(duration)}.m4a")
    cmd = [
        ffmpeg, "-y",
        "-ss", str(start),
        "-t",  str(duration),
        "-i",  file_path,
        "-vn",
        "-ac", "1",
        "-ar", "8000",   # 8kHz (음성 인식에 충분)
        "-c:a", "aac",
        "-b:a", "8k",    # 8kbps (120초 = ~120KB)
        tmp_path,
        "-loglevel", "error",
    ]
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=120
    )
    err = result.stderr.decode('utf-8', errors='ignore') if result.stderr else ''
    if result.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
        raise RuntimeError(f"ffmpeg 실패 (start={start:.0f}s): {err[:200]}")
    with open(tmp_path, 'rb') as f:
        data = f.read()
    try:
        os.remove(tmp_path)
    except Exception:
        pass
    return data


def _gemini_transcribe_chunk(audio_bytes, start, duration, model_name, chunk_idx):
    """
    오디오 bytes → Gemini 업로드 → LRC 텍스트 반환.
    타임스탬프는 start 기준 절대값으로 보정.
    """
    now = datetime.now().strftime('%H:%M:%S')
    size_kb = len(audio_bytes) // 1024
    print(f"[{now}][AI 청크{chunk_idx}] 업로드 중... ({size_kb}KB, {start:.0f}s~{start+duration:.0f}s)", flush=True)

    audio_file = client.files.upload(
        file=io.BytesIO(audio_bytes),
        config={
            'display_name': f"chunk_{chunk_idx}_{int(start)}s.m4a",
            'mime_type':    'audio/mp4',
        }
    )

    wait = 0
    while audio_file.state.name == "PROCESSING":
        time.sleep(2)
        audio_file = client.files.get(name=audio_file.name)
        wait += 1
        if wait > 60:
            raise TimeoutError(f"청크{chunk_idx} 업로드 타임아웃")

    if audio_file.state.name != "ACTIVE":
        raise RuntimeError(f"청크{chunk_idx} 파일 상태 비정상: {audio_file.state.name}")

    prompt = """Listen to the audio and transcribe the lyrics exactly as you hear them.
Do not add any extra metadata, commentary, or guessed words. If a part is completely inaudible, just write [?].

OUTPUT FORMAT (timestamps must be RELATIVE TO THIS CLIP, starting from 00:00.00):
[mm:ss.xx] transcribed lyric line here
"""

    now = datetime.now().strftime('%H:%M:%S')
    print(f"[{now}][AI 청크{chunk_idx}] Gemini 분석 중...", flush=True)
    result = client.models.generate_content(
        model=model_name,
        contents=[prompt, audio_file]
    )

    # Gemini 파일 삭제
    try:
        client.files.delete(name=audio_file.name)
    except Exception:
        pass

    if not result.text:
        print(f"[AI 청크{chunk_idx}] 빈 결과", flush=True)
        return ""

    raw = re.sub(r'```[a-zA-Z]*\n|\n```', '', result.text.strip()).strip()

    # 상대 타임스탬프 → 절대 시간으로 보정
    def adjust_timestamps(lrc_text, offset):
        """LRC 타임스탬프에 offset(초)을 더해 절대 시간으로 변환"""
        lines = []
        # [mm:ss.xx], [mm:ss], [m:ss.x] 등 다양한 형식 지원
        pattern = re.compile(r'\[(\d+):(\d+(?:\.\d*)?)\](.*)')
        for line in lrc_text.splitlines():
            line = line.strip()
            if not line:
                continue
            m = pattern.match(line)
            if m:
                mm  = int(m.group(1))
                ss  = float(m.group(2))
                text = m.group(3).strip()
                abs_sec = mm * 60 + ss + offset
                new_mm  = int(abs_sec) // 60
                new_ss  = abs_sec - new_mm * 60
                lines.append(f"[{new_mm:02d}:{new_ss:05.2f}]{text}")
            else:
                lines.append(line)
        return "\n".join(lines)

    adjusted = adjust_timestamps(raw, start)
    now = datetime.now().strftime('%H:%M:%S')
    line_count = len([l for l in adjusted.splitlines() if l.strip().startswith('[')])
    # 타임스탬프 샘플 출력 (첫 줄과 마지막 줄)
    sample_lines = [l for l in adjusted.splitlines() if l.strip().startswith('[')]
    if sample_lines:
        print(f"[{now}][AI 청크{chunk_idx}] 완료: {line_count}줄 ({start:.0f}s~{start+duration:.0f}s) "
              f"| 첫줄: {sample_lines[0][:20]} 마지막: {sample_lines[-1][:20]}", flush=True)
    else:
        print(f"[{now}][AI 청크{chunk_idx}] 완료: 0줄 ({start:.0f}s~{start+duration:.0f}s)", flush=True)
    return adjusted


def run_ai_listening_lrc_chunked(file_path, on_chunk=None, on_complete=None):
    """
    청크 병렬 처리로 빠른 가사 생성.
    - 첫 2분: Flash로 즉시 처리 → on_chunk(화면 표시, DB 저장 없음)
    - 나머지: 20분 단위 병렬 처리 → on_chunk(화면 갱신)
    - 모든 청크 완료 → on_complete(DB 최종 저장)
    """
    if not HAS_AI or not client:
        return None, None

    def _merge(parts):
        lines = []
        for i in sorted(parts.keys()):
            p = parts.get(i, "")
            if p:
                lines.extend([l for l in p.splitlines() if l.strip()])
        return "\n".join(lines)

    try:
        total_duration = _get_audio_duration(file_path)
        if total_duration == 0:
            print("[AI Chunked] 길이 측정 실패, 기존 방식으로 폴백", flush=True)
            return run_ai_listening_lrc(file_path)

        print(f"[AI Chunked] 총 길이: {total_duration:.0f}초, 청크 분할 시작", flush=True)
        all_lrc_parts = {}

        # ── 첫 청크: Flash로 즉시 처리 ──
        first_dur = min(FIRST_CHUNK_DURATION, total_duration)
        print(f"[AI Chunked] 첫 청크 ({first_dur:.0f}초) Flash 모델로 우선 처리...", flush=True)

        first_bytes = _extract_chunk_bytes(file_path, 0, first_dur)
        first_lrc   = _gemini_transcribe_chunk(first_bytes, 0, first_dur, MODEL_FLASH, 0)
        all_lrc_parts[0] = first_lrc or ""

        # 첫 청크 완료 → 화면 표시 (DB 저장 없음)
        if on_chunk and first_lrc:
            on_chunk(first_lrc)

        if total_duration <= FIRST_CHUNK_DURATION:
            if on_complete and first_lrc:
                on_complete(first_lrc)
            return first_lrc, None

        # ── 나머지 청크: 백그라운드 병렬 처리 ──
        def _process_remaining():
            chunk_starts = []
            s = FIRST_CHUNK_DURATION
            while s < total_duration:
                chunk_starts.append(s)
                s += MAIN_CHUNK_DURATION

            print(f"[AI Chunked] 나머지 {len(chunk_starts)}개 청크 병렬 처리 시작...", flush=True)

            with ThreadPoolExecutor(max_workers=min(len(chunk_starts), MAX_PARALLEL_CHUNKS)) as executor:
                futures = {}
                for idx, cstart in enumerate(chunk_starts, 1):
                    cdur = min(MAIN_CHUNK_DURATION, total_duration - cstart)
                    if cdur <= 5:
                        break
                    future = executor.submit(
                        lambda s=cstart, d=cdur, i=idx: (
                            i,
                            _gemini_transcribe_chunk(
                                _extract_chunk_bytes(file_path, s, d),
                                s, d, MODEL_PRO, i
                            )
                        )
                    )
                    futures[future] = idx

                for future in as_completed(futures):
                    try:
                        cidx, lrc = future.result()
                        if lrc:
                            all_lrc_parts[cidx] = lrc
                            # 청크 완료마다 누적 가사로 화면 갱신 (DB 저장 없음)
                            if on_chunk:
                                on_chunk(_merge(all_lrc_parts))
                    except Exception as e:
                        print(f"[AI Chunked] 청크 실패: {e}", flush=True)

            # 모든 청크 완료 → 최종 병합 후 DB 저장
            full_lrc = _merge(all_lrc_parts)
            count = len([l for l in full_lrc.splitlines() if l.strip()])
            print(f"[AI Chunked] 전체 병합 완료: {count}줄 → DB 저장", flush=True)
            if on_complete:
                on_complete(full_lrc)

        threading.Thread(target=_process_remaining, daemon=True).start()
        return first_lrc, None

    except Exception as e:
        print(f"[AI Chunked ERROR] {e}", flush=True)
        return None, None


def run_ai_listening_lrc(file_path):
    if not HAS_AI or not client: return None
    try:
        print(f"[AI listening] Starting analysis for: {file_path}", flush=True)

        # [AAC 리샘플링] 전체 파일을 AAC 16kHz/32kbps 모노로 변환 후 업로드
        # 16kHz = 음성/가사 인식 최적, 32kbps = 3분 곡 약 720KB (원본 대비 ~90% 감소)
        import tempfile
        aac_tmp = os.path.join(tempfile.gettempdir(), f"ai_full_{int(time.time())}.m4a")
        try:
            ffmpeg = _get_ffmpeg()
            cmd = [
                ffmpeg, "-y", "-i", file_path,
                "-vn", "-ac", "1", "-ar", "16000",
                "-c:a", "aac", "-b:a", "32k",
                aac_tmp, "-loglevel", "error"
            ]
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
            if r.returncode == 0 and os.path.exists(aac_tmp) and os.path.getsize(aac_tmp) > 0:
                upload_path = aac_tmp
                mtype = 'audio/mp4'
                size_kb = os.path.getsize(aac_tmp) // 1024
                print(f"[AI listening] AAC 변환 완료: {size_kb}KB → 업로드 시작", flush=True)
            else:
                # 변환 실패 시 원본 파일 그대로 업로드
                upload_path = file_path
                ext = os.path.splitext(file_path)[1].lower()
                mime_map = {'.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.flac': 'audio/flac',
                            '.m4a': 'audio/mp4', '.ogg': 'audio/ogg', '.opus': 'audio/opus'}
                mtype = mime_map.get(ext, 'application/octet-stream')
                print(f"[AI listening] AAC 변환 실패 → 원본 업로드: {os.path.basename(file_path)}", flush=True)
        except Exception as fe:
            upload_path = file_path
            ext = os.path.splitext(file_path)[1].lower()
            mime_map = {'.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.flac': 'audio/flac',
                        '.m4a': 'audio/mp4', '.ogg': 'audio/ogg', '.opus': 'audio/opus'}
            mtype = mime_map.get(ext, 'application/octet-stream')
            print(f"[AI listening] ffmpeg 오류 → 원본 업로드: {fe}", flush=True)

        with open(upload_path, 'rb') as f:
            temp_display_name = f"audio_upload_{int(time.time())}.m4a"
            print(f"[AI listening] Uploading file (Type: {mtype})...", flush=True)
            audio_file = client.files.upload(file=f, config={'display_name': temp_display_name, 'mime_type': mtype})

        # 임시 AAC 파일 삭제
        try:
            if aac_tmp and os.path.exists(aac_tmp):
                os.remove(aac_tmp)
        except Exception:
            pass
            
        wait_count = 0
        while audio_file.state.name == "PROCESSING":
            time.sleep(2); audio_file = client.files.get(name=audio_file.name); wait_count += 1
            if wait_count % 5 == 0: print(f"[AI listening] Still processing... ({wait_count*2}s)", flush=True)
            if wait_count > 60: 
                print("[AI listening] Timeout waiting for file to be ACTIVE", flush=True)
                return None 
                
        if audio_file.state.name != "ACTIVE":
            print(f"[AI listening] File state is {audio_file.state.name}, not ACTIVE", flush=True)
            return None
            
        print("[AI listening] File ACTIVE. Generating lyrics (Insight deferred)...", flush=True)
        
        # [V80.71] 가사 우선 모드 - 창작/기억 기반 출력 방지, 순수 받아쓰기만 허용
        prompt = """Listen to the audio and transcribe the lyrics exactly as you hear them.
		Do not add any extra metadata, commentary, or guessed words. If a part is completely inaudible, just write [?].

		OUTPUT FORMAT:
		[mm:ss.xx] transcribed lyric line here
		"""
        
        result = client.models.generate_content(model=MODEL_PRO, contents=[prompt, audio_file])
        
        if not result.text:
            print("[AI listening] AI returned empty text", flush=True)
            return None, None
            
        full_text = result.text.strip()
        lrc_text = ""
        artist = "Unknown"
        title = "Unknown"
        
        if "---LYRICS---" in full_text:
            parts = full_text.split("---LYRICS---")
            meta_part = parts[0]
            lrc_text = parts[1].strip()
            
            for line in meta_part.split('\n'):
                if "Artist:" in line: artist = line.split("Artist:")[1].strip()
                if "Title:" in line: title = line.split("Title:")[1].strip()
        else:
            lrc_text = full_text
            
        lrc_text = re.sub(r'```[a-zA-Z]*\n|\n```', '', lrc_text).strip()
        
        # [Background] 해설 생성 쓰레드 시작
        # [FIX] DB 메타데이터만 사용. 없으면 자동 생성 안 함.
        db_row = db_mgr.get_song_metadata(file_path)
        if db_row:
            db_artist = (db_row.get('artist') or '').strip()
            db_title  = (db_row.get('title')  or '').strip()
            if db_artist and db_artist != 'Unknown' and db_title and db_title != 'Unknown':
                threading.Thread(target=run_background_insight, args=(db_artist, db_title, file_path)).start()
            else:
                print(f"[AI Background] Skipping insight: DB metadata missing for {os.path.basename(file_path)}", flush=True)
        
        print(f"[AI listening] Generated LRC ({len(lrc_text)} chars). Insight generating in background...", flush=True)
        return lrc_text, None # Insight는 즉시 반환하지 않음 (나중에 DB 조회)
        
    except Exception as e:
        print(f"[AI listening ERROR] {e}", flush=True)
        return None, None

def start_ai_job(file_path, lang, job_type="listening", orig_lrc=None, user_instruction=None):
    row = db_mgr.get_song_metadata(file_path)
    if not row: return False
    master_id = row['song_master_id']
    
    # [V56.12] 원어 정보 명시적 조회 (프롬프트 강화용)
    src_lang_name = "Unknown"
    try:
        with db_mgr.get_conn() as conn:
            res = conn.execute("SELECT original_lang FROM songs_master WHERE id = ?", (master_id,)).fetchone()
            if res and res['original_lang']:
                src_lang_name = LANG_MAP.get(res['original_lang'], res['original_lang'])
    except: pass

    def _normalize_lyrics_text(text):
        t = re.sub(r"\[[0-9:.\-]+\]", " ", text or "")
        t = re.sub(r"[^A-Za-zÀ-ÖØ-öø-ÿ\u3040-\u30ff\u4e00-\u9fff가-힣 ]+", " ", t)
        t = re.sub(r"\s+", " ", t).strip().lower()
        return t

    with ai_lrc_lock:
        if (master_id, lang) in ai_lrc_jobs: return False
        ai_lrc_jobs[(master_id, lang)] = "🚀 AI 엔진을 가동하고 있습니다..."
    def _worker():
        nonlocal master_id
        try:
            # [V80.1] 작업 시작 전 취소 체크
            with ai_lrc_lock:
                if (master_id, lang) not in ai_lrc_jobs: return

            # [V98.2] Master ID 유효성 검증 및 복구 (고아 ID 방지)
            try:
                with db_mgr.get_conn() as conn:
                    chk = conn.execute("SELECT id FROM songs_master WHERE id = ?", (master_id,)).fetchone()
                    if not chk:
                        print(f"[AI JOB] Invalid Master ID {master_id}. Attempting repair...", flush=True)
                        # 메타데이터 재저장으로 ID 복구
                        # (row는 start_ai_job 초입에서 가져온 것이므로 사용 가능)
                        db_mgr.save_song_metadata(file_path, row['artist'], row['title'], row['album'], force_re_normalize=True)
                        # ID 갱신
                        new_row = db_mgr.get_song_metadata(file_path)
                        if new_row: 
                            master_id = new_row['song_master_id']
                            print(f"[AI JOB] Master ID repaired to {master_id}", flush=True)
            except Exception as e:
                print(f"[AI JOB ERROR] ID Repair failed: {e}", flush=True)

            instruction_block = ""
            if user_instruction:
                instruction_block = f"USER EXPLICIT INSTRUCTION: {user_instruction}\nCRITICAL: FOLLOW THE USER INSTRUCTION ABOVE.\n"

            if job_type == "listening":
                with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "🎧 AI가 가사를 분석 중입니다 (AAC 리샘플링 후 업로드 중)..."

                res_text, res_insight = run_ai_listening_lrc(file_path)

                with ai_lrc_lock:
                    if (master_id, lang) not in ai_lrc_jobs: return

                if res_text:
                    fresh_row = db_mgr.get_song_metadata(file_path)
                    mid = fresh_row['song_master_id'] if fresh_row and fresh_row.get('song_master_id') else master_id
                    print(f"[AI JOB] DB 저장: master_id={mid}, {len(res_text)}자", flush=True)
                    db_mgr.save_entity_asset(mid, 'song', 'lyrics', '', res_text, "AI Audio Analysis", overwrite=True)
                    with ai_lrc_lock:
                        ai_lrc_results[(mid, lang)] = parse_lrc_string(res_text)
                        ai_lrc_jobs[(mid, lang)] = "✅ 가사 분석 완료 (DB 저장됨)"
                    print(f"[AI JOB] 저장 완료 ({len(res_text)}자)", flush=True)

                if res_insight:
                    db_mgr.save_entity_asset(master_id, 'song', 'insight', '', res_insight, "AI Audio Analysis", overwrite=False)

            elif job_type == "translation" and orig_lrc:
                with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = f"🌐 {LANG_MAP.get(lang, lang)} 번역 엔진을 준비 중입니다..."
                
                with ai_lrc_lock:
                    if (master_id, lang) not in ai_lrc_jobs: return
                # [V58.4] 원문 가사 내용으로 원어 감지해 프롬프트에 반영 (DB가 잘못돼도 이탈리아어→영어 등 정확히 번역)
                detected_src = db_mgr.detect_lang(orig_lrc) if orig_lrc else None
                trans_src_name = (LANG_MAP.get(detected_src, detected_src) or src_lang_name) if detected_src else src_lang_name
                prompt = (
                    f"{instruction_block}"
                    f"YOU ARE A PROFESSIONAL TRANSLATOR. \n"
                    f"SOURCE LANGUAGE (the lyrics below): {trans_src_name}\n"
                    f"TARGET LANGUAGE (output ONLY in this): {LANG_MAP.get(lang, lang)}\n"
                    "CRITICAL: You MUST translate every line into the TARGET language. Do NOT copy or repeat the source text. "
                    "KEEP [mm:ss.xx] timestamps EXACTLY.\n\n"
                    f"SOURCE LYRICS:\n{orig_lrc}"
                )
                # [V57.3] 번역 정확도를 위해 Pro 모델 사용 (없으면 Flash)
                res = client.models.generate_content(model=MODEL_PRO or SELECTED_MODEL_NAME, contents=prompt)
                if res.text:
                    res_text = res.text.strip()
                    res_text = re.sub(r'^```[a-zA-Z]*\n', '', res_text)
                    res_text = re.sub(r'\n```$', '', res_text).strip()
                    
                    if orig_lrc and SequenceMatcher(None, _normalize_lyrics_text(res_text), _normalize_lyrics_text(orig_lrc)).ratio() >= 0.9:
                        with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "⚠️ 번역 결과가 원문과 동일하여 재시도 중..."
                        retry_prompt = (
                            f"{instruction_block}"
                            f"The lyrics below are in {trans_src_name}. Translate them into {LANG_MAP.get(lang, lang)} ONLY. "
                            "Output ZERO words from the source language. Every line must be in the target language. KEEP [mm:ss.xx] timestamps.\n\n"
                            f"SOURCE LYRICS:\n{orig_lrc}"
                        )

                        retry_res = client.models.generate_content(model=MODEL_PRO or SELECTED_MODEL_NAME, contents=retry_prompt)
                        if retry_res.text:
                            retry_text = retry_res.text.strip()
                            retry_text = re.sub(r'^```[a-zA-Z]*\n', '', retry_text)
                            retry_text = re.sub(r'\n```$', '', retry_text).strip()
                            
                            if SequenceMatcher(None, _normalize_lyrics_text(retry_text), _normalize_lyrics_text(orig_lrc)).ratio() < 0.9:
                                with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "💾 번역이 완료되어 데이터베이스를 업데이트하고 있습니다..."
                                db_mgr.save_entity_asset(master_id, 'song', 'lyrics', lang, retry_text, "AI Translation", overwrite=True)
                                # [V97.0] 결과 즉시 반환
                                with ai_lrc_lock: ai_lrc_results[(master_id, lang)] = parse_lrc_string(retry_text)
                            else:
                                with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "⚠️ 번역 결과가 원문과 동일하여 저장하지 않았습니다."
                    else:
                        with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "💾 번역이 완료되어 데이터베이스를 업데이트하고 있습니다..."
                        db_mgr.save_entity_asset(master_id, 'song', 'lyrics', lang, res_text, "AI Translation", overwrite=True)
                        # [V97.0] 결과 즉시 반환
                        with ai_lrc_lock: ai_lrc_results[(master_id, lang)] = parse_lrc_string(res_text)

            # [V98.0] Safety Check: 저장된 데이터 검증 및 재시도
            try:
                time.sleep(1) # DB 반영 대기
                check_asset = db_mgr.get_asset_by_id(master_id, 'lyrics', lang)
                if not check_asset:
                    print(f"[AI JOB WARNING] DB verification failed for ID {master_id}. Retrying save...", flush=True)
                    target_text = res_text if 'res_text' in locals() else (retry_text if 'retry_text' in locals() else '')
                    if target_text:
                        db_mgr.save_entity_asset(master_id, 'song', 'lyrics', lang, target_text, "AI Retry", overwrite=True)
            except: pass

            with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = "✨ 모든 작업이 성공적으로 완료되었습니다!"
            time.sleep(2) # 유저가 완료 메시지를 볼 시간을 줌
        except Exception as e:
            with ai_lrc_lock: ai_lrc_jobs[(master_id, lang)] = f"⚠️ 작업 중 중단됨: {str(e)}"
            print(f"[AI JOB ERROR] {job_type} for {os.path.basename(file_path)}: {e}", flush=True)
        finally:
            with ai_lrc_lock: ai_lrc_jobs.pop((master_id, lang), None)
    cpu_executor.submit(_worker); return True

def parse_lrc_string(lrc_text):
    if not lrc_text: return []
    # [V58.9] 줄바꿈 문자(\n)뿐만 아니라 이스케이프된 줄바꿈(\\n)도 처리 (사용자 제보 버그 수정)
    lrc_text = lrc_text.replace('\\n', '\n')
    data = []; time_pattern = re.compile(r"\[(\d+):(\d+)(?::(\d+))?([.:]\d+)?\]")
    
    # [V90.0] 메타데이터 태그 ([ar:...], [ti:...] 등) 필터링
    # 가사 줄만 파싱하고 나머지는 무시
    lines = lrc_text.split("\n")
    for line in lines:
        line = line.strip()
        match = time_pattern.search(line)
        if match:
            try:
                p1, p2, p3, p4 = int(match.group(1)), int(match.group(2)), match.group(3), match.group(4)
                t = p1 * 3600 + p2 * 60 + int(p3) if p3 else p1 * 60 + p2
                if p4: t += float(p4.replace(':', '.'))
                # 타임스탬프 뒤의 텍스트만 추출
                text = line[match.end():].strip() or "..."
                data.append({'time': t, 'text': text})
            except: continue
            
    if not data: 
        # [V99.0] 타임스탬프 파싱 실패 시 원문 전체 반환 (연주곡 or 텍스트 가사 지원)
        stripped = lrc_text.strip()
        if stripped: return [{'time': 0, 'text': stripped.replace('\n', ' ')}]
        return []
    data.sort(key=lambda x: x['time']); return data

def parse_song_filename(filename):
    """[V61.0] 지능형 파일명 파서: 다양한 패턴(번호, 대시, 언더바 등)에서 아티스트와 제목 추출"""
    name = os.path.splitext(filename)[0]
    # 1. 불필요한 태그 제거 (예: (new), [Official] 등)
    name = re.sub(r'[\(\[][^\]\)]*[\)\]]', '', name).strip()
    
    # 2. 구분자 표준화 (언더바나 여러 개의 대시를 ' - '로 통일)
    name = re.sub(r'[\s_]*-[\s_]*', ' - ', name)
    name = re.sub(r'\s{2,}', ' ', name)
    
    # 3. 패턴 매칭
    # 패턴 A: "01 - Artist - Title" 또는 "Artist - Title"
    parts = [p.strip() for p in name.split(" - ") if p.strip()]
    
    art, tit = "Unknown", name
    if len(parts) >= 3:
        # 앞부분이 숫자라면 무시하고 다음을 아티스트로 취급
        if re.match(r'^\d+$', parts[0]): art, tit = parts[1], " ".join(parts[2:])
        else: art, tit = parts[0], " ".join(parts[1:])
    elif len(parts) == 2:
        # "01 Artist" 형태 방지하기 위해 앞부분 숫자 체크
        art_part = re.sub(r'^\d+\s+', '', parts[0]).strip()
        art, tit = art_part, parts[1]
    else:
        # 구분자가 없는 경우: "01 Artist Title" 패턴 시도
        match = re.match(r'^(\d+\s+)?(.*)$', name)
        if match: tit = match.group(2).strip()

    return art, tit

def _fix_meta_encoding(s):
    """파일 태그/DB에서 읽은 한글 등이 Latin-1로 깨진 경우 복구 시도 (UTF-8 → 올바른 한글)."""
    if not s or not isinstance(s, str):
        return s
    try:
        b = s.encode('latin-1')
        u = b.decode('utf-8')
        if u and '\ufffd' not in u:
            return u
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    try:
        b = s.encode('latin-1')
        u = b.decode('cp949')
        if u and '\ufffd' not in u:
            return u
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    return s


def read_lines_safe(filepath):
    """[V61.0] 플레이리스트 BOM 및 유령 문자 완벽 제거"""
    if not os.path.exists(filepath): return []
    for enc in ['utf-8-sig', 'utf-8', 'cp949', 'euc-kr']:
        try:
            with open(filepath, 'r', encoding=enc, errors='replace') as f:
                lines = []
                for l in f:
                    clean_l = l.strip().replace('\ufeff', '') # BOM 강제 제거
                    if clean_l and not clean_l.startswith('#'):
                        lines.append(clean_l)
                return lines
        except: continue
    return []

# -------------------------------------------------------------------------
# [HTML TEMPLATE] (Same as before)
# -------------------------------------------------------------------------

def get_sample_rate(file_path, ffmpeg_cmd):
    probe_cmd = ffmpeg_cmd.replace('ffmpeg.exe', 'ffprobe.exe')
    if not os.path.exists(probe_cmd): return 44100
    try:
        cmd = [probe_cmd, '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=sample_rate', '-of', 'default=noprint_wrappers=1:nokey=1', file_path]
        return int(subprocess.check_output(cmd, stderr=subprocess.DEVNULL).strip())
    except: return 44100
@mobile_bp.route('/js/<path:filename>')
def serve_js(filename):
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), filename)
@app.route('/stream_pitch')
def stream_pitch():
    file_path = request.args.get('path')
    pitch = request.args.get('pitch', '0')
    
    # 경로 정규화
    if file_path: file_path = os.path.normpath(file_path)
    
    if not file_path or not os.path.exists(file_path): 
        print(f"[Mobile Stream 404] Not Found: {file_path}")
        return "File not found", 404
        
    if pitch == '0' or pitch == '': 
        response = send_file(file_path)
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    # FFmpeg 스트리밍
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

        # 1. 원본 샘플링 레이트 확인
        origin_rate = get_sample_rate(file_path, ffmpeg_cmd)

        # 2. 정밀 계산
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
            
        # 4. 최종 리샘플링
        filter_parts.append(f"aresample={origin_rate}")
        
        filter_str = ",".join(filter_parts)
        
        cmd = [ffmpeg_cmd, '-i', file_path, '-af', filter_str, '-f', 'mp3', '-']
        # stderr를 PIPE로 잡아서 에러 로그를 확인 가능하게 함
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        # [V99.97] 재생 초반 멈칫 완화: 청크 4KB→32KB로 확대 (버퍼 언더런 감소)
        STREAM_CHUNK_SIZE = 32768

        def generate():
            try:
                # 첫 데이터 읽기 시도 (여기서 에러나면 즉시 알 수 있음)
                # FFmpeg 초기화 에러 체크
                if process.poll() is not None:
                     err = process.stderr.read().decode('utf-8', errors='ignore')
                     print(f"[FFmpeg Init Error] {err}")
                     return

                while True:
                    data = process.stdout.read(STREAM_CHUNK_SIZE)
                    if not data: break
                    yield data
            finally:
                process.kill()

        response = Response(stream_with_context(generate()), mimetype="audio/mp3")
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    except Exception as e:
        import traceback
        print(f"[Stream Pitch Error] {e}")
        traceback.print_exc() # 상세 에러 출력
        return send_file(file_path)

@mobile_bp.route('/')
def home(): return redirect(url_for('mobile.browse', path=start_path))



def _collect_playlist_paths(path):
    """플레이리스트 파일에서 존재하는 파일 경로만 리스트로 반환 (메타 조회 없이 빠른 수집)."""
    out = []
    for line in read_lines_safe(path):
        p = line.strip()
        if not p or p.startswith("#"):
            continue
        if not os.path.isabs(p):
            p = os.path.normpath(os.path.join(os.path.dirname(path), p))
        if not os.path.exists(p) and os.path.isabs(p) and len(p) > 2 and p[1:3] == ":\\":
            p_drive = os.path.splitdrive(path)[0]
            for alt in (p_drive + p[2:], "G:" + p[2:], "C:" + p[2:]):
                if os.path.exists(alt):
                    p = alt
                    break
        if os.path.exists(p):
            out.append(p)
    return out


def _collect_folder_paths(path):
    """폴더 내 음원 파일 경로 리스트 반환 (메타 조회 없이)."""
    out = []
    for i in sorted(os.listdir(path)):
        full = os.path.join(path, i)
        if i.lower().endswith(('.mp3', '.wav', '.flac', '.m4a')):
            out.append(full)
    return out


@app.route('/api/browse_songs')
def api_browse_songs():
    """곡 목록을 메타(DB/ACRCloud) 기준으로 만들어 JSON 반환. offset/limit 있으면 해당 구간만 반환(대량 목록용)."""
    import sys
    raw_path = request.args.get('path', '')
    path = os.path.normpath(urllib.parse.unquote(urllib.parse.unquote(raw_path)))
    mode = request.args.get('mode', 'folder')
    force_refresh = (request.args.get('force_refresh') or '').strip().lower() in ('1', 'true', 'yes')
    try:
        offset = max(0, int(request.args.get('offset', 0)))
        limit = max(0, int(request.args.get('limit', 0)))
    except (TypeError, ValueError):
        offset, limit = 0, 0
    def log(msg):
        print(msg, flush=True)
    log("[API] browse_songs 진입 | force_refresh=%s | path=%s | offset=%s limit=%s" % (force_refresh, os.path.basename(path), offset, limit))
    start_path_norm = os.path.normpath(start_path)
    if not path or not os.path.exists(path):
        log("[API] browse_songs: 경로 없음/미존재")
        return jsonify({"songs": [], "total": 0})
    if not path.lower().startswith(start_path_norm.lower()):
        log("[API] browse_songs: start_path 밖")
        return jsonify({"songs": [], "total": 0})
    paths_all = []
    try:
        if mode == 'playlist' and os.path.isfile(path):
            paths_all = _collect_playlist_paths(path)
        elif os.path.isdir(path):
            paths_all = _collect_folder_paths(path)
    except Exception:
        pass
    total = len(paths_all)
    if total == 0:
        return jsonify({"songs": [], "total": 0, "meta_refreshed": False, "meta_background": False})

    use_chunk = limit > 0
    if use_chunk:
        paths_slice = paths_all[offset:offset + limit]
    else:
        paths_slice = paths_all

    # 메타 없으면 파일명만 표시. 자동 ACR/백그라운드 갱신 없음. 유저가 '메타 다시 가져오기' 시에만 갱신.
    songs = []
    for p in paths_slice:
        try:
            display_name = get_display_name_for_path(p, force_refresh=False)
            songs.append({"name": display_name, "url_path": urllib.parse.quote(p)})
        except Exception:
            songs.append({"name": "", "url_path": urllib.parse.quote(p)})

    if force_refresh and paths_all:
        # '메타 다시 가져오기' 클릭 시: 즉시 현재 이름으로 응답하고, 전체 경로로 백그라운드 갱신만 시작.
        trigger_full_meta_refresh(paths_all, path_key=path)
    meta_background = bool(force_refresh and paths_all)

    out = {"songs": songs, "total": total, "meta_refreshed": force_refresh, "meta_background": meta_background}
    if use_chunk:
        out["offset"] = offset
        out["limit"] = limit
        out["chunked"] = True
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.route('/api/meta_refresh_stream')
def api_meta_refresh_stream():
    """SSE: ACR 등으로 곡별 메타가 갱신될 때마다 { url_path, name } 이벤트 전송. 화면에서 해당 행만 갱신."""
    def gen():
        q = queue_module.Queue()
        with meta_update_listeners_lock:
            meta_update_listeners.add(q)
        try:
            while True:
                try:
                    msg = q.get(timeout=25)
                    yield "data: %s\n\n" % msg
                except queue_module.Empty:
                    yield "data: {\"heartbeat\":1}\n\n"
        finally:
            with meta_update_listeners_lock:
                meta_update_listeners.discard(q)
    return Response(
        stream_with_context(gen()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.route('/api/meta_refresh_status')
def api_meta_refresh_status():
    """메타 백그라운드 갱신 진행 여부. 완료되면 running=false, done=total."""
    raw = request.args.get('path', '')
    path_key = os.path.normpath(urllib.parse.unquote(urllib.parse.unquote(raw)))
    with meta_refresh_lock:
        job = meta_refresh_jobs.get(path_key)
    if not job:
        return jsonify({"running": False, "total": 0, "done": 0})
    return jsonify({"running": job.get("running", False), "total": job.get("total", 0), "done": job.get("done", 0)})


@app.route('/api/leveling_gain', methods=['GET', 'POST'])
def api_leveling_gain():
    """[V100] GET: 저장된 gain 조회. POST: 레벨링 결과 저장 (파일은 수정하지 않음)."""
    if request.method == 'GET':
        raw = request.args.get('path', '')
        path = os.path.normpath(urllib.parse.unquote(raw)) if raw else ''
        if not path:
            return jsonify({"gain": None})
        g = db_mgr.get_leveling_gain(path)
        return jsonify({"gain": g})
    data = request.get_json(silent=True) or {}
    path = (data.get('path') or '').strip()
    path = os.path.normpath(urllib.parse.unquote(path)) if path else ''
    gain = data.get('gain')
    if not path or gain is None:
        return jsonify({"ok": False})
    db_mgr.save_leveling_gain(path, gain)
    return jsonify({"ok": True})


@app.route('/browse')
def browse():
    print("[browse] 진입", flush=True)
    path = os.path.normpath(request.args.get('path', start_path)); mode = request.args.get('mode', 'folder')
    start_path_norm = os.path.normpath(start_path)
    
    # [V52.2] Restrict to start_path (Case-insensitive for Windows)
    if not os.path.exists(path) or not path.lower().startswith(start_path_norm.lower()):
        path = start_path_norm
    print(f"[browse] path={path[:60]}... mode={mode}", flush=True)
        
    # 상위는 플레이리스트 루트(start_path) 안에서만. 루트 밖(디스크 전체)으로 나가면 안 됨
    _parent_dir = os.path.normpath(os.path.dirname(path))
    if path.lower() == start_path_norm.lower():
        parent_path = None  # 플레이리스트 최상위 → 상위폴더로 숨김
    elif _parent_dir.lower().startswith(start_path_norm.lower()):
        parent_path = urllib.parse.quote(_parent_dir)  # 루트 안의 상위 폴더만 허용
    else:
        parent_path = None  # 상위가 루트 밖이면 노출하지 않음
    folders = []; playlists = []; songs = []
    loading_songs = False
    browse_path_encoded = urllib.parse.quote(path)
    browse_mode = mode
    try:
        if mode == 'playlist' and os.path.isfile(path):
            # 플레이리스트 첫 화면은 가볍게: 곡 목록은 클라이언트가 /api/browse_songs(offset/limit)로 50개씩 받음. 서버에서 .m3u 전부 읽지 않음.
            loading_songs = True
            songs = []
            print(f"--- Playlist (light): {path} ---")
            return render_template('mobile.html', is_playlist=True, current_folder_name=os.path.basename(path), songs=songs, parent_path=parent_path, folders=[], playlists=[], loading_songs=loading_songs, browse_path_encoded=browse_path_encoded, browse_mode=browse_mode)
        print("[browse] listdir 전", flush=True)
        for i in sorted(os.listdir(path)):
            full = os.path.join(path, i); enc = urllib.parse.quote(full)
            if os.path.isdir(full): folders.append({'name': i, 'encoded_path': enc})
            elif i.lower().endswith(('.m3u', '.m3u8')): playlists.append({'name': i, 'encoded_path': enc})
            elif i.lower().endswith(('.mp3', '.wav', '.flac', '.m4a')):
                songs.append({'name': '', 'url_path': enc})
        loading_songs = bool(songs)
        songs = []

        # [TOP100] 루트 진입 시 재집계 (폴더는 sorted()로 자연히 최상단 노출)
        if path.lower() == start_path_norm.lower():
            generate_top100_playlist()

        print("[browse] listdir 완료, render 전", flush=True)
    except Exception as e:
        print(f"[browse] path={path!r} mode={mode} error: {e}", flush=True)
    print("[browse] render_template 호출", flush=True)
    return render_template('mobile.html', is_playlist=False, current_folder_name=os.path.basename(path), folders=folders, playlists=playlists, songs=songs, parent_path=parent_path, loading_songs=loading_songs, browse_path_encoded=browse_path_encoded, browse_mode=browse_mode)


@app.route('/play')
def play_shared():
    """
    [DEPRECATED] 이전 버전 공유 링크 호환용.
    새 공유 시스템은 ~공유 폴더에 .m3u8을 생성하고 일반 /browse?...&autoplay=1 URL을 사용함.
    이 라우트는 옛 링크가 들어왔을 때 적절히 처리하기 위한 폴백.
    """
    raw_song = request.args.get('song', '').strip()
    raw_list = request.args.get('list', '').strip()

    # 옛 링크가 들어오면 새 형식으로 리다이렉트
    if raw_list:
        # 플레이리스트가 있으면 그걸로 자동재생
        url = '/browse?path=' + raw_list + '&mode=playlist&autoplay=1'
        if raw_song:
            url += '&start_song=' + raw_song
        return redirect(url)
    elif raw_song:
        # 단일 곡 → ~공유 폴더에 .m3u8 만들고 그걸 가리키는 URL로 리다이렉트
        path = urllib.parse.unquote(raw_song)
        if '%' in path:
            try: path = urllib.parse.unquote(path)
            except Exception: pass
        path = os.path.normpath(path)
        pl_path = create_share_playlist(path) if os.path.exists(path) else None
        if pl_path:
            return redirect('/browse?path=' + urllib.parse.quote(pl_path) + '&mode=playlist&autoplay=1')

    return redirect(url_for('mobile.home'))


@app.route('/api/readme')
def api_readme():
    """
    README content endpoint. ?lang=ko|en|ja|zh|fr|de|it|es|pt
    Looks for README_<lang>.md first, falls back to AI translation of README.md (English).
    Translated results are cached on disk for instant subsequent loads.
    """
    lang = (request.args.get('lang') or 'en').lower().strip()
    if lang not in LANG_MAP and lang != 'en':
        return jsonify({'error': f'unsupported language: {lang}'}), 400

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # Priority 1: Hand-written translation README_<lang>.md
    candidate = os.path.join(root, f'README_{lang}.md')
    if os.path.exists(candidate):
        with open(candidate, 'r', encoding='utf-8') as f:
            return jsonify({'lang': lang, 'content': f.read(), 'source': 'file'})

    # English is just README.md
    en_path = os.path.join(root, 'README.md')
    if not os.path.exists(en_path):
        return jsonify({'error': 'README.md not found'}), 404

    with open(en_path, 'r', encoding='utf-8') as f:
        en_content = f.read()

    if lang == 'en':
        return jsonify({'lang': 'en', 'content': en_content, 'source': 'file'})

    # Priority 2: Cached translation (.readme_cache/README_<lang>.md)
    cache_dir = os.path.join(root, '.readme_cache')
    os.makedirs(cache_dir, exist_ok=True)
    cache_file = os.path.join(cache_dir, f'README_{lang}.md')

    if os.path.exists(cache_file):
        if os.path.getmtime(cache_file) >= os.path.getmtime(en_path):
            with open(cache_file, 'r', encoding='utf-8') as f:
                return jsonify({'lang': lang, 'content': f.read(), 'source': 'cache'})

    # Priority 3: AI translation (first time or cache stale)
    if not HAS_AI or not client:
        return jsonify({'error': 'AI not configured; cannot translate. Only English and Korean (if README_ko.md exists) are available.'}), 503

    target_name = LANG_MAP.get(lang, lang)
    prompt = (
        f"Translate the following Markdown document from English to {target_name}. "
        f"CRITICAL RULES:\n"
        f"1) Preserve ALL Markdown formatting exactly (headers, lists, code blocks, links, tables).\n"
        f"2) Do NOT translate code, file names, command-line examples, environment variable names, or URLs.\n"
        f"3) Do NOT add any explanation or preamble — output ONLY the translated Markdown.\n"
        f"4) Keep the same overall structure and section ordering.\n\n"
        f"Document:\n\n{en_content}"
    )

    try:
        res = client.models.generate_content(model=MODEL_FLASH or SELECTED_MODEL_NAME, contents=prompt)
        translated = res.text
    except Exception as e:
        print(f"[README] translation failed: {e}", flush=True)
        return jsonify({'error': f'translation failed: {e}'}), 500

    try:
        with open(cache_file, 'w', encoding='utf-8') as f:
            f.write(translated)
        print(f"[README] cached translation: {lang}", flush=True)
    except Exception as e:
        print(f"[README] cache write failed (ignored): {e}", flush=True)

    return jsonify({'lang': lang, 'content': translated, 'source': 'ai'})


@app.route('/recorder')
def recorder_page():
    """Max Recorder 스타일 전용 레코더 화면 (항상 열어두고 수시 녹음 가능)."""
    return render_template('recorder.html')


@app.route('/recorder/control')
def recorder_control():
    """레코더 조작 전용 작은 창 — 다른 창으로 이동해도 시작/중지 조작 가능."""
    return render_template('recorder_control.html')


def _parse_range_header(range_header, total_size):
    """Range 헤더 파싱. 단일 bytes=start-end만 지원. (start, end) 또는 None."""
    if not range_header or not range_header.strip().lower().startswith("bytes="):
        return None
    try:
        part = range_header.strip()[6:].strip()  # "bytes=" 제거
        if "-" not in part:
            return None
        start_s, _, end_s = part.partition("-")
        start_s = start_s.strip()
        end_s = end_s.strip()
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else (total_size - 1)
        if start < 0 or end >= total_size:
            end = total_size - 1
        if start > end:
            return None
        return (start, end)
    except (ValueError, TypeError):
        return None


@app.route('/stream')
def stream():
    # [V52.3] Robust path decoding
    raw_path = request.args.get('path', '')
    path = urllib.parse.unquote(raw_path)
    
    # Try decoding again if it still looks encoded (e.g., contains %25)
    if '%' in path:
        path = urllib.parse.unquote(path)
        
    path = os.path.normpath(path)
    
    if not os.path.exists(path):
        print(f"[STREAM] File not found: {path}")
        return ("Not Found", 404)

    print(f"[STREAM] Serving: {path}")
    # [V99.98] 4~5초/16~20초 구간 멈칫 완화: HTTP Range(206) 수동 구현
    # 브라우저가 구간별로 요청해 버퍼링을 안정화할 수 있도록 함
    ext = os.path.splitext(path)[1].lower()
    _stream_mimes = {'.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.flac': 'audio/flac',
                     '.m4a': 'audio/mp4', '.ogg': 'audio/ogg', '.opus': 'audio/opus',
                     '.webm': 'audio/webm', '.wma': 'audio/x-ms-wma'}
    mime = _stream_mimes.get(ext, 'application/octet-stream')
    total_size = os.path.getsize(path)

    # [TOP100] TOP100 플레이리스트에서 재생 중인 경우 play_count 집계 제외
    _referer = request.headers.get("Referer", "")
    _from_top100 = TOP100_FOLDER_NAME in urllib.parse.unquote(_referer)

    range_spec = _parse_range_header(request.headers.get("Range"), total_size)
    if range_spec is not None:
        start, end = range_spec
        # [TOP100] Range start=0 인 첫 요청 = 새 재생 시작으로 간주하여 횟수 집계 (TOP100 재생 시 제외)
        if start == 0 and not _from_top100:
            db_mgr.log_play(path)
        length = end - start + 1
        def generate():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                chunk_size = 256 * 1024  # 256KB
                while remaining > 0:
                    to_read = min(chunk_size, remaining)
                    data = f.read(to_read)
                    if not data:
                        break
                    remaining -= len(data)
                    yield data
        resp = Response(stream_with_context(generate()), status=206, mimetype=mime)
        resp.headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"
        resp.headers["Content-Length"] = str(length)
        resp.headers["Accept-Ranges"] = "bytes"
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

    # Range 없음: 전체 파일 요청(200) = 재생 시작으로 간주하여 횟수 집계 (TOP100 재생 시 제외)
    if not _from_top100:
        db_mgr.log_play(path)
    response = send_file(path, mimetype=mime, as_attachment=False, conditional=True)
    response.headers["Accept-Ranges"] = "bytes"
    response.headers["Access-Control-Allow-Origin"] = "*"
    return response

def normalize_worker(path):
    # [V80.70] 백그라운드 표준화 작업 (초기 30초 딜레이 제거용)
    try:
        # DB에서 현재 정보 읽기
        row = db_mgr.get_song_metadata(path)
        if row:
            # 이미 등록된 곡에 대해 AI 표준화 재수행 (force=True, skip_ai=False)
            # 주의: 사용자가 보고 있는 화면이 깜빡일 수 있으나, 데이터 정합성을 위해 수행
            print(f"[NORMALIZE BG] Starting AI normalization for: {os.path.basename(path)}")
            # 표준화 수행 (이때는 AI 사용)
            db_mgr.save_song_metadata(path, row['artist'], row['title'], row['album'], force_re_normalize=True, skip_ai=False)
            print(f"[NORMALIZE BG] Completed: {os.path.basename(path)}")
    except Exception as e:
        print(f"[NORMALIZE BG ERROR] {e}")

def trigger_bg_normalization(path):
    cpu_executor.submit(normalize_worker, path)


def write_audio_metadata(file_path, artist, title, album):
    """ACR 등으로 확보한 메타를 해당 오디오 파일의 내장 태그(artist/title/album)에 기록. MP3/FLAC/M4A 등 지원."""
    if not HAS_MUTAGEN or not file_path or not os.path.exists(file_path):
        return
    try:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".mp3":
            try:
                audio = EasyID3(file_path)
            except Exception:
                audio = EasyID3()
            audio["artist"] = artist or "Unknown"
            audio["title"] = title or "Unknown"
            audio["album"] = album or "Unknown"
            audio.save(file_path)
        elif ext == ".flac":
            audio = FLAC(file_path)
            audio["artist"] = [artist or "Unknown"]
            audio["title"] = [title or "Unknown"]
            audio["album"] = [album or "Unknown"]
            audio.save()
        elif ext in (".m4a", ".mp4"):
            audio = MP4(file_path)
            if audio.tags is None:
                audio.add_tags()
            audio.tags["\xa9ART"] = [artist or "Unknown"]
            audio.tags["\xa9nam"] = [title or "Unknown"]
            audio.tags["\xa9alb"] = [album or "Unknown"]
            audio.save()
        else:
            return
        print(f"[파일태그] 메타 기록 완료: {os.path.basename(file_path)} → {artist} - {title}", flush=True)
    except Exception as e:
        print(f"[파일태그] 기록 실패: {os.path.basename(file_path)} — {e}", flush=True)


def get_display_name_for_path(file_path, force_refresh=False):
    """표시 순서: 1) 파일 내부 메타(TinyTag) 2) DB 메타 3) 없으면 파일명 표시 후 백그라운드 ACR로 DB·파일 갱신하며 화면 하나씩 갱신. force_refresh=True면 ACR로 갱신."""
    p = os.path.normpath(file_path)
    if not os.path.exists(p):
        return os.path.basename(p)
    base = os.path.basename(p)
    row = db_mgr.get_song_metadata(p)

    if not force_refresh:
        # 1) 첫째: 파일 내부 메타 (Title, Contributing artists 등)
        if TinyTag:
            try:
                tag = TinyTag.get(p)
                art = _fix_meta_encoding((tag.artist or "").strip())
                tit = _fix_meta_encoding((tag.title or "").strip())
                alb = _fix_meta_encoding((tag.album or "").strip())
                if art or tit:
                    art = art or "Unknown"
                    tit = tit or base
                    db_mgr.save_song_metadata(p, art, tit, alb or "Unknown", force_re_normalize=False, skip_ai=True)
                    return f"{art} - {tit}"
            except Exception:
                pass
        # 2) 둘째: DB 메타
        if row and row.get("artist") and row.get("title") and row["artist"] != "Unknown" and row["title"] != "Unknown":
            art = _fix_meta_encoding((row.get("artist") or "").strip())
            tit = _fix_meta_encoding((row.get("title") or "").strip())
            return f"{art} - {tit}"
        # 3) 그것도 없으면 파일명 표시 (백그라운드 ACR 호출 → DB·파일 업데이트 → SSE로 화면 하나씩 갱신)
        return base

    # force_refresh: ACR 시도 → 성공 시 DB·파일 갱신 후 브로드캐스트
    if acrcloud_identify:
        acr = acrcloud_identify(p)
        if acr:
            artist, title, album = acr
            db_mgr.save_song_metadata(p, artist, title, album, force_re_normalize=True, skip_ai=True)
            write_audio_metadata(p, artist, title, album)
            broadcast_meta_update(p, f"{artist} - {title}")
            try:
                _sync_mod.pusher.push(_sync_mod.build_meta_payload(artist, title, album or "Unknown", ""))
            except Exception as e: print(f"[SYNC] ACR refresh sync error: {e}", flush=True)
            print("[표시명] ACR 조회 → DB·파일태그 갱신:", base, "→", artist, "-", title, flush=True)
            return f"{artist} - {title}"
    if TinyTag:
        try:
            tag = TinyTag.get(p)
            art = _fix_meta_encoding((tag.artist or "").strip())
            tit = _fix_meta_encoding((tag.title or "").strip())
            alb = _fix_meta_encoding((tag.album or "").strip())
            if art or tit:
                art = art or "Unknown"
                tit = tit or base
                db_mgr.save_song_metadata(p, art, tit, alb or "Unknown", force_re_normalize=True, skip_ai=True)
                return f"{art} - {tit}"
        except Exception:
            pass
    if not row:
        art, tit = parse_song_filename(base)
        db_mgr.save_song_metadata(p, art, tit, "Unknown", force_re_normalize=True, skip_ai=True)
    return base


def _acrcloud_playlist_worker(song_paths):
    """플레이리스트/폴더 로드 시 메타가 Unknown인 곡에 대해 ACRCloud로 보강 (백그라운드). 조회 성공 시 DB 갱신."""
    if not acrcloud_identify:
        return
    for i, path in enumerate(song_paths):
        try:
            # [V99.99] 곡 간 0.5초 간격으로 디스크 I/O 폭주 완화 (재생 중 스트리밍과 경쟁 완화)
            if i > 0:
                time.sleep(0.5)
            path = os.path.normpath(urllib.parse.unquote(path))
            if not os.path.exists(path):
                continue
            row = db_mgr.get_song_metadata(path)
            if not row:
                filename = os.path.basename(path)
                art, tit = parse_song_filename(filename)
                db_mgr.save_song_metadata(path, art, tit, "Unknown", skip_ai=True)
                row = db_mgr.get_song_metadata(path)
            if not row:
                continue
            art, tit = (row.get("artist") or "").strip(), (row.get("title") or "").strip()
            if art == "Unknown" or tit == "Unknown" or not art or not tit:
                result = acrcloud_identify(path)
                if result:
                    artist, title, album = result
                    db_mgr.save_song_metadata(path, artist, title, album, force_re_normalize=True, skip_ai=True)
                    write_audio_metadata(path, artist, title, album)
                    broadcast_meta_update(path, f"{artist} - {title}")
                    try:
                        _sync_mod.pusher.push(_sync_mod.build_meta_payload(artist, title, album or "Unknown", ""))
                    except Exception as e: print(f"[SYNC] bg ACR sync error: {e}", flush=True)
                    print(f"[ACR 백그라운드] Unknown 곡 ACR 조회 → DB·파일태그 갱신: {os.path.basename(path)} → {artist} - {title}", flush=True)
        except Exception as e:
            print(f"[ACR 백그라운드] 오류: {path}: {e}", flush=True)


# [V99.99] ACR 백그라운드 지연 시작 (초). 폴더 오픈 직후 재생과 디스크 I/O 경쟁으로 멈칫 방지. 30=메타 빨리 나옴, 45=더 안전
_ACR_PLAYLIST_DELAY_SEC = 30

def trigger_playlist_acrcloud(song_paths, limit=500):
    """플레이리스트/폴더에 포함된 곡 경로 리스트를 넘기면, 백그라운드에서 ACRCloud 보강을 실행. limit: 한 번에 처리할 최대 곡 수."""
    if not song_paths or not acrcloud_identify:
        return
    paths = list(song_paths)[:limit]

    def run_acr_later():
        time.sleep(_ACR_PLAYLIST_DELAY_SEC)
        _acrcloud_playlist_worker(paths)

    # 재생 직후 디스크 I/O 경쟁 방지: ACR을 N초 뒤에 시작 (어제 추가한 ACR 호출이 16~20초 멈칫 원인으로 추정)
    cpu_executor.submit(run_acr_later)


def _full_meta_refresh_worker(paths, path_key=None):
    """메타 다시 가져오기: 각 경로에 대해 ACR → DB(artists, albums, songs_master, songs, song_assets 등)·파일태그 갱신을 백그라운드로 실행. path_key가 있으면 완료 시 상태 갱신."""
    total = len(paths)
    if path_key is not None:
        with meta_refresh_lock:
            meta_refresh_jobs[path_key] = {"running": True, "total": total, "done": 0}
    for i, p in enumerate(paths):
        try:
            p = os.path.normpath(urllib.parse.unquote(p))
            if os.path.exists(p):
                get_display_name_for_path(p, force_refresh=True)
            if path_key is not None:
                with meta_refresh_lock:
                    if path_key in meta_refresh_jobs:
                        meta_refresh_jobs[path_key]["done"] = i + 1
            if (i + 1) % 50 == 0 or i + 1 == total:
                print("[메타 백그라운드] %s/%s 곡 처리됨" % (i + 1, total), flush=True)
        except Exception as e:
            print("[메타 백그라운드] 오류:", os.path.basename(p), e, flush=True)
    if path_key is not None:
        with meta_refresh_lock:
            if path_key in meta_refresh_jobs:
                meta_refresh_jobs[path_key]["running"] = False
                meta_refresh_jobs[path_key]["done"] = total
    print("[메타 백그라운드] 완료 — %s곡" % total, flush=True)


def trigger_full_meta_refresh(paths, path_key=None, limit=1000):
    """메타 다시 가져오기를 백그라운드에서 실행. path_key가 있으면 /api/meta_refresh_status로 완료 여부 조회 가능."""
    paths = list(paths)[:limit]
    if not paths:
        return
    cpu_executor.submit(_full_meta_refresh_worker, paths, path_key)
    print("[API] 메타 다시 가져오기 — 백그라운드 %s곡 처리 예정 (화면은 즉시 갱신)" % len(paths), flush=True)


def search_internet_lrc(artist, title, master_id=None):
    # [V58.2] 검색어 클리닝
    def clean_term(t):
        if not t: return ""
        return re.sub(r'^\d+\s*[-_.]\s*', '', t).strip()

    c_artist = clean_term(artist)
    c_title = clean_term(title)
    
    # [V80.22] 상태 업데이트 헬퍼
    def update_status(msg):
        # [V81.6] master_id가 유효할 때만 상태 업데이트
        if master_id:
            with ai_lrc_lock: ai_lrc_jobs[(master_id, '')] = msg
    
    if not requests: return None
    try:
        # 1. LRCLIB 시도
        msg = f"🔍 LRCLIB 데이터베이스 검색 중... ({c_artist} - {c_title})"
        print(f"[LRC SEARCH] {msg}", flush=True)
        update_status(msg)
        
        url = "https://lrclib.net/api/search"
        params = {"artist_name": c_artist, "track_name": c_title}
        try:
            resp = requests.get(url, params=params, timeout=5) # 타임아웃 5초로 단축
            if resp.status_code == 200 and resp.json():
                for item in resp.json():
                    if item.get("syncedLyrics"):
                        print(f"[LRC SEARCH] Found on LRCLIB", flush=True)
                        return item["syncedLyrics"]
        except Exception as e:
            print(f"[LRC SEARCH] LRCLIB Timeout or Error: {e}", flush=True)

        # 2. syncedlyrics 시도 (Musixmatch 등 광범위 검색)
        if syncedlyrics:
            msg = f"🔍 SyncedLyrics (Musixmatch 등) 광범위 검색 중..."
            print(f"[LRC SEARCH] {msg}", flush=True)
            update_status(msg)
            
            # 검색어 조합 최적화
            search_query = f"{c_artist} {c_title}"
            # [V92.0] LRCLIB은 이미 위에서 실패했으므로, 여기서는 Musixmatch 등 다른 소스에 집중
            # providers 옵션이 지원되면 명시 (라이브러리 버전에 따라 다를 수 있어 try-except)
            lrc = None
            try:
                # 1. Musixmatch 우선 시도
                print(f"[LRC SEARCH] Calling syncedlyrics with providers=['musixmatch']...", flush=True)
                lrc = syncedlyrics.search(search_query, providers=["musixmatch"])
            except:
                # 2. 옵션 지원 안 하면 그냥 기본 검색 (LRCLIB 포함될 수 있음)
                print(f"[LRC SEARCH] syncedlyrics providers option failed, using default...", flush=True)
                lrc = syncedlyrics.search(search_query)
                
            if lrc:
                print(f"[LRC SEARCH] Found on syncedlyrics (Length: {len(lrc)})", flush=True)
                return lrc
            else:
                print(f"[LRC SEARCH] Not found on syncedlyrics", flush=True)
        else:
            print("[LRC SEARCH] syncedlyrics module is NOT loaded.", flush=True)

        return None
    except Exception as e:
        print(f"[LRC SEARCH ERROR] {e}", flush=True)
        return None


def start_search_job(file_path, master_id, artist, title, user_instruction=None):
    with ai_lrc_lock:
        if (master_id, '') in ai_lrc_jobs: return
        ai_lrc_jobs[(master_id, '')] = "🔍 검색 작업 시작..."
        ai_lrc_timestamps[(master_id, '')] = time.time() # [V81.8] 시작 시간 기록
        
    def _worker():
        try:
            # [V80.80] 검색 전 메타데이터 품질 확인 및 보정 (비동기 스레드 내에서 수행)
            row = db_mgr.get_song_metadata(file_path)
            art, tit = row['artist'], row['title']
            
            # 정보가 부실하면 AI 표준화 수행 (UI 블로킹 없이 여기서 수행)
            # [Revert V86.0] 사용자 요청으로 표준화 로직 복구 (force_re_normalize=True)
            if not art or art == "Unknown" or not tit or tit == "Unknown" or "track" in tit.lower():
                with ai_lrc_lock: ai_lrc_jobs[(master_id, '')] = "🔍 곡 정보 분석 및 표준화 중..."
                print(f"[SEARCH JOB] Enhancing metadata for: {os.path.basename(file_path)}")
                
                # force_re_normalize=True 유지 (필수 과정)
                db_mgr.save_song_metadata(file_path, art, tit, row['album'], force_re_normalize=True, skip_ai=False)
                
                # [V81.1] 메타데이터 갱신 후 ID 변경 가능성 체크
                new_row = db_mgr.get_song_metadata(file_path)
                if new_row:
                    art, tit = new_row['artist'], new_row['title']
                    new_master_id = new_row['song_master_id']
                    
                    # ID가 변경되었다면 작업 키와 타겟 ID를 모두 갱신해야 함
                    if new_master_id != master_id:
                        print(f"[SEARCH JOB] Master ID changed: {master_id} -> {new_master_id}")
                        with ai_lrc_lock:
                            # 기존 작업 메시지 가져오기
                            msg = ai_lrc_jobs.get((master_id, ''), "Processing...")
                            # 기존 키 삭제
                            ai_lrc_jobs.pop((master_id, ''), None)
                            # 새 키로 등록
                            ai_lrc_jobs[(new_master_id, '')] = msg
                            # [V81.8] 타임스탬프도 같이 이동
                            if (master_id, '') in ai_lrc_timestamps:
                                ts = ai_lrc_timestamps.pop((master_id, ''), time.time())
                                ai_lrc_timestamps[(new_master_id, '')] = ts
                        # 타겟 ID 교체
                        master_id = new_master_id
            
            # [V81.5] 검색 상태 메시지 업데이트
            with ai_lrc_lock: ai_lrc_jobs[(master_id, '')] = f"🔍 가사 검색 중... ({art} - {tit})"

            lrc = search_internet_lrc(art, tit, master_id=master_id)
            if lrc and len(lrc) > 10: # [Safety] 내용이 있는 경우만 성공 처리
                # [V90.0] 저장 결과에 따른 메시지 분기
                # overwrite=True로 설정하여 내용이 다르면 업데이트하도록 함
                res_code = db_mgr.save_entity_asset(master_id, 'song', 'lyrics', '', lrc, "Internet Search", overwrite=True)
                
                final_msg = ""
                if res_code == 'INSERT': final_msg = "✅ [New] 새 가사를 저장했습니다!"
                elif res_code == 'UPDATE': final_msg = "🔄 [Update] 기존 가사를 최신으로 업데이트했습니다."
                elif res_code == 'SKIP': final_msg = "✨ [Skip] 이미 최신 가사가 저장되어 있습니다."
                else: final_msg = "⚠️ 저장 중 오류가 발생했습니다."

                print(f"[SEARCH JOB] Result: {res_code} - {final_msg}")
                with ai_lrc_lock: ai_lrc_jobs[(master_id, '')] = final_msg
                
                # 성공 메시지 유지 시간을 늘려서 클라이언트가 감지할 수 있게 함
                time.sleep(2) 
                
                # 작업을 지우기 전에 마지막으로 '완료' 상태를 명시
                with ai_lrc_lock: 
                    ai_lrc_jobs.pop((master_id, ''), None)
                    ai_lrc_timestamps.pop((master_id, ''), None)
                    if (master_id, '') in ai_lrc_jobs: del ai_lrc_jobs[(master_id, '')]
            else:
                # [V80.23] 자동 AI 전환 제거 & 상세 실패 사유 표시
                msg = "❌ 최종적으로 가사를 찾지 못했습니다."
                if not artist or artist == "Unknown":
                    msg += " (아티스트 정보 부족)"
                elif not title or title == "Unknown":
                    msg += " (제목 정보 부족)"
                else:
                    msg += " (인터넷 DB에 없음)"
                
                # 사용자가 AI 버튼(🎧)을 눌러서 해결하도록 유도
                msg += " 🎧 버튼을 눌러 AI에게 요청해보세요."

                with ai_lrc_lock: ai_lrc_jobs[(master_id, '')] = msg
                time.sleep(3) # 메시지를 충분히 보여줌
                with ai_lrc_lock: 
                    ai_lrc_jobs.pop((master_id, ''), None)
                    ai_lrc_timestamps.pop((master_id, ''), None) # [V81.8] 타임스탬프 제거
                
        except Exception as e:
            print(f"[SEARCH ERROR] {e}")
            with ai_lrc_lock: 
                ai_lrc_jobs[(master_id, '')] = f"❌ 검색 오류: {e}"
            # [V81.7] 오류 발생 시에도 작업을 종료하여 무한 로딩 방지
            time.sleep(3)
            with ai_lrc_lock: 
                ai_lrc_jobs.pop((master_id, ''), None)
                ai_lrc_timestamps.pop((master_id, ''), None) # [V81.8] 타임스탬프 제거
            
    cpu_executor.submit(_worker)

@app.route('/api/check_status')
def check_ai_task_status():
    path = os.path.normpath(urllib.parse.unquote(request.args.get('path', '')))
    lang = request.args.get('lang', '')
    row = db_mgr.get_song_metadata(path)
    if not row: return jsonify({"status": "done", "result": "fail"})
    
    master_id = row['song_master_id']
    
    # [V81.8] 오래된 좀비 작업 강제 정리
    status_msg = get_ai_lrc_status(master_id, lang)
    
    # [청크 우선] ai_lrc_results에 결과가 있으면 즉시 반환 (작업 진행 중이어도)
    with ai_lrc_lock:
        if (master_id, lang) in ai_lrc_results:
            result_data = ai_lrc_results.get((master_id, lang))
            if result_data:
                # 결과가 있으면 즉시 done으로 반환 (나머지 청크는 백그라운드에서 계속)
                # ai_lrc_results는 pop하지 않음 → 나머지 청크 완료 시 계속 갱신됨
                return jsonify({
                    "status": "done",
                    "result": "success",
                    "result_data": result_data
                })

    if status_msg:
        return jsonify({"status": "running", "message": status_msg})
    else:
        # 캐시에 없으면 DB 확인 (기존 로직 Fallback)
        with ai_lrc_lock:
            if (master_id, lang) in ai_lrc_results:
                result_data = ai_lrc_results.pop((master_id, lang))
                if result_data:
                    return jsonify({"status": "done", "result": "success", "result_data": result_data})

        asset = _get_lyrics_from_db(master_id, lang)
        return jsonify({"status": "done", "result": "success" if asset else "fail"})

def _get_lyrics_from_db(master_id, lang):
    """
    [V88.0] DB에서 가사를 안전하게 조회하는 헬퍼 함수
    - 요청 언어(lang)가 있으면 해당 언어 우선 조회
    - 없으면 원문(original_lang) 조회
    - 그래도 없으면 아무거나(fallback) 조회
    """
    try:
        # 1. 요청된 언어 확인
        if lang:
            asset = db_mgr.get_asset_by_id(master_id, 'lyrics', lang)
            if asset and (asset.get('raw') or '').strip():
                return asset

        # 2. 원문(lang='') 확인
        orig_asset = db_mgr.get_asset_by_id(master_id, 'lyrics', '')
        if orig_asset and (orig_asset.get('raw') or '').strip():
            return orig_asset

        # 3. songs_master의 original_lang 확인
        with db_mgr.get_conn() as conn:
            m = conn.execute("SELECT original_lang FROM songs_master WHERE id = ?", (master_id,)).fetchone()
            if m and m['original_lang']:
                a = db_mgr.get_asset_by_id(master_id, 'lyrics', m['original_lang'])
                if a and (a.get('raw') or '').strip(): return a
                
        # [V88.0] 4. Fallback: 언어 불문 아무거나라도 있으면 가져옴 (중요!)
        # "가사가 있는데도 없다고 하는" 버그 해결의 핵심
        # (예: lang='en'인데 저장된 건 lang=''이거나 그 반대일 때 놓치지 않도록)
        with db_mgr.get_conn() as conn:
            fallback = conn.execute(
                "SELECT content, lang FROM song_assets WHERE song_master_id = ? AND asset_type = 'lyrics' LIMIT 1", 
                (master_id,)
            ).fetchone()
            if fallback and (fallback['content'] or '').strip():
                return {'raw': fallback['content'], 'full': fallback['content'], 'lang': fallback['lang']}
                
    except Exception as e:
        print(f"[DB ERROR] _get_lyrics_from_db: {e}")
    return None

@app.route('/song_info')
def song_info():
    """
    [V83.0] Pure Read-Only API
    - 오직 DB에 있는 데이터만 조회해서 반환합니다.
    - 검색이나 AI 작업을 트리거하지 않습니다.
    """
    raw_path = request.args.get('path', '')
    path = urllib.parse.unquote(raw_path)
    if '%' in path: path = urllib.parse.unquote(path)
    path = os.path.normpath(path)
    lang = request.args.get('lang', '')

    # 1. Path Normalization
    # DB 조회 확률을 높이기 위해 원본 경로와 보정된 경로를 모두 시도
    row = db_mgr.get_song_metadata(path)
    
    if not row:
        # 파일이 실제로 존재하지 않거나 경로가 다를 경우 보정 시도
        real_path = path
        if not os.path.exists(path):
            for drive in ['C', 'D', 'E', 'F', 'G']:
                alt_path = drive + path[1:] if len(path) > 1 and path[1] == ':' else path
                if os.path.exists(alt_path):
                    real_path = alt_path; break
        real_path = os.path.normpath(real_path)
        
        if real_path != path:
            row = db_mgr.get_song_metadata(real_path)
            
        # 여전히 없으면 신규 등록 시도 (실제 파일이 있는 경우만)
        if not row and os.path.exists(real_path):
            filename = os.path.basename(real_path)
            art, tit = parse_song_filename(filename)
            db_mgr.save_song_metadata(real_path, art, tit, "Unknown", skip_ai=True)
            row = db_mgr.get_song_metadata(real_path)
    
    if not row: return jsonify([])
    master_id = row['song_master_id']

    # 3. Check Status (진행 중인 작업 확인)
    status = get_ai_lrc_status(master_id, lang if lang else '')
    if status:
        return jsonify([{"time": 0, "text": status, "status": "pending"}])

    # 4. Fetch Lyrics from DB (스마트 조회 로직 적용)
    # [V97.5] Path ID로 가사를 못 찾으면, Metadata(Artist/Title)로 원조 ID를 역추적
    asset = _get_lyrics_from_db(master_id, lang)
    
    if not asset and row and row['artist'] != 'Unknown' and row['title'] != 'Unknown':
        # 가사가 없는데 아티스트/제목은 있다? -> 혹시 다른 ID(원조)에 가사가 있는지 확인
        try:
            with db_mgr.get_conn() as conn:
                # 아티스트명과 제목이 일치하는 다른 마스터 ID 검색 (가장 먼저 등록된 것 우선)
                # 정규화된 DB 구조(artists 테이블 조인) 고려
                query = """
                    SELECT sm.id 
                    FROM songs_master sm 
                    JOIN artists a ON sm.artist_id = a.id 
                    WHERE LOWER(REPLACE(a.name, ' ', '')) = ? 
                      AND LOWER(REPLACE(sm.title, ' ', '')) = ?
                      AND sm.id != ?
                    LIMIT 1
                """
                # 공백/대소문자 무시 비교
                safe_art = row['artist'].lower().replace(' ', '')
                safe_tit = row['title'].lower().replace(' ', '')
                
                alt_res = conn.execute(query, (safe_art, safe_tit, master_id)).fetchone()
                
                if alt_res:
                    alt_id = alt_res['id']
                    # 다른 ID로 가사 조회 재시도
                    asset_alt = _get_lyrics_from_db(alt_id, lang)
                    if asset_alt:
                        print(f"[SONG INFO] Smart Match! Linked ID {master_id} to existing ID {alt_id} ({row['artist']} - {row['title']})")
                        asset = asset_alt # 가사 데이터 교체
        except Exception as e:
            print(f"[SONG INFO ERROR] Smart match failed: {e}")

    if asset:
        result = parse_lrc_string(asset['raw'])
        # [V84.3] 언어 정보 함께 반환 (클라이언트 자동 번역 판단용)
        # 결과 리스트의 첫 번째 항목에 메타데이터로 언어 코드 추가
        if result and len(result) > 0:
            result[0]['lang_code'] = asset.get('lang', '') # DB에 저장된 언어 코드
        return jsonify(result)

    # 5. 없으면 빈 값 반환 (클라이언트가 판단해서 검색 요청)
    return jsonify([])

@app.route('/api/search_lyrics_direct')
def search_lyrics_direct():
    """
    [V84.0] Direct Search API (Synchronous Response + Background Save)
    - 사용자가 검색 요청 시, 결과를 '즉시' 반환하여 화면에 표시
    - DB 저장은 백그라운드에서 비동기로 수행 (ID 이슈 회피)
    """
    raw_path = request.args.get('path', '')
    path = os.path.normpath(urllib.parse.unquote(raw_path))
    
    # 1. 메타데이터 확보
    row = db_mgr.get_song_metadata(path)
    if not row: return jsonify({"success": False, "msg": "Metadata not found"})
    
    # [V94.3] row 객체가 sqlite3.Row인 경우 딕셔너리로 변환하여 안전하게 접근
    if row:
        # dict() 변환이 가능한지 확인 (sqlite3.Row는 가능)
        try:
            row = dict(row)
        except:
            pass # 이미 dict이거나 변환 불가하면 그대로 사용

    artist = row['artist']
    title = row['title']
    master_id = row['song_master_id']
    
    print(f"[DIRECT SEARCH] Searching for: {artist} - {title}")
    
    # [V94.0] 정석 프로세스: 표준화 선행 -> 검색 수행
    # 1. 표준화 (이미 되어있으면 패스, 안 되어있으면 AI 수행)
    start_t = time.time()
    # [V94.2] 안전한 접근 (get 사용)
    is_std = row.get('is_standardized', 0)
    
    if is_std != 1:
        print(f"[DIRECT SEARCH] Normalizing metadata first...")
        # force=False: 이미 표준화된 건 건너뜀 (속도 최적화)
        # skip_ai=False: 안 된 건 AI 사용 (품질 최적화)
        db_mgr.save_song_metadata(path, artist, title, row['album'], force_re_normalize=False, skip_ai=False)
        
        # 갱신된 메타데이터 다시 로드
        row = db_mgr.get_song_metadata(path)
        if row:
            artist = row['artist']
            title = row['title']
            master_id = row['song_master_id']
            print(f"[DIRECT SEARCH] Normalized to: {artist} - {title} (Took {time.time()-start_t:.1f}s)")

    # 2. 동기식 인터넷 검색 수행
    print(f"[DIRECT SEARCH] Searching for: {artist} - {title}")
    lrc = search_internet_lrc(artist, title) 
    
    # 3. 결과 저장 (가사 찾은 경우만)
    if lrc and len(lrc) > 10:
        def _bg_save():
            try:
                # 이미 위에서 표준화 했으므로 여기서는 가사 저장만 집중
                # 혹시 ID가 바뀌었을 수 있으므로 재확인
                final_row = db_mgr.get_song_metadata(path)
                final_id = final_row['song_master_id'] if final_row else master_id
                
                res_code = db_mgr.save_entity_asset(final_id, 'song', 'lyrics', '', lrc, "Internet Search (Direct)", overwrite=True)
                print(f"[BG SAVE] Saved lyrics for {artist} - {title} (ID: {final_id}) -> {res_code}")
            except Exception as e:
                print(f"[BG SAVE ERROR] {e}")

        cpu_executor.submit(_bg_save) # 저장은 비동기로 (응답 속도 향상)

        return jsonify({"success": True, "lyrics": parse_lrc_string(lrc)})
    else:
        return jsonify({"success": False, "msg": "검색 결과가 없습니다."})

@app.route('/api/ai_lyrics_trigger')
def ai_lyrics_trigger():
    """
    [V97.3] 명시적 모드 분기 (사용자 요청 반영)
    - job_type='translation': 무조건 번역 모드 (기존 가사 활용)
    - job_type='listening' (또는 기타): 무조건 리스닝 모드 (음원 재분석)
    """
    raw_path = request.args.get('path', '')
    path = os.path.normpath(urllib.parse.unquote(raw_path))
    lang = request.args.get('lang', '')
    user_instruction = request.args.get('instruction', '')
    force_job_type = request.args.get('job_type', '') # [New] 강제 모드 파라미터
    
    row = db_mgr.get_song_metadata(path)
    if not row: return jsonify({"status": "fail", "msg": "Metadata not found"})
    master_id = row['song_master_id']

    # 1. 원문 가사 존재 여부 확인 (번역 모드일 때 필요)
    orig_lrc = None
    if force_job_type == 'translation':
        asset = db_mgr.get_asset(path, 'lyrics', '')
        if asset and asset.get('raw') and asset.get('raw').strip():
            orig_lrc = asset['raw']
        
        if not orig_lrc:
            # 번역을 요청했는데 원문이 없으면 -> 리스닝으로 Fallback하거나 에러
            # 사용자 의도가 "번역"이므로, 원문이 없으면 리스닝으로 원문을 따는 게 맞음
            print(f"[AI TRIGGER] 번역 요청받았으나 원문 없음 -> 리스닝 모드 자동 전환")
            force_job_type = 'listening'

    # 2. 새 작업 시작 전 이전 캐시 결과 삭제 (기존 결과가 즉시 반환되는 버그 방지)
    with ai_lrc_lock:
        ai_lrc_results.pop((master_id, lang), None)
        ai_lrc_jobs.pop((master_id, lang), None)
    print(f"[AI TRIGGER] 이전 캐시 초기화 (master_id={master_id}, lang={lang!r})")

    # 3. 작업 모드 실행
    if force_job_type == 'translation' and orig_lrc:
        print(f"[AI TRIGGER] 번역 모드 실행 ({lang})")
        start_ai_job(path, lang, job_type="translation", orig_lrc=orig_lrc, user_instruction=user_instruction)
    else:
        # Listening (기본값)
        print(f"[AI TRIGGER] 리스닝 모드 실행 (AAC 리샘플링)")
        start_ai_job(path, lang, job_type="listening", user_instruction=user_instruction)

    return jsonify({"status": "started", "msg": "AI Job started"})

@app.route('/api/cancel_job')
def cancel_ai_job():
    raw_path = request.args.get('path', '')
    lang = request.args.get('lang', '')
    path = os.path.normpath(urllib.parse.unquote(raw_path))
    
    row = db_mgr.get_song_metadata(path)
    if not row: return jsonify({"success": False})
    
    master_id = row['song_master_id']
    with ai_lrc_lock:
        if (master_id, lang) in ai_lrc_jobs:
            del ai_lrc_jobs[(master_id, lang)]
            print(f"[AI JOB CANCELED] Job for {master_id} ({lang}) removed by user request.")
            return jsonify({"success": True})
    return jsonify({"success": False, "msg": "No active job found"})

def _yt_download(artist, title, token):
    """yt-dlp로 검색 후 다운로드. 성공 시 _yt_temp_files[token]에 경로 저장."""
    global _yt_temp_files
    if not token or not re.match(r'^[a-f0-9]{16}$', token):
        return None
    os.makedirs(_yt_temp_dir, exist_ok=True)
    out_tpl = os.path.join(_yt_temp_dir, token + '.%(ext)s')
    query = 'ytsearch1:' + (artist or '') + ' ' + (title or '')
    try:
        subprocess.run([
            sys.executable, '-m', 'yt_dlp',
            '-f', 'best[ext=mp4]/best[ext=webm]/best',
            '--no-playlist', '--no-warnings', '-q',
            '-o', out_tpl,
            query
        ], capture_output=True, timeout=120, cwd=os.path.dirname(__file__))
    except Exception as e:
        print(f"[yt_dlp] download error: {e}", flush=True)
        return None
    found = glob_module.glob(os.path.join(_yt_temp_dir, token + '.*'))
    if not found:
        return None
    with _yt_temp_lock:
        _yt_temp_files[token] = found[0]
    return found[0]

@app.route('/get_youtube_video')
def get_youtube_video():
    """기존 iframe 방식 대신 다운로드 후 재생 URL 반환. 실패 시 빈 html."""
    path = os.path.normpath(urllib.parse.unquote(request.args.get('path', '')))
    row = db_mgr.get_song_metadata(path)
    if not row:
        return jsonify({"html": "", "error": "Song not found"})
    artist = (row.get('artist') or '').strip()
    title = (row.get('title') or '').strip()
    token = hashlib.sha256((path + str(time.time())).encode()).hexdigest()[:16]
    if _yt_download(artist, title, token):
        video_url = url_for('mobile.serve_yt_video', token=token, _external=False)
        return jsonify({"video_url": video_url, "cleanup_token": token, "html": ""})
    return jsonify({"html": "", "error": "다운로드 실패 (yt-dlp 설치 및 네트워크 확인)"})

@app.route('/serve_yt_video/<token>')
def serve_yt_video(token):
    """다운로드된 유튜브 임시 파일 스트리밍."""
    if not token or not re.match(r'^[a-f0-9]{16}$', token):
        return '', 404
    with _yt_temp_lock:
        path = _yt_temp_files.get(token)
    if not path or not os.path.isfile(path):
        return '', 404
    ext = os.path.splitext(path)[1].lower()
    mimetypes = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mkv': 'video/x-matroska'}
    mimetype = mimetypes.get(ext, 'video/mp4')
    return send_file(path, mimetype=mimetype, as_attachment=False, conditional=True)

@app.route('/api/yt_cleanup', methods=['POST'])
def yt_cleanup():
    """유튜브 임시 파일 삭제 (곡 전환/레이어 닫기 시 호출)."""
    data = request.get_json(silent=True) or {}
    token = (data.get('token') or '').strip()
    if not token or not re.match(r'^[a-f0-9]{16}$', token):
        return jsonify({"ok": False})
    with _yt_temp_lock:
        path = _yt_temp_files.pop(token, None)
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except Exception:
            pass
    return jsonify({"ok": True})

@app.route('/api/replace_with_youtube', methods=['POST'])
def replace_with_youtube():
    """손상된 음원 파일을 유튜브에서 다운로드한 오디오로 교체."""
    data = request.get_json(silent=True) or {}
    file_path = data.get('file_path', '').strip()
    if not file_path:
        return jsonify({"ok": False, "error": "파일 경로 없음"})

    file_path = os.path.normpath(urllib.parse.unquote(file_path))
    row = db_mgr.get_song_metadata(file_path)
    if not row:
        return jsonify({"ok": False, "error": "DB에서 곡 정보를 찾을 수 없음"})

    artist = (row.get('artist') or '').strip()
    title  = (row.get('title')  or '').strip()
    if not title:
        return jsonify({"ok": False, "error": "곡 제목 정보 없음"})

    # 원본 파일 확장자 유지
    orig_ext = os.path.splitext(file_path)[1].lower() or '.mp3'
    token = hashlib.sha256((file_path + str(time.time())).encode()).hexdigest()[:16]
    os.makedirs(_yt_temp_dir, exist_ok=True)
    out_tpl = os.path.join(_yt_temp_dir, token + '.%(ext)s')
    query = 'ytsearch1:' + artist + ' ' + title

    try:
        subprocess.run([
            sys.executable, '-m', 'yt_dlp',
            '-f', 'bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio',
            '--no-playlist', '--no-warnings', '-q',
            '-o', out_tpl,
            query
        ], capture_output=True, timeout=90, cwd=os.path.dirname(__file__))
    except Exception as e:
        return jsonify({"ok": False, "error": f"다운로드 실패: {e}"})

    found = glob_module.glob(os.path.join(_yt_temp_dir, token + '.*'))
    if not found:
        return jsonify({"ok": False, "error": "YouTube에서 오디오를 찾을 수 없음"})

    downloaded = found[0]
    downloaded_ext = os.path.splitext(downloaded)[1].lower()
    orig_ext = os.path.splitext(file_path)[1].lower()

    try:
        # 기존 파일 백업 (.bak)
        bak_path = file_path + '.bak'
        if os.path.isfile(file_path):
            os.replace(file_path, bak_path)
        # 다운로드 파일을 원본 경로로 이동 (일단 확장자 무관하게 덮어씀)
        import shutil as _shutil
        _shutil.move(downloaded, file_path)
    except Exception as e:
        return jsonify({"ok": False, "error": f"파일 교체 실패: {e}"})

    print(f"[YT Replace] {file_path} → 교체 완료 (백업: {bak_path})", flush=True)

    # 확장자가 다른 경우 백그라운드에서 ffmpeg 변환
    if downloaded_ext != orig_ext and orig_ext in ('.mp3', '.m4a', '.wav', '.flac'):
        def _convert_bg(src_path, src_ext, target_ext):
            conv_path = src_path + '.tmp' + target_ext  # e.g. song.mp3.tmp.mp3 → ffmpeg 인식 가능
            try:
                import shutil as _sh_which
                ffmpeg_cmd = _sh_which.which('ffmpeg') or os.path.join(os.path.dirname(__file__), 'ffmpeg.exe')
                # 입력 포맷 명시 (-f) 로 ffmpeg이 확장자 무관하게 인식
                in_fmt = src_ext.lstrip('.')  # 'm4a' or 'webm'
                result = subprocess.run([
                    ffmpeg_cmd, '-y',
                    '-f', in_fmt, '-i', src_path,
                    '-vn', '-acodec', 'libmp3lame', '-q:a', '2',
                    conv_path
                ], capture_output=True, timeout=300)
                if result.returncode == 0 and os.path.isfile(conv_path) and os.path.getsize(conv_path) > 0:
                    os.replace(conv_path, src_path)
                    print(f"[YT Replace] 변환 완료: {src_path}", flush=True)
                else:
                    err_msg = result.stderr.decode('utf-8', errors='replace')[-500:] if result.stderr else '(no stderr)'
                    print(f"[YT Replace] 변환 실패 (returncode={result.returncode})\n{err_msg}", flush=True)
            except Exception as e:
                print(f"[YT Replace] 백그라운드 변환 오류: {e}", flush=True)
            finally:
                if os.path.isfile(conv_path):
                    try: os.remove(conv_path)
                    except: pass

        t = threading.Thread(target=_convert_bg, args=(file_path, downloaded_ext, orig_ext), daemon=True)
        t.start()
        return jsonify({"ok": True, "message": f"교체 완료 (백그라운드에서 MP3 변환 중)\n원본 백업: {os.path.basename(bak_path)}"})

    return jsonify({"ok": True, "message": f"교체 완료\n원본 백업: {os.path.basename(bak_path)}"})

@app.route('/get_album_info')
def album_info():
    path = os.path.normpath(urllib.parse.unquote(request.args.get('path', ''))); lang = request.args.get('lang', '')
    refresh = request.args.get('refresh', '0') == '1'
    asset = db_mgr.get_asset(path, 'album_info', lang); row = db_mgr.get_song_metadata(path)
    album_id = row['album_id'] if row else None
    tracks = []
    if album_id:
        tracks = db_mgr.get_album_tracks(album_id)
        for t in tracks:
            if t['file_path']: t['url_path'] = urllib.parse.quote(t['file_path'])
    yt_html = db_mgr.get_youtube_embed_html(row['artist'] if row else "Unknown", row['album'] if row else "Unknown")
    if asset and not refresh:
        # [V58.8] 저장된 데이터(Original/ko)가 한글이 아니면 재생성 강제
        if (not lang or lang == 'ko') and db_mgr.detect_lang(asset['full']) != 'ko':
            pass # asset 무시하고 재생성 로직으로 이동
        else:
            return jsonify({"info": asset['full'].replace('\n', '<br>'), "tracks": tracks})
    if HAS_AI and client:
        alb = row['album'] if row else "Unknown"; lang_full = LANG_MAP.get(lang, lang)
        
        source_text = db_mgr.get_any_asset_source(path, 'album_info') if lang else None
        if not lang and refresh: source_text = None

        # [V53.8] Code-based language detection
        detected_orig_lang = db_mgr.detect_lang(source_text, path=path)
        
        # Smart Copy: If requested lang matches detected original lang
        if lang == detected_orig_lang and source_text:
            db_mgr.save_entity_asset(album_id if album_id else path, 'album' if row else 'song', 'album_info', lang, source_text, f"Auto-copy ({detected_orig_lang})", overwrite=True)
            return jsonify({"info": source_text.replace('\n', '<br>'), "tracks": tracks})

        # [V58.7] lang='ko'일 때는 번역이 아니라 '직접 생성' (사용자 요청: 해설은 오리지널이 한글)
        if lang and source_text and lang != 'ko': 
            prompt = f"Translate the following ALBUM information EXACTLY into {lang_full}. Keep all structure and context. Content:\n\n{source_text}"
        else: 
            # [V58.8] 해설/정보의 Original(lang='')은 무조건 'Korean' (사용자 요청)
            # [V81.0] 한글 프롬프트 적용
            if not lang or lang == 'ko':
                prompt = f"전문 음악 비평가가 되어, 아티스트 '{row['artist'] if row else 'Unknown'}'의 앨범 '{alb}'에 대한 상세 정보를 '한국어'로 작성해 주세요. '[앨범 정보]'로 시작하세요."
            else:
                out_lang = f" in {lang_full}"
                prompt = f"ACT AS A PROFESSIONAL MUSIC CRITIC. Provide detailed information about the ALBUM '{alb}' by '{row['artist'] if row else 'Unknown'}'{out_lang}. Start with '[앨범 정보]' or '[ALBUM INFO]'."
        
        res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
        
        # [V80.40] 실패 응답 저장 방지 (재시도 기회 보장)
        fail_keywords = ["찾을 수 없습니다", "cannot find", "no information", "unable to provide", "죄송합니다"]
        is_failure = any(k in res.text for k in fail_keywords) and len(res.text) < 200
        
        if not is_failure:
            db_mgr.save_entity_asset(album_id if album_id else path, 'album' if album_id else 'song', 'album_info', lang or '', res.text, "", overwrite=refresh)
        
        return jsonify({"info": res.text.replace('\n', '<br>'), "tracks": tracks})
    return jsonify({"info": "AI Offline", "tracks": tracks})

@app.route('/get_song_insight')
def song_insight():
    path = os.path.normpath(urllib.parse.unquote(request.args.get('path', ''))); lang = request.args.get('lang', '')
    refresh = request.args.get('refresh', '0') == '1'
    asset = db_mgr.get_asset(path, 'insight', lang); row = db_mgr.get_song_metadata(path)
    others = []
    if row:
        others = db_mgr.get_other_versions(row['song_master_id'], path)
        for o in others: o['url_path'] = urllib.parse.quote(o['file_path'])
    
    yt_html = db_mgr.get_youtube_embed_html(row['artist'] if row else "Unknown", row['title'] if row else "Unknown")
    
    if asset and not refresh:
        # [V58.8] 저장된 데이터(Original/ko)가 한글이 아니면 재생성 강제
        if (not lang or lang == 'ko') and db_mgr.detect_lang(asset['full']) != 'ko':
            pass # asset 무시하고 재생성 로직으로 이동
        else:
            return jsonify({"insight": asset['full'].replace('\n', '<br>'), "others": others})
    if HAS_AI and client:
        display_name = f"{row['artist']} - {row['title']}" if row else "Unknown"
        lang_full = LANG_MAP.get(lang, lang)
        
        source_text = db_mgr.get_any_asset_source(path, 'insight') if lang else None
        if not lang and refresh: source_text = None

        # [V53.8] Code-based detection
        detected_orig_lang = db_mgr.detect_lang(source_text, path=path)
        if lang == detected_orig_lang and source_text:
            db_mgr.save_entity_asset(path, 'song', 'insight', lang, source_text, f"Auto-copy ({detected_orig_lang})", overwrite=True)
            return jsonify({"insight": source_text.replace('\n', '<br>'), "others": others})

        # [V58.7] lang='ko'일 때는 번역이 아니라 '직접 생성'
        if lang and source_text and lang != 'ko': 
            prompt = f"Translate the following SONG INSIGHT EXACTLY into {lang_full}. Keep all context and tone. Content:\n\n{source_text}"
        else: 
            # [V58.8] 해설/정보의 Original(lang='')은 무조건 'Korean' (사용자 요청)
            # [V81.0] 한글 프롬프트 직접 적용
            if not lang or lang == 'ko':
                prompt = f"""
                전문 대중음악 칼럼니스트가 되어 '{display_name}'에 대한 깊이 있는 한 편의 음악 칼럼을 완성해 주세요.
                독자가 흥미롭게 읽을 수 있도록 다음의 전개 방식을 따라 자연스럽게 흐름을 이어가며 상세히 작성해 주세요.

                [칼럼 전개 방식]
                1. 도입부 (시대적 배경과 곡의 등장): 독자의 시선을 끄는 문장으로 시작하세요. 아티스트와 곡명을 단서로 내부 지식을 총동원하여 '앨범명'과 '발매 연도'를 명확한 팩트로 서술하며 무대를 세팅해 주세요. (예: "19XX년, 역사적인 앨범 [OO]를 통해 세상에 나온 이 곡은...") 더불어 이 곡이 탄생한 사회/문화적 맥락을 짚어주세요.
                2. 전개 1 (사운드와 악기 편곡): 보컬의 표현력과 함께 기타, 베이스, 드럼, 신디사이저 등 주요 악기 파트별 돋보이는 연주 기법과 사운드 특징을 전문가적 시선으로 상세히 해설하세요.
                3. 전개 2 (가사와 정서적 깊이): 가사의 은유를 해석하고, 곡이 주는 분위기를 구체적으로 묘사하세요. 곡이 대중에게 전달하고자 했던 철학이나 메시지를 깊이 있게 다뤄주세요.
                4. 전개 3 (비하인드와 상업적 성과): 곡 작업 과정의 흥미로운 에피소드, 발매 당시 대중과 평단의 반응, 빌보드 등 상업적 히트 수준을 서술하세요.
                5. 결론 (앨범의 가치와 감상 포인트): 앞서 언급한 앨범이 지닌 음악사적 가치를 다시 한번 환기하며, 왜 지금 이 곡을 감상해볼 만한지 짚어주세요. 더불어 해당 앨범에 수록된 다른 주요 곡들에 대한 개괄적인 평가도 곁들여, 독자가 앨범 전체를 들어보고 싶게끔 유도해 주세요. 칼럼니스트 특유의 여운이 남는 문장으로 글을 매듭지어 주세요.

                [안전 장치]
                만약 특정 파트(예: 비하인드 스토리, 앨범의 다른 수록곡 등)에 대한 확실한 팩트 지식이 없다면, 절대 지어내지 마세요. 해당 정보가 없다는 사실을 문장에 티 내지 말고, 자연스럽게 다음 파트로 넘어가거나 음악적 분석(사운드, 가사)에 더 집중하여 칼럼의 분량과 흐름을 유지하세요. 불확실한 추측성 표현은 철저히 배제합니다.
                
                '[곡 해설]'로 시작하세요.
                """
            else:
                out_lang = f" in {lang_full}"
                prompt = f"""
                ACT AS A WORLD-CLASS POP MUSIC COLUMNIST. Write a comprehensive, engaging music column about '{display_name}'{out_lang}.
                Ensure a natural, compelling narrative flow by following this specific structure:
                
                [Column Structure]
                1. Introduction (Context & Arrival): Hook the reader. Use your internal knowledge to explicitly state the Album Name and Release Year to set the stage (e.g., 'Emerging from the historic 19XX album [OO]...'). Explain the social/cultural background and how the song was born.
                2. Body 1 (Sound & Arrangement): Detail the notable playing techniques and sound characteristics of major instruments (vocals, guitar, bass, drums, synths, etc.) with a critic's ear.
                3. Body 2 (Lyrics & Emotion): Interpret the lyrics conceptually and describe the song's atmosphere vividly. Explore the emotional depth and the core philosophy the song aimed to deliver.
                4. Body 3 (Behind-the-scenes & Success): Share fascinating episodes from the production process, critical/public reception upon release, and chart success.
                5. Conclusion (Album Value & Listening Point): Revisit the historical value of the aforementioned album, explaining why this song is still essential listening today. Briefly review other notable tracks on the same album to encourage the reader to explore the full record. End with an insightful, resonant closing statement.
                
                [Safety Guard]
                If you lack factual knowledge for a specific part (e.g., behind-the-scenes, other tracks), NEVER invent it. Do not mention the lack of information; simply skip it naturally or focus more heavily on the musical analysis (sound, lyrics) to maintain the column's flow and length. Exclude uncertain or speculative expressions entirely.
                
                Start with '[SONG INSIGHT]'.
                """
        
        res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
        
        # [V80.40] "정보 없음" 응답은 DB에 저장하지 않음 (재시도 기회 보장)
        # 실패 키워드: "찾을 수 없습니다", "cannot find", "no information", "unable to provide", "죄송합니다"
        fail_keywords = ["찾을 수 없습니다", "cannot find", "no information", "unable to provide", "죄송합니다"]
        is_failure = any(k in res.text for k in fail_keywords) and len(res.text) < 200
        
        if not is_failure:
            db_mgr.save_entity_asset(path, 'song', 'insight', lang or '', res.text, "", overwrite=refresh)
        
        return jsonify({"insight": res.text, "others": others})
    return jsonify({"insight": "AI Offline", "others": others})

@app.route('/get_artist_info')
def artist_info():
    path = os.path.normpath(urllib.parse.unquote(request.args.get('path', ''))); lang = request.args.get('lang', '')
    refresh = request.args.get('refresh', '0') == '1'
    asset = db_mgr.get_asset(path, 'artist_info', lang); row = db_mgr.get_song_metadata(path)
    
    yt_html = db_mgr.get_youtube_embed_html(row['artist'] if row else "Unknown", "Official")

    if asset and not refresh:
        # [V58.8] 저장된 데이터(Original/ko)가 한글이 아니면 재생성 강제
        if (not lang or lang == 'ko') and db_mgr.detect_lang(asset['full']) != 'ko':
            pass
        else:
            return jsonify({"info": asset['full']})
    if HAS_AI and client:
        art = row['artist'] if row else "Unknown"; lang_full = LANG_MAP.get(lang, lang)
        source_text = db_mgr.get_any_asset_source(path, 'artist_info') if lang else None
        if not lang and refresh: source_text = None

        # [V53.8] Code-based detection
        detected_orig_lang = db_mgr.detect_lang(source_text, path=path)
        if lang == detected_orig_lang and source_text:
            db_mgr.save_entity_asset(row['artist_id'] if row else path, 'artist' if row else 'song', 'artist_info', lang, source_text, f"Auto-copy ({detected_orig_lang})", overwrite=True)
            return jsonify({"info": source_text.replace('\n', '<br>')})

        # [V58.7] lang='ko'일 때는 번역이 아니라 '직접 생성'
        if lang and source_text and lang != 'ko': prompt = f"Translate the FOLLOWING artist history EXACTLY into {lang_full}. Keep all context. Content:\n\n{source_text}"
        else:
            # [V58.8] 해설/정보의 Original(lang='')은 무조건 'Korean' (사용자 요청)
            # [V81.0] 한글 프롬프트 적용
            if not lang or lang == 'ko':
                prompt = f"아티스트 '{art}'에 대한 상세 정보를 '한국어'로 작성해 주세요. '[아티스트 정보]'로 시작하세요."
            else:
                out_lang = f" in {lang_full}"
                prompt = f"Detailed artist info for {art}{out_lang}. Start with '[아티스트 정보]' or '[ARTIST INFO]'."
        
        res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=prompt)
        
        # [V80.40] 실패 응답 저장 방지
        fail_keywords = ["찾을 수 없습니다", "cannot find", "no information", "unable to provide", "죄송합니다"]
        is_failure = any(k in res.text for k in fail_keywords) and len(res.text) < 200
        
        if not is_failure:
            db_mgr.save_entity_asset(row['artist_id'] if row else path, 'artist' if row else 'song', 'artist_info', lang or '', res.text, "", overwrite=refresh)
        
        return jsonify({"info": res.text.replace('\n', '<br>')})
    return jsonify({"info": "AI Offline"})

@app.route('/get_edit_data')
def get_edit_data():
    raw_path = request.args.get('path', '')
    print(f"[EDIT DEBUG] Raw Path: '{raw_path}'") # [DEBUG]
    
    path = os.path.normpath(urllib.parse.unquote(raw_path))
    lang = request.args.get('lang', '')
    asset_type = request.args.get('type', 'lyrics') # [V70.0] 자산 타입 구분

    asset = db_mgr.get_asset(path, asset_type, lang)
    
    # [V56.2] 메타데이터 함께 반환 (편집창용)
    row = db_mgr.get_song_metadata(path)
    source_lang = ""
    artist = ""
    title = ""
    
    if row:
        with db_mgr.get_conn() as conn:
            # 원어 정보 조회
            res = conn.execute("SELECT original_lang, title, artist_id FROM songs_master WHERE id = ?", (row['song_master_id'],)).fetchone()
            if res:
                source_lang = res['original_lang']
                title = res['title']
                # 아티스트 이름 조회
                art_res = conn.execute("SELECT name FROM artists WHERE id = ?", (res['artist_id'],)).fetchone()
                if art_res: artist = art_res['name']
        
        # [V74.0] 앨범 정보 수정 시, 제목 대신 앨범명을 보여줌
        if asset_type == 'album_info' and row.get('album_id'):
            with db_mgr.get_conn() as conn:
                alb_res = conn.execute("SELECT title, artist_id FROM albums WHERE id = ?", (row['album_id'],)).fetchone()
                if alb_res:
                    title = alb_res['title']
                    if alb_res['artist_id']:
                         alb_art = conn.execute("SELECT name FROM artists WHERE id = ?", (alb_res['artist_id'],)).fetchone()
                         if alb_art: artist = alb_art['name']

    content = asset['raw'] if asset else ""
    if not content and asset: content = asset.get('full', '')

    return jsonify({
        "content": content, 
        "source_lang": source_lang,
        "artist": artist,
        "title": title,
        "master_id": row['song_master_id'] if row else None
    })

@app.route('/save_edit_data', methods=['POST'])
def save_edit_data():
    try:
        data = request.get_json(force=True, silent=True)
        if not data:
            return jsonify({"success": False, "error": "요청 데이터 없음"}), 400

        path          = os.path.normpath(urllib.parse.unquote(data.get('path', '')))
        new_artist    = (data.get('artist') or '').strip()
        new_title     = (data.get('title')  or '').strip()
        new_orig_lang = (data.get('orig_lang') or '').strip()
        lang       = data.get('lang', '')
        content    = data.get('content') or ''
        master_id  = data.get('master_id')
        asset_type = data.get('type', 'lyrics')

        row = db_mgr.get_song_metadata(path)
        if master_id or row:
            target_id = master_id if master_id else row['song_master_id']
            try:
                with db_mgr.get_conn() as conn:
                    if new_orig_lang:
                        conn.execute("UPDATE songs_master SET original_lang = ? WHERE id = ?",
                                     (new_orig_lang, target_id))

                    # [V74.0] 타입별 메타데이터 업데이트 분기
                    if asset_type == 'album_info' and row and row.get('album_id'):
                        if new_title:
                            conn.execute("UPDATE albums SET title = ? WHERE id = ?",
                                         (new_title, row['album_id']))
                            conn.execute("UPDATE songs SET album = ? WHERE album_id = ?",
                                         (new_title, row['album_id']))
                        if new_artist:
                            conn.execute("INSERT OR IGNORE INTO artists (name) VALUES (?)", (new_artist,))
                            art_row = conn.execute("SELECT id FROM artists WHERE name = ?",
                                                   (new_artist,)).fetchone()
                            if art_row:
                                conn.execute("UPDATE albums SET artist_id = ? WHERE id = ?",
                                             (art_row['id'], row['album_id']))
                                conn.execute("UPDATE songs SET artist = ? WHERE album_id = ?",
                                             (new_artist, row['album_id']))

                    elif asset_type == 'artist_info' and row and row.get('artist_id'):
                        if new_artist:
                            conn.execute("UPDATE artists SET name = ? WHERE id = ?",
                                         (new_artist, row['artist_id']))
                            conn.execute("UPDATE songs SET artist = ? WHERE artist_id = ?",
                                         (new_artist, row['artist_id']))
                        if new_title:
                            conn.execute("UPDATE songs_master SET title = ? WHERE id = ?",
                                         (new_title, target_id))

                    else:
                        # [FIX] songs_master UNIQUE(artist_id, title) 안전 업데이트 + 중복 시 병합
                        cur_sm = conn.execute(
                            "SELECT artist_id, title FROM songs_master WHERE id = ?", (target_id,)
                        ).fetchone()
                        final_title = new_title if new_title else (cur_sm["title"] if cur_sm else "")
                        final_artist_id = cur_sm["artist_id"] if cur_sm else None

                        if new_artist:
                            conn.execute("INSERT OR IGNORE INTO artists (name) VALUES (?)", (new_artist,))
                            art_row = conn.execute("SELECT id FROM artists WHERE name = ?",
                                                   (new_artist,)).fetchone()
                            if art_row:
                                final_artist_id = art_row["id"]

                        # 목표 조합이 이미 다른 행으로 존재하는지 확인
                        existing_sm = conn.execute(
                            "SELECT id FROM songs_master WHERE artist_id = ? AND title = ? AND id != ?",
                            (final_artist_id, final_title, target_id)
                        ).fetchone()

                        if existing_sm:
                            # [MERGE] 동일 조합 이미 존재 → 전체 병합
                            target_id = db_mgr.merge_songs_master(
                                conn, old_id=target_id, new_id=existing_sm["id"])
                        else:
                            # [SAFE UPDATE] artist_id + title 한 번에 업데이트
                            conn.execute(
                                "UPDATE songs_master SET artist_id = ?, title = ? WHERE id = ?",
                                (final_artist_id, final_title, target_id)
                            )

                        if new_artist or new_title:
                            conn.execute(
                                "UPDATE songs SET artist = ?, title = ? WHERE file_path = ?",
                                (new_artist if new_artist else (row or {}).get("artist") or "",
                                 new_title  if new_title  else (row or {}).get("title")  or "",
                                 path)
                            )
                    conn.commit()
                    # [SYNC v2.2] 아티스트/앨범/곡제목 직접 변경 시 meta 싱크 push
                    try:
                        _final_row = db_mgr.get_song_metadata(path)
                        if _final_row:
                            _sync_mod.pusher.push(_sync_mod.build_meta_payload(
                                _final_row.get('artist', ''),
                                _final_row.get('title', ''),
                                _final_row.get('album', 'Unknown'),
                                _final_row.get('original_lang', '')))
                    except Exception:
                        pass
            except Exception as meta_err:
                import traceback
                print(f"[save_edit_data] 메타 업데이트 에러: {meta_err}", flush=True)
                traceback.print_exc()
                return jsonify({"success": False, "error": f"메타 업데이트 실패: {meta_err}"}), 500

        # [V70.0] 자산 타입에 맞춰 저장 (병합 후 최신 row 재조회)
        row = db_mgr.get_song_metadata(path)
        real_target = path
        real_entity = "song"

        if asset_type == "album_info":
            if row and row.get("album_id"):
                real_target = row["album_id"]
                real_entity = "album"
        elif asset_type == "artist_info":
            if row and row.get("artist_id"):
                real_target = row["artist_id"]
                real_entity = "artist"
        elif asset_type in ("lyrics", "insight"):
            real_entity = "song"

        ok = db_mgr.save_entity_asset(real_target, real_entity, asset_type, lang, content,
                                       "UserEdit", overwrite=True)
        if not ok:
            print(f"[save_edit_data] save_entity_asset 실패: path={path}, type={asset_type}",
                  flush=True)
            return jsonify({"success": False, "error": "DB 저장 실패. 서버 로그를 확인하세요."}), 500

        # [FIX] 메타 수정 시 플레이리스트 실시간 갱신을 위해 SSE 브로드캐스트 및 네트워크 동기화 추가
        if new_artist or new_title:
            row = db_mgr.get_song_metadata(path)
            updated_artist = (row.get("artist") or new_artist or "").strip() if row else new_artist
            updated_title  = (row.get("title")  or new_title  or "").strip() if row else new_title
            if updated_artist and updated_title:
                display_name = f"{updated_artist} - {updated_title}"
                broadcast_meta_update(path, display_name)
                # Network sync trigger
                try:
                    _sync_mod.pusher.push(_sync_mod.build_meta_payload(
                        updated_artist, updated_title, (row.get("album") if row else "Unknown"), ""
                    ))
                except Exception as e:
                    print(f"[SYNC ERROR] Metadata edit sync failed: {e}", flush=True)

                return jsonify({"success": True, "updated_name": display_name,
                                "url_path": urllib.parse.quote(path)})

        return jsonify({"success": True})

    except Exception as e:
        import traceback
        print(f"[save_edit_data] 예외: {e}", flush=True)
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/delete_lrc', methods=['POST'])
def delete_lrc():
    # [V67.0] 가사 데이터 완전 삭제 기능
    data = request.json
    path = os.path.normpath(urllib.parse.unquote(data.get('path', '')))
    lang = data.get('lang', '')
    
    row = db_mgr.get_song_metadata(path)
    if row:
        master_id = row['song_master_id']
        try:
            with db_mgr.get_conn() as conn:
                print(f"[DELETE] Deleting lyrics for master_id {master_id}, lang='{lang}'")
                conn.execute("DELETE FROM song_assets WHERE song_master_id = ? AND asset_type = 'lyrics' AND lang = ?", (master_id, lang))
                conn.commit()
                db_mgr.log_action("DELETE", "song", master_id, "lyrics", lang, old_content="USER_DELETE")
                # [SYNC v2.2] 가사 삭제 시 상대방에도 삭제 신호 (빈 content로 덮어쓰기)
                try:
                    _del_row = db_mgr.get_song_metadata(path)
                    if _del_row:
                        import datetime as _dt
                        _payload = _sync_mod.build_asset_payload(
                            conn, 'song', master_id, 'lyrics', lang, None, '', 
                            _dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                        if _payload:
                            _sync_mod.pusher.push(_payload)
                except Exception:
                    pass
        except Exception as e:
            print(f"[DELETE ERROR] {e}")
            return jsonify({"success": False})
            
    return jsonify({"success": True})

@app.route('/adjust_sync', methods=['POST'])
def adjust_sync():
    # [V68.0] 가사 싱크 일괄 조정
    data = request.json
    path = os.path.normpath(urllib.parse.unquote(data.get('path', '')))
    lang = data.get('lang', '')
    offset = float(data.get('offset', 0))
    
    if offset == 0: return jsonify({"success": True})

    asset = db_mgr.get_asset(path, 'lyrics', lang)
    if not asset: return jsonify({"success": False, "msg": "No lyrics found"})
    
    raw_lrc = asset['raw']
    
    def replacer(match):
        # [mm:ss.xx] 패턴 처리
        m_str = match.group(1); s_str = match.group(2)
        ms_val = 0
        if match.group(3): ms_val = int(match.group(3)) # :xx
        elif match.group(4): ms_val = int(match.group(4)[1:]) # .xx
        
        total = int(m_str)*60 + int(s_str) + (ms_val/100.0)
        new_total = total + offset
        if new_total < 0: new_total = 0
        
        nm = int(new_total // 60)
        ns = int(new_total % 60)
        nms = int(round((new_total - int(new_total)) * 100))
        return f"[{nm:02d}:{ns:02d}.{nms:02d}]"

    # 타임스탬프 패턴 찾기
    pattern = re.compile(r"\[(\d+):(\d+)(?::(\d+))?([.:]\d+)?\]")
    new_lrc = pattern.sub(replacer, raw_lrc)
    
    db_mgr.save_entity_asset(path, 'song', 'lyrics', lang, new_lrc, f"Sync Adjusted ({offset:+.2f}s)", overwrite=True)
    return jsonify({"success": True})

# ─────────────────────────────────────────────────────────────────
# [채점하기] /launch-scorer  — recording_logic.js 에서 직접 호출
# ─────────────────────────────────────────────────────────────────
@app.route('/launch-scorer', methods=['POST'])
def launch_scorer():
    try:
        file = request.files.get('file')
        if not file:
            return jsonify({'error': '파일 없음'}), 400

        # 임시 폴더에 녹음 파일 저장
        temp_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "temp_convert"
        )
        os.makedirs(temp_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        wav_path = os.path.join(temp_dir, f"score_{timestamp}.wav")
        file.save(wav_path)

        # scorer_v9.py 경로 (mobile.py 와 같은 routes 폴더)
        scorer_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "scorer_v9.py"
        )
        if not os.path.exists(scorer_path):
            return jsonify({'error': f'scorer_v9.py 를 찾을 수 없습니다: {scorer_path}'}), 500

        # Windows: 새 콘솔 창으로 채점기 실행
        creation_flags = 0
        if sys.platform == 'win32':
            creation_flags = subprocess.CREATE_NEW_CONSOLE

        proc = subprocess.Popen(
            [sys.executable, scorer_path, wav_path],
            creationflags=creation_flags
        )
        return jsonify({'ok': True, 'pid': proc.pid})

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/user_guide_chat', methods=['POST'])
def chat():
    data = request.json; path = os.path.normpath(urllib.parse.unquote(data.get('path', '')))
    lang, asset_type, prompt = data.get('lang', ''), data.get('type', 'insight'), data.get('prompt', '')
    
    # [V52.7] Robust metadata handling for chat
    row = db_mgr.get_song_metadata(path)
    if not row:
        art, tit = parse_song_filename(os.path.basename(path))
        alb = "Unknown"
        if TinyTag:
            try: t = TinyTag.get(path); art, tit, alb = t.artist or art, t.title or tit, t.album or alb
            except: pass
        db_mgr.save_song_metadata(path, art, tit, alb)
        row = db_mgr.get_song_metadata(path)

    if HAS_AI and client:
        current_history = db_mgr.get_asset(path, asset_type, lang)
        
        # [V62.0] 의도 분석 단계 메시지 강화
        print(f"[CHAT] 유저 요청 의도 분석 중: {prompt[:30]}...")
        
        # [V55.2] Ultra-Precise Prompt Analysis: Identify Action and Target ID
        analysis_prompt = f"The user says: '{prompt}'. \n"
        analysis_prompt += "History Context:\n" + (current_history['ai_context'] if current_history else "Empty") + "\n\n"
        analysis_prompt += "Identify the required action and target ID from the history:\n"
        analysis_prompt += "1. [IDENTITY]: Correcting Artist/Title.\n"
        analysis_prompt += "2. [REPLACE_ID: XX]: Completely delete ID XX and generate new content for that part.\n"
        analysis_prompt += "3. [UPDATE_ID: XX]: The user is correcting a PART of ID XX. I should rewrite ID XX entirely with the correction.\n"
        analysis_prompt += "4. [REPLACE_ALL]: Clear everything and start fresh.\n"
        analysis_prompt += "5. [APPEND_TO: XX]: Keep the history but focus/expand on a specific ID's answer.\n"
        analysis_prompt += "6. [GENERAL_APPEND]: Just a normal follow-up question.\n"
        analysis_prompt += "Return Format: ACTION | Target ID | Official Artist (if identity) | Official Title (if identity) | ISO Lang. Output ONLY this line."
        
        analysis_res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=analysis_prompt)
        analysis_text = analysis_res.text.strip()
        
        action = "APPEND"
        target_id = None
        if "[IDENTITY]" in analysis_text: action = "IDENTITY"
        elif "[REPLACE_ID:" in analysis_text:
            action = "REPLACE_ID"
            try: target_id = analysis_text.split('[REPLACE_ID:')[1].split(']')[0].strip()
            except: pass
        elif "[UPDATE_ID:" in analysis_text:
            action = "UPDATE_ID"
            try: target_id = analysis_text.split('[UPDATE_ID:')[1].split(']')[0].strip()
            except: pass
        elif "[REPLACE_ALL]" in analysis_text: action = "REPLACE_ALL"
        elif "[APPEND_TO:" in analysis_text:
            action = "APPEND_TO"
            try: target_id = analysis_text.split('[APPEND_TO:')[1].split(']')[0].strip()
            except: pass
        
        overwrite_mode = False
        is_update_operation = False
        if action == "IDENTITY":
            try:
                parts = analysis_text.replace("[IDENTITY]", "").strip().split('|')
                new_art = parts[0].strip(); new_tit = parts[1].strip(); new_lang = parts[2].strip().lower() if len(parts) > 2 else 'en'
                db_mgr.save_song_metadata(path, new_art, new_tit, "Unknown", force_re_normalize=True)
                with db_mgr.get_conn() as conn:
                    conn.execute("UPDATE songs_master SET original_lang = ?, is_standardized = 1 WHERE id = (SELECT song_master_id FROM songs WHERE file_path = ?)", (new_lang, path))
                    conn.commit()
                # [SYNC v2.2] IDENTITY 변경 시 meta 싱크 push
                try:
                    _sync_mod.pusher.push(_sync_mod.build_meta_payload(new_art, new_tit, "Unknown", new_lang))
                except Exception:
                    pass
                prompt += f" (Note: Identity fixed to '{new_art} - {new_tit}')"
                overwrite_mode = True # New identity needs fresh content
            except: pass
        elif action == "REPLACE_ID" and target_id is not None:
            with db_mgr.get_conn() as conn:
                table = asset_type.replace('info','assets')
                if str(target_id) == "0":
                    id_col = "song_master_id" if asset_type in ('lyrics','insight') else ("album_id" if asset_type=='album_info' else "artist_id")
                    target_entity_id = path if asset_type in ('lyrics','insight') else (row['album_id'] if asset_type=='album_info' else row['artist_id'])
                    if asset_type in ('lyrics','insight'):
                        conn.execute(f"DELETE FROM {table} WHERE song_master_id = (SELECT song_master_id FROM songs WHERE file_path = ?) AND user_prompt IS NULL AND lang = ?", (path, lang))
                    else:
                        conn.execute(f"DELETE FROM {table} WHERE {id_col} = ? AND user_prompt IS NULL AND lang = ?", (target_entity_id, lang))
                    overwrite_mode = True # New content will become the new ID 0
                else:
                    conn.execute(f"DELETE FROM {table} WHERE id = ?", (target_id,))
                conn.commit()
            prompt += f" (Note: Content ID {target_id} has been replaced/redone)"
        elif action == "UPDATE_ID" and target_id is not None:
            is_update_operation = True
            prompt += f" (Note: I am updating the content of ID {target_id} with the following correction: {prompt})"
        elif action == "REPLACE_ALL":
            overwrite_mode = True

        # Re-fetch history if modified
        if action in ("IDENTITY", "REPLACE_ID", "REPLACE_ALL"):
            current_history = db_mgr.get_asset(path, asset_type, lang)

        # [V53.2] Context for AI
        type_label = "SONG INSIGHT"
        if asset_type == 'album_info': type_label = "ALBUM INFO"
        elif asset_type == 'artist_info': type_label = "ARTIST INFO"
        
        history_context = f"--- PREVIOUS HISTORY (referenced by IDs) ---\n{current_history['ai_context'] if current_history else 'None'}\n--- END ---\n\n"
        if is_update_operation:
            ai_instruction = f"YOU ARE A MUSIC ASSISTANT. TASK: REWRITE ID {target_id} with corrections.\n[CONTEXT]\n- Artist: '{row['artist']}', Title: '{row['title']}'\n{history_context}\nUSER'S CORRECTION: {prompt}\nCRITICAL: Output the NEW, FULL content for ID {target_id} only. (Answer in {LANG_MAP.get(lang, lang) or 'Korean'})"
        else:
            ai_instruction = f"YOU ARE A MUSIC ASSISTANT. FOCUS: {type_label}\n[CONTEXT]\n- Artist: '{row['artist']}', Title: '{row['title']}'\n{history_context}\nUSER'S REQUEST: {prompt}\n(Answer in {LANG_MAP.get(lang, lang) or 'Korean'})"
        
        res = client.models.generate_content(model=SELECTED_MODEL_NAME, contents=ai_instruction)
        res_text = res.text.replace("--- [AI 응답]:", "").strip()
        
        # Save results
        if is_update_operation and target_id is not None:
            # [V55.2] Update existing row directly
            with db_mgr.get_conn() as conn:
                table = asset_type.replace('info','assets')
                if str(target_id) == "0":
                    id_col = "song_master_id" if asset_type in ('lyrics','insight') else ("album_id" if asset_type=='album_info' else "artist_id")
                    target_entity_id = path if asset_type in ('lyrics','insight') else (row['album_id'] if asset_type=='album_info' else row['artist_id'])
                    if asset_type in ('lyrics','insight'):
                        conn.execute(f"UPDATE {table} SET content = ? WHERE song_master_id = (SELECT song_master_id FROM songs WHERE file_path = ?) AND user_prompt IS NULL AND lang = ?", (res_text, path, lang))
                    else:
                        conn.execute(f"UPDATE {table} SET content = ? WHERE {id_col} = ? AND user_prompt IS NULL AND lang = ?", (res_text, target_entity_id, lang))
                else:
                    conn.execute(f"UPDATE {table} SET content = ? WHERE id = ?", (res_text, target_id))
                conn.commit()
                # [SYNC v2.1 BUGFIX] 직접 SQL UPDATE 경로는 save_entity_asset()을 우회하므로
                # push가 자동으로 발생하지 않음. 여기서 명시적으로 트리거.
                try:
                    import datetime as _dt
                    entity_type_for_sync = 'song' if asset_type in ('lyrics', 'insight') else ('album' if asset_type == 'album_info' else 'artist')
                    sync_entity_id = row.get('song_master_id') if entity_type_for_sync == 'song' else (row.get('album_id') if entity_type_for_sync == 'album' else row.get('artist_id'))
                    if sync_entity_id:
                        now_str = _dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                        _payload = _sync_mod.build_asset_payload(
                            conn, entity_type_for_sync, sync_entity_id,
                            asset_type, lang, prompt, res_text, now_str)
                        if _payload:
                            _sync_mod.pusher.push(_payload)
                except Exception:
                    pass
        else:
            db_mgr.save_entity_asset(path if (asset_type in ('lyrics','insight')) else (row['album_id'] if asset_type=='album_info' else row['artist_id']), 
                                     'song' if (asset_type in ('lyrics','insight')) else ('album' if asset_type=='album_info' else 'artist'), 
                                     asset_type, lang, res_text, prompt, overwrite=overwrite_mode)
        
        # [V63.0] 안전한 결과 반환: 조회가 실패하거나 잘못된 타입 요청 시 방어 로직 추가
        asset_data = db_mgr.get_asset(path, asset_type, lang)
        if asset_data:
            return jsonify({"result": asset_data['full']})
        else:
            return jsonify({"result": "⚠️ 요청하신 정보를 업데이트했으나, 결과를 불러오는 데 실패했습니다. 잠시 후 새로고침해 주세요."})
    return jsonify({"result": "AI Offline"})

def diagnose_db_schema():
    print("\n[DB DIAGNOSIS] Checking Schema...")
    try:
        with db_mgr.get_conn() as conn:
            # 1. Tables
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            print(f"Tables: {[t[0] for t in tables]}")
            
            # 2. song_assets Columns
            if any(t[0] == 'song_assets' for t in tables):
                cols = conn.execute("PRAGMA table_info(song_assets)").fetchall()
                print(f"Columns in 'song_assets': {[c[1] for c in cols]}")
                
                # 3. Data Sample
                count = conn.execute("SELECT count(*) FROM song_assets").fetchone()[0]
                print(f"Rows in 'song_assets': {count}")
                if count > 0:
                    sample = conn.execute("SELECT * FROM song_assets LIMIT 1").fetchone()
                    print(f"Sample Data: {dict(sample)}")
            else:
                print("!! 'song_assets' table NOT FOUND")
                
            # 4. songs_master Columns
            if any(t[0] == 'songs_master' for t in tables):
                cols = conn.execute("PRAGMA table_info(songs_master)").fetchall()
                print(f"Columns in 'songs_master': {[c[1] for c in cols]}")
    except Exception as e:
        print(f"[DIAGNOSIS ERROR] {e}")
    print("[DB DIAGNOSIS] Done.\n")

if __name__ == '__main__':
    # [V2.0] 백업은 jukebox_server.py 에서 통합 관리됨
    
    host = socket.gethostbyname(socket.gethostname())
    print(f"\nJUKEBOX V52.1 SMART REFRESH: http://{host}:5000\n")
    # app.run(host='0.0.0.0', port=5000, debug=True, threaded=True) # Handled by server.py


