# -*- coding: utf-8 -*-
"""Vocal Studio — 웹 브라우저용 라우트 (Flask). /scorer 에서 접근."""

import os
import io
import tempfile
import uuid
import threading
import wave
import numpy as np
import librosa
from flask import Blueprint, request, jsonify, send_file, render_template
from werkzeug.utils import secure_filename

# 웹 전용: pydub만 사용 (pyaudio/sounddevice 없음)
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError

from routes.scorer_score import analyse_score

# yt-dlp (유튜브)
try:
    import yt_dlp
    YTDLP_OK = True
except ImportError:
    YTDLP_OK = False

# 보컬 분리 (demucs) — 첫 요청 시 로딩 느릴 수 있음
def _get_separate_vocal():
    from routes.scorer_vocal import separate_vocal
    return separate_vocal

scorer_bp = Blueprint(
    "scorer_web",
    __name__,
    template_folder="../templates",
    static_folder="../static",
)

SR = 22050
# 세션별 저장: file_id -> { path, duration, times, music_pitch, music_y, ... }
_store = {}


def _to_json_float(obj):
    """numpy float32 등이 들어간 리스트/튜플을 JSON 직렬화 가능한 native float로 변환."""
    if isinstance(obj, np.ndarray):
        return [float(x) for x in obj.tolist()]
    if isinstance(obj, (list, tuple)):
        return [_to_json_float(x) if isinstance(x, (list, tuple, np.ndarray)) else (float(x) if isinstance(x, (np.floating, np.integer)) else x) for x in obj]
    if isinstance(obj, (np.floating, np.integer)):
        return float(obj)
    return obj
_TEMP_DIR = tempfile.gettempdir()
_ALLOWED = {"audio/wav", "audio/wave", "audio/x-wav", "audio/mpeg", "audio/mp3", "audio/mp4", "application/octet-stream"}


def _pitch(y, sr, fmin=60, fmax=500):
    f0, _, _ = librosa.pyin(y, fmin=fmin, fmax=fmax, sr=sr, frame_length=2048)
    return np.nan_to_num(f0).astype(np.float32)


def _load_audio_web(path):
    """웹용: 파일 로드 + 음원 피치 분석 (스테레오/모노 모두)."""
    seg = AudioSegment.from_file(path)
    if seg.frame_rate != SR:
        seg = seg.set_frame_rate(SR)
    if seg.channels >= 2:
        arr = np.array(seg.get_array_of_samples()).reshape((-1, 2)).astype(np.float32).mean(axis=1)
    else:
        arr = np.array(seg.get_array_of_samples()).astype(np.float32)
    arr = arr / 32768.0
    music_y = np.ascontiguousarray(arr, dtype=np.float32)
    f0 = _pitch(music_y, SR)
    times = librosa.times_like(f0, sr=SR)
    n = len(times)
    music_pitch = np.zeros(n, dtype=np.float32)
    music_pitch[:] = f0[:n] if len(f0) >= n else np.pad(f0, (0, n - len(f0)))
    duration = float(len(music_y) / SR)
    return {
        "duration": duration,
        "times": times.tolist(),
        "music_pitch": music_pitch.tolist(),
        "music_y_len": len(music_y),
        "sr": SR,
    }


def _path_to_music_y(path):
    """파일 경로 → float32 mono 배열 (보컬 분리용)."""
    seg = AudioSegment.from_file(path)
    if seg.frame_rate != SR:
        seg = seg.set_frame_rate(SR)
    if seg.channels >= 2:
        arr = np.array(seg.get_array_of_samples()).reshape((-1, 2)).astype(np.float32).mean(axis=1)
    else:
        arr = np.array(seg.get_array_of_samples()).astype(np.float32)
    return (arr / 32768.0).astype(np.float32)


def _download_youtube_web(url):
    """유튜브 URL → 임시 wav 경로. 실패 시 None."""
    if not YTDLP_OK:
        return None
    _here = os.path.dirname(os.path.abspath(__file__))
    out_path = os.path.join(_TEMP_DIR, f"scorer_yt_{uuid.uuid4().hex}")
    _ffmpeg = None
    for _cand in [_here, os.path.dirname(_here), os.path.join(_here, "bin"), os.path.join(os.path.dirname(_here), "bin")]:
        if os.path.exists(os.path.join(_cand, "ffmpeg.exe")):
            _ffmpeg = os.path.abspath(_cand)
            break
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_path,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
        "quiet": True,
    }
    if _ffmpeg:
        ydl_opts["ffmpeg_location"] = _ffmpeg
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        for ext in ("wav", "m4a", "webm", "mp3", "opus"):
            p = out_path + "." + ext
            if os.path.exists(p):
                return p
        return None
    except Exception as e:
        print(f"[scorer_web yt-dlp] {e}")
        return None


@scorer_bp.route("/")
def index():
    return render_template("scorer.html", yt_dlp_ok=YTDLP_OK)


@scorer_bp.route("/api/upload", methods=["POST"])
def api_upload():
    if "file" not in request.files:
        return jsonify({"error": "파일이 없습니다."}), 400
    f = request.files["file"]
    if f.filename == "":
        return jsonify({"error": "파일을 선택해주세요."}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    safe = secure_filename(f.filename) or "audio"
    if not safe.endswith(ext):
        safe = safe + ext
    tmp = os.path.join(_TEMP_DIR, f"scorer_{uuid.uuid4().hex}{ext}")
    try:
        f.save(tmp)
        data = _load_audio_web(tmp)
        file_id = uuid.uuid4().hex
        data["path"] = tmp
        data["filename"] = f.filename
        data["mic_pitch"] = [0.0] * len(data["times"])
        data["segments"] = []
        _store[file_id] = data
        return jsonify({
            "file_id": file_id,
            "duration": data["duration"],
            "times": _to_json_float(data["times"]),
            "music_pitch": _to_json_float(data["music_pitch"]),
            "mic_pitch": _to_json_float(data["mic_pitch"]),
            "filename": data["filename"],
        })
    except Exception as e:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass
        return jsonify({"error": str(e)}), 500


@scorer_bp.route("/api/youtube", methods=["POST"])
def api_youtube():
    """유튜브 URL → 다운로드 후 로드 (동기, 최대 대기 시간 길게)."""
    if not YTDLP_OK:
        return jsonify({"error": "yt-dlp가 설치되어 있지 않습니다. pip install yt-dlp"}), 503
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "URL을 입력해주세요."}), 400
    try:
        tmp = _download_youtube_web(url)
        if not tmp or not os.path.exists(tmp):
            return jsonify({"error": "다운로드에 실패했습니다. URL과 ffmpeg를 확인하세요."}), 500
        loaded = _load_audio_web(tmp)
        file_id = uuid.uuid4().hex
        loaded["path"] = tmp
        loaded["filename"] = "유튜브 음원.wav"
        loaded["mic_pitch"] = [0.0] * len(loaded["times"])
        loaded["segments"] = []
        _store[file_id] = loaded
        return jsonify({
            "file_id": file_id,
            "duration": loaded["duration"],
            "times": _to_json_float(loaded["times"]),
            "music_pitch": _to_json_float(loaded["music_pitch"]),
            "mic_pitch": _to_json_float(loaded["mic_pitch"]),
            "filename": loaded["filename"],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _run_separation(file_id):
    """백그라운드: 보컬 분리 후 _store 갱신."""
    if file_id not in _store:
        return
    data = _store[file_id]
    data["sep_status"] = "running"
    data["sep_error"] = None
    try:
        path = data.get("path")
        if not path or not os.path.exists(path):
            raise FileNotFoundError("원본 파일이 없습니다.")
        music_y = _path_to_music_y(path)
        separate_vocal = _get_separate_vocal()
        vocal_y, instr_y = separate_vocal(music_y, SR)
        if vocal_y is None:
            raise RuntimeError("보컬 분리 실패 (demucs 오류)")
        vocal_pitch = _pitch(vocal_y, SR)
        times = np.array(data["times"])
        n = len(times)
        vp = vocal_pitch[:n] if len(vocal_pitch) >= n else np.pad(vocal_pitch, (0, n - len(vocal_pitch)))
        data["music_pitch"] = np.nan_to_num(vp).tolist()
        data["sep_done"] = True
        # 반주만 재생용 wav 저장
        instr_path = os.path.join(_TEMP_DIR, f"scorer_instr_{file_id}.wav")
        pcm = (np.clip(instr_y, -1.0, 1.0) * 32767).astype(np.int16)
        seg = AudioSegment(data=pcm.tobytes(), sample_width=2, frame_rate=SR, channels=1)
        seg.export(instr_path, format="wav")
        data["path_instr"] = instr_path
        # 보컬만 재생용 wav 저장
        vocal_path = os.path.join(_TEMP_DIR, f"scorer_vocal_{file_id}.wav")
        pcm_v = (np.clip(vocal_y, -1.0, 1.0) * 32767).astype(np.int16)
        seg_v = AudioSegment(data=pcm_v.tobytes(), sample_width=2, frame_rate=SR, channels=1)
        seg_v.export(vocal_path, format="wav")
        data["path_vocal"] = vocal_path
        data["sep_status"] = "done"
    except Exception as e:
        data["sep_status"] = "failed"
        data["sep_error"] = str(e)
        data["sep_done"] = False


@scorer_bp.route("/api/separate", methods=["POST"])
def api_separate():
    """보컬 분리 시작 (비동기)."""
    data = request.get_json(silent=True) or {}
    file_id = data.get("file_id")
    if not file_id or file_id not in _store:
        return jsonify({"error": "파일을 먼저 불러오세요."}), 400
    if _store[file_id].get("sep_done"):
        return jsonify({"error": "이미 보컬 분리가 완료된 파일입니다."}), 400
    if _store[file_id].get("sep_status") == "running":
        return jsonify({"status": "running"})
    threading.Thread(target=_run_separation, args=(file_id,), daemon=True).start()
    return jsonify({"status": "running"})


@scorer_bp.route("/api/separate/status/<file_id>")
def api_separate_status(file_id):
    """보컬 분리 진행 상태 및 완료 시 갱신된 music_pitch."""
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    status = data.get("sep_status", "idle")
    out = {"status": status}
    if status == "failed":
        out["error"] = data.get("sep_error", "알 수 없는 오류")
    if status == "done":
        out["music_pitch"] = _to_json_float(data.get("music_pitch", []))
        out["sep_done"] = True
    return jsonify(out)


def _mime_for(path):
    ext = os.path.splitext(path)[1].lower()
    return {"": "audio/wav", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(ext, "application/octet-stream")


def _slice_audio(path, start_sec, end_sec):
    """구간만 잘라서 BytesIO WAV 반환."""
    seg = AudioSegment.from_file(path)
    start_ms = int(start_sec * 1000)
    end_ms = int(end_sec * 1000)
    seg = seg[start_ms:end_ms]
    buf = io.BytesIO()
    seg.export(buf, format="wav")
    buf.seek(0)
    return buf


@scorer_bp.route("/api/play/<file_id>")
def api_play(file_id):
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    mode = request.args.get("mode", "full")
    start_s = request.args.get("start", type=float)
    end_s = request.args.get("end", type=float)
    if mode == "instr" and data.get("sep_done") and data.get("path_instr") and os.path.exists(data["path_instr"]):
        path = data["path_instr"]
    elif mode == "vocal" and data.get("sep_done") and data.get("path_vocal") and os.path.exists(data["path_vocal"]):
        path = data["path_vocal"]
    else:
        path = data.get("path")
    if not path or not os.path.exists(path):
        return jsonify({"error": "파일이 만료되었습니다."}), 404
    if start_s is not None and end_s is not None and start_s < end_s:
        buf = _slice_audio(path, start_s, end_s)
        return send_file(buf, mimetype="audio/wav", as_attachment=False, download_name="segment.wav")
    return send_file(
        path,
        mimetype=_mime_for(path),
        as_attachment=False,
        download_name=os.path.basename(path),
    )


@scorer_bp.route("/api/score", methods=["POST"])
def api_score():
    """ref file_id + 녹음 blob (wav 또는 webm) → 채점 결과."""
    file_id = request.form.get("file_id")
    if not file_id or file_id not in _store:
        return jsonify({"error": "기준 음원을 먼저 불러오세요."}), 400
    ref = _store[file_id]
    times_arr = np.array(ref["times"], dtype=np.float32)
    ref_pitch = np.array(ref["music_pitch"], dtype=np.float32)
    if "recording" not in request.files:
        return jsonify({"error": "녹음 파일이 없습니다."}), 400
    rec = request.files["recording"]
    rec_format = request.form.get("format", "wav").lower()
    if rec_format == "webm" or (rec.filename and "webm" in rec.filename.lower()):
        rec_format = "webm"
    else:
        rec_format = "wav"
    try:
        buf = io.BytesIO(rec.read())
        seg = AudioSegment.from_file(buf, format=rec_format)
        if seg.frame_rate != SR:
            seg = seg.set_frame_rate(SR)
        arr = np.array(seg.get_array_of_samples())
        if seg.channels == 2:
            arr = arr.reshape((-1, 2))[:, 0]
        y = arr.astype(np.float32) / 32768.0
        mic_pitch = _pitch(y, SR)
        n = len(times_arr)
        if len(mic_pitch) != n:
            mic_pitch = np.interp(
                np.linspace(0, 1, n),
                np.linspace(0, 1, len(mic_pitch)),
                mic_pitch,
            ).astype(np.float32)
        else:
            mic_pitch = mic_pitch[:n].astype(np.float32)
        res = analyse_score(mic_pitch, ref_pitch, times_arr)
        if res is None:
            return jsonify({"error": "채점할 데이터가 부족합니다."}), 400
        return jsonify({
            "total": res["total"],
            "pitch_errors": res["pitch_errors"],
            "silence_errors": res["silence_errors"],
            "pitch_deduct": res["pitch_deduct"],
            "silence_deduct": res["silence_deduct"],
            "error_spans": _to_json_float(res["error_spans"]),
            "pitch_error_spans": _to_json_float(res.get("pitch_error_spans", [])),
            "silence_error_spans": _to_json_float(res.get("silence_error_spans", [])),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── 구간/테이크 (데스크톱 Scorer와 동일) ────────────────────────────────
import datetime


def _ensure_segments_mic(data):
    if "segments" not in data:
        data["segments"] = []
    if "mic_pitch" not in data:
        data["mic_pitch"] = [0.0] * len(data["times"])


@scorer_bp.route("/api/record", methods=["POST"])
def api_record():
    """구간 녹음 반영: file_id, start, end, recording → 세그먼트/테이크 추가, mic_pitch 갱신, 채점 반환."""
    file_id = request.form.get("file_id")
    start_s = request.form.get("start", type=float)
    end_s = request.form.get("end", type=float)
    if not file_id or file_id not in _store:
        return jsonify({"error": "파일이 서버에 없습니다. 페이지를 새로 고친 뒤 파일을 다시 불러와 주세요.", "code": "file_not_found"}), 400
    if start_s is None or end_s is None:
        return jsonify({"error": "구간(start, end)이 필요합니다."}), 400
    if "recording" not in request.files:
        return jsonify({"error": "녹음 파일이 없습니다."}), 400
    data = _store[file_id]
    _ensure_segments_mic(data)
    times_arr = np.array(data["times"], dtype=np.float32)
    ref_pitch = np.array(data["music_pitch"], dtype=np.float32)
    i0 = int(np.searchsorted(times_arr, start_s))
    i1 = int(np.searchsorted(times_arr, end_s))
    if i0 >= i1:
        return jsonify({"error": "구간이 올바르지 않습니다."}), 400
    rec = request.files["recording"]
    rec_format = "webm" if (request.form.get("format") or "").lower() == "webm" else "wav"
    try:
        buf = io.BytesIO(rec.read())
        if buf.getbuffer().nbytes < 500:
            return jsonify({"error": "녹음 데이터가 너무 짧거나 비어 있습니다. 마이크 권한과 입력 장치를 확인해 주세요."}), 400
        seg_audio = AudioSegment.from_file(buf, format=rec_format)
        if seg_audio.frame_rate != SR:
            seg_audio = seg_audio.set_frame_rate(SR)
        # 반드시 int16으로 정규화 (webm/opus 등은 sample_width가 다를 수 있음)
        seg_audio = seg_audio.set_sample_width(2)
        arr = np.array(seg_audio.get_array_of_samples(), dtype=np.int16)
        if seg_audio.channels == 2:
            # 스테레오 녹음: 두 채널 평균으로 순수 마이크만 추출 (채널0만 쓰면 음원 누적 위험)
            arr = arr.reshape((-1, 2)).astype(np.int32).mean(axis=1).astype(np.int16)
        pcm = arr  # int16 mono
        if len(pcm) < SR * 0.3:
            return jsonify({"error": "녹음이 너무 짧습니다. 마이크가 제대로 녹음되는지 확인해 주세요."}), 400
        if np.max(np.abs(pcm)) < 200:
            return jsonify({"error": "녹음이 거의 무음입니다. 상단에서 '마이크' 드롭다운으로 실제 마이크를 선택했는지, Windows 기본 입력 장치를 확인해 주세요."}), 400
        y = pcm.astype(np.float32) / 32768.0
        pitch = _pitch(y, SR)
        tlen = i1 - i0
        if len(pitch) != tlen:
            pitch = np.interp(np.linspace(0, 1, tlen), np.linspace(0, 1, len(pitch)), pitch).astype(np.float32)
        else:
            pitch = pitch[:tlen].astype(np.float32)
        ref_slice = ref_pitch[i0:i1]
        res = analyse_score(pitch, ref_slice, times_arr[i0:i1])
        score_val = res["total"] if res else None
        actual_end = start_s + len(pcm) / SR
        segments = data["segments"]
        seg = None
        for s in segments:
            if abs(s["start"] - start_s) < 0.5 and abs(s["end"] - actual_end) < 0.5:
                seg = s
                break
        if seg is None:
            seg = {"start": round(start_s, 3), "end": round(actual_end, 3), "label": "", "takes": []}
            segments.append(seg)
            segments.sort(key=lambda x: x["start"])
        take_num = len(seg["takes"]) + 1
        take_path = os.path.join(_TEMP_DIR, f"scorer_take_{file_id}_{uuid.uuid4().hex}.wav")
        # L=마이크, R=재생 모드에 따른 음원(반주/보컬/전체)으로 스테레오 저장 → 재생 시 양쪽 다 재생
        rec_mode = (request.form.get("mode") or "full").strip().lower()
        music_path = None
        if rec_mode == "instr" and data.get("sep_done") and data.get("path_instr") and os.path.exists(data["path_instr"]):
            music_path = data["path_instr"]
        elif rec_mode == "vocal" and data.get("sep_done") and data.get("path_vocal") and os.path.exists(data["path_vocal"]):
            music_path = data["path_vocal"]
        elif rec_mode == "full" and data.get("path") and os.path.exists(data.get("path") or ""):
            music_path = data["path"]
        save_stereo = (request.form.get("stereo") or "0").strip().lower() in ("1", "true", "yes")
        # inputMix: -5(마이크100%음원0%) ~ 0(5:5) ~ +5(마이크0%음원100%)
        _mix = max(-5, min(5, int(request.form.get("input_mix", 0) or 0)))
        mic_gain   = (5 - _mix) / 5.0   # -5→2.0, 0→1.0, +5→0.0
        music_gain = (5 + _mix) / 5.0   # -5→0.0, 0→1.0, +5→2.0
        if save_stereo and music_path and os.path.exists(music_path):
            try:
                n_mic = len(pcm)
                # 마이크 신호: 노멀라이즈 후 mic_gain 적용
                mic_float = pcm.astype(np.float32)
                mic_peak = np.max(np.abs(mic_float))
                if mic_peak > 0:
                    mic_float = mic_float / mic_peak * 30000.0 * mic_gain
                pcm_mic = np.clip(mic_float, -32768, 32767).astype(np.int16)
                # 음원 구간을 녹음 길이와 동일하게 잘라서 샘플 수가 맞도록 함 (작동 코드 방식)
                # 유튜브 다운로드(webm/m4a/opus 등) 포맷 무관하게 안전하게 처리
                full_mus = AudioSegment.from_file(music_path).set_frame_rate(SR)
                start_ms = max(0, int(start_s * 1000))
                end_ms = min(len(full_mus), int(start_s * 1000 + n_mic / SR * 1000))
                if end_ms <= start_ms:
                    raise ValueError("음원 구간 길이 0")
                # 슬라이싱 후 set_sample_width(2) — 슬라이싱 전에 적용하면 pydub가 다시 되돌릴 수 있음
                music_seg = full_mus[start_ms:end_ms].set_sample_width(2)
                mus_samples = np.frombuffer(music_seg.raw_data, dtype=np.int16)
                if music_seg.channels >= 2:
                    # int32로 올려서 평균 → 오버플로 방지
                    mus_samples = mus_samples.reshape((-1, music_seg.channels)).astype(np.int32).mean(axis=1).astype(np.int16)
                # int16 → float (-1.0 ~ 1.0) → 다시 int16
                mus_arr = mus_samples.astype(np.float32) / 32768.0
                if len(mus_arr) != n_mic:
                    mus_arr = np.interp(
                        np.linspace(0, len(mus_arr) - 1, n_mic),
                        np.arange(len(mus_arr)),
                        mus_arr,
                    )
                r_final = np.clip(mus_arr * 32767 * music_gain, -32768, 32767).astype(np.int16)
                stereo_data = np.stack([pcm_mic, r_final], axis=1).copy(order="C")
                with wave.open(take_path, "wb") as wav_out:
                    wav_out.setnchannels(2)
                    wav_out.setsampwidth(2)
                    wav_out.setframerate(SR)
                    wav_out.writeframes(stereo_data.tobytes())
            except Exception as e:
                import traceback
                traceback.print_exc()
                seg_audio.export(take_path, format="wav")
        else:
            seg_audio.export(take_path, format="wav")
        for t in seg["takes"]:
            t["selected"] = False
        seg["takes"].append({
            "take_num": take_num,
            "pcm_path": take_path,
            "pitch": _to_json_float(pitch),
            "score": score_val,
            "recorded_at": datetime.datetime.now().strftime("%H:%M:%S"),
            "selected": True,
        })
        mic_pitch = data["mic_pitch"]
        if isinstance(mic_pitch, list):
            mic_pitch = np.array(mic_pitch, dtype=np.float32)
        mic_pitch[i0:i0 + len(pitch)] = pitch
        data["mic_pitch"] = _to_json_float(mic_pitch)
        out_segments = []
        for si, s in enumerate(segments):
            out_segments.append({
                "start": s["start"], "end": s["end"], "label": s.get("label", ""),
                "takes": [{"take_num": t["take_num"], "score": t["score"], "recorded_at": t["recorded_at"], "selected": t["selected"]} for t in s["takes"]]
            })
        out = {
            "segments": out_segments,
            "mic_pitch": _to_json_float(data["mic_pitch"]),
            "score": score_val,
            "score_detail": {k: _to_json_float(v) for k, v in res.items()} if res else None,
        }
        if res:
            out["pitch_error_spans"] = _to_json_float(res.get("pitch_error_spans", []))
            out["silence_error_spans"] = _to_json_float(res.get("silence_error_spans", []))
        return jsonify(out)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


CHUNK_DUR = 0.5  # 실시간 청크 구간(초). 박자 체크를 위해 0.5초(약 1박 단위) 사용


@scorer_bp.route("/api/record_chunk", methods=["POST"])
def api_record_chunk():
    """녹음 중 1초 단위 청크: 피치 추출 + 해당 구간 채점 → 실시간 차트/오류 표시용."""
    file_id = request.form.get("file_id")
    start_s = request.form.get("start", type=float)
    chunk_index = request.form.get("chunk_index", type=int, default=0)
    if not file_id or file_id not in _store or start_s is None:
        return jsonify({"error": "파일이 서버에 없습니다. 페이지를 새로 고친 뒤 파일을 다시 불러와 주세요.", "code": "file_not_found"}), 400
    if "recording" not in request.files:
        return jsonify({"error": "녹음 청크가 없습니다."}), 400
    data = _store[file_id]
    _ensure_segments_mic(data)
    times_arr = np.array(data["times"], dtype=np.float32)
    ref_pitch = np.array(data["music_pitch"], dtype=np.float32)
    chunk_start = start_s + chunk_index * CHUNK_DUR
    rec = request.files["recording"]
    rec_format = "webm" if (request.form.get("format") or "").lower() == "webm" else "wav"
    try:
        buf = io.BytesIO(rec.read())
        nbytes = buf.getbuffer().nbytes
        # 너무 작은 청크는 webm이 불완전해 ffmpeg 디코딩 실패가 나기 쉬움
        if nbytes < 1024:
            return jsonify({"pitch": [], "times": [], "chunk_index": chunk_index, "chunk_start": float(chunk_start), "chunk_end": float(chunk_start)})
        try:
            seg = AudioSegment.from_file(buf, format=rec_format)
        except (CouldntDecodeError, IndexError, AttributeError, KeyError):
            # webm 불완전·오디오 스트림 없음 등 → 빈 구간으로 응답
            return jsonify({
                "pitch": [], "times": [],
                "chunk_index": chunk_index, "chunk_start": float(chunk_start), "chunk_end": float(chunk_start),
            }), 200
        if seg.frame_rate != SR:
            seg = seg.set_frame_rate(SR)
        arr = np.array(seg.get_array_of_samples())
        if seg.channels == 2:
            arr = arr.reshape((-1, 2))[:, 0]
        y = arr.astype(np.float32) / 32768.0
        actual_dur = len(y) / SR
        chunk_end = chunk_start + actual_dur
        i0 = int(np.searchsorted(times_arr, chunk_start))
        i1 = int(np.searchsorted(times_arr, chunk_end))
        if i0 >= i1:
            i1 = min(i0 + 1, len(times_arr))
        times_slice = times_arr[i0:i1]
        ref_slice = ref_pitch[i0:i1]
        pitch = _pitch(y, SR)
        tlen = len(times_slice)
        if len(pitch) != tlen:
            pitch = np.interp(
                np.linspace(0, 1, tlen),
                np.linspace(0, 1, len(pitch)),
                pitch,
            ).astype(np.float32)
        else:
            pitch = pitch[:tlen].astype(np.float32)
        res = analyse_score(pitch, ref_slice, times_slice)
        chunk_end_val = float(times_slice[-1]) if len(times_slice) else float(chunk_end)
        out = {
            "pitch": _to_json_float(pitch),
            "times": _to_json_float(times_slice),
            "chunk_index": int(chunk_index),
            "chunk_start": float(chunk_start),
            "chunk_end": chunk_end_val,
        }
        if res:
            out["total"] = float(res["total"])
            out["pitch_error_spans"] = _to_json_float(res.get("pitch_error_spans", []))
            out["silence_error_spans"] = _to_json_float(res.get("silence_error_spans", []))
        return jsonify(out)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({
            "pitch": [], "times": [],
            "chunk_index": chunk_index, "chunk_start": float(chunk_start), "chunk_end": float(chunk_start),
            "error": str(e),
        }), 200


@scorer_bp.route("/api/segments/<file_id>")
def api_segments(file_id):
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    _ensure_segments_mic(data)
    out = []
    for s in data["segments"]:
        out.append({
            "start": s["start"], "end": s["end"], "label": s.get("label", ""),
            "takes": [{"take_num": t["take_num"], "score": t["score"], "recorded_at": t["recorded_at"], "selected": t["selected"]} for t in s["takes"]]
        })
    return jsonify({"segments": out, "mic_pitch": _to_json_float(data.get("mic_pitch", []))})


@scorer_bp.route("/api/select_take", methods=["POST"])
def api_select_take():
    body = request.get_json(silent=True) or {}
    file_id = body.get("file_id")
    seg_idx = body.get("seg_idx", type=int)
    tk_idx = body.get("tk_idx", type=int)
    if file_id is None or seg_idx is None or tk_idx is None or file_id not in _store:
        return jsonify({"error": "file_id, seg_idx, tk_idx 필요."}), 400
    data = _store[file_id]
    segments = data["segments"]
    if seg_idx < 0 or seg_idx >= len(segments):
        return jsonify({"error": "구간 인덱스 오류."}), 400
    seg = segments[seg_idx]
    if tk_idx < 0 or tk_idx >= len(seg["takes"]):
        return jsonify({"error": "테이크 인덱스 오류."}), 400
    for t in seg["takes"]:
        t["selected"] = False
    seg["takes"][tk_idx]["selected"] = True
    times_arr = np.array(data["times"], dtype=np.float32)
    i0 = int(np.searchsorted(times_arr, seg["start"]))
    i1 = int(np.searchsorted(times_arr, seg["end"]))
    pitch = np.array(seg["takes"][tk_idx]["pitch"], dtype=np.float32)
    tlen = i1 - i0
    if len(pitch) != tlen:
        pitch = np.interp(np.linspace(0, 1, tlen), np.linspace(0, 1, len(pitch)), pitch).astype(np.float32)
    else:
        pitch = pitch[:tlen]
    mic_pitch = np.array(data["mic_pitch"], dtype=np.float32)
    mic_pitch[i0:i1] = pitch
    data["mic_pitch"] = mic_pitch.tolist()
    return jsonify({"mic_pitch": _to_json_float(data["mic_pitch"])})


@scorer_bp.route("/api/play_take/<file_id>/<int:seg_idx>/<int:tk_idx>")
def api_play_take(file_id, seg_idx, tk_idx):
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    segments = data.get("segments", [])
    if seg_idx < 0 or seg_idx >= len(segments):
        return jsonify({"error": "구간 없음."}), 404
    seg = segments[seg_idx]
    if tk_idx < 0 or tk_idx >= len(seg["takes"]):
        return jsonify({"error": "테이크 없음."}), 404
    path = seg["takes"][tk_idx].get("pcm_path")
    if not path or not os.path.exists(path):
        return jsonify({"error": "테이크 파일 없음."}), 404
    return send_file(path, mimetype="audio/wav", as_attachment=False, download_name=f"take_{seg['takes'][tk_idx]['take_num']}.wav")


@scorer_bp.route("/api/save_take/<file_id>/<int:seg_idx>/<int:tk_idx>")
def api_save_take(file_id, seg_idx, tk_idx):
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    segments = data.get("segments", [])
    if seg_idx < 0 or seg_idx >= len(segments):
        return jsonify({"error": "구간 없음."}), 404
    seg = segments[seg_idx]
    if tk_idx < 0 or tk_idx >= len(seg["takes"]):
        return jsonify({"error": "테이크 없음."}), 404
    path = seg["takes"][tk_idx].get("pcm_path")
    if not path or not os.path.exists(path):
        return jsonify({"error": "테이크 파일 없음."}), 404
    return send_file(path, mimetype="audio/wav", as_attachment=True, download_name=f"take_{seg['takes'][tk_idx]['take_num']}.wav")


@scorer_bp.route("/api/delete_take", methods=["POST"])
def api_delete_take():
    body = request.get_json(silent=True) or {}
    file_id = body.get("file_id")
    seg_idx = body.get("seg_idx", type=int)
    tk_idx = body.get("tk_idx", type=int)
    if file_id is None or seg_idx is None or tk_idx is None or file_id not in _store:
        return jsonify({"error": "file_id, seg_idx, tk_idx 필요."}), 400
    data = _store[file_id]
    segments = data["segments"]
    if seg_idx < 0 or seg_idx >= len(segments):
        return jsonify({"error": "구간 인덱스 오류."}), 400
    seg = segments[seg_idx]
    if tk_idx < 0 or tk_idx >= len(seg["takes"]):
        return jsonify({"error": "테이크 인덱스 오류."}), 400
    take = seg["takes"][tk_idx]
    pcm_path = take.get("pcm_path")
    if pcm_path and os.path.exists(pcm_path):
        try:
            os.remove(pcm_path)
        except Exception:
            pass
    seg["takes"].pop(tk_idx)
    for i, t in enumerate(seg["takes"]):
        t["take_num"] = i + 1
    if not seg["takes"]:
        times_arr = np.array(data["times"], dtype=np.float32)
        i0 = int(np.searchsorted(times_arr, seg["start"]))
        i1 = int(np.searchsorted(times_arr, seg["end"]))
        mic_pitch = np.array(data["mic_pitch"], dtype=np.float32)
        mic_pitch[i0:i1] = 0
        data["mic_pitch"] = mic_pitch.tolist()
        segments.pop(seg_idx)
    else:
        if not any(t["selected"] for t in seg["takes"]):
            seg["takes"][-1]["selected"] = True
        times_arr = np.array(data["times"], dtype=np.float32)
        i0 = int(np.searchsorted(times_arr, seg["start"]))
        i1 = int(np.searchsorted(times_arr, seg["end"]))
        sel = next(t for t in seg["takes"] if t["selected"])
        pitch = np.array(sel["pitch"], dtype=np.float32)
        tlen = i1 - i0
        if len(pitch) != tlen:
            pitch = np.interp(np.linspace(0, 1, tlen), np.linspace(0, 1, len(pitch)), pitch).astype(np.float32)
        else:
            pitch = pitch[:tlen]
        mic_pitch = np.array(data["mic_pitch"], dtype=np.float32)
        mic_pitch[i0:i1] = pitch
        data["mic_pitch"] = mic_pitch.tolist()
    out_segments = []
    for s in segments:
        out_segments.append({
            "start": s["start"], "end": s["end"], "label": s.get("label", ""),
            "takes": [{"take_num": t["take_num"], "score": t["score"], "recorded_at": t["recorded_at"], "selected": t["selected"]} for t in s["takes"]]
        })
    return jsonify({"segments": out_segments, "mic_pitch": _to_json_float(data["mic_pitch"])})


@scorer_bp.route("/api/rename_segment", methods=["POST"])
def api_rename_segment():
    body = request.get_json(silent=True) or {}
    file_id = body.get("file_id")
    seg_idx = body.get("seg_idx", type=int)
    label = (body.get("label") or "").strip()
    if file_id is None or seg_idx is None or file_id not in _store:
        return jsonify({"error": "file_id, seg_idx, label 필요."}), 400
    data = _store[file_id]
    segments = data["segments"]
    if seg_idx < 0 or seg_idx >= len(segments):
        return jsonify({"error": "구간 인덱스 오류."}), 400
    segments[seg_idx]["label"] = label
    return jsonify({"ok": True})


@scorer_bp.route("/api/score_current")
def api_score_current():
    """현재 mic_pitch 기준 채점 (구간 또는 전체)."""
    file_id = request.args.get("file_id")
    start_s = request.args.get("start", type=float)
    end_s = request.args.get("end", type=float)
    if not file_id or file_id not in _store:
        return jsonify({"error": "file_id 필요."}), 400
    data = _store[file_id]
    _ensure_segments_mic(data)
    times_arr = np.array(data["times"], dtype=np.float32)
    mic_pitch = np.array(data["mic_pitch"], dtype=np.float32)
    ref_pitch = np.array(data["music_pitch"], dtype=np.float32)
    if start_s is not None and end_s is not None and start_s < end_s:
        i0 = int(np.searchsorted(times_arr, start_s))
        i1 = int(np.searchsorted(times_arr, end_s))
        times_arr = times_arr[i0:i1]
        mic_pitch = mic_pitch[i0:i1]
        ref_pitch = ref_pitch[i0:i1]
    res = analyse_score(mic_pitch, ref_pitch, times_arr)
    if res is None:
        return jsonify({"error": "채점할 데이터 부족."}), 400
    return jsonify({
        "total": res["total"],
        "pitch_errors": res["pitch_errors"],
        "silence_errors": res["silence_errors"],
        "pitch_deduct": res["pitch_deduct"],
        "silence_deduct": res["silence_deduct"],
        "error_spans": _to_json_float(res["error_spans"]),
        "pitch_error_spans": _to_json_float(res.get("pitch_error_spans", [])),
        "silence_error_spans": _to_json_float(res.get("silence_error_spans", [])),
    })


@scorer_bp.route("/api/merge/<file_id>")
def api_merge(file_id):
    """선택된 테이크를 이어붙인 완성본 WAV 반환."""
    if file_id not in _store:
        return jsonify({"error": "파일을 찾을 수 없습니다."}), 404
    data = _store[file_id]
    segments = data.get("segments", [])
    if not segments:
        return jsonify({"error": "저장된 테이크가 없습니다."}), 400
    path = data.get("path_instr") if data.get("sep_done") else data.get("path")
    if not path or not os.path.exists(path):
        return jsonify({"error": "원본 파일 없음."}), 404
    ref_seg = AudioSegment.from_file(path)
    if ref_seg.frame_rate != SR:
        ref_seg = ref_seg.set_frame_rate(SR)
    ref_samples = np.array(ref_seg.get_array_of_samples())
    if ref_seg.channels == 2:
        ref_mono = ref_samples.reshape((-1, 2)).astype(np.float32).mean(axis=1)
    else:
        ref_mono = ref_samples.astype(np.float32)
    n = len(ref_mono)
    l_ch = np.zeros(n, dtype=np.int16)
    r_ch = np.clip(ref_mono, -32768, 32767).astype(np.int16)
    for s in segments:
        sel = next((t for t in s["takes"] if t["selected"]), s["takes"][-1])
        p_path = sel.get("pcm_path")
        if not p_path or not os.path.exists(p_path):
            continue
        take_seg = AudioSegment.from_file(p_path)
        if take_seg.frame_rate != SR:
            take_seg = take_seg.set_frame_rate(SR)
        pcm = np.array(take_seg.get_array_of_samples())
        if take_seg.channels == 2:
            pcm = pcm.reshape((-1, 2))[:, 0]
        rs = int(s["start"] * SR)
        re = min(rs + len(pcm), n)
        sl = re - rs
        if sl > 0:
            l_ch[rs:re] = pcm[:sl]
    raw = np.stack([l_ch, r_ch], axis=1).tobytes()
    out = AudioSegment(data=raw, sample_width=2, frame_rate=SR, channels=2)
    buf = io.BytesIO()
    out.export(buf, format="wav")
    buf.seek(0)
    return send_file(buf, mimetype="audio/wav", as_attachment=True, download_name="완성본.wav")
