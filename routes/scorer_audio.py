# -*- coding: utf-8 -*-
"""Vocal Studio / Pitch Scorer — 오디오 로드/재생/녹음/저장, 유튜브 다운로드."""

import os
import sys
import time
import numpy as np
import pyaudio
import sounddevice as sd
import librosa
from pydub import AudioSegment

from .scorer_vocal import separate_vocal

# ── ffmpeg 자동 탐지 → pydub 에 경로 설정 ────────────────────────────────
def _find_ffmpeg():
    """스크립트 폴더 → 상위 폴더 → bin 폴더 → PATH 순으로 ffmpeg 탐색."""
    _base = os.path.dirname(os.path.abspath(__file__))
    _candidates = [_base, os.path.dirname(_base),
                   os.path.join(_base, "bin"),
                   os.path.join(os.path.dirname(_base), "bin")]
    _exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    for _d in _candidates:
        if os.path.exists(os.path.join(_d, _exe)):
            return os.path.abspath(_d)
    return None

_ffmpeg_dir = _find_ffmpeg()
if _ffmpeg_dir:
    _ffexe   = os.path.join(_ffmpeg_dir, "ffmpeg.exe"  if sys.platform == "win32" else "ffmpeg")
    _ffprobe = os.path.join(_ffmpeg_dir, "ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    AudioSegment.converter = _ffexe
    AudioSegment.ffprobe   = _ffprobe

# yt-dlp (유튜브 기능)
try:
    import yt_dlp
    YTDLP_OK = True
except ImportError:
    YTDLP_OK = False


# ─────────────────────────────────────────────────────────────
# 오디오 엔진
# ─────────────────────────────────────────────────────────────
class AudioEngine:
    def __init__(self):
        self.sr    = 22050
        self.chunk = 512
        self.p = pyaudio.PyAudio()
        self.temp_mr_full   = "temp_mr_full.wav"    # 음원 채널 원본 (보컬+반주)
        self.temp_mr_instr  = "temp_mr_instr.wav"   # 반주만 (보컬 분리 후)
        self.temp_mr_vocal  = "temp_mr_vocal.wav"   # 보컬만 (채점 기준)
        self.temp_yt        = None                   # 유튜브 다운로드 임시파일
        # sounddevice 재생용
        self._sd_stream     = None
        self._sd_data       = None   # float32 stereo (N, 2)
        self._sd_pos        = 0      # 현재 재생 위치 (샘플)
        self._sd_vol_l      = 1.0    # L채널(마이크) 볼륨
        self._sd_vol_r      = 1.0    # R채널(음원)   볼륨
        self._sd_master     = 1.0    # 마스터 볼륨
        self._sd_playing    = False

    # ── 채널 검증 ──────────────────────────────────────────────
    def _validate_channels(self, seg):
        if seg.channels < 2:
            return ("모노 파일입니다.\n\n"
                    "채점하려면 쥬크박스에서\n"
                    "[채점용 스테레오 분리] 옵션을 체크하고\n"
                    "다시 녹음해주세요.\n\n"
                    "(L채널 = 마이크,  R채널 = 음원)")
        raw = np.array(seg.get_array_of_samples()).reshape((-1, 2))
        yf  = raw.astype(np.float32) / 32768.0
        c0  = float(np.sqrt(np.mean(yf[:, 0] ** 2)))
        c1  = float(np.sqrt(np.mean(yf[:, 1] ** 2)))
        if c0 > 0.001 and c1 > 0.001:
            corr = float(np.corrcoef(yf[:, 0], yf[:, 1])[0, 1])
            if corr > 0.95:
                return ("두 채널이 동일한 믹스 파일입니다.\n\n"
                        "채점하려면 쥬크박스에서\n"
                        "[채점용 스테레오 분리] 옵션을 체크하고\n"
                        "다시 녹음해주세요.\n\n"
                        "(L채널 = 마이크,  R채널 = 음원)")
        if c1 < 0.001:
            return ("음원(R채널) 신호가 없습니다.\n\n"
                    "채점하려면 쥬크박스에서\n"
                    "[채점용 스테레오 분리] 옵션을 체크하고\n"
                    "다시 녹음해주세요.")
        if c0 < 0.001:
            return ("마이크(L채널) 신호가 없습니다.\n\n"
                    "마이크가 제대로 연결되었는지 확인하고\n"
                    "다시 녹음해주세요.")
        return None  # OK

    # ── 로드 ───────────────────────────────────────────────────
    def load_audio(self, path):
        if not os.path.exists(path):
            return {"error": "파일 없음: " + path}
        try:
            seg = AudioSegment.from_file(path)
            if seg.frame_rate != self.sr:
                seg = seg.set_frame_rate(self.sr)

            # 쥬크박스 파일 여부 판단 (L=마이크, R=음원 구조인지)
            is_jukebox = self._is_jukebox_file(seg)

            if is_jukebox:
                # ── 쥬크박스 파일: L=마이크, R=음원 그대로 사용 ──
                raw = np.array(seg.get_array_of_samples()).reshape((-1, 2))
                yf  = raw.astype(np.float32) / 32768.0
                ch0_rms = float(np.sqrt(np.mean(yf[:, 0] ** 2)))
                ch1_rms = float(np.sqrt(np.mean(yf[:, 1] ** 2)))
                music_y = yf[:, 1].copy()
                mic_y   = yf[:, 0].copy()
            else:
                # ── 일반 음원 파일: R에 음원, L=0 으로 재구성 ──
                if seg.channels >= 2:
                    arr = (np.array(seg.get_array_of_samples())
                           .reshape((-1, 2)).astype(np.float32)
                           .mean(axis=1))
                else:
                    arr = np.array(seg.get_array_of_samples()).astype(np.float32)
                n   = len(arr)
                raw = np.zeros((n, 2), dtype=np.int16)
                raw[:, 1] = np.clip(arr, -32768, 32767).astype(np.int16)
                yf  = raw.astype(np.float32) / 32768.0
                ch0_rms = 0.0
                ch1_rms = float(np.sqrt(np.mean(yf[:, 1] ** 2)))
                music_y = yf[:, 1].copy()
                mic_y   = yf[:, 0].copy()   # 전부 0

            # 음원 채널 → temp_mr_full 저장
            mr_pcm = raw[:, 1].tobytes()
            mr_seg = AudioSegment(data=mr_pcm, sample_width=2,
                                  frame_rate=self.sr, channels=1)
            mr_seg.export(self.temp_mr_full, format="wav")

            dur      = len(raw) / self.sr
            n_frames = 1 + int(dur * self.sr / 512)
            times    = np.linspace(0, dur, n_frames)

            return {
                "file_path":    path,
                "duration":     dur,
                "times":        times,
                "mic_pitch":    np.zeros(n_frames, dtype=np.float32),
                "music_pitch":  np.zeros(n_frames, dtype=np.float32),
                "mic_y":        mic_y,
                "music_y":      music_y,
                "vocal_pitch":  None,
                "vocal_y":      None,
                "instr_y":      None,
                "sep_done":     False,
                "pitch_ready":  False,
                "orig_sr":      self.sr,
                "raw_data":     raw.copy(),
                "ch0_rms":      ch0_rms,
                "ch1_rms":      ch1_rms,
                "yt_source":    not is_jukebox,
            }
        except Exception as e:
            return {"error": str(e)}

    def _is_jukebox_file(self, seg):
        """L채널=마이크, R채널=음원으로 분리된 쥬크박스 파일인지 판단."""
        if seg.channels < 2:
            return False
        raw = np.array(seg.get_array_of_samples()).reshape((-1, 2))
        yf  = raw.astype(np.float32) / 32768.0
        c0  = float(np.sqrt(np.mean(yf[:, 0] ** 2)))
        c1  = float(np.sqrt(np.mean(yf[:, 1] ** 2)))
        if c0 > 0.001 and c1 > 0.001:
            corr = float(np.corrcoef(yf[:, 0], yf[:, 1])[0, 1])
            return corr < 0.95
        return False

    # ── 보컬 분리 (별도 스레드에서 호출) ────────────────────────
    def run_separation(self, data):
        """
        data["music_y"] 를 demucs-infer로 분리.
        성공 시 data 딕셔너리를 직접 수정하고 True 반환.
        """
        vocal_y, instr_y = separate_vocal(data["music_y"], self.sr)
        if vocal_y is None:
            return False

        # 보컬 피치 계산
        f0_vocal = self._pitch(vocal_y)
        data["vocal_y"]     = vocal_y
        data["instr_y"]     = instr_y
        data["vocal_pitch"] = np.nan_to_num(f0_vocal)
        data["music_pitch"] = data["vocal_pitch"]   # 채점 기준 교체
        data["sep_done"]    = True

        # 반주 전용 재생 파일 저장
        self._float32_to_wav(instr_y, self.sr, self.temp_mr_instr)
        # 보컬 전용 파일 저장 (필요 시)
        self._float32_to_wav(vocal_y,  self.sr, self.temp_mr_vocal)
        # 녹음 시 R채널로 쓸 스테레오 버퍼 (L=0, R=반주/보컬)
        n = len(data["raw_data"])
        instr_pad = instr_y[:n] if len(instr_y) >= n else np.pad(instr_y, (0, max(0, n - len(instr_y))))
        vocal_pad = vocal_y[:n] if len(vocal_y) >= n else np.pad(vocal_y, (0, max(0, n - len(vocal_y))))
        raw_instr = np.zeros((n, 2), dtype=np.int16)
        raw_instr[:, 1] = (np.clip(instr_pad, -1.0, 1.0) * 32767).astype(np.int16)
        raw_vocal = np.zeros((n, 2), dtype=np.int16)
        raw_vocal[:, 1] = (np.clip(vocal_pad, -1.0, 1.0) * 32767).astype(np.int16)
        data["raw_data_instr"] = raw_instr
        data["raw_data_vocal"] = raw_vocal
        return True

    @staticmethod
    def _float32_to_wav(y, sr, path):
        pcm = (np.clip(y, -1.0, 1.0) * 32767).astype(np.int16)
        seg = AudioSegment(
            data=pcm.tobytes(), sample_width=2,
            frame_rate=sr, channels=1)
        seg.export(path, format="wav")

    # ── 피치 추출 ────────────────────────────────────────────────
    def _pitch(self, y, fmin=60, fmax=500):
        f0, _, _ = librosa.pyin(y, fmin=fmin, fmax=fmax,
                                sr=self.sr, frame_length=2048)
        return np.nan_to_num(f0)

    # ── 재생용 파일 선택 ─────────────────────────────────────────
    def get_play_path(self, data, mode):
        """
        mode: "full"   → 음원 채널 원본 (보컬+반주)
              "instr"  → 반주만 (분리 완료 시)
              "vocal"  → 보컬만 (분리 완료 시)
        """
        if mode == "instr" and data.get("sep_done") and \
                os.path.exists(self.temp_mr_instr):
            return self.temp_mr_instr
        if mode == "vocal" and data.get("sep_done") and \
                os.path.exists(self.temp_mr_vocal):
            return self.temp_mr_vocal
        return self.temp_mr_full

    # ── sounddevice 재생 ─────────────────────────────────────────
    def sd_play(self, raw_data, sr, start_sample, vol_l, vol_r, master):
        """raw_data: int16 stereo (N,2) numpy — sounddevice 로 재생."""
        self.sd_stop()
        self._sd_vol_l   = vol_l
        self._sd_vol_r   = vol_r
        self._sd_master  = master
        self._sd_data    = raw_data.astype(np.float32) / 32768.0
        self._sd_pos     = start_sample
        self._sd_playing = True

        def callback(outdata, frames, time_info, status):
            if not self._sd_playing:
                outdata[:] = 0
                raise sd.CallbackStop()
            end = self._sd_pos + frames
            chunk = self._sd_data[self._sd_pos:end]
            got   = len(chunk)
            if got < frames:
                self._sd_playing = False
            buf = np.zeros((frames, 2), dtype=np.float32)
            if got > 0:
                buf[:got, 0] = chunk[:, 0] * self._sd_vol_l * self._sd_master
                buf[:got, 1] = chunk[:, 1] * self._sd_vol_r * self._sd_master
            outdata[:] = buf
            self._sd_pos += got
            if not self._sd_playing:
                raise sd.CallbackStop()

        self._sd_stream = sd.OutputStream(
            samplerate=sr, channels=2, dtype='float32',
            blocksize=self.chunk, callback=callback,
            finished_callback=lambda: setattr(self, '_sd_playing', False))
        self._sd_stream.start()

    def sd_stop(self):
        self._sd_playing = False
        if self._sd_stream:
            try:
                self._sd_stream.stop()
                self._sd_stream.close()
            except Exception:
                pass
            self._sd_stream = None

    def sd_set_volume(self, vol_l=None, vol_r=None, master=None):
        if vol_l  is not None: self._sd_vol_l  = vol_l
        if vol_r  is not None: self._sd_vol_r  = vol_r
        if master is not None: self._sd_master = master

    def sd_is_playing(self):
        return self._sd_playing and (
            self._sd_stream is not None and self._sd_stream.active)

    def sd_pos_seconds(self, sr):
        return self._sd_pos / sr

    # ── 녹음 ─────────────────────────────────────────────────────
    def record_section(self, t0, t1, raw_data, vol_l, vol_r, master,
                        stop_event=None, rt_callback=None):
        """
        raw_data    : int16 stereo (N,2) — 음원 raw (재생용)
        vol_l/r     : L(마이크)/R(음원) 채널 볼륨
        master      : 마스터 볼륨
        stop_event  : threading.Event — set() 호출 시 즉시 중단.
        rt_callback : callable(t_sec, pitch_hz) — 실시간 피치 콜백
        반환: (pcm, pitch, aborted)
        """
        dur = t1 - t0
        if dur <= 0: return None, None, False
        start_sample = int(t0 * self.sr)
        self.sd_play(raw_data, self.sr, start_sample, vol_l, vol_r, master)
        try:
            stream = self.p.open(format=pyaudio.paInt16, channels=1,
                                 rate=self.sr, input=True,
                                 frames_per_buffer=self.chunk)
        except Exception as e:
            print(f"[mic] {e}"); self.sd_stop(); return None, None, False
        frames  = []
        aborted = False
        RT_FRAMES = max(1, int(self.sr * 0.08 / self.chunk))
        rt_buf = []
        try:
            deadline = time.time() + dur
            while time.time() < deadline:
                if stop_event and stop_event.is_set():
                    aborted = True; break
                if not self.sd_is_playing():
                    break
                chunk = stream.read(self.chunk, exception_on_overflow=False)
                frames.append(chunk)
                if rt_callback:
                    rt_buf.append(chunk)
                    if len(rt_buf) >= RT_FRAMES:
                        rt_pcm = np.frombuffer(b"".join(rt_buf), dtype=np.int16)
                        f0 = self._pitch(rt_pcm.astype(np.float32) / 32768.0)
                        f0 = np.nan_to_num(f0)
                        t_now = self.sd_pos_seconds(self.sr)
                        rt_callback(t_now, float(np.median(f0[f0 > 30])) if (f0 > 30).any() else 0.0)
                        rt_buf = []
        finally:
            stream.stop_stream(); stream.close()
        self.sd_stop()
        if not frames:
            return None, None, aborted
        pcm   = np.frombuffer(b"".join(frames), dtype=np.int16)
        pitch = self._pitch(pcm.astype(np.float32) / 32768.0)
        return pcm, np.nan_to_num(pitch), aborted

    # ── 병합 ─────────────────────────────────────────────────────
    def merge(self, data, t0, t1, pcm, pitch, take_label="", raw_used=None):
        """
        raw_used: 녹음 시 재생했던 음원 (재생 모드에 따른 R채널).
                  있으면 해당 구간 R채널도 raw_data에 반영 (L=마이크, R=음원).
        """
        import datetime
        if pcm is None: return data
        times = data["times"]
        i0, i1 = np.searchsorted(times, t0), np.searchsorted(times, t1)
        tlen = i1 - i0
        if len(pitch) != tlen and tlen > 0:
            pitch = np.interp(np.linspace(0,1,tlen),
                              np.linspace(0,1,len(pitch)), pitch)
        se = min(i0+len(pitch), len(data["mic_pitch"]))
        rl = se - i0
        if rl > 0: data["mic_pitch"][i0:se] = pitch[:rl]
        sr = data["orig_sr"]
        rs = int(t0*sr); re = min(rs+len(pcm), len(data["raw_data"]))
        sl = re - rs
        if sl > 0:
            data["raw_data"][rs:re, 0] = pcm[:sl]
            if raw_used is not None and raw_used.shape[0] >= re:
                data["raw_data"][rs:re, 1] = raw_used[rs:re, 1]

        segments = data.setdefault("segments", [])
        actual_end = round(t0 + len(pcm) / sr, 3)

        seg = None
        for s in segments:
            if abs(s["start"] - t0) < 0.5 and abs(s["end"] - actual_end) < 0.5:
                seg = s
                break

        if seg is None:
            seg = {
                "start":  round(t0, 3),
                "end":    actual_end,
                "label":  take_label,
                "takes":  [],
            }
            segments.append(seg)
            segments.sort(key=lambda x: x["start"])

        take_num = len(seg["takes"]) + 1
        seg["takes"].append({
            "take_num":    take_num,
            "pcm":         pcm.copy(),
            "pitch":       pitch.copy(),
            "score":       None,
            "recorded_at": datetime.datetime.now().strftime("%H:%M:%S"),
            "selected":    True,
        })
        for t in seg["takes"][:-1]:
            t["selected"] = False
        data["has_recording"] = True
        return data

    # ── 저장 ─────────────────────────────────────────────────────
    def save(self, data, path):
        seg = AudioSegment(data=data["raw_data"].tobytes(),
                           sample_width=2, frame_rate=data["orig_sr"],
                           channels=2)
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        seg.export(path, format=ext if ext in ("mp3","wav","flac") else "wav")

    def cleanup(self):
        self.sd_stop()
        for p in (self.temp_mr_full, self.temp_mr_instr,
                  self.temp_mr_vocal, self.temp_yt):
            if p and os.path.exists(p):
                try: os.remove(p)
                except: pass

    # ── 유튜브 다운로드 ──────────────────────────────────────────
    def download_youtube(self, url, progress_cb=None):
        if not YTDLP_OK:
            return None
        _here = os.path.dirname(os.path.abspath(__file__))
        out_path = os.path.join(_here, "temp_yt_audio")
        self.temp_yt = out_path + ".wav"

        def _hook(d):
            if progress_cb and d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate", 1)
                downloaded = d.get("downloaded_bytes", 0)
                if total:
                    progress_cb(int(downloaded / total * 100))

        _ffmpeg = None
        for _cand in [_here, os.path.join(_here, ".."), os.path.join(_here, "bin")]:
            if os.path.exists(os.path.join(_cand, "ffmpeg.exe")):
                _ffmpeg = os.path.abspath(_cand)
                break

        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": out_path,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }],
            "progress_hooks": [_hook],
            "quiet": False,
            "no_warnings": False,
            "verbose": True,
        }
        if _ffmpeg:
            ydl_opts["ffmpeg_location"] = _ffmpeg

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            if os.path.exists(self.temp_yt):
                return self.temp_yt
            for ext in ("wav", "m4a", "webm", "mp3", "opus"):
                p = out_path + "." + ext
                if os.path.exists(p):
                    self.temp_yt = p
                    return p
            return None
        except Exception as e:
            print(f"[yt-dlp] {e}")
            return None
