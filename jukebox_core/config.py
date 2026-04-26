import os
import logging
import threading

# .env 로드 (프로젝트 루트의 .env 사용)
_env_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_env_path = os.path.join(_env_root, ".env")

try:
    from dotenv import load_dotenv
    load_dotenv(_env_path)
except ImportError:
    pass

# dotenv 미설치 또는 .env 미적용 시 수동 파싱 (ACRCloud 등 환경변수 확보)
def _load_env_manual(path):
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass

_load_env_manual(_env_path)

# Base Paths
BASE_DIR = _env_root
# [V214 Fix] DB 경로를 루트로 통일
DB_PATH = os.path.join(BASE_DIR, "jukebox_master_new.db")

# Google Gemini API Key (load from .env: GEMINI_API_KEY or GOOGLE_API_KEY)
GOOGLE_API_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()

# ACRCloud Music Recognition (.env: ACR_HOST, ACR_ACCESS_KEY, ACR_ACCESS_SECRET 또는 ACRCLOUD_*)
ACRCLOUD_HOST = (os.environ.get("ACR_HOST") or os.environ.get("ACRCLOUD_HOST") or "").strip()
ACRCLOUD_ACCESS_KEY = (os.environ.get("ACR_ACCESS_KEY") or os.environ.get("ACRCLOUD_ACCESS_KEY") or "").strip()
ACRCLOUD_ACCESS_SECRET = (os.environ.get("ACR_ACCESS_SECRET") or os.environ.get("ACRCLOUD_ACCESS_SECRET") or "").strip()

# Supported Music Extensions
MUSIC_EXTS = {".mp3", ".flac", ".wav", ".wma", ".m4a", ".aac", ".ogg", ".ape", ".alac", ".aiff", ".dsd", ".dff", ".mp2", ".m4p", ".mpc", ".tta", ".wv"}

# Language Map
LANG_MAP = {
    "ko": "Korean", "en": "English", "ja": "Japanese", "zh": "Chinese",
    "fr": "French", "de": "German", "it": "Italian", "es": "Spanish",
    "pt": "Portuguese"
}

# Revision Management Config
ENABLE_ACTION_LOGGING = True  # 변경/삭제 내역 기록 여부

# -------------------------------------------------------------------------
# [V95.7] AI Configuration (Centralized)
# -------------------------------------------------------------------------
HAS_AI = False
SELECTED_MODEL_NAME = ""
MODEL_PRO = ""
MODEL_FLASH = ""
client = None # Google GenAI client instance

# [V95.7] Shared state for AI background jobs
ai_lrc_jobs = {}
ai_lrc_lock = threading.Lock()

def init_ai():
    """Initializes the Google Generative AI client and models."""
    global HAS_AI, SELECTED_MODEL_NAME, MODEL_PRO, MODEL_FLASH, client
    
    logging.info("AI CONFIG: Attempting to initialize Google Generative AI...")
    print("[AI CONFIG] Attempting to initialize Google Generative AI...", flush=True)
    
    try:
        from google import genai
        
        # Ensure API key is set
        if not GOOGLE_API_KEY:
            logging.error("AI CONFIG ERROR: GOOGLE_API_KEY is not set.")
            print("[AI CONFIG ERROR] GOOGLE_API_KEY is not set.", flush=True)
            HAS_AI = False
            return

        client = genai.Client(api_key=GOOGLE_API_KEY)
        
        models = list(client.models.list())
        valid_model_names = [m.name for m in models]
        
        # [V57.2] 모델 분리: 정밀 작업(Pro) vs 일반 작업(Flash)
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
        
        # Fallback if specific models not found
        if not MODEL_FLASH: 
            logging.warning("AI CONFIG: No Flash model found. Falling back to Pro if available.")
            MODEL_FLASH = MODEL_PRO
        if not MODEL_PRO: 
            logging.warning("AI CONFIG: No Pro model found. Falling back to Flash if available.")
            MODEL_PRO = MODEL_FLASH
        
        SELECTED_MODEL_NAME = MODEL_FLASH # Default to Flash for general tasks
        
        if SELECTED_MODEL_NAME:
            HAS_AI = True
            logging.info(f"AI CONFIG: Successfully initialized. Selected Model: {SELECTED_MODEL_NAME}, Pro: {MODEL_PRO}, Flash: {MODEL_FLASH}")
            print(f"[AI CONFIG] Successfully initialized. Selected Model: {SELECTED_MODEL_NAME}", flush=True)
        else:
            logging.warning("AI CONFIG: No valid AI model could be selected. HAS_AI remains False.")
            print("[AI CONFIG WARNING] No valid AI model could be selected. AI features will be disabled.", flush=True)

    except Exception as e:
        logging.error(f"AI CONFIG ERROR: AI initialization failed: {e}", exc_info=True)
        print(f"[AI CONFIG ERROR] AI initialization failed: {e}", flush=True)
    finally:
        logging.info(f"AI CONFIG: Final HAS_AI status after init_ai(): {HAS_AI}")
        print(f"[AI CONFIG] Final HAS_AI status: {HAS_AI}", flush=True)
