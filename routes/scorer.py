# -*- coding: utf-8 -*-
"""JUKEBOX Vocal Studio — Pitch Scorer (메인 진입점)."""

import sys
import os

# 단독 실행 시 (python routes/scorer.py) 패키지 경로 보정
if __name__ == "__main__" and not __package__:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _root not in sys.path:
        sys.path.insert(0, _root)
    __package__ = "routes"

# PortAudio DLL 경로 (Windows: torch 전에 추가)
_dll_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if hasattr(os, "add_dll_directory"):
    os.add_dll_directory(_dll_path)

# torch/demucs를 tkinter보다 먼저 로드 (Windows DLL 충돌 방지)
from .scorer_vocal import DEMUCS_OK

import time
import shutil
import tempfile
import threading
import numpy as np
import librosa
import pyaudio
import sounddevice as sd
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib import rcParams as _mplrc
import matplotlib.font_manager as _fm
from pydub import AudioSegment

from .scorer_const import P, FB, FS, FM, MS
from .scorer_ui import Btn, HSlider
from .scorer_score import analyse_score
from .scorer_audio import AudioEngine, YTDLP_OK


# ── matplotlib 한글 폰트 설정 ─────────────────────────────────
def _set_korean_font():
    candidates = [
        "Malgun Gothic", "NanumGothic", "NanumBarunGothic",
        "AppleGothic", "Noto Sans KR", "DejaVu Sans",
    ]
    available = {f.name for f in _fm.fontManager.ttflist}
    for name in candidates:
        if name in available:
            _mplrc["font.family"] = name
            break
    _mplrc["axes.unicode_minus"] = False

_set_korean_font()


# ─────────────────────────────────────────────────────────────
# 메인 GUI
# ─────────────────────────────────────────────────────────────
class KaraokeStudio:
    def __init__(self, root):
        self.root   = root
        self.engine = AudioEngine()
        self.data   = None

        # 재생
        self.is_playing   = False
        self.is_recording = False
        self.play_start   = 0.0
        self.play_end     = 0.0
        # 재생 모드: "full"=보컬+반주 원본, "instr"=반주만
        self.play_mode    = "full"

        # 볼륨 (0.0~1.0)
        self.vol_l       = 1.0   # L채널(마이크) 출력 볼륨
        self.vol_r       = 1.0   # R채널(음원)   출력 볼륨
        self.vol_master  = 1.0   # 마스터 (내부 고정)
        self.vol_mic_in  = 0.5   # 녹음 믹스: 마이크 비율
        self._vol_mus_in = 0.5   # 녹음 믹스: 음원 비율

        # 구간
        self._ms         = MS.IDLE
        self.mark_start  = None
        self.mark_end    = None
        self._mark_lines = []
        self._mark_span  = None

        # 가이드 선
        self._guide_line = None
        self._mouse_cid  = None

        # 틀린 구간 하이라이트
        self._err_patches = []

        # 유튜브 다운로드 상태
        self._yt_downloading = False

        # 녹음 중단 이벤트
        self._rec_stop_event = None
        self._rec_backup     = None   # 녹음 전 data 백업

        self._setup_window()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ─────────────────────────────────────────────────────────
    # 윈도우
    # ─────────────────────────────────────────────────────────
    def _setup_window(self):
        self.root.title("🎤  Vocal Studio  ·  Pitch Scorer")
        self.root.geometry("1400x860")
        self.root.minsize(1000, 660)
        self.root.configure(bg=P["bg"])
        s = ttk.Style(); s.theme_use("clam")
        s.configure("S.Horizontal.TProgressbar",
                    troughcolor=P["card"], background=P["c_ok"], thickness=8)

    # ─────────────────────────────────────────────────────────
    # UI 구성
    # ─────────────────────────────────────────────────────────
    def _build_ui(self):
        self._build_header()
        mid = tk.Frame(self.root, bg=P["bg"])
        mid.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6,4))
        self._build_graph(mid)
        self._build_side(mid)
        self._build_bottom()

    # ── 헤더 ──
    def _build_header(self):
        h = tk.Frame(self.root, bg=P["panel"],
                     highlightbackground=P["border"], highlightthickness=1)
        h.pack(fill=tk.X)
        tk.Label(h, text="◈  VOCAL STUDIO", bg=P["panel"], fg=P["c_mr"],
                 font=("Consolas",14,"bold")).pack(side=tk.LEFT, padx=18, pady=10)
        tk.Button(h, text=" 📂 파일 열기", command=self._load_file,
                  bg=P["card"], fg=P["t_hi"], activebackground=P["hover"],
                  activeforeground=P["t_hi"], relief="flat", bd=0,
                  font=FB, padx=10, pady=5, cursor="hand2"
                  ).pack(side=tk.LEFT, padx=6, pady=8)
        yt_color = P["btn_vocal"] if YTDLP_OK else P["btn_clr"]
        yt_text  = " 📺 유튜브" if YTDLP_OK else " 📺 유튜브(미설치)"
        self.btn_yt = tk.Button(
            h, text=yt_text, command=self._load_youtube,
            bg=yt_color, fg="#fff", activebackground=P["hover"],
            activeforeground="#fff", relief="flat", bd=0,
            font=FB, padx=10, pady=5, cursor="hand2")
        self.btn_yt.pack(side=tk.LEFT, padx=2, pady=8)
        self.lbl_file = tk.Label(h, text="파일을 불러오세요",
                                 bg=P["panel"], fg=P["t_mid"], font=FB)
        self.lbl_file.pack(side=tk.LEFT, padx=14)
        self.lbl_status = tk.Label(h, text="●  Ready",
                                   bg=P["panel"], fg=P["c_ok"],
                                   font=("맑은 고딕", 12, "bold"))
        self.lbl_status.pack(side=tk.RIGHT, padx=18)

    # ── 그래프 ──
    def _build_graph(self, parent):
        wrap = tk.Frame(parent, bg=P["bg"])
        wrap.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # 줌 + 재생 모드 선택 바
        ctrl = tk.Frame(wrap, bg=P["panel"])
        ctrl.pack(fill=tk.X, pady=(0,2))

        tk.Label(ctrl, text="확대/축소", bg=P["panel"],
                 fg=P["t_mid"], font=FS).pack(side=tk.LEFT, padx=(10,4))
        for txt, cmd in [("  +  ", self._zoom_in),
                         ("  −  ", self._zoom_out),
                         (" 전체보기 ", self._zoom_reset)]:
            tk.Button(ctrl, text=txt, command=cmd,
                      bg=P["card"], fg=P["t_hi"],
                      activebackground=P["hover"], activeforeground=P["t_hi"],
                      relief="flat", bd=0, font=FB, padx=4, pady=3,
                      cursor="hand2").pack(side=tk.LEFT, padx=3, pady=4)

        # 구분선
        tk.Frame(ctrl, bg=P["border"], width=1).pack(
            side=tk.LEFT, fill=tk.Y, padx=12, pady=4)

        # 재생 모드 토글
        tk.Label(ctrl, text="재생 모드", bg=P["panel"],
                 fg=P["t_mid"], font=FS).pack(side=tk.LEFT, padx=(0,6))
        self.btn_mode_full = tk.Button(
            ctrl, text="🎵 보컬+반주", command=lambda: self._set_play_mode("full"),
            bg=P["btn_vocal"], fg="#fff", activebackground=P["hover"],
            relief="flat", bd=0, font=FS, padx=8, pady=3, cursor="hand2")
        self.btn_mode_full.pack(side=tk.LEFT, padx=2, pady=4)
        self.btn_mode_instr = tk.Button(
            ctrl, text="🎸 반주만", command=lambda: self._set_play_mode("instr"),
            bg=P["card"], fg=P["t_mid"], activebackground=P["hover"],
            relief="flat", bd=0, font=FS, padx=8, pady=3, cursor="hand2")
        self.btn_mode_instr.pack(side=tk.LEFT, padx=2, pady=4)
        self.btn_mode_vocal = tk.Button(
            ctrl, text="🎤 보컬만", command=lambda: self._set_play_mode("vocal"),
            bg=P["card"], fg=P["t_mid"], activebackground=P["hover"],
            relief="flat", bd=0, font=FS, padx=8, pady=3, cursor="hand2")
        self.btn_mode_vocal.pack(side=tk.LEFT, padx=2, pady=4)

        # 보컬 분리 상태 레이블
        self.lbl_sep = tk.Label(ctrl, text="", bg=P["panel"],
                                fg=P["t_low"], font=FS)
        self.lbl_sep.pack(side=tk.LEFT, padx=10)

        # ── 볼륨 슬라이더 행 (ctrl 아래 별도 줄) ──────────────────
        vol_bar = tk.Frame(wrap, bg="#1e2440",
                           highlightbackground=P["border"],
                           highlightthickness=1)
        vol_bar.pack(fill=tk.X, pady=(0,2))

        VBG = "#1e2440"

        def _sep():
            tk.Frame(vol_bar, bg="#3a4060", width=1).pack(
                side=tk.LEFT, fill=tk.Y, padx=10, pady=5)

        def _lbl(text):
            l = tk.Label(vol_bar, text=text, bg=VBG,
                         fg="#c8d0e8", font=("맑은 고딕", 10, "bold"))
            l.pack(side=tk.LEFT, padx=(10,3))
            return l

        def _val_lbl(text, width=4):
            l = tk.Label(vol_bar, text=text, bg=VBG,
                         fg="#7effc4", font=("Consolas", 10, "bold"), width=width)
            l.pack(side=tk.LEFT, padx=(3,6))
            return l

        # ── 출력: 마이크 볼륨 (독립) ─────────────────────────
        _lbl("🎤 출력")
        self._sld_vol_l = HSlider(
            vol_bar, from_=0, to=100, value=100, width=120, bg=VBG,
            track_color="#3a4468", fill_color="#00c8a0",
            handle_color="#ffffff", command=self._on_vol_l)
        self._sld_vol_l.pack(side=tk.LEFT, padx=2, pady=4)
        self._lbl_vol_l = _val_lbl("100")

        _sep()

        # ── 출력: 음원 볼륨 (독립) ───────────────────────────
        _lbl("🎵 출력")
        self._sld_vol_r = HSlider(
            vol_bar, from_=0, to=100, value=100, width=120, bg=VBG,
            track_color="#3a4468", fill_color="#ffe066",
            handle_color="#ffffff", command=self._on_vol_r)
        self._sld_vol_r.pack(side=tk.LEFT, padx=2, pady=4)
        self._lbl_vol_r = _val_lbl("100")

        _sep()

        # ── 입력: 녹음 믹스 비율 (중앙=5:5) ─────────────────
        _lbl("🎤 입력")
        self._mix_slider = HSlider(
            vol_bar, from_=-5, to=5, value=0, width=160, bg=VBG,
            track_color="#3a4468", fill_color="#ff7eb3",
            handle_color="#ffffff", command=self._on_mix)
        self._mix_slider.pack(side=tk.LEFT, padx=2, pady=4)
        _lbl("🎵")
        self._lbl_mix = _val_lbl("5:5", width=5)

        # 더미
        self._lbl_vol_master = self._lbl_mix
        self._var_mix = None
        self._var_vol_master = None
        self._var_vol_mic_in = None

        # 그래프
        self.fig = Figure(figsize=(10, 4.2), dpi=100, facecolor=P["bg"])
        self.ax  = self.fig.add_subplot(111)
        self._init_axes()

        self.canvas = FigureCanvasTkAgg(self.fig, master=wrap)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.canvas.mpl_connect("button_press_event", self._on_click)

        # 가로 스크롤바 (ttk.Scrollbar — 항상 보임)
        self._hscroll_var = tk.DoubleVar(value=0.0)
        style = ttk.Style()
        style.configure("Zoom.Horizontal.TScrollbar",
                        background="#4a5280", troughcolor="#1e2440",
                        arrowcolor="#c8d0e8", bordercolor="#1e2440",
                        relief="flat")
        self.hscroll = ttk.Scrollbar(
            wrap, orient=tk.HORIZONTAL, style="Zoom.Horizontal.TScrollbar",
            command=self._on_hscroll_sb)
        self.hscroll.pack(fill=tk.X, pady=(2,2))
        self.hscroll.set(0.0, 1.0)   # 전체보기 상태

    def _init_axes(self):
        ax = self.ax
        ax.set_facecolor(P["plot_bg"])
        ax.tick_params(colors=P["t_mid"])
        ax.spines[:].set_color(P["border"])
        ax.grid(True, color=P["grid"], linestyle="--", alpha=0.6)
        ax.set_xlabel("Time (s)", color=P["t_mid"], fontsize=11)
        ax.set_ylabel("Freq (Hz)", color=P["t_mid"], fontsize=11)
        self.line_mr,  = ax.plot([], [], color=P["c_mr"],  alpha=0.6,
                                 linewidth=1.8, label="Guide (원곡보컬)")
        self.line_mic, = ax.plot([], [], color=P["c_mic"], linewidth=2.0,
                                 label="My Voice")
        self.line_cur  = ax.axvline(x=0, color="white", lw=1.2, alpha=0.5)
        lgd = ax.legend(facecolor=P["card"], edgecolor=P["border"],
                        labelcolor=P["t_hi"], loc="upper right", fontsize=11)
        lgd.get_frame().set_alpha(0.85)
        self.fig.tight_layout(pad=1.5)

    # ── 사이드 패널 ──
    def _build_side(self, parent):
        side = tk.Frame(parent, bg=P["panel"], width=280,
                        highlightbackground=P["border"], highlightthickness=1)
        side.pack(side=tk.RIGHT, fill=tk.Y, padx=(8,0))
        side.pack_propagate(False)

        def sep():
            tk.Frame(side, bg=P["border"], height=1).pack(
                fill=tk.X, padx=10, pady=4)

        # 구간 정보
        tk.Label(side, text="구간 정보", bg=P["panel"], fg=P["t_mid"],
                 font=FS).pack(anchor="w", padx=14, pady=(10,2))
        sep()
        self.lbl_sec = tk.Label(side, text="전체 모드",
                                bg=P["panel"], fg=P["t_hi"],
                                font=FB, wraplength=230, justify="left")
        self.lbl_sec.pack(anchor="w", padx=14, pady=4)

        sep()
        tk.Label(side, text="현재 위치", bg=P["panel"],
                 fg=P["t_mid"], font=FS).pack(anchor="w", padx=14, pady=(6,2))
        self.lbl_time = tk.Label(side, text="0.00 s",
                                 bg=P["panel"], fg=P["c_mr"],
                                 font=("Consolas",22,"bold"))
        self.lbl_time.pack(anchor="w", padx=14)

        sep()
        # 채점 결과
        tk.Label(side, text="채점 결과", bg=P["panel"],
                 fg=P["t_mid"], font=FS).pack(anchor="w", padx=14, pady=(6,2))
        score_row = tk.Frame(side, bg=P["panel"])
        score_row.pack(fill=tk.X, padx=14)
        self.lbl_score = tk.Label(score_row, text="—",
                                  bg=P["panel"], fg=P["c_ok"],
                                  font=("Consolas",34,"bold"))
        self.lbl_score.pack(side=tk.LEFT)
        tk.Label(score_row, text="점", bg=P["panel"],
                 fg=P["t_mid"], font=FB).pack(side=tk.LEFT, padx=(2,0), pady=(14,0))

        self.score_bar = ttk.Progressbar(
            side, style="S.Horizontal.TProgressbar",
            orient="horizontal", length=220,
            mode="determinate", maximum=100, value=0)
        self.score_bar.pack(padx=14, pady=(2,4))

        self.lbl_detail = tk.Label(side, text="",
                                   bg=P["panel"], fg=P["t_mid"],
                                   font=FS, justify="left", wraplength=230)
        self.lbl_detail.pack(anchor="w", padx=14, pady=(0,4))

        # 채점 기준 표시
        self.lbl_score_basis = tk.Label(
            side, text="채점 기준: 음원 전체 피치",
            bg=P["panel"], fg=P["t_low"], font=FS)
        self.lbl_score_basis.pack(anchor="w", padx=14, pady=(0,4))

        sep()
        self.lbl_hint = tk.Label(
            side,
            text=("💡 [구간 지정] 버튼 → 가이드 선\n"
                  "   클릭: 시작점 → 클릭: 끝점\n\n"
                  "   구간 안 우클릭: 해제\n"
                  "   [구간 해제] 버튼도 동일\n\n"
                  "   스크롤 휠로도 줌 가능"),
            bg=P["panel"], fg=P["t_low"], font=FS, justify="left")
        self.lbl_hint.pack(anchor="w", padx=14, pady=8)

        sep()
        # ── 테이크 목록 헤더 ──
        take_hdr = tk.Frame(side, bg=P["panel"])
        take_hdr.pack(fill=tk.X, padx=10, pady=(4,2))
        tk.Label(take_hdr, text="🎙 테이크 목록", bg=P["panel"],
                 fg=P["t_mid"], font=FS).pack(side=tk.LEFT)
        self.btn_merge_takes = tk.Button(
            take_hdr, text="🎵 완성본", command=self._merge_takes,
            bg=P["btn_vocal"], fg="#fff", activebackground=P["hover"],
            relief="flat", bd=0, font=FS, padx=6, pady=2,
            cursor="hand2", state="disabled")
        self.btn_merge_takes.pack(side=tk.RIGHT)

        # 스크롤 가능한 캔버스 (구간+테이크 트리)
        take_canvas_frame = tk.Frame(side, bg=P["panel"])
        take_canvas_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0,4))
        take_vsb = tk.Scrollbar(take_canvas_frame, orient=tk.VERTICAL,
                                bg=P["panel"], troughcolor=P["card"])
        take_vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.take_canvas = tk.Canvas(
            take_canvas_frame, bg=P["panel"], bd=0,
            highlightthickness=0, yscrollcommand=take_vsb.set)
        self.take_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        take_vsb.config(command=self.take_canvas.yview)
        self.take_inner = tk.Frame(self.take_canvas, bg=P["panel"])
        self._take_canvas_win = self.take_canvas.create_window(
            (0,0), window=self.take_inner, anchor="nw")
        self.take_inner.bind("<Configure>", lambda e: (
            self.take_canvas.configure(
                scrollregion=self.take_canvas.bbox("all")),
            self.take_canvas.itemconfig(
                self._take_canvas_win,
                width=self.take_canvas.winfo_width())))
        self.take_canvas.bind("<Configure>", lambda e:
            self.take_canvas.itemconfig(
                self._take_canvas_win, width=e.width))
        # 마우스 휠 스크롤
        self.take_canvas.bind("<MouseWheel>",
            lambda e: self.take_canvas.yview_scroll(
                int(-1*(e.delta/120)), "units"))

    # ── 하단 바 ──
    def _build_bottom(self):
        bar = tk.Frame(self.root, bg=P["panel"],
                       highlightbackground=P["border"], highlightthickness=2,
                       pady=10)
        bar.pack(fill=tk.X)
        left  = tk.Frame(bar, bg=P["panel"]); left.pack(side=tk.LEFT,  padx=16)
        right = tk.Frame(bar, bg=P["panel"]); right.pack(side=tk.RIGHT, padx=16)

        self.btn_play = Btn(left, "▶ 재생", self._toggle_play,
                            P["btn_play"], width=8)
        self.btn_play.pack(side=tk.LEFT, padx=4)
        self.btn_play.config(state="disabled")

        self.btn_rec = Btn(left, "● 녹음", self._toggle_record,
                           P["btn_rec"], width=8)
        self.btn_rec.pack(side=tk.LEFT, padx=4)
        self.btn_rec.config(state="disabled")

        self.btn_mark = Btn(left, "✂ 구간", self._start_marking,
                            P["btn_mark"], width=7)
        self.btn_mark.pack(side=tk.LEFT, padx=4)
        self.btn_mark.config(state="disabled")

        self.btn_clr = Btn(left, "✕ 해제", self._clear_marks,
                           P["btn_clr"], width=7)
        self.btn_clr.pack(side=tk.LEFT, padx=4)
        self.btn_clr.config(state="disabled")

        # 채점 버튼
        self.btn_score = Btn(left, "🎯 채점", self._do_score,
                             "#ccf0ff", fg="#003344", width=8)
        self.btn_score.pack(side=tk.LEFT, padx=4)
        self.btn_score.config(state="disabled")
        self.btn_rescore = self.btn_score   # 기존 코드 호환 별칭

        # 더미 속성 (참조 오류 방지)
        self.btn_analyze = self.btn_score
        self.btn_sep     = self.btn_score

        self.btn_save = Btn(right, "💾 저장", self._save_as,
                            P["btn_save"], fg="#002244", width=8)
        self.btn_save.pack(side=tk.RIGHT, padx=4)
        self.btn_save.config(state="disabled")

    # ─────────────────────────────────────────────────────────
    # 재생 모드
    # ─────────────────────────────────────────────────────────

    # ── [V9.7] UI 상태 및 버튼 상관관계 통합 제어 ──────────────────────
    def _update_ui_state(self, state="IDLE"):
        """상태(IDLE, BUSY, PLAYING, SCORING)에 따라 버튼 활성화를 제어합니다."""
        is_idle = (state == "IDLE")
        has_data = (self.data is not None)
        has_mark = (self.mark_start is not None and self.mark_end is not None)

        # 1. 파일 로드 버튼 (작업 중엔 잠금)
        self.btn_load = getattr(self, 'btn_load', None) # UI 빌드 전 참조 방지
        if hasattr(self, 'btn_yt'): self.btn_yt.config(state="normal" if is_idle else "disabled")

        # 2. 메인 액션 버튼 그룹
        act_btns = [self.btn_play, self.btn_rec, self.btn_mark, self.btn_score, self.btn_save]
        for b in act_btns:
            if b: b.config(state="normal" if (is_idle and has_data) else "disabled")

        # 3. [해제] 버튼 특수 로직: 아이들 상태 AND 구간 설정이 있을 때만 활성화
        if hasattr(self, 'btn_clr'):
            self.btn_clr.config(state="normal" if (is_idle and has_data and has_mark) else "disabled")

        # 4. 마킹 잠금 플래그 (재생/분석 중 차트 클릭 방지)
        self._marking_locked = not is_idle

        # 5. 상태바 표시
        if state == "BUSY":
            self._status("●  작업 중... (잠시만 기다려주세요)", P["c_warn"])
            self.root.config(cursor="wait")
        elif state == "SCORING":
            self._status("●  AI 분석 중...", P["c_mark"])
            self.root.config(cursor="wait")
        elif state == "PLAYING":
            self._status("▶  재생 중", P["c_ok"])
            self.root.config(cursor="")
        else:
            self._status("●  준비 완료", P["c_ok"] if has_data else P["dim"])
            self.root.config(cursor="")

    def _on_vol_l(self, val=None):
        """마이크 출력 볼륨 (0~100, 10단위)."""
        v = round(int(float(val)) / 10) * 10 if val is not None else self._sld_vol_l.get()
        v = max(0, min(100, v))
        self._sld_vol_l.set(v)
        self.vol_l = v / 100.0
        self._lbl_vol_l.config(text=str(v))
        self.engine.sd_set_volume(vol_l=self.vol_l)

    def _on_vol_r(self, val=None):
        """음원 출력 볼륨 (0~100, 10단위)."""
        v = round(int(float(val)) / 10) * 10 if val is not None else self._sld_vol_r.get()
        v = max(0, min(100, v))
        self._sld_vol_r.set(v)
        self.vol_r = v / 100.0
        self._lbl_vol_r.config(text=str(v))
        self.engine.sd_set_volume(vol_r=self.vol_r)

    def _on_mix(self, val=None):
        """입력 믹스 비율: -5=마이크100%, 0=5:5, +5=음원100% (10단위)."""
        v = round(int(float(val))) if val is not None else self._mix_slider.get()
        v = max(-5, min(5, v))
        self._mix_slider.set(v)
        mic_pct = (5 - v) * 10   # -5→100, 0→50, +5→0
        mus_pct = (5 + v) * 10   # -5→0,   0→50, +5→100
        self.vol_mic_in      = mic_pct / 100.0
        self._vol_mus_in     = mus_pct / 100.0
        self._lbl_mix.config(text=f"{mic_pct//10}:{mus_pct//10}")

    def _on_vol_master(self, val=None):
        pass   # 마스터 슬라이더 없음 — 호환용

    def _set_play_mode(self, mode):
        self.play_mode = mode
        sep_done = self.data and self.data.get("sep_done")

        if mode == "full":
            self.btn_mode_full.config(bg=P["btn_vocal"], fg="#fff")
            self.btn_mode_instr.config(bg=P["card"], fg=P["t_mid"])
            self.btn_mode_vocal.config(bg=P["card"], fg=P["t_mid"])
        elif mode == "instr":
            if not sep_done:
                messagebox.showinfo(
                    "보컬 분리 필요",
                    "반주만 재생하려면 먼저 [🎤 보컬 분리]를 실행해주세요.")
                self.play_mode = "full"
                return
            self.btn_mode_full.config(bg=P["card"], fg=P["t_mid"])
            self.btn_mode_instr.config(bg=P["btn_vocal"], fg="#fff")
            self.btn_mode_vocal.config(bg=P["card"], fg=P["t_mid"])
        else:  # vocal
            if not sep_done:
                messagebox.showinfo(
                    "보컬 분리 필요",
                    "보컬만 재생하려면 먼저 [🎤 보컬 분리]를 실행해주세요.")
                self.play_mode = "full"
                return
            self.btn_mode_full.config(bg=P["card"], fg=P["t_mid"])
            self.btn_mode_instr.config(bg=P["card"], fg=P["t_mid"])
            self.btn_mode_vocal.config(bg=P["btn_vocal"], fg="#fff")

    # ─────────────────────────────────────────────────────────
    # 자동 처리 (로드 직후: 음원 피치 분석 → 보컬 분리)
    # ─────────────────────────────────────────────────────────
    def _start_auto_process(self):
        """로드 완료 직후 자동으로 음원 분석 + 보컬 분리를 순서대로 실행.
        진행 상황을 모달 팝업으로 표시."""
        if not self.data:
            return

        # 진행 팝업 생성
        dlg = tk.Toplevel(self.root)
        dlg.title("음원 처리 중")
        dlg.geometry("380x160")
        dlg.configure(bg=P["bg"])
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)  # 닫기 버튼 비활성

        tk.Label(dlg, text="음원을 분석하고 있습니다…",
                 bg=P["bg"], fg=P["t_hi"], font=FB).pack(pady=(20, 8))
        self._auto_lbl = tk.Label(dlg, text="⏳ 음원 피치 분석 중…",
                                  bg=P["bg"], fg=P["c_mark"], font=FS)
        self._auto_lbl.pack()

        self._auto_bar_var = tk.IntVar(value=0)
        bar = ttk.Progressbar(dlg, style="S.Horizontal.TProgressbar",
                              orient="horizontal", length=320,
                              mode="determinate", maximum=100,
                              variable=self._auto_bar_var)
        bar.pack(pady=12)

        self._auto_dlg = dlg
        self._set_all_btns_disabled(True)
        self.root.update()

        threading.Thread(target=self._auto_process_thread, daemon=True).start()

    def _auto_process_thread(self):
        """백그라운드: 1) 음원 피치 분석  2) 보컬 분리 (demucs)."""
        data = self.data

        # ── 1단계: 음원 피치 분석 ─────────────────────────────
        self.root.after(0, lambda: self._auto_lbl.config(
            text="⏳ 음원 피치 분석 중…"))
        self.root.after(0, lambda: self._auto_bar_var.set(10))
        try:
            music_y  = data["music_y"]
            f0_music = self.engine._pitch(music_y)
            times    = librosa.times_like(f0_music, sr=self.engine.sr)
            n        = len(times)
            pad      = lambda a: (a[:n] if len(a) >= n
                                  else np.pad(a, (0, n - len(a))))
            data["times"]       = times
            data["music_pitch"] = np.nan_to_num(pad(f0_music)).astype(np.float32)
            data["mic_pitch"]   = np.zeros(n, dtype=np.float32)
            data["pitch_ready"] = True
        except Exception as e:
            print(f"[analysis] {e}")

        self.root.after(0, lambda: self._auto_bar_var.set(40))

        # ── 2단계: 보컬 분리 ──────────────────────────────────
        if DEMUCS_OK:
            self.root.after(0, lambda: self._auto_lbl.config(
                text="⏳ 보컬 분리 중… (수 분 소요, 잠시 쉬어가세요 ☕)"))
            self.root.after(0, lambda: self._auto_bar_var.set(45))

            ok = self.engine.run_separation(data)

            if ok:
                self.root.after(0, lambda: self._auto_bar_var.set(95))
            else:
                self.root.after(0, lambda: self._auto_lbl.config(
                    text="⚠ 보컬 분리 실패 — 음원 전체 피치로 채점합니다"))
        else:
            self.root.after(0, lambda: self._auto_lbl.config(
                text="ℹ demucs 미설치 — 음원 전체 피치로 채점합니다"))

        self.root.after(0, lambda: self._auto_bar_var.set(100))
        self.root.after(0, self._auto_process_done)

    def _auto_process_done(self):
        """자동 처리 완료 — 팝업 닫기 + 상태 업데이트."""
        data = self.data

        # 팝업 닫기
        try:
            self._auto_dlg.grab_release()
            self._auto_dlg.destroy()
        except Exception:
            pass

        if data.get("sep_done"):
            self.lbl_sep.config(
                text="✅ 보컬 분리 완료 — 반주만 모드 사용 가능",
                fg=P["c_ok"])
            self.lbl_score_basis.config(
                text="채점 기준: 원곡 보컬 피치 (분리 완료)",
                fg=P["c_ok"])
            self._set_play_mode("instr")
            self._status("●  준비 완료 — 녹음을 시작하거나 채점하세요", P["c_ok"])
        else:
            self.lbl_sep.config(
                text="음원 분석 완료 (보컬 미분리)",
                fg=P["t_mid"])
            self.lbl_score_basis.config(
                text="채점 기준: 음원 전체 피치",
                fg=P["t_low"])
            self._status("●  준비 완료 — 녹음을 시작하거나 채점하세요", P["c_ok"])

        self._refresh_graph()
        self._set_all_btns_disabled(False)

    # 음원 피치 분석 (내부용 — 레거시 호환)
    # ─────────────────────────────────────────────────────────
    def _run_analysis(self):
        """[🎵 음원 분석] 버튼 → 음원 피치 분석 후 차트 표시."""
        if not self.data:
            return
        if self.data.get("pitch_ready"):
            return

        self._set_all_btns_disabled(True)
        self.btn_analyze.config(text="⏳ 분석 중…", state="disabled",
                                bg="#555")
        self._status("⏳  음원 피치 분석 중… 잠시 기다려주세요", P["c_mark"])
        self.lbl_sep.config(text="음원 분석 완료 후 보컬 분리를 실행하세요",
                            fg=P["t_low"])

        # 진행 애니메이션
        self._analyze_anim_step = 0
        self._analyze_animate()

        self.root.update()
        threading.Thread(target=self._analysis_thread, daemon=True).start()

    def _analyze_animate(self):
        """음원 분석 중 진행 도트 애니메이션."""
        if not self.data or self.data.get("pitch_ready"):
            return
        dots = ["   ", ".  ", ".. ", "..."]
        self._analyze_anim_step = (self._analyze_anim_step + 1) % 4
        self.btn_analyze.config(
            text=f"⏳ 분석 중{dots[self._analyze_anim_step]}")
        self.root.after(500, self._analyze_animate)

    def _analysis_thread(self):
        """백그라운드: 음원 + 마이크 피치 분석."""
        data = self.data
        try:
            raw     = data.get("raw_data")
            music_y = data["music_y"]
            mic_y   = raw[:, 0].astype(np.float32) / 32768.0                       if raw is not None else None

            f0_music = self.engine._pitch(music_y)

            if mic_y is not None:
                f0_mic = self.engine._pitch(mic_y)
            else:
                f0_mic = np.zeros_like(f0_music)

            times = librosa.times_like(f0_music, sr=self.engine.sr)
            n     = len(times)
            pad   = lambda a: (a[:n] if len(a) >= n
                               else np.pad(a, (0, n - len(a))))
            data["times"]       = times
            data["mic_pitch"]   = np.nan_to_num(pad(f0_mic)).astype(np.float32)
            data["music_pitch"] = np.nan_to_num(pad(f0_music)).astype(np.float32)
            data["pitch_ready"] = True
        except Exception as e:
            print(f"[analysis] {e}")
        self.root.after(0, self._analysis_done)

    def _analysis_done(self):
        """분석 완료 후 메인 스레드 처리."""
        self._set_all_btns_disabled(False)
        if self.data and self.data.get("pitch_ready"):
            self._refresh_graph()
            self._status(
                "●  분석 완료 — 녹음을 시작하거나 채점하세요", P["c_ok"])
            self.lbl_sep.config(
                text="보컬 미분리 — [🎤 보컬 분리] 실행 권장",
                fg=P["t_low"])
        else:
            self._status("●  분석 실패", P["c_err"])
        self._refresh_btns()

    # 보컬 분리 (비동기)
    # ─────────────────────────────────────────────────────────
    def _run_separation_async(self):
        if not self.data:
            return
        if not DEMUCS_OK:
            import sys as _sys
            # 실제 import 에러 메시지 수집
            _err = ""
            try:
                import torch
            except Exception as e:
                _err += f"torch: {e}\n"
            try:
                import demucs.pretrained
            except Exception as e:
                _err += f"demucs: {e}\n"
            messagebox.showwarning(
                "보컬 분리 사용 불가",
                "보컬 분리 모듈 로드에 실패했습니다.\n\n"
                + (_err if _err else "알 수 없는 오류") +
                "\n설치 명령:\n"
                "pip install demucs-infer torch")
            return
        if self.data.get("sep_done"):
            messagebox.showinfo("완료", "이미 보컬 분리가 완료된 파일입니다.")
            return

        dur_min = int(self.data.get("duration", 0) // 60)
        dur_sec = int(self.data.get("duration", 0) % 60)
        ans = messagebox.askyesno(
            "보컬 분리 시작",
            f"곡 길이: {dur_min}분 {dur_sec}초\n\n"
            "보컬 분리는 CPU 기준 수 분이 소요됩니다.\n"
            "분리가 완료될 때까지 다른 기능은 사용할 수 없습니다.\n\n"
            "지금 시작할까요?")
        if not ans:
            return

        # 모든 버튼 비활성화
        self._set_all_btns_disabled(True)
        self.btn_sep.config(text="⏳ 분리 중…", state="disabled", bg="#555")
        self.lbl_sep.config(text="🎤 보컬 분리 중… ☕ 잠시 쉬어가세요",
                            fg=P["c_mark"])
        self._status("🎤  보컬 분리 중… (수 분 소요)", P["c_mark"])

        # 진행 애니메이션 시작
        self._sep_anim_step = 0
        self._sep_animate()

        self.root.update()
        threading.Thread(target=self._sep_thread, daemon=True).start()

    def _sep_animate(self):
        """보컬 분리 중 진행 도트 애니메이션."""
        if not self.data or self.data.get("sep_done") is not False:
            return
        dots = ["   ", ".  ", ".. ", "..."]
        self._sep_anim_step = (self._sep_anim_step + 1) % 4
        self.lbl_sep.config(
            text=f"🎤 보컬 분리 중{dots[self._sep_anim_step]}  ☕ 잠시 쉬어가세요")
        self.root.after(600, self._sep_animate)

    def _set_all_btns_disabled(self, disabled):
        """분석/분리 중 모든 조작 버튼 일괄 비활성/활성."""
        state = "disabled" if disabled else "normal"
        for btn in (self.btn_play, self.btn_rec, self.btn_mark,
                    self.btn_clr, self.btn_score, self.btn_save):
            btn.config(state=state)
        if not disabled:
            self._refresh_btns()

    def _sep_thread(self):
        ok = self.engine.run_separation(self.data)
        self.root.after(0, lambda: self._sep_done(ok))

    def _sep_done(self, ok):
        # 버튼 복구
        self._set_all_btns_disabled(False)
        if ok:
            self.lbl_sep.config(
                text="✅ 보컬 분리 완료 — 반주만 모드 사용 가능",
                fg=P["c_ok"])
            self.lbl_score_basis.config(
                text="채점 기준: 원곡 보컬 피치 (분리 완료)",
                fg=P["c_ok"])
            self.btn_sep.config(text="✅ 분리 완료", bg="#1a5c1a",
                                state="disabled")
            self._status("●  보컬 분리 완료 — 반주만 모드 사용 가능", P["c_ok"])
            self._refresh_graph()
            # 반주만 모드 자동 전환
            self._set_play_mode("instr")
            messagebox.showinfo(
                "보컬 분리 완료",
                "원곡 보컬 분리가 완료되었습니다! 🎉\n\n"
                "• 재생 모드가 [반주만]으로 전환되었습니다.\n"
                "• 채점 기준이 원곡 보컬 피치로 변경됩니다.")
        else:
            self.lbl_sep.config(text="❌ 보컬 분리 실패", fg=P["c_err"])
            self.btn_sep.config(text="🎤 보컬분리", bg=P["btn_vocal"],
                                state="normal")
            self._status("●  분리 실패", P["c_err"])
            messagebox.showwarning(
                "보컬 분리 실패",
                "demucs-infer 처리 중 오류가 발생했습니다.\n"
                "음원 채널 전체 피치로 채점합니다.")

    # ─────────────────────────────────────────────────────────
    # 파일 로드
    # ─────────────────────────────────────────────────────────
    def _load_path(self, path):
        self._update_ui_state("BUSY")
        """파일 경로를 직접 받아 로드 (커맨드라인 / 외부 호출용)."""
        self._status("Loading…", P["c_mark"])
        self.root.update()
        res = self.engine.load_audio(path)
        if res and "error" not in res:
            self.data = res
            fname = os.path.basename(path)
            self.lbl_file.config(
                text=f"{fname}  ·  {res['duration']:.1f}s",
                fg=P["t_hi"])
            self._hard_reset()
            self._reset_axes()
            c0, c1 = res.get("ch0_rms", 0), res.get("ch1_rms", 0)
            self.lbl_sec.config(
                text=f"L(마이크) RMS: {c0:.4f}\nR(음원)   RMS: {c1:.4f}")
            self.canvas.get_tk_widget().bind("<MouseWheel>", self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-4>",   self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-5>",   self._on_scroll)
            self._refresh_btns()
            self.root.after(200, self._start_auto_process)
        else:
            err = res.get("error") if res else "오류"
            messagebox.showerror("로드 실패", err)
            self._status("●  Error", "#ef5350")

    def _load_file(self):
        path = filedialog.askopenfilename(
            filetypes=[("Audio", "*.wav;*.mp3"), ("All", "*.*")])
        if not path: return
        self._status("Loading…", P["c_mark"])
        self.root.update()
        res = self.engine.load_audio(path)
        if res and "error" not in res:
            self.data = res
            self.lbl_file.config(
                text=f"{os.path.basename(path)}  ·  {res['duration']:.1f}s",
                fg=P["t_hi"])
            self._hard_reset()
            self._reset_axes()
            c0, c1 = res.get("ch0_rms", 0), res.get("ch1_rms", 0)
            self.lbl_sec.config(
                text=f"L(마이크) RMS: {c0:.4f}\nR(음원)   RMS: {c1:.4f}")
            self.canvas.get_tk_widget().bind("<MouseWheel>", self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-4>",   self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-5>",   self._on_scroll)
            self._status("●  로드 완료 — 음원 분석 중…", P["c_mark"])
            self._refresh_btns()
            self.root.after(200, self._start_auto_process)
        else:
            err = res.get("error") if res else "오류"
            messagebox.showerror("로드 실패", err)
            self._status("●  Error", "#ef5350")

    # ─────────────────────────────────────────────────────────
    # ─────────────────────────────────────────────────────────
    # 유튜브 로드
    # ─────────────────────────────────────────────────────────
    def _load_youtube(self):
        if not YTDLP_OK:
            messagebox.showwarning(
                "yt-dlp 미설치",
                "유튜브 기능을 사용하려면 yt-dlp를 설치하세요.\n\n"
                "pip install yt-dlp\n\n"
                "ffmpeg도 필요합니다 (PATH에 등록되어야 함)")
            return
        if self._yt_downloading:
            return

        # URL 입력 다이얼로그
        dlg = tk.Toplevel(self.root)
        dlg.title("유튜브에서 불러오기")
        dlg.geometry("520x220")
        dlg.configure(bg=P["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        tk.Label(dlg, text="📺  유튜브 URL 입력",
                 bg=P["bg"], fg=P["c_mr"],
                 font=("맑은 고딕", 13, "bold")).pack(pady=(18, 6))
        tk.Label(dlg, text="유튜브 영상 URL을 붙여넣으세요",
                 bg=P["bg"], fg=P["t_mid"], font=FS).pack()

        url_var = tk.StringVar()
        entry = tk.Entry(dlg, textvariable=url_var,
                         bg=P["card"], fg=P["t_hi"],
                         insertbackground=P["t_hi"],
                         relief="flat", font=FM, width=52)
        entry.pack(padx=24, pady=12, ipady=7)
        entry.focus()

        prog_lbl = tk.Label(dlg, text="", bg=P["bg"],
                            fg=P["c_mark"], font=FS)
        prog_lbl.pack()

        def do_download():
            url = url_var.get().strip()
            if not url:
                return
            btn_dl.config(state="disabled", text="다운로드 중…")
            prog_lbl.config(text="연결 중…")
            dlg.update()
            self._yt_downloading = True

            def progress_cb(pct):
                self.root.after(0, lambda: prog_lbl.config(
                    text=f"다운로드 중… {pct}%"))

            def _thread():
                path = self.engine.download_youtube(url, progress_cb)
                self.root.after(0, lambda: _done(path))

            def _done(path):
                self._yt_downloading = False
                dlg.destroy()
                if not path:
                    messagebox.showerror(
                        "다운로드 실패",
                        "오디오 다운로드에 실패했습니다.\n\n"
                        "• URL이 올바른지 확인하세요\n"
                        "• ffmpeg가 설치되어 있는지 확인하세요")
                    return
                # 다운받은 파일은 스테레오가 아니므로 모노 처리 특별 경로
                self._load_yt_audio(path)

            threading.Thread(target=_thread, daemon=True).start()

        btn_row = tk.Frame(dlg, bg=P["bg"])
        btn_row.pack(pady=4)
        btn_dl = tk.Button(btn_row, text="  ▶  다운로드  ",
                           command=do_download,
                           bg=P["btn_vocal"], fg="#fff",
                           activebackground=P["hover"],
                           relief="flat", bd=0, font=FB,
                           padx=12, pady=6, cursor="hand2")
        btn_dl.pack(side=tk.LEFT, padx=8)
        tk.Button(btn_row, text="취소", command=dlg.destroy,
                  bg=P["card"], fg=P["t_mid"],
                  activebackground=P["hover"],
                  relief="flat", bd=0, font=FS,
                  padx=10, pady=6, cursor="hand2").pack(side=tk.LEFT, padx=4)
        entry.bind("<Return>", lambda e: do_download())

    def _load_yt_audio(self, path):
        """유튜브에서 받은 모노/스테레오 오디오를 로드.
        쥬크박스 파일(L=마이크, R=음원)과 달리 음원 전체가 한 채널이므로
        채널 검증을 우회하고 음원 채널로 직접 사용.
        """
        self._status("로드 중…", P["c_mark"])
        self.root.update()
        try:
            from pydub import AudioSegment as AS
            seg = AS.from_file(path)
            if seg.frame_rate != self.engine.sr:
                seg = seg.set_frame_rate(self.engine.sr)

            # 모노/스테레오 모두 R채널에 음원, L채널은 0으로 초기화
            # → 녹음 시 L=마이크, R=음원 구조 유지
            mono_seg = seg.split_to_mono()[0]  # L or mono
            # 음원 평균값 (L+R)/2 or mono → R에 사용
            if seg.channels >= 2:
                mono_arr = (np.array(seg.get_array_of_samples())
                            .reshape((-1, 2))
                            .astype(np.float32)
                            .mean(axis=1))
            else:
                mono_arr = np.array(seg.get_array_of_samples()).astype(np.float32)

            n = len(mono_arr)
            # raw_data: L=0(마이크 빈 채널), R=음원
            raw = np.zeros((n, 2), dtype=np.int16)
            raw[:, 1] = np.clip(mono_arr, -32768, 32767).astype(np.int16)
            yf = raw.astype(np.float32) / 32768.0

            # 음원 채널 → temp_mr_full 저장
            from pydub import AudioSegment as _AS
            mr_pcm = raw[:, 1].tobytes()
            mr_seg = _AS(data=mr_pcm, sample_width=2,
                         frame_rate=self.engine.sr, channels=1)
            mr_seg.export(self.engine.temp_mr_full, format="wav")

            dur      = n / self.engine.sr
            n_frames = 1 + int(dur * self.engine.sr / 512)
            times    = np.linspace(0, dur, n_frames)

            self.data = {
                "file_path":    path,
                "duration":     dur,
                "times":        times,
                "mic_pitch":    np.zeros(n_frames, dtype=np.float32),
                "music_pitch":  np.zeros(n_frames, dtype=np.float32),
                "mic_y":        yf[:, 0].copy(),   # 빈 L채널
                "music_y":      yf[:, 1].copy(),   # 음원 R채널
                "vocal_pitch":  None,
                "vocal_y":      None,
                "instr_y":      None,
                "sep_done":     False,
                "pitch_ready":  False,
                "orig_sr":      self.engine.sr,
                "raw_data":     raw.copy(),
                "ch0_rms":      0.0,
                "ch1_rms":      float(np.sqrt(np.mean(yf[:,1]**2))),
                "yt_source":    True,
            }
            import os as _os
            fname = _os.path.basename(path)
            self.lbl_file.config(
                text=f"📺 {fname}  ·  {dur:.1f}s",
                fg=P["c_mr"])
            self._hard_reset()
            self._reset_axes()
            self.lbl_sec.config(
                text=f"유튜브 음원\nR(음원) RMS: {self.data['ch1_rms']:.4f}")
            self.canvas.get_tk_widget().bind("<MouseWheel>", self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-4>",   self._on_scroll)
            self.canvas.get_tk_widget().bind("<Button-5>",   self._on_scroll)
            self._refresh_graph()
            self._status("●  로드 완료 — 음원 분석 중…", P["c_mark"])
            self._refresh_btns()
            self.root.after(200, self._start_auto_process)
        except Exception as e:
            messagebox.showerror("로드 실패", str(e))
            self._status("●  Error", "#ef5350")

    # ─────────────────────────────────────────────────────────
    # 줌
    # ─────────────────────────────────────────────────────────
    def _zoom_in(self):
        if not self.data: return
        xl, xr = self.ax.get_xlim()
        cx = (xl+xr)/2; hw = (xr-xl)/2
        nw = max(hw*0.6, 0.5)
        self.ax.set_xlim(max(0, cx-nw), min(self.data["duration"], cx+nw))
        self._sync_hscroll(); self.canvas.draw()

    def _zoom_out(self):
        if not self.data: return
        xl, xr = self.ax.get_xlim()
        cx = (xl+xr)/2; hw = (xr-xl)/2
        nw = min(hw/0.6, self.data["duration"]/2)
        self.ax.set_xlim(max(0, cx-nw), min(self.data["duration"], cx+nw))
        self._sync_hscroll(); self.canvas.draw()

    def _zoom_reset(self):
        if not self.data: return
        self.ax.set_xlim(0, self.data["duration"])
        self._sync_hscroll(); self.canvas.draw()

    def _sync_hscroll(self):
        if not self.data: return
        dur = self.data["duration"]
        xl, xr = self.ax.get_xlim()
        if dur > 0:
            lo = max(0.0, xl / dur)
            hi = min(1.0, xr / dur)
        else:
            lo, hi = 0.0, 1.0
        self.hscroll.set(lo, hi)

    def _on_hscroll_sb(self, action, *args):
        """ttk.Scrollbar 콜백."""
        if not self.data: return
        dur = self.data["duration"]
        xl, xr = self.ax.get_xlim()
        span = xr - xl
        lo, hi = float(self.hscroll.get()[0]), float(self.hscroll.get()[1])
        if action == "moveto":
            lo = float(args[0])
            lo = max(0.0, min(1.0 - span/dur, lo))
            hi = lo + span / dur
        elif action == "scroll":
            delta = int(args[0]) * (span * 0.2)
            lo = max(0.0, min(1.0 - span/dur, xl/dur + delta/dur))
            hi = lo + span / dur
        nl = lo * dur; nr = hi * dur
        self.ax.set_xlim(nl, nr)
        self.hscroll.set(lo, hi)
        self.canvas.draw()

    def _on_scroll(self, event):
        if not self.data: return
        delta = getattr(event, "delta", 0)
        if delta == 0: delta = 120 if event.num == 4 else -120
        if delta > 0: self._zoom_in()
        else:         self._zoom_out()

    # ─────────────────────────────────────────────────────────
    # 구간 지정
    # ─────────────────────────────────────────────────────────
    def _start_marking(self):
        if not self.data or self._ms == MS.DONE: return
        if self._ms in (MS.GUIDE1, MS.GUIDE2):
            self._cancel_guide(); return
        self._ms = MS.GUIDE1
        self.btn_mark.config(text="✂ 지정취소", bg="#b04000")
        self.lbl_sec.config(text="그래프 위 클릭:\n시작점 설정")
        xl, xr = self.ax.get_xlim()
        self._guide_line = self.ax.axvline(
            x=(xl+xr)/2, color=P["c_guide"], lw=1.5, linestyle="-", alpha=0.85)
        self._mouse_cid = self.canvas.mpl_connect(
            "motion_notify_event", self._on_guide_move)
        self.canvas.draw()

    def _cancel_guide(self):
        self._disconnect_guide()
        if self._guide_line:
            try: self._guide_line.remove()
            except: pass
            self._guide_line = None
        self._ms = MS.IDLE
        self.btn_mark.config(text="✂ 구간", bg=P["btn_mark"])
        self.lbl_sec.config(text="전체 모드")
        self._refresh_btns(); self.canvas.draw()

    def _disconnect_guide(self):
        if self._mouse_cid:
            self.canvas.mpl_disconnect(self._mouse_cid)
            self._mouse_cid = None

    def _on_guide_move(self, event):
        if not self._guide_line or event.inaxes != self.ax: return
        if event.xdata is None: return
        self._guide_line.set_xdata([event.xdata])
        self.canvas.draw_idle()

    # ─────────────────────────────────────────────────────────
    # 그래프 클릭
    # ─────────────────────────────────────────────────────────
    def _on_click(self, event):
        if getattr(self, '_marking_locked', False): return
        if not self.data or event.inaxes != self.ax: return
        if self.is_playing: return
        x = event.xdata
        if x is None: return

        if event.button == 3:
            if self._ms == MS.DONE and self.mark_start <= x <= self.mark_end:
                self._clear_marks()
            elif self._ms in (MS.GUIDE1, MS.GUIDE2):
                self._cancel_guide()
            return
        if event.button != 1: return

        if self._ms == MS.GUIDE1:
            self.mark_start = x
            ln = self.ax.axvline(x=x, color=P["c_mark"],
                                 lw=1.5, linestyle="--", alpha=0.9)
            self._mark_lines.append(ln)
            self._ms = MS.GUIDE2
            self.lbl_sec.config(
                text=f"시작  {x:.2f}s\n그래프 클릭:\n끝점 설정")
            self.canvas.draw(); return

        if self._ms == MS.GUIDE2:
            if x < self.mark_start:
                x, self.mark_start = self.mark_start, x
                self._mark_lines[-1].set_xdata([self.mark_start])
            self.mark_end = x
            self._update_ui_state("IDLE")
            self._disconnect_guide()
            if self._guide_line:
                try: self._guide_line.remove()
                except: pass
                self._guide_line = None
            ln = self.ax.axvline(x=self.mark_end, color=P["c_mark"],
                                 lw=1.5, linestyle="--", alpha=0.9)
            self._mark_lines.append(ln)
            self._mark_span = self.ax.axvspan(
                self.mark_start, self.mark_end,
                color=P["c_mark"], alpha=0.10)
            self._ms = MS.DONE
            self.btn_mark.config(text="✂ 구간", bg=P["btn_mark"])
            dur = self.mark_end - self.mark_start
            self.lbl_sec.config(
                text=f"시작  {self.mark_start:.2f}s\n끝    {self.mark_end:.2f}s\n길이  {dur:.2f}s")
            self.ax.set_xlim(self.mark_start, self.mark_end)
            self._refresh_graph()
            self._refresh_btns()
            self.canvas.draw(); return

        if self._ms == MS.DONE: return

    # ─────────────────────────────────────────────────────────
    # 구간 해제
    # ─────────────────────────────────────────────────────────
    def _clear_marks(self):
        self._cancel_guide()
        self._erase_mark_visuals()
        self.mark_start = None; self.mark_end = None
        self._update_ui_state("IDLE")
        self._ms = MS.IDLE
        self.lbl_sec.config(text="전체 모드")
        if self.data:
            self.ax.set_xlim(0, self.data["duration"])
            self._refresh_graph()
        self._refresh_btns(); self.canvas.draw()

    def _hard_reset(self):
        self._cancel_guide()
        self._erase_mark_visuals()
        self._clear_err_patches()
        self.mark_start = None; self.mark_end = None
        self._ms = MS.IDLE
        self.play_mode = "full"
        self.btn_mode_full.config(bg=P["btn_vocal"], fg="#fff")
        self.btn_mode_instr.config(bg=P["card"], fg=P["t_mid"])
        self.btn_mode_vocal.config(bg=P["card"], fg=P["t_mid"])
        self.lbl_sec.config(text="전체 모드")
        self.lbl_score.config(text="—", fg=P["c_ok"])
        self.lbl_detail.config(text="")
        self.score_bar["value"] = 0
        if DEMUCS_OK:
            self.btn_sep.config(text="🎤 보컬분리", bg=P["btn_vocal"],
                                state="disabled")
        self.btn_score.config(state="disabled", text="🎯 채점")

        self.btn_merge_takes.config(state="disabled")
        if hasattr(self, "take_inner"):
            for w in self.take_inner.winfo_children():
                w.destroy()
        self._refresh_btns()

    def _erase_mark_visuals(self):
        for ln in self._mark_lines:
            try: ln.remove()
            except: pass
        self._mark_lines = []
        if self._mark_span:
            try: self._mark_span.remove()
            except: pass
        self._mark_span = None

    def _draw_marks(self):
        """구간 시작/끝 선과 영역을 다시 그립니다 (테이크 목록에서 구간 선택 시)."""
        self._erase_mark_visuals()
        if self.mark_start is None or self.mark_end is None:
            self.canvas.draw()
            return
        ln1 = self.ax.axvline(x=self.mark_start, color=P["c_mark"],
                             lw=1.5, linestyle="--", alpha=0.9)
        self._mark_lines.append(ln1)
        ln2 = self.ax.axvline(x=self.mark_end, color=P["c_mark"],
                              lw=1.5, linestyle="--", alpha=0.9)
        self._mark_lines.append(ln2)
        self._mark_span = self.ax.axvspan(
            self.mark_start, self.mark_end,
            color=P["c_mark"], alpha=0.10)
        self.canvas.draw()

    # ─────────────────────────────────────────────────────────
    # 버튼 상태
    # ─────────────────────────────────────────────────────────
    def _refresh_btns(self):
        ok  = self.data is not None
        sec = (self._ms == MS.DONE)
        self.btn_play.config(
            state="normal" if ok else "disabled",
            text="▶ 구간재생" if sec else "▶ 재생",
            bg=P["btn_play"])
        self.btn_rec.config(
            state="normal" if ok else "disabled",
            text="● 구간녹음" if sec else "● 녹음",
            bg=P["btn_rec"])
        self.btn_mark.config(
            state="normal" if (ok and self._ms != MS.DONE) else
                  ("disabled" if self._ms == MS.DONE else "normal"),
            text="✂ 구간" if self._ms not in (MS.GUIDE1, MS.GUIDE2)
                 else "✂ 지정취소",
            bg=P["btn_mark"] if self._ms not in (MS.GUIDE1, MS.GUIDE2)
               else "#b04000")
        self.btn_clr.config(state="normal" if sec else "disabled")
        self.btn_score.config(state="normal" if ok else "disabled")
        self.btn_save.config(state="normal" if ok else "disabled")


    # ─────────────────────────────────────────────────────────
    # 그래프 그리기
    # ─────────────────────────────────────────────────────────
    def _reset_axes(self):
        if not self.data: return
        self.ax.set_xlim(0, self.data["duration"])
        self.ax.set_ylim(0, 600)
        self.line_mr.set_data([], [])
        self.line_mic.set_data([], [])
        self.line_cur.set_xdata([0])
        self.canvas.draw()

    def _refresh_graph(self):
        if not self.data: return
        if self._ms == MS.DONE:
            m = ((self.data["times"] >= self.mark_start) &
                 (self.data["times"] <= self.mark_end))
        else:
            m = np.ones(len(self.data["times"]), dtype=bool)
        t = self.data["times"][m]
        self.line_mr.set_data(t,  self.data["music_pitch"][m])
        self.line_mic.set_data(t, self.data["mic_pitch"][m])
        self.canvas.draw()

    def _clear_graph(self):
        self.line_mr.set_data([], [])
        self.line_mic.set_data([], [])
        self.canvas.draw()

    def _draw_err_patches(self, spans):
        self._clear_err_patches()
        for t0, t1 in spans:
            p = self.ax.axvspan(t0, t1, color=P["c_err"], alpha=0.22, zorder=1)
            self._err_patches.append(p)
        self.canvas.draw()

    def _clear_err_patches(self):
        for p in self._err_patches:
            try: p.remove()
            except: pass
        self._err_patches = []

    # ─────────────────────────────────────────────────────────
    # 재생
    # ─────────────────────────────────────────────────────────
    def _toggle_play(self):
        if self.is_playing: self._stop_play()
        else:               self._start_play()

    def _start_play(self):
        if not self.data: return
        sec   = (self._ms == MS.DONE)
        start = self.mark_start if sec else 0.0
        self.play_end = self.mark_end if sec else self.data["duration"]

        # 재생 모드에 따라 재생할 버퍼 선택 (보컬+반주 / 반주만 / 보컬만)
        play_raw = self.data["raw_data"]
        if self.play_mode == "instr" and self.data.get("raw_data_instr") is not None:
            play_raw = self.data["raw_data_instr"]
        elif self.play_mode == "vocal" and self.data.get("raw_data_vocal") is not None:
            play_raw = self.data["raw_data_vocal"]

        self._clear_graph()
        try:
            self.engine.sd_play(
                play_raw, self.engine.sr,
                int(start * self.engine.sr),
                self.vol_l, self.vol_r, self.vol_master)
        except Exception as e:
            messagebox.showerror("재생 오류", str(e)); return

        self.is_playing = True
        self.play_start = start
        self.btn_play.config(text="⏹ 정지", bg="#ffc0c0", fg="#7a0000")
        self.btn_rec.config(state="disabled")
        self.btn_clr.config(state="disabled")
        self._animate()

    def _stop_play(self):
        self.engine.sd_stop()
        self.is_playing = False
        self._refresh_graph(); self.canvas.draw()
        self._refresh_btns()

    def _animate(self):
        if not self.is_playing: return
        if not self.engine.sd_is_playing():
            self._stop_play(); return
        pos = self.engine.sd_pos_seconds(self.engine.sr)
        if pos >= self.play_end:
            self._stop_play(); return
        t = self.data["times"]
        m = t <= pos
        if self._ms == MS.DONE: m &= t >= self.mark_start
        self.line_mr.set_data(t[m],  self.data["music_pitch"][m])
        self.line_mic.set_data(t[m], self.data["mic_pitch"][m])
        self.line_cur.set_xdata([pos])
        self.canvas.draw()
        self.lbl_time.config(text=f"{pos:.2f} s")
        self.root.after(30, self._animate)

    # ─────────────────────────────────────────────────────────
    # 녹음
    # ─────────────────────────────────────────────────────────
    def _toggle_record(self):
        # 녹음 중이면 중단
        if self._rec_stop_event is not None:
            self._rec_stop_event.set()
            return

        # 구간 지정된 경우 카운트다운 후 녹음
        if self._ms == MS.DONE:
            self._start_countdown()
        else:
            self._start_record_now()

    def _start_countdown(self, count=5):
        """구간 녹음 전 5초 카운트다운 — 차트 중앙에 크게 표시."""
        if count == 5:
            # 첫 호출: 버튼 전부 비활성
            self.btn_rec.config(bg="#ffe0b0", fg="#7a3000", state="disabled")
            self.btn_play.config(state="disabled")
            self.btn_mark.config(state="disabled")
            self.btn_score.config(state="disabled")
            self.btn_save.config(state="disabled")
            self.btn_clr.config(state="disabled")
            # 차트 위 카운트다운 텍스트 오브젝트 생성
            xl, xr = self.ax.get_xlim()
            yl, yr = self.ax.get_ylim()
            cx = (xl + xr) / 2; cy = (yl + yr) / 2
            self._cd_text = self.ax.text(
                cx, cy, "", fontsize=72, color="#ffe066",
                ha="center", va="center", alpha=0.85,
                fontweight="bold", zorder=10,
                bbox=dict(boxstyle="round,pad=0.3",
                          fc="#0a0f1e", ec="#ffe066", alpha=0.7))

        if count > 0:
            self.btn_rec.config(text=f"● {count}")
            self._status(f"  {'█'*(6-count)}{'░'*(count-1)}  {count}초 후 녹음 시작…",
                         P["c_mark"])
            self.lbl_sec.config(text=f"준비하세요!  {'♩' * count}")
            # 차트 중앙 숫자 업데이트
            self._cd_text.set_text(str(count))
            self.canvas.draw_idle()
            self.root.after(1000, lambda: self._start_countdown(count - 1))
        else:
            # 카운트다운 끝 → 오버레이 즉시 제거 후 녹음 시작
            if hasattr(self, "_cd_text") and self._cd_text:
                try: self._cd_text.remove()
                except Exception: pass
                self._cd_text = None
            self._status("🎤  스타트!", "#ef5350")
            self.lbl_sec.config(text="녹음 중… (■ 중단 버튼으로 정지)")
            self.canvas.draw_idle()
            self._start_record_now()

    def _start_record_now(self):
        """실제 녹음 시작."""
        import copy
        self._rec_backup = copy.deepcopy(self.data) if self.data else None
        self._rec_stop_event = threading.Event()

        self.btn_rec.config(text="■ 중단", bg="#ffc0c0", fg="#7a0000", state="normal")
        self.btn_play.config(state="disabled")
        self.btn_clr.config(state="disabled")
        self.btn_save.config(state="disabled")
        self.btn_mark.config(state="disabled")
        self.btn_sep.config(state="disabled")
        self.btn_score.config(state="disabled")
        self._status("●  REC", "#ef5350")
        self.lbl_sec.config(text="녹음 중… (■ 중단 버튼으로 정지)")
        # 음원 차트 유지, 마이크 라인 초기화, 가이드라인 시작점으로
        self.line_mic.set_data([], [])
        self._rt_mic_t  = []
        self._rt_mic_f0 = []
        sec = (self._ms == MS.DONE)
        self._rec_t0 = self.mark_start if sec else 0.0
        self.line_cur.set_xdata([self._rec_t0])
        self.canvas.draw()
        self.is_recording = True
        self._rec_animate()   # 가이드라인 애니메이션 시작
        threading.Thread(target=self._rec_thread, daemon=True).start()

    def _rec_animate(self):
        """녹음 중 가이드라인 + 실시간 마이크 피치 애니메이션."""
        if not self.is_recording:
            return
        pos = self.engine.sd_pos_seconds(self.engine.sr)
        # 가이드라인 이동
        self.line_cur.set_xdata([pos])
        # 실시간 마이크 피치 업데이트
        if self._rt_mic_t:
            self.line_mic.set_data(list(self._rt_mic_t), list(self._rt_mic_f0))
        # 현재 위치가 화면 밖이면 차트 자동 스크롤
        xl, xr = self.ax.get_xlim()
        if pos > xr - (xr - xl) * 0.1:
            span = xr - xl
            self.ax.set_xlim(pos - span * 0.1, pos + span * 0.9)
            self._sync_hscroll()
        self.lbl_time.config(text=f"{pos:.2f} s")
        self.canvas.draw_idle()
        self.root.after(40, self._rec_animate)

    def _rec_thread(self):
        sec = (self._ms == MS.DONE)
        s   = self.mark_start if sec else 0.0
        e   = self.mark_end   if sec else self.data["duration"]

        def _rt_cb(t_sec, f0):
            """실시간 피치 콜백 — UI 업데이트는 after()로."""
            self._rt_mic_t.append(t_sec)
            self._rt_mic_f0.append(f0)
            self.root.after(0, self._rec_rt_update)

        # 재생 모드에 따라 녹음 시 재생·R채널로 쓸 음원 선택 (마이크+반주 / 마이크+보컬 / 마이크+전체)
        raw_for_record = self.data["raw_data"]
        if self.play_mode == "instr" and self.data.get("raw_data_instr") is not None:
            raw_for_record = self.data["raw_data_instr"]
        elif self.play_mode == "vocal" and self.data.get("raw_data_vocal") is not None:
            raw_for_record = self.data["raw_data_vocal"]

        pcm, pitch, aborted = self.engine.record_section(
            s, e, raw_for_record,
            self.vol_mic_in, self._vol_mus_in, self.vol_master,
            self._rec_stop_event, rt_callback=_rt_cb)
        self._rec_stop_event = None
        ok = pcm is not None
        if ok and self.vol_mic_in != 1.0:
            # 마이크 입력 gain 적용
            pcm = np.clip(
                pcm.astype(np.float32) * self.vol_mic_in,
                -32768, 32767).astype(np.int16)
            pitch = self.engine._pitch(pcm.astype(np.float32) / 32768.0)
        if ok and not aborted:
            self.data = self.engine.merge(self.data, s, e, pcm, pitch, raw_used=raw_for_record)
            self.root.after(0, lambda: self._finish_rec(True, False))
        elif ok and aborted:
            self.root.after(0, lambda: self._finish_rec_aborted(s, e, pcm, pitch, raw_for_record))
        else:
            self.root.after(0, lambda: self._finish_rec(False, False))

    def _rec_rt_update(self):
        """실시간 피치 콜백 — _rec_animate가 처리하므로 패스."""
        pass

    def _finish_rec(self, ok, aborted=False):
        self.is_recording = False
        if ok:
            self._refresh_graph()
            self._status("●  녹음 완료  ·  [🎯 채점하기]를 눌러주세요", P["c_ok"])
        else:
            self._status("●  Rec Failed", "#ef5350")
            messagebox.showwarning("실패", "녹음 중 오류가 발생했습니다.")
        if self._ms == MS.DONE:
            dur = self.mark_end - self.mark_start
            self.lbl_sec.config(
                text=f"시작  {self.mark_start:.2f}s\n끝    {self.mark_end:.2f}s\n길이  {dur:.2f}s")
        else:
            self.lbl_sec.config(text="전체 모드")
        self._rec_backup = None
        self._refresh_take_list()
        self._refresh_btns()

    def _finish_rec_aborted(self, s, e, pcm, pitch, raw_used=None):
        self.is_recording = False
        """녹음 중단 시: 저장 / 버리기 선택."""
        recorded_sec = len(pcm) / self.engine.sr
        msg = (f"녹음이 중단되었습니다.\n"
               f"녹음된 구간: {recorded_sec:.1f}초\n\n"
               f"이 녹음을 저장할까요?")
        ans = messagebox.askyesno("녹음 중단", msg,
                                  icon="question",
                                  default=messagebox.NO)
        if ans:
            # 저장: 중단 시점까지의 데이터 병합 (재생 모드에 맞는 R채널 반영)
            self.data = self.engine.merge(self.data, s, e, pcm, pitch, raw_used=raw_used)
            self._finish_rec(True)
        else:
            # 버리기: 백업으로 복구
            if self._rec_backup is not None:
                self.data = self._rec_backup
            self._rec_backup = None
            self._refresh_graph()
            self._status("●  녹음 취소됨", P["t_mid"])
            if self._ms == MS.DONE:
                dur = self.mark_end - self.mark_start
                self.lbl_sec.config(
                    text=f"시작  {self.mark_start:.2f}s\n끝    {self.mark_end:.2f}s\n길이  {dur:.2f}s")
            else:
                self.lbl_sec.config(text="전체 모드")
            self._refresh_btns()


    # ─────────────────────────────────────────────────────────
    # 채점 (피치 분석 포함)
    # ─────────────────────────────────────────────────────────
    def _do_score(self):
        self._update_ui_state("SCORING")
        """채점하기 버튼 → 피치 미분석이면 먼저 분석 후 채점."""
        if not self.data:
            return
        if not self.data.get("pitch_ready", False):
            self.btn_score.config(state="disabled", text="⏳ 분석 중…")
            self.btn_rec.config(state="disabled")
            self.btn_play.config(state="disabled")
            threading.Thread(target=self._score_with_analysis, daemon=True).start()
        else:
            self._run_score()
            self._status("●  채점 완료", P["c_ok"])

    def _score_with_analysis(self):
        """백그라운드: 피치 분석 후 채점."""
        data = self.data
        try:
            raw = data.get("raw_data")
            if raw is not None:
                mic_y   = raw[:, 0].astype(np.float32) / 32768.0
                music_y = data["music_y"]

                self.root.after(0, lambda: self._status("⏳  마이크 피치 분석…", P["c_mark"]))
                f0_mic = self.engine._pitch(mic_y)

                self.root.after(0, lambda: self._status("⏳  음원 피치 분석…", P["c_mark"]))
                f0_music = self.engine._pitch(music_y)

                times = librosa.times_like(f0_music, sr=self.engine.sr)
                n = len(times)
                pad = lambda a: a[:n] if len(a) >= n else np.pad(a, (0, n - len(a)))
                data["times"]       = times
                data["mic_pitch"]   = np.nan_to_num(pad(f0_mic)).astype(np.float32)
                data["music_pitch"] = np.nan_to_num(pad(f0_music)).astype(np.float32)
                data["pitch_ready"] = True
        except Exception as e:
            print(f"[score_analysis] {e}")
        self.root.after(0, self._after_analysis_score)

    def _after_analysis_score(self):
        """분석 완료 후 메인 스레드: 그래프 업데이트 + 채점."""
        self._refresh_graph()
        self._status("⏳  채점 중…", P["c_mark"])
        self.root.update()
        self._run_score()
        self._status("●  채점 완료", P["c_ok"])
        self.btn_score.config(state="normal", text="🎯 채점")
        self._refresh_btns()

    # ─────────────────────────────────────────────────────────
    # 채점 (내부)
    # ─────────────────────────────────────────────────────────
    def _run_score(self):
        if not self.data: return
        if self._ms == MS.DONE:
            m   = ((self.data["times"] >= self.mark_start) &
                   (self.data["times"] <= self.mark_end))
            mic = self.data["mic_pitch"][m]
            ref = self.data["music_pitch"][m]   # 보컬 분리 됐으면 보컬 피치
            t   = self.data["times"][m]
        else:
            mic = self.data["mic_pitch"]
            ref = self.data["music_pitch"]
            t   = self.data["times"]

        res = analyse_score(mic, ref, t)
        if res is None:
            self.lbl_score.config(text="—", fg=P["t_mid"])
            self.lbl_detail.config(text="분석 데이터 부족")
            self.score_bar["value"] = 0
            return

        score = res["total"]
        color = (P["c_ok"]  if score >= 80 else
                 P["c_mark"] if score >= 55 else P["c_err"])
        self.lbl_score.config(text=str(score), fg=color)
        self.score_bar["value"] = score

        sep_label = "원곡 보컬" if self.data.get("sep_done") else "음원 전체"
        detail = (
            f"[{sep_label} 기준]\n"
            f"음정 오류  {res['pitch_errors']:3d} 프레임  −{res['pitch_deduct']}점\n"
            f"묵음 오류  {res['silence_errors']:3d} 프레임  −{res['silence_deduct']}점\n"
            f"틀린 구간  {len(res['error_spans'])}곳"
        )
        self.lbl_detail.config(text=detail, fg=P["t_mid"])
        self._draw_err_patches(res["error_spans"])

        # 현재 구간에 해당하는 선택된 테이크 score 업데이트
        if self.data and "segments" in self.data:
            for seg in self.data["segments"]:
                if self._ms == MS.DONE:
                    if abs(seg["start"] - self.mark_start) < 0.5:
                        for tk_ in seg["takes"]:
                            if tk_["selected"]:
                                tk_["score"] = score
                        break
                else:
                    for tk_ in seg["takes"]:
                        if tk_["selected"]:
                            tk_["score"] = score
            self._refresh_take_list()

    # ─────────────────────────────────────────────────────────
    # 테이크 관리
    # ─────────────────────────────────────────────────────────
    def _refresh_take_list(self):
        """세그먼트/테이크 트리 갱신."""
        if not hasattr(self, "take_inner"):
            return
        # 기존 위젯 제거
        for w in self.take_inner.winfo_children():
            w.destroy()

        segments = (self.data or {}).get("segments", [])
        has_any  = bool(segments)

        for seg_idx, seg in enumerate(segments):
            # ── 구간 헤더 ──
            seg_frame = tk.Frame(self.take_inner, bg=P["card"],
                                 highlightbackground=P["border"],
                                 highlightthickness=1)
            seg_frame.pack(fill=tk.X, pady=(4,0), padx=2)

            hdr = tk.Frame(seg_frame, bg=P["card"])
            hdr.pack(fill=tk.X, padx=6, pady=4)

            dur       = round(seg["end"] - seg["start"], 1)
            label_str = f"  [{seg['label']}]" if seg.get("label") else ""
            seg_title = (f"▸ {seg['start']:.1f}s ~ {seg['end']:.1f}s"
                         f"  ({dur}s){label_str}")
            tk.Label(hdr, text=seg_title, bg=P["card"],
                     fg=P["t_hi"], font=FS,
                     anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)

            # 구간 이름 버튼
            def _rename_seg(s=seg):
                self._rename_segment(s)
            tk.Button(hdr, text="✏", command=_rename_seg,
                      bg=P["card"], fg=P["t_low"],
                      relief="flat", bd=0, font=FS,
                      cursor="hand2").pack(side=tk.RIGHT, padx=2)

            # 구간 클릭 → 해당 구간 마킹
            def _sel_seg(s=seg):
                self.mark_start = s["start"]
                self.mark_end   = s["end"]
                self._ms        = MS.DONE
                self._draw_marks()
                self._refresh_btns()
            seg_frame.bind("<Button-1>", lambda e, s=seg: _sel_seg(s))
            hdr.bind("<Button-1>",       lambda e, s=seg: _sel_seg(s))

            # ── 테이크 행들 ──
            for tk_idx, take in enumerate(seg["takes"]):
                self._build_take_row(seg_frame, seg, seg_idx, tk_idx, take)

        self.btn_merge_takes.config(
            state="normal" if has_any else "disabled")

        # 캔버스 스크롤 영역 업데이트
        self.take_inner.update_idletasks()
        self.take_canvas.configure(
            scrollregion=self.take_canvas.bbox("all"))

    def _build_take_row(self, parent, seg, seg_idx, tk_idx, take):
        """테이크 한 행 위젯 생성."""
        row = tk.Frame(parent, bg=P["bg"])
        row.pack(fill=tk.X, padx=6, pady=1)

        # 라디오버튼 (선택)
        var_key = f"seg_{seg_idx}_sel"
        if not hasattr(self, "_take_vars"):
            self._take_vars = {}
        if var_key not in self._take_vars:
            self._take_vars[var_key] = tk.IntVar(
                value=self._selected_take_idx(seg))
        var = self._take_vars[var_key]
        var.set(self._selected_take_idx(seg))

        rb = tk.Radiobutton(
            row, variable=var, value=tk_idx,
            bg=P["bg"], activebackground=P["bg"],
            selectcolor=P["btn_vocal"],
            command=lambda si=seg_idx, ti=tk_idx: self._select_take(si, ti))
        rb.pack(side=tk.LEFT)

        score_str = f"{take['score']}점" if take["score"] is not None else "—"
        info = (f"Take {take['take_num']}  "
                f"{take['recorded_at']}  {score_str}")
        tk.Label(row, text=info, bg=P["bg"], fg=P["t_mid"],
                 font=("Consolas", 8)).pack(side=tk.LEFT, padx=4)

        # ▶ 재생
        def _play(t=take, s=seg):
            self._play_take(s, t)
        tk.Button(row, text="▶", command=_play,
                  bg=P["bg"], fg=P["c_ok"],
                  relief="flat", bd=0, font=FS,
                  cursor="hand2").pack(side=tk.LEFT, padx=2)

        # 💾 저장
        def _save(t=take):
            self._save_take(t)
        tk.Button(row, text="💾", command=_save,
                  bg=P["bg"], fg=P["t_mid"],
                  relief="flat", bd=0, font=FS,
                  cursor="hand2").pack(side=tk.LEFT, padx=2)

        # 🗑 삭제
        def _del(si=seg_idx, ti=tk_idx):
            self._delete_take(si, ti)
        tk.Button(row, text="🗑", command=_del,
                  bg=P["bg"], fg=P["c_err"],
                  relief="flat", bd=0, font=FS,
                  cursor="hand2").pack(side=tk.LEFT, padx=2)

    def _selected_take_idx(self, seg):
        """세그먼트에서 selected=True인 테이크의 인덱스 반환."""
        for i, t in enumerate(seg["takes"]):
            if t["selected"]:
                return i
        return len(seg["takes"]) - 1

    def _select_take(self, seg_idx, tk_idx):
        """라디오버튼 선택 → 해당 테이크 selected 갱신."""
        if not self.data:
            return
        seg = self.data["segments"][seg_idx]
        for i, t in enumerate(seg["takes"]):
            t["selected"] = (i == tk_idx)
        # mic_pitch 를 선택된 테이크 pitch 로 교체
        selected = seg["takes"][tk_idx]
        times = self.data["times"]
        i0 = np.searchsorted(times, seg["start"])
        i1 = np.searchsorted(times, seg["end"])
        tlen = i1 - i0
        p = selected["pitch"]
        if len(p) != tlen:
            p = np.interp(np.linspace(0,1,tlen),
                          np.linspace(0,1,len(p)), p)
        self.data["mic_pitch"][i0:i1] = p[:tlen]
        self._refresh_graph()

    def _play_take(self, seg, take):
        """테이크 PCM 을 sounddevice 로 직접 재생 (L채널=마이크)."""
        try:
            sr  = self.data["orig_sr"]
            pcm = take["pcm"]  # int16 mono
            # stereo 로 만들어서 재생 (L=마이크, R=무음)
            stereo = np.zeros((len(pcm), 2), dtype=np.float32)
            stereo[:, 0] = pcm.astype(np.float32) / 32768.0 * self.vol_l * self.vol_master
            self.engine.sd_stop()
            sd.play(stereo, samplerate=sr)
            self._status(f"▶  Take {take['take_num']} 재생 중…", P["c_ok"])
        except Exception as e:
            messagebox.showerror("재생 오류", str(e))

    def _save_take(self, take):
        """테이크 단독 저장."""
        fn = filedialog.asksaveasfilename(
            defaultextension=".wav",
            initialfile=f"take_{take['take_num']}.wav",
            filetypes=[("WAV","*.wav"),("MP3","*.mp3")],
            title=f"Take {take['take_num']} 저장")
        if not fn:
            return
        try:
            sr  = self.data["orig_sr"]
            seg = AudioSegment(
                data=take["pcm"].tobytes(), sample_width=2,
                frame_rate=sr, channels=1)
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            seg.export(fn, format=ext if ext in ("mp3","wav","flac") else "wav")
            self._status(f"●  Take {take['take_num']} 저장 완료", P["c_ok"])
        except Exception as e:
            messagebox.showerror("저장 실패", str(e))

    def _delete_take(self, seg_idx, tk_idx):
        """테이크 삭제."""
        if not self.data:
            return
        seg  = self.data["segments"][seg_idx]
        take = seg["takes"][tk_idx]
        ans  = messagebox.askyesno(
            "테이크 삭제",
            f"Take {take['take_num']} ({seg['start']:.1f}s~{seg['end']:.1f}s)\n"
            "를 삭제할까요?",
            default=messagebox.NO)
        if not ans:
            return
        seg["takes"].pop(tk_idx)
        # 남은 테이크 번호 재부여
        for i, t in enumerate(seg["takes"]):
            t["take_num"] = i + 1
        # 세그먼트에 테이크 없으면 세그먼트도 제거
        if not seg["takes"]:
            # mic_pitch 초기화
            times = self.data["times"]
            i0 = np.searchsorted(times, seg["start"])
            i1 = np.searchsorted(times, seg["end"])
            self.data["mic_pitch"][i0:i1] = 0
            sr = self.data["orig_sr"]
            rs = int(seg["start"] * sr)
            re = int(seg["end"]   * sr)
            self.data["raw_data"][rs:re, 0] = 0
            self.data["segments"].pop(seg_idx)
        else:
            # 남은 테이크 중 선택 보장
            if not any(t["selected"] for t in seg["takes"]):
                seg["takes"][-1]["selected"] = True
            # 선택된 테이크의 var 키 초기화
            var_key = f"seg_{seg_idx}_sel"
            if hasattr(self, "_take_vars") and var_key in self._take_vars:
                del self._take_vars[var_key]
        self._ms = MS.IDLE
        self._clear_marks()
        self._refresh_take_list()
        self._refresh_graph()

    def _rename_segment(self, seg):
        """구간 이름 편집."""
        dlg = tk.Toplevel(self.root)
        dlg.title("구간 이름")
        dlg.geometry("300x130")
        dlg.configure(bg=P["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)
        tk.Label(dlg, text="구간 이름 (예: 1절, 후렴)",
                 bg=P["bg"], fg=P["t_hi"], font=FB).pack(pady=(16,6))
        var = tk.StringVar(value=seg.get("label",""))
        entry = tk.Entry(dlg, textvariable=var, bg=P["card"], fg=P["t_hi"],
                         insertbackground=P["t_hi"], relief="flat",
                         font=FM, width=28)
        entry.pack(padx=20, ipady=5)
        entry.select_range(0, tk.END)
        entry.focus()
        def ok():
            seg["label"] = var.get().strip()
            self._refresh_take_list()
            dlg.destroy()
        entry.bind("<Return>", lambda e: ok())
        tk.Button(dlg, text="확인", command=ok,
                  bg=P["btn_vocal"], fg="#fff", relief="flat",
                  bd=0, font=FS, padx=14, pady=4,
                  cursor="hand2").pack(pady=10)

    def _merge_takes(self):
        """각 구간의 선택된 테이크를 이어붙여 완성본 저장."""
        if not self.data:
            return
        segments = self.data.get("segments", [])
        if not segments:
            messagebox.showinfo("완성본", "저장된 테이크가 없습니다.")
            return

        total_dur = self.data["duration"]
        covered   = sum(s["end"] - s["start"] for s in segments)
        coverage  = covered / total_dur * 100

        msg = f"구간 {len(segments)}개  ·  커버리지 {coverage:.0f}%\n\n"
        for seg in segments:
            sel = next((t for t in seg["takes"] if t["selected"]), seg["takes"][-1])
            score_str = f"{sel['score']}점" if sel["score"] is not None else "미채점"
            label_str = f" [{seg['label']}]" if seg.get("label") else ""
            msg += (f"  {seg['start']:.1f}s~{seg['end']:.1f}s{label_str}"
                    f"  →  Take {sel['take_num']}  {score_str}\n")
        msg += "\n완성본으로 저장할까요?"

        if not messagebox.askyesno("완성본 합치기", msg):
            return

        fn = filedialog.asksaveasfilename(
            defaultextension=".wav",
            filetypes=[("WAV","*.wav"),("MP3","*.mp3")],
            title="완성본 저장")
        if not fn:
            return

        try:
            self._status("⏳  완성본 합치는 중…", P["c_mark"])
            self.root.update()

            sr  = self.data["orig_sr"]
            raw = self.data["raw_data"].copy()

            for seg in segments:
                sel = next((t for t in seg["takes"] if t["selected"]),
                           seg["takes"][-1])
                pcm = sel["pcm"]
                rs  = int(seg["start"] * sr)
                re  = min(rs + len(pcm), len(raw))
                sl  = re - rs
                if sl > 0:
                    raw[rs:re, 0] = pcm[:sl]

            out = AudioSegment(
                data=raw.tobytes(), sample_width=2,
                frame_rate=sr, channels=2)
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            out.export(fn, format=ext if ext in ("mp3","wav","flac") else "wav")
            self._status("●  완성본 저장 완료", P["c_ok"])
            messagebox.showinfo("저장 완료", f"완성본이 저장되었습니다:\n{fn}")
        except Exception as e:
            messagebox.showerror("저장 실패", str(e))
            self._status("●  Error", "#ef5350")

    # ─────────────────────────────────────────────────────────
    # 저장
    # ─────────────────────────────────────────────────────────
    def _save_as(self):
        if not self.data: return
        fn = filedialog.asksaveasfilename(
            defaultextension=".mp3",
            filetypes=[("MP3","*.mp3"),("WAV","*.wav")],
            title="저장")
        if fn:
            try:
                self.engine.save(self.data, fn)
                self.engine.cleanup()
                self._status(f"●  Saved: {os.path.basename(fn)}", P["c_mr"])
                messagebox.showinfo("저장 완료", f"저장:\n{fn}")
            except Exception as e:
                messagebox.showerror("저장 실패", str(e))

    # ─────────────────────────────────────────────────────────
    # 유틸
    # ─────────────────────────────────────────────────────────
    def _status(self, t, c):
        self.lbl_status.config(text=t, fg=c)

    def _on_close(self):
        self.engine.cleanup()
        sd.stop()
        self.root.destroy()
        sys.exit()


# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Karaoke Scorer v9")
    parser.add_argument("file", nargs="?", default=None, help="Audio path")
    args = parser.parse_args()

    try:
        root = tk.Tk()
        # Windows DPI Fix
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except: pass
        
        app = KaraokeStudio(root)
        if args.file and os.path.exists(args.file):
            root.after(500, lambda: app._load_path(args.file))
        root.mainloop()
    except Exception as e:
        print(f"[Error] {e}")
        sys.exit(1)
