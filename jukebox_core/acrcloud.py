# -*- coding: utf-8 -*-
"""
ACRCloud 음원 인식 API 연동.
플레이리스트/폴더 최초 로드 시 메타가 Unknown인 곡에 대해 ACRCloud로 아티스트/곡명/앨범 보강.
"""
import os
import base64
import hmac
import hashlib
import subprocess
import tempfile
import shutil

try:
    import requests
except ImportError:
    requests = None

from . import config


def _get_ffmpeg():
    base_dir = config.BASE_DIR
    exe = os.path.join(base_dir, "ffmpeg.exe")
    if os.path.exists(exe):
        return exe
    exe = os.path.join(base_dir, "ffmpeg")
    if os.path.exists(exe):
        return exe
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


# organizer.py와 동일: ACRCloud는 160KB 샘플을 multipart로 전송
SAMPLE_SIZE_BYTES = 160 * 1024


def _sample_audio_bytes(file_path, start_seconds=0):
    """organizer.py와 동일: MP3는 파일에서 160KB 직접 읽기, 그 외는 ffmpeg로 MP3 변환 후 읽기."""
    if not os.path.exists(file_path):
        return None
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".mp3":
        try:
            with open(file_path, "rb") as f:
                if start_seconds > 0:
                    skip = min(start_seconds * 16 * 1024, os.path.getsize(file_path) - 1)
                    if skip > 0:
                        f.seek(skip)
                sample_bytes = f.read(SAMPLE_SIZE_BYTES)
            if sample_bytes and len(sample_bytes) > 1000:
                return sample_bytes
        except Exception:
            pass
        return None
    ffmpeg_exe = _get_ffmpeg()
    if not ffmpeg_exe:
        return None
    try:
        cmd = [
            ffmpeg_exe, "-y", "-err_detect", "ignore_err",
            "-i", file_path, "-t", "12",
            "-acodec", "libmp3lame", "-q:a", "2", "-f", "mp3", "-"
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=30)
        if out and len(out) > 1000:
            return out[:SAMPLE_SIZE_BYTES] if len(out) > SAMPLE_SIZE_BYTES else out
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


def acrcloud_identify(file_path):
    """
    ACRCloud Identify API로 음원 인식.
    Returns:
        (artist, title, album) 또는 인식 실패/미설정 시 None
    """
    base = os.path.basename(file_path)
    if not all([config.ACRCLOUD_HOST, config.ACRCLOUD_ACCESS_KEY, config.ACRCLOUD_ACCESS_SECRET]):
        print("[ACRCloud] 건너뜀: 설정 없음 (.env에 ACR_HOST, ACR_ACCESS_KEY, ACR_ACCESS_SECRET 필요) — %s" % base, flush=True)
        return None
    if not requests:
        print("[ACRCloud] 건너뜀: requests 모듈 없음 — %s" % base, flush=True)
        return None

    sample_bytes = _sample_audio_bytes(file_path)
    if not sample_bytes:
        sample_bytes = _sample_audio_bytes(file_path, 30)
    if not sample_bytes:
        sample_bytes = _sample_audio_bytes(file_path, 60)
    if not sample_bytes:
        print("[ACRCloud] 샘플 추출 실패 (ffmpeg 또는 파일):", base, flush=True)
        return None

    import time
    timestamp = str(int(time.time()))
    # organizer.py와 동일: string_to_sign
    string_to_sign = "\n".join([
        "POST", "/v1/identify", config.ACRCLOUD_ACCESS_KEY, "audio", "1", timestamp,
    ])
    sign = base64.b64encode(
        hmac.new(
            config.ACRCLOUD_ACCESS_SECRET.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha1
        ).digest()
    ).decode("utf-8")

    host = config.ACRCLOUD_HOST.rstrip("/").replace("https://", "").replace("http://", "")
    url = "https://{0}/v1/identify".format(host)
    # organizer.py와 동일: sample은 multipart files로 전송
    files = {"sample": ("sample.mp3", sample_bytes, "audio/mpeg")}
    form_data = {
        "access_key": config.ACRCLOUD_ACCESS_KEY,
        "sample_bytes": str(len(sample_bytes)),
        "timestamp": timestamp,
        "signature": sign,
        "data_type": "audio",
        "signature_version": "1",
    }

    try:
        r = requests.post(url, files=files, data=form_data, timeout=15)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict):
            print("[ACRCloud] 응답이 dict 아님:", base, flush=True)
            return None
        status = data.get("status") or {}
        code = status.get("code")
        msg = (status.get("msg") or "").strip()
        # code가 0이거나 "0", msg가 Success면 성공 (타입 유연하게)
        ok = (code == 0 or code == "0" or str(code) == "0") or (msg == "Success")
        if not ok:
            print("[ACRCloud] API 상태 실패:", base, "code=%r msg=%r" % (code, msg), flush=True)
            if data.get("metadata"):
                print("[ACRCloud] 응답 일부:", str(data)[:300], flush=True)
            return None
        metadata = data.get("metadata") or {}
        music_list = metadata.get("music") or []
        if not music_list:
            print("[ACRCloud] 매칭 결과 없음 (music 빈 배열):", base, flush=True)
            return None
        first = music_list[0]
        artists = (first.get("artists") or [])
        artist = (artists[0].get("name") or "").strip() if artists else ""
        title = (first.get("title") or "").strip()
        album_info = first.get("album") or {}
        album = (album_info.get("name") or "").strip() if isinstance(album_info, dict) else ""
        if not artist and not title:
            print("[ACRCloud] 매칭됐지만 artist/title 없음:", base, flush=True)
            return None
        print("[ACRCloud] OK:", base, "->", artist, "-", title, flush=True)
        return (artist or "Unknown", title or "Unknown", album or "Unknown")
    except requests.exceptions.RequestException as e:
        print("[ACRCloud] HTTP 오류:", base, str(e), flush=True)
        return None
    except Exception as e:
        print("[ACRCloud] 오류:", base, type(e).__name__, str(e), flush=True)
        return None
