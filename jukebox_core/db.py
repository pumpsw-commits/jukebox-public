import sqlite3
import os
import datetime
import time
import re # Added for regex operations
from .config import DB_PATH, ENABLE_ACTION_LOGGING

class DatabaseManager:
    def __init__(self, db_path=None):
        self.db_path = db_path if db_path else DB_PATH
        self.init_db()
        self.check_and_update_schema()

    def get_conn(self):
        # Timeout을 60초로 늘려 락 대기 시간 확보
        conn = sqlite3.connect(self.db_path, timeout=60.0)
        # WAL 모드 활성화 (동시성 성능 향상)
        try: conn.execute("PRAGMA journal_mode=WAL;") 
        except: pass
        conn.row_factory = sqlite3.Row
        return conn
        
    def safe_execute(self, query, params=(), max_retries=5):
        """[V80.8] DB 락 방지를 위한 안전한 실행 래퍼"""
        for i in range(max_retries):
            try:
                with self.get_conn() as conn:
                    conn.execute(query, params)
                    conn.commit()
                return True
            except sqlite3.OperationalError as e:
                if 'locked' in str(e):
                    time.sleep(0.2 * (i + 1))
                else:
                    print(f"[DB Error] {e}")
                    return False
            except Exception as e:
                print(f"[DB Error] {e}")
                return False
        return False

    def init_db(self):
        with self.get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS songs (
                    file_path TEXT PRIMARY KEY,
                    master_id INTEGER,
                    song_master_id INTEGER,
                    std_name TEXT,
                    title TEXT,
                    artist TEXT,
                    album TEXT,
                    album_id INTEGER,
                    artist_id INTEGER,
                    last_updated DATETIME
                )
            """)
            # song_master_id는 songs_master 테이블 참조
            
            conn.execute("""
                CREATE TABLE IF NOT EXISTS songs_master (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
                    artist_id INTEGER,
                    album_id INTEGER,
                    std_name TEXT,
                    original_lang TEXT,
                    is_standardized INTEGER DEFAULT 0,
                    updated_at DATETIME DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(title, artist_id)
                )
            """)
            
            # 통합된 자산 테이블 (가사, 해설, 앨범정보 등)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS song_assets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    song_master_id INTEGER, 
                    album_id INTEGER,
                    artist_id INTEGER,
                    asset_type TEXT, 
                    lang TEXT,
                    content TEXT,
                    created_at DATETIME,
                    user_prompt TEXT,
                    UNIQUE(song_master_id, asset_type, lang),
                    UNIQUE(album_id, asset_type, lang),
                    UNIQUE(artist_id, asset_type, lang)
                )
            """)
            
            # 테이블 스키마 검사 후 album_id, artist_id 추가 (기존 DB 하위 호환)
            cur = conn.execute("PRAGMA table_info(song_assets)")
            sa_cols = [r['name'] for r in cur.fetchall()]
            if 'album_id' not in sa_cols:
                try: conn.execute("ALTER TABLE song_assets ADD COLUMN album_id INTEGER")
                except Exception as e: print(f"[Schema Warning] song_assets album_id add failed: {e}")
            if 'artist_id' not in sa_cols:
                try: conn.execute("ALTER TABLE song_assets ADD COLUMN artist_id INTEGER")
                except Exception as e: print(f"[Schema Warning] song_assets artist_id add failed: {e}")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS artists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE,
                    info TEXT,
                    updated_at DATETIME DEFAULT (datetime('now', 'localtime'))
                )
            """)
            
            conn.execute("""
                CREATE TABLE IF NOT EXISTS albums (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
                    artist_id INTEGER,
                    info TEXT,
                    updated_at DATETIME DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(title, artist_id)
                )
            """)
            
            # 코드 수정 로그 테이블
            conn.execute("""
                CREATE TABLE IF NOT EXISTS code_edits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filepath TEXT,
                    edit_time DATETIME,
                    start_line INTEGER,
                    end_line INTEGER,
                    old_code TEXT,
                    new_code TEXT,
                    user_request TEXT
                )
            """)
            
            # 액션 로그 테이블
            conn.execute("""
                CREATE TABLE IF NOT EXISTS action_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT,
                    target_table TEXT,
                    target_id INTEGER,
                    details TEXT,
                    timestamp DATETIME
                )
            """)

            # 삭제 추적 테이블 (싱크 시 DELETE 전파용)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS deleted_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT,
                    identifier TEXT,
                    title TEXT,
                    artist_name TEXT,
                    album_title TEXT,
                    std_name TEXT,
                    file_path TEXT,
                    asset_type TEXT,
                    lang TEXT,
                    content_preview TEXT,
                    deleted_by TEXT,
                    deleted_at DATETIME DEFAULT (datetime('now', 'localtime'))
                )
            """)
            
            # 동기화 대기열 큐 (오프라인 상태일 때 대기, 연결 시 전송)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sync_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload TEXT,
                    created_at DATETIME DEFAULT (datetime('now', 'localtime')),
                    attempts INTEGER DEFAULT 0,
                    last_attempt DATETIME,
                    status TEXT DEFAULT 'pending'
                )
            """)
            conn.commit()

    def check_and_update_schema(self):
        try:
            with self.get_conn() as conn:
                # songs 테이블에 artist_id, album_id 추가 확인
                cur = conn.execute("PRAGMA table_info(songs)")
                cols = [r['name'] for r in cur.fetchall()]
                if 'artist_id' not in cols: conn.execute("ALTER TABLE songs ADD COLUMN artist_id INTEGER")
                if 'album_id' not in cols: conn.execute("ALTER TABLE songs ADD COLUMN album_id INTEGER")
                if 'song_master_id' not in cols: conn.execute("ALTER TABLE songs ADD COLUMN song_master_id INTEGER")

                # artists, albums, songs_master에 컬럼 추가 (기존 DB 대응)
                for table in ('artists', 'albums', 'songs_master'):
                    try:
                        cur = conn.execute(f"PRAGMA table_info({table})")
                        cols = [r['name'] for r in cur.fetchall()]
                        if 'updated_at' not in cols:
                            conn.execute(f"ALTER TABLE {table} ADD COLUMN updated_at DATETIME")
                            conn.execute(f"UPDATE {table} SET updated_at = datetime('now', 'localtime')")
                    except Exception as e: print(f"Schema update failed for {table}: {e}")
                
                # song_assets 테이블에 album_id, artist_id 추가 확인
                try:
                    cur = conn.execute("PRAGMA table_info(song_assets)")
                    cols = [r['name'] for r in cur.fetchall()]
                    if 'album_id' not in cols:
                        conn.execute("ALTER TABLE song_assets ADD COLUMN album_id INTEGER")
                    if 'artist_id' not in cols:
                        conn.execute("ALTER TABLE song_assets ADD COLUMN artist_id INTEGER")
                except Exception as e: print(f"[Schema Warning] song_assets column update failed: {e}")
                
                try:
                    cur = conn.execute("PRAGMA table_info(songs_master)")
                    cols = [r['name'] for r in cur.fetchall()]
                    if 'album_id' not in cols:
                        conn.execute("ALTER TABLE songs_master ADD COLUMN album_id INTEGER")
                except Exception as e: print(f"Schema update failed for songs_master album_id: {e}")

                # deleted_records 테이블 생성 및 컬럼 확장 (기존 DB 대응)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS deleted_records (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        entity_type TEXT,
                        identifier TEXT,
                        title TEXT,
                        artist_name TEXT,
                        album_title TEXT,
                        std_name TEXT,
                        file_path TEXT,
                        asset_type TEXT,
                        lang TEXT,
                        content_preview TEXT,
                        deleted_by TEXT,
                        deleted_at DATETIME DEFAULT (datetime('now', 'localtime'))
                    )
                """)
                # 기존 DB에 컬럼이 없으면 추가
                cur = conn.execute("PRAGMA table_info(deleted_records)")
                dr_cols = [r['name'] for r in cur.fetchall()]
                for col, coltype in [
                    ('title',           'TEXT'),
                    ('artist_name',     'TEXT'),
                    ('album_title',     'TEXT'),
                    ('std_name',        'TEXT'),
                    ('file_path',       'TEXT'),
                    ('content_preview', 'TEXT'),
                    ('deleted_by',      'TEXT'),
                ]:
                    if col not in dr_cols:
                        try: conn.execute(f"ALTER TABLE deleted_records ADD COLUMN {col} {coltype}")
                        except Exception as e: print(f"Schema update failed for deleted_records {col}: {e}")

                # deleted_at 은 따로 추가 (DEFAULT 구문 지원 문제 회피)
                if 'deleted_at' not in dr_cols:
                    try: conn.execute(f"ALTER TABLE deleted_records ADD COLUMN deleted_at DATETIME")
                    except Exception as e: print(f"Schema update failed for deleted_records deleted_at: {e}")
                    
                sync_q_cur = conn.execute("PRAGMA table_info(sync_queue)")
                if not sync_q_cur.fetchone():
                    # 동기화 대기열 큐 (오프라인 상태일 때 대기, 연결 시 전송)
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS sync_queue (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            payload TEXT,
                            created_at DATETIME DEFAULT (datetime('now', 'localtime')),
                            attempts INTEGER DEFAULT 0,
                            last_attempt DATETIME,
                            status TEXT DEFAULT 'pending'
                        )
                    """)
                    
                # 삭제 시 deleted_records 자동 기록 트리거
                # UPDATE 시 updated_at 자동 갱신 트리거 등록
                existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}

                # 기존 단순 트리거 제거 후 상세 버전으로 교체
                # [FIX] trg_song_assets_deleted_v2도 제거 대상에 추가:
                #   song_assets에 album_id 컬럼이 없을 때 생성된 경우 OLD.album_id 오류 발생
                for old_trg in ('trg_songs_deleted', 'trg_artists_deleted', 'trg_albums_deleted',
                                'trg_songs_master_deleted', 'trg_song_assets_deleted',
                                'trg_song_assets_deleted_v2'):
                    if old_trg in existing:
                        conn.execute(f"DROP TRIGGER {old_trg}")

                # songs 삭제 → 상세 정보 저장
                if 'trg_songs_deleted_v2' not in existing:
                    conn.execute("""
                        CREATE TRIGGER trg_songs_deleted_v2
                        AFTER DELETE ON songs
                        BEGIN
                            INSERT INTO deleted_records (
                                entity_type, identifier, title, artist_name, album_title,
                                std_name, file_path, deleted_by)
                            VALUES (
                                'song',
                                OLD.std_name,
                                OLD.title,
                                OLD.artist,
                                OLD.album,
                                OLD.std_name,
                                OLD.file_path,
                                'CASCADE_OR_DIRECT'
                            );
                        END
                    """)

                # artists 삭제 → 상세 정보 저장
                if 'trg_artists_deleted_v2' not in existing:
                    conn.execute("""
                        CREATE TRIGGER trg_artists_deleted_v2
                        AFTER DELETE ON artists
                        BEGIN
                            INSERT INTO deleted_records (
                                entity_type, identifier, artist_name, deleted_by)
                            VALUES (
                                'artist',
                                OLD.name,
                                OLD.name,
                                'CASCADE_OR_DIRECT'
                            );
                        END
                    """)

                # albums 삭제 → 상세 정보 저장
                if 'trg_albums_deleted_v2' not in existing:
                    conn.execute("""
                        CREATE TRIGGER trg_albums_deleted_v2
                        AFTER DELETE ON albums
                        BEGIN
                            INSERT INTO deleted_records (
                                entity_type, identifier, title, album_title,
                                artist_name, deleted_by)
                            VALUES (
                                'album',
                                OLD.title || '||' || CAST(OLD.artist_id AS TEXT),
                                OLD.title,
                                OLD.title,
                                (SELECT name FROM artists WHERE id = OLD.artist_id),
                                'CASCADE_OR_DIRECT'
                            );
                        END
                    """)

                # songs_master 삭제 → 상세 정보 저장
                if 'trg_songs_master_deleted_v2' not in existing:
                    conn.execute("""
                        CREATE TRIGGER trg_songs_master_deleted_v2
                        AFTER DELETE ON songs_master
                        BEGIN
                            INSERT INTO deleted_records (
                                entity_type, identifier, title, artist_name,
                                std_name, deleted_by)
                            VALUES (
                                'songs_master',
                                OLD.std_name,
                                OLD.title,
                                (SELECT name FROM artists WHERE id = OLD.artist_id),
                                OLD.std_name,
                                'CASCADE_OR_DIRECT'
                            );
                        END
                    """)

                # song_assets 삭제 → 상세 정보 저장 (content 앞 200자 미리보기)
                # [FIX] v2→v3 로 변경: 기존 DB에 잘못 생성된 v2 트리거를 교체
                if 'trg_song_assets_deleted_v3' not in existing:
                    conn.execute("""
                        CREATE TRIGGER trg_song_assets_deleted_v3
                        AFTER DELETE ON song_assets
                        BEGIN
                            INSERT INTO deleted_records (
                                entity_type, identifier, title, artist_name, album_title,
                                std_name, asset_type, lang, content_preview, deleted_by)
                            VALUES (
                                CASE
                                    WHEN OLD.song_master_id IS NOT NULL THEN 'song_asset'
                                    WHEN OLD.album_id       IS NOT NULL THEN 'album_asset'
                                    ELSE 'artist_asset'
                                END,
                                CASE
                                    WHEN OLD.song_master_id IS NOT NULL THEN
                                        (SELECT std_name FROM songs_master WHERE id = OLD.song_master_id)
                                    WHEN OLD.album_id IS NOT NULL THEN
                                        (SELECT title FROM albums WHERE id = OLD.album_id)
                                    ELSE
                                        (SELECT name FROM artists WHERE id = OLD.artist_id)
                                END,
                                CASE WHEN OLD.song_master_id IS NOT NULL THEN
                                    (SELECT title FROM songs_master WHERE id = OLD.song_master_id) END,
                                CASE WHEN OLD.song_master_id IS NOT NULL THEN
                                    (SELECT name FROM artists WHERE id =
                                        (SELECT artist_id FROM songs_master WHERE id = OLD.song_master_id)) END,
                                CASE WHEN OLD.album_id IS NOT NULL THEN
                                    (SELECT title FROM albums WHERE id = OLD.album_id) END,
                                CASE WHEN OLD.song_master_id IS NOT NULL THEN
                                    (SELECT std_name FROM songs_master WHERE id = OLD.song_master_id) END,
                                OLD.asset_type,
                                OLD.lang,
                                SUBSTR(OLD.content, 1, 200),
                                'CASCADE_OR_DIRECT'
                            );
                        END
                    """)

                # 기존 잘못 생성된 트리거 정리
                conn.execute("DROP TRIGGER IF EXISTS trg_songs_updated_at")

                triggers = {
                    "artists":      ("id",        "NEW.id", "updated_at"),
                    "albums":       ("id",        "NEW.id", "updated_at"),
                    "songs_master": ("id",        "NEW.id", "updated_at"),
                    "songs":        ("file_path", "NEW.file_path", "last_updated"),
                }
                for table, (pk_col, pk_val, update_col) in triggers.items():
                    tname = f"trg_{table}_{update_col}"
                    if tname not in existing:
                        conn.execute(f"""
                            CREATE TRIGGER {tname}
                            AFTER UPDATE ON {table}
                            BEGIN
                                UPDATE {table} SET {update_col} = datetime('now', 'localtime')
                                WHERE {pk_col} = {pk_val};
                            END
                        """)

                conn.commit()
        except Exception as e:
            print(f"[Schema Error] {e}")

    # --- Metadata Management ---
    
    def save_song_metadata(self, file_path, artist, title, album, force_re_normalize=False):
        """곡 메타데이터 저장 및 Master/Artist/Album ID 연결 (통합 로직)"""
        std_name = f"{artist} - {title}" if artist != "Unknown" else os.path.basename(file_path)
        try:
            with self.get_conn() as conn:
                # 1. Artist ID
                artist_id = None
                if artist and artist != "Unknown":
                    cur = conn.execute("SELECT id FROM artists WHERE name = ?", (artist,))
                    row = cur.fetchone()
                    if row: artist_id = row['id']
                    else:
                        cur = conn.execute("INSERT OR IGNORE INTO artists (name) VALUES (?)", (artist,))
                        # IGNORE로 실패했을 수도 있으니 다시 조회
                        cur = conn.execute("SELECT id FROM artists WHERE name = ?", (artist,))
                        row = cur.fetchone()
                        if row: artist_id = row['id']

                # 2. Album ID
                album_id = None
                if album and album != "Unknown" and artist_id:
                    cur = conn.execute("SELECT id FROM albums WHERE title = ? AND artist_id = ?", (album, artist_id))
                    row = cur.fetchone()
                    if row: album_id = row['id']
                    else:
                        cur = conn.execute("INSERT OR IGNORE INTO albums (title, artist_id) VALUES (?, ?)", (album, artist_id))
                        cur = conn.execute("SELECT id FROM albums WHERE title = ? AND artist_id = ?", (album, artist_id))
                        row = cur.fetchone()
                        if row: album_id = row['id']

                # 3. Song Master ID
                master_id = None
                if artist_id:
                    cur = conn.execute("SELECT id FROM songs_master WHERE title=? AND artist_id=?", (title, artist_id))
                else:
                    cur = conn.execute("SELECT id FROM songs_master WHERE title=? AND (artist_id IS NULL OR artist_id=0)", (title,))
                
                row = cur.fetchone()
                if row:
                    master_id = row['id']
                    if force_re_normalize: # 강제 업데이트 시
                        conn.execute("UPDATE songs_master SET std_name=?, album_id=? WHERE id=?", (std_name, album_id, master_id))
                else:
                    cur = conn.execute("INSERT INTO songs_master (title, artist_id, album_id, std_name) VALUES (?, ?, ?, ?)", 
                                     (title, artist_id, album_id, std_name))
                    master_id = cur.lastrowid

                # 4. Songs Table Update
                conn.execute("""
                    INSERT OR REPLACE INTO songs (file_path, master_id, song_master_id, std_name, title, artist, album, artist_id, album_id, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (file_path, master_id, master_id, std_name, title, artist, album, artist_id, album_id, datetime.datetime.now()))
                
                conn.commit()
                # Return stats for batch processing
                return {"artists": 1 if artist_id else 0, "masters": 1, "songs": 1, "albums": 1 if album_id else 0}
        except Exception as e:
            print(f"[DB Error] save_song_metadata: {e}")
            return None

    def get_song_metadata(self, file_path):
        with self.get_conn() as conn:
            return conn.execute("SELECT * FROM songs WHERE file_path = ?", (file_path,)).fetchone()

    # --- Asset Management (Lyrics, Insight, etc.) ---

    def save_entity_asset(self, entity_id, entity_type, asset_type, lang, content, prompt=None, overwrite=False):
        """
        entity_id: file_path (for song) OR id (for album/artist)
        entity_type: 'song', 'album', 'artist'
        """
        try:
            with self.get_conn() as conn:
                target_col = "song_master_id"
                target_val = entity_id
                
                if entity_type == 'song':
                    # path가 들어오면 master_id로 변환
                    if isinstance(entity_id, str):
                        row = conn.execute("SELECT song_master_id FROM songs WHERE file_path = ?", (entity_id,)).fetchone()
                        if not row: return False
                        target_val = row['song_master_id']
                    target_col = "song_master_id"
                elif entity_type == 'album':
                    target_col = "album_id"
                elif entity_type == 'artist':
                    target_col = "artist_id"

                # Check existence
                query = f"SELECT id FROM song_assets WHERE {target_col} = ? AND asset_type = ? AND lang = ?"
                cur = conn.execute(query, (target_val, asset_type, lang))
                row = cur.fetchone()

                if row:
                    if overwrite:
                        conn.execute(f"UPDATE song_assets SET content = ?, created_at = ?, user_prompt = ? WHERE id = ?", 
                                   (content, datetime.datetime.now(), prompt, row['id']))
                else:
                    conn.execute(f"INSERT INTO song_assets ({target_col}, asset_type, lang, content, created_at, user_prompt) VALUES (?, ?, ?, ?, ?, ?)",
                               (target_val, asset_type, lang, content, datetime.datetime.now(), prompt))
                conn.commit()
                return True
        except Exception as e:
            print(f"[DB Asset Error] {e}")
            return False

    def get_asset(self, entity_id, asset_type, lang=''):
        """
        통합 자산 조회 (song_assets 테이블)
        entity_id: file_path (song) or ID (album/artist)
        """
        try:
            # Retry logic handled by caller or simple retry here
            for _ in range(3):
                try:
                    with self.get_conn() as conn:
                        target_col = "song_master_id"
                        target_val = entity_id
                        
                        # ID 식별 (경로면 Song으로 간주)
                        if isinstance(entity_id, str) and os.path.exists(entity_id):
                             # Song Metadata First
                            row = conn.execute("SELECT song_master_id, album_id, artist_id FROM songs WHERE file_path = ?", (entity_id,)).fetchone()
                            if not row: return None
                            
                            if asset_type == 'album_info':
                                target_col = "album_id"; target_val = row['album_id']
                            elif asset_type == 'artist_info':
                                target_col = "artist_id"; target_val = row['artist_id']
                            else:
                                target_col = "song_master_id"; target_val = row['song_master_id']
                        
                        if not target_val: return None

                        query = f"SELECT content, user_prompt, lang FROM song_assets WHERE {target_col} = ? AND asset_type = ? AND lang = ?"
                        row = conn.execute(query, (target_val, asset_type, lang)).fetchone()
                        
                        if row:
                            return {'raw': row['content'], 'full': row['content'], 'ai_context': row['user_prompt'] or ''}
                        return None
                except sqlite3.OperationalError:
                    time.sleep(0.1)
        except Exception: return None
        return None

    def get_any_asset_source(self, path, asset_type):
        """번역을 위한 원본 소스 찾기 (lang='' 인 것 우선, 없으면 아무거나)"""
        # 1. Try lang=''
        res = self.get_asset(path, asset_type, '')
        if res: return res['raw']
        
        # 2. Try any lang
        # (구현 생략: 보통 lang=''이 원본임)
        return None

    # --- Utils ---
    def detect_lang(self, text, path=None):
        if not text: return 'en'
        # 간단한 로직 (실제로는 langdetect 등 사용 권장)
        import re # re 모듈 임포트 추가
        if re.search('[가-힣]', text): return 'ko'
        if re.search('[ぁ-んァ-ン]', text): return 'ja'
        if re.search('[áéíóúàâêôõç]', text, re.IGNORECASE): return 'pt' # 포르투갈어 감지 추가
        return 'en'

    def get_youtube_embed_html(self, artist, title):
        # 간단한 임베드 코드 생성
        q = f"{artist} {title}"
        return f'<iframe width="100%" height="315" src="https://www.youtube.com/embed?listType=search&list={q}" frameborder="0" allowfullscreen></iframe>'

    def get_album_tracks(self, album_id):
        with self.get_conn() as conn:
            return conn.execute("SELECT title, file_path FROM songs WHERE album_id = ? ORDER BY file_path", (album_id,)).fetchall()

    def get_other_versions(self, master_id, current_path):
        with self.get_conn() as conn:
            return conn.execute("SELECT title, album, file_path FROM songs WHERE song_master_id = ? AND file_path != ?", (master_id, current_path)).fetchall()

    def log_code_edit(self, filepath, start, end, old, new, req):
        if not ENABLE_ACTION_LOGGING: return
        try:
            with self.get_conn() as conn:
                conn.execute("INSERT INTO code_edits (filepath, edit_time, start_line, end_line, old_code, new_code, user_request) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (filepath, datetime.datetime.now(), start, end, old, new, req))
                conn.commit()
        except: pass

    def log_action(self, action, table, target_id, details, lang='', old_content=''):
        if not ENABLE_ACTION_LOGGING: return
        try:
            with self.get_conn() as conn:
                conn.execute("INSERT INTO action_logs (action_type, target_table, target_id, details, timestamp) VALUES (?, ?, ?, ?, ?)",
                           (action, table, target_id, f"{details} (Lang: {lang})", datetime.datetime.now()))
                conn.commit()
        except: pass
