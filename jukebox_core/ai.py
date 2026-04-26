from google import genai
from google.genai import types
import re
import os
from .config import GOOGLE_API_KEY, LANG_MAP

# Setup Client
# [V2.0] Upgrade to new google-genai SDK (Future-proof)
client = None
HAS_AI = False
SELECTED_MODEL_NAME = ""

try:
    client = genai.Client(api_key=GOOGLE_API_KEY)
    
    # [V57.2] 모델 자동 탐지 로직 (temp.py에서 통합)
    models = list(client.models.list())
    valid_model_names = [m.name for m in models]
    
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
    
    SELECTED_MODEL_NAME = MODEL_FLASH
    if SELECTED_MODEL_NAME:
        HAS_AI = True
        print(f"[AI INFO] Initialized. Main Model: {SELECTED_MODEL_NAME}")

except Exception as e:
    print(f"[AI SETUP ERROR] {e}")
    HAS_AI = False

MODEL_NAME = SELECTED_MODEL_NAME or "gemini-1.5-flash" 

def run_ai_listening_lrc(file_path, user_instruction=None):
    """오디오 파일을 업로드하여 LRC 가사 생성 (New SDK)"""
    try:
        print(f"[AI] Uploading: {file_path}")
        
        # [New SDK] File Upload
        with open(file_path, "rb") as f:
            uploaded_file = client.files.upload(file=f, config=dict(mime_type='audio/mp3')) # mime_type is safer to specify
        
        prompt_text = """
        Listen to this audio. 
        Transcribe the lyrics strictly in LRC format with timestamps (e.g., [00:12.50] Lyrics...).
        If instrumental, output: [00:00.00] [Instrumental]
        Do not include markdown blocks or intro text. Just the LRC data.
        """
        
        if user_instruction:
            prompt_text = f"USER EXPLICIT INSTRUCTION: {user_instruction}\nCRITICAL: FOLLOW THE USER INSTRUCTION ABOVE.\n" + prompt_text
        
        print("[AI] Generating content...")
        
        # [New SDK] Generate Content
        response = client.models.generate_content(
            model=MODEL_NAME,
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
        
        text = response.text
        
        # Cleanup markdown
        text = re.sub(r'^```[a-zA-Z]*\n', '', text)
        text = re.sub(r'\n```$', '', text)
        return text.strip()
        
    except Exception as e:
        print(f"[AI Error] {e}")
        return None

def translate_lyrics(text, target_lang, source_lang_name="Unknown", user_instruction=None):
    """가사 번역 (텍스트 -> 텍스트) (New SDK)"""
    target_lang_name = LANG_MAP.get(target_lang, target_lang)
    
    instruction_block = ""
    if user_instruction:
        instruction_block = f"USER EXPLICIT INSTRUCTION: {user_instruction}\nCRITICAL: FOLLOW THE USER INSTRUCTION ABOVE.\n"

    prompt = (
        f"{instruction_block}"
        f"YOU ARE A PROFESSIONAL TRANSLATOR. \n"
        f"SOURCE LANGUAGE: {source_lang_name}\n"
        f"TARGET LANGUAGE: {target_lang_name}\n"
        "CRITICAL: Translate every line into the TARGET language. Do NOT return the original text. "
        "KEEP [mm:ss.xx] timestamps EXACTLY.\n\n"
        f"{text}"
    )
    
    try:
        # [New SDK] Simple Text Generation
        res = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt
        )
        text = res.text.strip()
        # [V80.13] 번역 결과에서도 마크다운 블록 제거 (타임라인 파싱 오류 방지)
        text = re.sub(r'^```[a-zA-Z]*\n', '', text)
        text = re.sub(r'\n```$', '', text)
        return text.strip()
    except Exception as e:
        print(f"[AI Trans Error] {e}")
        return None
