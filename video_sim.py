#!/usr/bin/env python3
"""
FPV Video Link Simulator — Live Encoder Parameter Tweaker

Reads a video file in a loop, encodes with configurable H.264/H.265
parameters, streams via UDP, and displays the result with ffplay.
Parameters can be changed live (encoder is seamlessly restarted).

Usage:
    python video_sim.py [--input /path/to/video.mp4]

Requirements:
    - ffmpeg + ffplay (apt install ffmpeg)
    - Python 3.10+  (only stdlib — tkinter)
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import subprocess
import threading
import shutil
import signal
import time
import sys
import os
import re
import base64


# ─── constants ───────────────────────────────────────────────────────────────
UDP_HOST = "127.0.0.1"
UDP_PORT = 5000
STREAM_URL = f"udp://{UDP_HOST}:{UDP_PORT}?pkt_size=1316"
DEBOUNCE_MS = 600  # ms after last slider move before auto-restart
ROI_HANDLE_SIZE = 6  # half-width of resize handles in canvas pixels

PRESETS_264 = ["ultrafast", "superfast", "veryfast", "faster", "fast",
               "medium", "slow", "slower", "veryslow"]
PRESETS_265 = ["ultrafast", "superfast", "veryfast", "faster", "fast",
               "medium", "slow", "slower", "veryslow"]
PROFILES_264 = ["baseline", "main", "high"]
PROFILES_265 = ["main", "main10", "main-intra"]
TUNES_264 = ["zerolatency", "film", "animation", "grain", "psnr", "ssim",
             "fastdecode", "stillimage"]
TUNES_265 = ["zerolatency", "grain", "psnr", "ssim", "fastdecode"]
RESOLUTIONS = ["native", "1920x1080", "1280x720", "960x540", "640x360",
               "480x270", "320x180"]

# ─── helpers ─────────────────────────────────────────────────────────────────

def which(name: str) -> bool:
    return shutil.which(name) is not None


def kill_proc(proc: subprocess.Popen | None):
    """Gracefully kill a subprocess."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ─── application ─────────────────────────────────────────────────────────────

class VideoLinkSim:
    def __init__(self, initial_file: str | None = None):
        self.root = tk.Tk()
        self.root.title("FPV Video Link Sim — Encoder Tweaker")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.minsize(520, 680)

        self.encoder_proc: subprocess.Popen | None = None
        self.player_proc: subprocess.Popen | None = None
        self.stats_thread: threading.Thread | None = None
        self.running = False
        self.input_file: str | None = initial_file
        if initial_file is None:
            default_path = "/home/vincent/Videos/DroneFlightIcelandTest.mp4"
            if os.path.exists(default_path):
                self.input_file = default_path
        self._debounce_id: str | None = None

        # ── Tkinter variables ────────────────────────────────────────────
        self.var_file = tk.StringVar(value=self.input_file or "(none)")
        self.var_codec = tk.StringVar(value="h264")
        self.var_bitrate = tk.IntVar(value=2000)
        self.var_preset = tk.StringVar(value="ultrafast")
        self.var_gop = tk.IntVar(value=30)
        self.var_fps = tk.IntVar(value=30)
        self.var_resolution = tk.StringVar(value="native")
        self.var_rc_mode = tk.StringVar(value="cbr")
        self.var_crf = tk.IntVar(value=23)
        self.var_tune = tk.StringVar(value="zerolatency")
        self.var_bframes = tk.IntVar(value=0)
        self.var_profile = tk.StringVar(value="baseline")
        self.var_threads = tk.IntVar(value=2)
        self.var_auto_apply = tk.BooleanVar(value=True)
        self.var_grayscale = tk.BooleanVar(value=False)

        # ROI (Region of Interest)
        self.var_roi_enable = tk.BooleanVar(value=False)
        self.var_roi_x = tk.IntVar(value=0)
        self.var_roi_y = tk.IntVar(value=0)
        self.var_roi_w = tk.IntVar(value=320)
        self.var_roi_h = tk.IntVar(value=240)
        self.var_roi_qoffset = tk.DoubleVar(value=-0.5)

        # Video dimensions (probed from input file)
        self._video_width: int = 0
        self._video_height: int = 0

        # Preview state
        self._preview_image: tk.PhotoImage | None = None
        self._canvas_scale: float = 1.0
        self._img_offset_x: int = 0
        self._img_offset_y: int = 0
        self._roi_rect_id: int | None = None
        self._roi_handles: list[int] = []
        self._drag_data: dict = {}
        self._canvas_resize_id: str | None = None

        # Mask zones
        self.var_mask_enable = tk.BooleanVar(value=False)
        self._mask_zones: list[dict] = []
        self._mask_selected: int = -1
        self._mask_preview_image: tk.PhotoImage | None = None
        self._mask_canvas_scale: float = 1.0
        self._mask_img_offset_x: int = 0
        self._mask_img_offset_y: int = 0
        self._mask_drag_data: dict = {}
        self._mask_canvas_resize_id: str | None = None

        # Stats
        self.var_stat_fps = tk.StringVar(value="—")
        self.var_stat_bitrate = tk.StringVar(value="—")
        self.var_stat_frame = tk.StringVar(value="—")
        self.var_stat_speed = tk.StringVar(value="—")
        self.var_stat_status = tk.StringVar(value="Stopped")

        # WFB link rate estimation
        self.var_fec_k = tk.IntVar(value=8)
        self.var_fec_n = tk.IntVar(value=12)
        self.var_stat_wfb_rate = tk.StringVar(value="—")

        self._build_gui()

        if self.input_file:
            self._probe_video_dimensions()
            self._clamp_roi_to_video()
            self.root.after(200, self._extract_preview_frame)
            self.root.after(200, self._extract_mask_preview_frame)

    # ── GUI construction ─────────────────────────────────────────────────

    def _build_gui(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=6, pady=6)

        # Tab 1: encoder params
        enc_frame = ttk.Frame(nb)
        nb.add(enc_frame, text="Encoder")

        # Tab 2: ROI preview
        preview_frame = ttk.Frame(nb)
        nb.add(preview_frame, text="ROI Preview")

        # Tab 3: mask zones
        mask_frame = ttk.Frame(nb)
        nb.add(mask_frame, text="Mask Zones")

        # Tab 4: stats
        stats_frame = ttk.Frame(nb)
        nb.add(stats_frame, text="Stats")

        # Tab 5: link sim (placeholder)
        link_frame = ttk.Frame(nb)
        nb.add(link_frame, text="Link Sim")

        self._build_encoder_tab(enc_frame)
        self._build_preview_tab(preview_frame)
        self._build_mask_tab(mask_frame)
        self._build_stats_tab(stats_frame)
        self._build_link_tab(link_frame)

        # Bottom bar: start / stop / status
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(bar, text="▶ Start", command=self._start).pack(side="left", padx=2)
        ttk.Button(bar, text="■ Stop", command=self._stop).pack(side="left", padx=2)
        ttk.Button(bar, text="↻ Apply now", command=self._apply_now).pack(side="left", padx=2)
        ttk.Label(bar, textvariable=self.var_stat_status, width=30,
                  anchor="e").pack(side="right")

    def _build_encoder_tab(self, parent):
        row = 0

        def _label(text, r):
            ttk.Label(parent, text=text, anchor="w").grid(
                row=r, column=0, sticky="w", padx=6, pady=2)

        def _auto_trace(*_):
            if self.var_auto_apply.get() and self.running:
                self._schedule_debounce()

        # File chooser
        _label("Input video:", row)
        f = ttk.Frame(parent)
        f.grid(row=row, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Label(f, textvariable=self.var_file, width=35,
                  relief="sunken").pack(side="left", fill="x", expand=True)
        ttk.Button(f, text="Browse…", command=self._browse_file).pack(
            side="right", padx=(4, 0))
        row += 1

        # Codec
        _label("Codec:", row)
        cb = ttk.Combobox(parent, textvariable=self.var_codec,
                          values=["h264", "h265"], state="readonly", width=10)
        cb.grid(row=row, column=1, sticky="w", padx=6)
        cb.bind("<<ComboboxSelected>>", self._on_codec_change)
        row += 1

        # Bitrate
        _label("Bitrate (kbps):", row)
        s = tk.Scale(parent, variable=self.var_bitrate, from_=100, to=20000,
                     orient="horizontal", length=280, resolution=50,
                     command=lambda _: _auto_trace())
        s.grid(row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_bitrate, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # Preset
        _label("Preset:", row)
        self.combo_preset = ttk.Combobox(
            parent, textvariable=self.var_preset,
            values=PRESETS_264, state="readonly", width=14)
        self.combo_preset.grid(row=row, column=1, sticky="w", padx=6)
        self.combo_preset.bind("<<ComboboxSelected>>", lambda _: _auto_trace())
        row += 1

        # Tune
        _label("Tune:", row)
        self.combo_tune = ttk.Combobox(
            parent, textvariable=self.var_tune,
            values=TUNES_264, state="readonly", width=14)
        self.combo_tune.grid(row=row, column=1, sticky="w", padx=6)
        self.combo_tune.bind("<<ComboboxSelected>>", lambda _: _auto_trace())
        row += 1

        # Profile
        _label("Profile:", row)
        self.combo_profile = ttk.Combobox(
            parent, textvariable=self.var_profile,
            values=PROFILES_264, state="readonly", width=14)
        self.combo_profile.grid(row=row, column=1, sticky="w", padx=6)
        self.combo_profile.bind("<<ComboboxSelected>>", lambda _: _auto_trace())
        row += 1

        # GOP size
        _label("GOP / keyint:", row)
        tk.Scale(parent, variable=self.var_gop, from_=1, to=250,
                 orient="horizontal", length=280,
                 command=lambda _: _auto_trace()).grid(
            row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_gop, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # FPS
        _label("FPS:", row)
        tk.Scale(parent, variable=self.var_fps, from_=1, to=120,
                 orient="horizontal", length=280,
                 command=lambda _: _auto_trace()).grid(
            row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_fps, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # Resolution
        _label("Resolution:", row)
        combo_res = ttk.Combobox(parent, textvariable=self.var_resolution,
                                 values=RESOLUTIONS, state="readonly", width=14)
        combo_res.grid(row=row, column=1, sticky="w", padx=6)
        combo_res.bind("<<ComboboxSelected>>", self._on_resolution_change)
        row += 1

        # Rate-control mode
        _label("Rate control:", row)
        rc_f = ttk.Frame(parent)
        rc_f.grid(row=row, column=1, sticky="w", padx=6)
        ttk.Radiobutton(rc_f, text="CBR", variable=self.var_rc_mode,
                        value="cbr", command=_auto_trace).pack(side="left")
        ttk.Radiobutton(rc_f, text="CRF", variable=self.var_rc_mode,
                        value="crf", command=_auto_trace).pack(side="left", padx=8)
        row += 1

        # CRF
        _label("CRF value:", row)
        tk.Scale(parent, variable=self.var_crf, from_=0, to=51,
                 orient="horizontal", length=280,
                 command=lambda _: _auto_trace()).grid(
            row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_crf, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # B-frames
        _label("B-frames:", row)
        tk.Scale(parent, variable=self.var_bframes, from_=0, to=8,
                 orient="horizontal", length=280,
                 command=lambda _: _auto_trace()).grid(
            row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_bframes, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # Threads
        _label("Threads:", row)
        tk.Scale(parent, variable=self.var_threads, from_=0, to=16,
                 orient="horizontal", length=280,
                 command=lambda _: _auto_trace()).grid(
            row=row, column=1, sticky="ew", padx=6)
        ttk.Label(parent, textvariable=self.var_threads, width=7).grid(
            row=row, column=2, padx=2)
        row += 1

        # Grayscale checkbox
        ttk.Checkbutton(parent, text="Grayscale",
                        variable=self.var_grayscale,
                        command=_auto_trace).grid(
            row=row, column=0, columnspan=3, sticky="w", padx=6, pady=6)
        row += 1

        # Auto-apply checkbox
        ttk.Checkbutton(parent, text="Auto-apply on change",
                        variable=self.var_auto_apply).grid(
            row=row, column=0, columnspan=3, sticky="w", padx=6, pady=6)
        row += 1

        parent.columnconfigure(1, weight=1)

    def _build_stats_tab(self, parent):
        info = [
            ("Status:", self.var_stat_status),
            ("Encoder FPS:", self.var_stat_fps),
            ("Bitrate (kbps):", self.var_stat_bitrate),
            ("Frame #:", self.var_stat_frame),
            ("Speed:", self.var_stat_speed),
        ]
        for i, (label, var) in enumerate(info):
            ttk.Label(parent, text=label, anchor="w", width=18).grid(
                row=i, column=0, sticky="w", padx=10, pady=4)
            ttk.Label(parent, textvariable=var, anchor="w", width=30,
                      relief="sunken").grid(
                row=i, column=1, sticky="ew", padx=10, pady=4)
        row = len(info)

        # ── WFB link rate estimation ──
        ttk.Separator(parent, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", padx=10, pady=(12, 6))
        row += 1

        ttk.Label(parent, text="WiFi Broadcast estimate",
                  font=("", 0, "bold"), anchor="w").grid(
            row=row, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 4))
        row += 1

        # FEC parameters
        ttk.Label(parent, text="FEC k (data):", anchor="w", width=18).grid(
            row=row, column=0, sticky="w", padx=10, pady=2)
        fec_k_frame = ttk.Frame(parent)
        fec_k_frame.grid(row=row, column=1, sticky="w", padx=10)
        tk.Spinbox(fec_k_frame, textvariable=self.var_fec_k,
                   from_=1, to=128, width=5,
                   command=self._update_wfb_rate).pack(side="left")
        row += 1

        ttk.Label(parent, text="FEC n (total):", anchor="w", width=18).grid(
            row=row, column=0, sticky="w", padx=10, pady=2)
        fec_n_frame = ttk.Frame(parent)
        fec_n_frame.grid(row=row, column=1, sticky="w", padx=10)
        tk.Spinbox(fec_n_frame, textvariable=self.var_fec_n,
                   from_=1, to=128, width=5,
                   command=self._update_wfb_rate).pack(side="left")
        ttk.Label(fec_n_frame, text="  (n/k = FEC overhead)",
                  foreground="gray").pack(side="left")
        row += 1

        # Calculated WFB rate
        ttk.Label(parent, text="WFB PHY rate:", anchor="w", width=18).grid(
            row=row, column=0, sticky="w", padx=10, pady=4)
        ttk.Label(parent, textvariable=self.var_stat_wfb_rate, anchor="w",
                  width=30, relief="sunken").grid(
            row=row, column=1, sticky="ew", padx=10, pady=4)
        row += 1

        parent.columnconfigure(1, weight=1)

        ttk.Label(parent, text=(
            "Stats are parsed from ffmpeg stderr in real time.\n"
            "WFB rate = bitrate × (n/k) × 1.05 (≈5% WiFi framing overhead)."
        ), wraplength=400, justify="left", foreground="gray").grid(
            row=row, column=0, columnspan=2, padx=10, pady=16, sticky="w")

    def _build_link_tab(self, parent):
        ttk.Label(parent, text=(
            "Link simulation (packet loss, latency, jitter)\n\n"
            "This tab will use Linux 'tc netem' on the loopback\n"
            "interface to inject real impairments into the UDP stream.\n\n"
            "Coming in v2 — for now, tweak encoder params in the\n"
            "Encoder tab and watch the video quality change live."
        ), wraplength=420, justify="left").pack(padx=16, pady=24)

    # ── file dialog ──────────────────────────────────────────────────────

    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Select input video",
            filetypes=[("Video files", "*.mp4 *.mkv *.avi *.mov *.ts *.webm"),
                       ("All files", "*.*")])
        if path:
            self.input_file = path
            self.var_file.set(os.path.basename(path))
            self._probe_video_dimensions()
            self._clamp_roi_to_video()
            self._extract_preview_frame()
            self._extract_mask_preview_frame()

    # ── codec change → update dropdowns ──────────────────────────────────

    def _on_codec_change(self, _event=None):
        codec = self.var_codec.get()
        if codec == "h264":
            self.combo_preset["values"] = PRESETS_264
            self.combo_tune["values"] = TUNES_264
            self.combo_profile["values"] = PROFILES_264
            self.var_profile.set("baseline")
        else:
            self.combo_preset["values"] = PRESETS_265
            self.combo_tune["values"] = TUNES_265
            self.combo_profile["values"] = PROFILES_265
            self.var_profile.set("main")

    # ── debounced auto-apply ─────────────────────────────────────────────

    def _schedule_debounce(self):
        if self._debounce_id:
            self.root.after_cancel(self._debounce_id)
        self._debounce_id = self.root.after(DEBOUNCE_MS, self._apply_now)

    # ── build ffmpeg command ─────────────────────────────────────────────

    def _build_encoder_cmd(self) -> list[str]:
        codec = self.var_codec.get()
        encoder = "libx264" if codec == "h264" else "libx265"
        bitrate = self.var_bitrate.get()
        preset = self.var_preset.get()
        gop = self.var_gop.get()
        fps = self.var_fps.get()
        res = self.var_resolution.get()
        rc = self.var_rc_mode.get()
        crf = self.var_crf.get()
        tune = self.var_tune.get()
        bframes = self.var_bframes.get()
        profile = self.var_profile.get()
        threads = self.var_threads.get()

        cmd = [
            "ffmpeg", "-hide_banner",
            "-stream_loop", "-1",      # loop input forever
            "-re",                       # read at native rate
            "-i", self.input_file,
        ]

        # Video filters (scale + ROI + fps)
        vf_parts = []
        if res != "native":
            w, h = res.split("x")
            vf_parts.append(f"scale={w}:{h}")
        if self.var_roi_enable.get():
            roi_x = self.var_roi_x.get()
            roi_y = self.var_roi_y.get()
            roi_w = self.var_roi_w.get()
            roi_h = self.var_roi_h.get()
            qoff = self.var_roi_qoffset.get()
            vf_parts.append(
                f"addroi=x={roi_x}:y={roi_y}:w={roi_w}:h={roi_h}"
                f":qoffset={qoff:.2f}:clear=1"
            )
        if self.var_mask_enable.get():
            for m in self._mask_zones:
                vf_parts.append(
                    f"drawbox=x={m['x']}:y={m['y']}:w={m['w']}:h={m['h']}"
                    f":color=black:t=fill"
                )
        if self.var_grayscale.get():
            vf_parts.append("format=gray")
        vf_parts.append(f"fps={fps}")
        cmd += ["-vf", ",".join(vf_parts)]

        # Encoder
        cmd += ["-c:v", encoder]

        if rc == "cbr":
            cmd += [
                "-b:v", f"{bitrate}k",
                "-maxrate", f"{bitrate}k",
                "-minrate", f"{bitrate}k",
                "-bufsize", f"{bitrate}k",  # tight VBV for low latency
            ]
        else:
            cmd += ["-crf", str(crf)]

        cmd += ["-preset", preset]
        cmd += ["-tune", tune]
        cmd += ["-g", str(gop)]

        if codec == "h264":
            cmd += ["-profile:v", profile, "-bf", str(bframes)]
        else:
            # x265 passes options via -x265-params
            cmd += [
                "-x265-params",
                f"bframes={bframes}:keyint={gop}",
            ]

        cmd += ["-threads", str(threads)]

        # No audio, output to UDP via MPEG-TS
        cmd += [
            "-an",
            "-f", "mpegts",
            STREAM_URL,
        ]
        return cmd

    def _build_player_cmd(self) -> list[str]:
        return [
            "ffplay",
            "-hide_banner",
            "-probesize", "32",
            "-analyzeduration", "0",
            "-fflags", "nobuffer+discardcorrupt",
            "-flags", "low_delay",
            "-framedrop",
            "-fast",
            "-window_title", "FPV Video Link Sim — Output",
            f"udp://{UDP_HOST}:{UDP_PORT}",
        ]

    # ── start / stop / apply ─────────────────────────────────────────────

    def _start(self):
        if not self.input_file:
            messagebox.showerror("No file", "Select an input video first.")
            return
        if not os.path.isfile(self.input_file):
            messagebox.showerror("File not found", f"{self.input_file}")
            return
        if not which("ffmpeg") or not which("ffplay"):
            messagebox.showerror(
                "ffmpeg not found",
                "Install ffmpeg:\n  sudo apt install ffmpeg")
            return

        self._stop()
        self.running = True

        # Start player first so it's listening when encoder starts
        self._start_player()
        time.sleep(0.3)
        self._start_encoder()

        self.var_stat_status.set("Running")

    def _stop(self):
        self.running = False
        kill_proc(self.encoder_proc)
        self.encoder_proc = None
        kill_proc(self.player_proc)
        self.player_proc = None
        self.var_stat_status.set("Stopped")
        self.var_stat_fps.set("—")
        self.var_stat_bitrate.set("—")
        self.var_stat_frame.set("—")
        self.var_stat_speed.set("—")

    def _apply_now(self):
        if not self.running:
            return
        self._start_encoder()   # restarts encoder, player keeps listening
        self.var_stat_status.set("Restarted encoder")

    def _start_encoder(self):
        kill_proc(self.encoder_proc)
        cmd = self._build_encoder_cmd()
        print("[encoder]", " ".join(cmd))
        self.encoder_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        # Start stats reader thread
        t = threading.Thread(target=self._read_stats, daemon=True)
        t.start()

    def _start_player(self):
        kill_proc(self.player_proc)
        cmd = self._build_player_cmd()
        print("[player]", " ".join(cmd))
        self.player_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    # ── stats parsing from ffmpeg stderr ─────────────────────────────────

    def _read_stats(self):
        proc = self.encoder_proc
        if proc is None or proc.stderr is None:
            return
        re_frame = re.compile(r"frame=\s*(\d+)")
        re_fps = re.compile(r"fps=\s*([\d.]+)")
        re_bitrate = re.compile(r"bitrate=\s*([\d.]+)kbits/s")
        re_speed = re.compile(r"speed=\s*([\d.x]+)")

        buf = ""
        try:
            while proc.poll() is None:
                ch = proc.stderr.read(1)
                if not ch:
                    break
                if ch == "\r" or ch == "\n":
                    line = buf
                    buf = ""
                    if not line:
                        continue
                    # Parse stats line
                    m_frame = re_frame.search(line)
                    m_fps = re_fps.search(line)
                    m_br = re_bitrate.search(line)
                    m_spd = re_speed.search(line)
                    if m_frame:
                        self.var_stat_frame.set(m_frame.group(1))
                    if m_fps:
                        self.var_stat_fps.set(m_fps.group(1))
                    if m_br:
                        self.var_stat_bitrate.set(m_br.group(1))
                        self._update_wfb_rate()
                    if m_spd:
                        self.var_stat_speed.set(m_spd.group(1))
                else:
                    buf += ch
        except Exception:
            pass

    # ── WFB link rate ──────────────────────────────────────────────────

    def _update_wfb_rate(self):
        """Calculate estimated WiFi Broadcast PHY rate from encoder bitrate."""
        try:
            br = float(self.var_stat_bitrate.get())
        except (ValueError, TypeError):
            self.var_stat_wfb_rate.set("—")
            return
        k = max(1, self.var_fec_k.get())
        n = max(k, self.var_fec_n.get())
        # FEC overhead (n/k) + ~5% WiFi framing (802.11 headers, preamble)
        wfb = br * (n / k) * 1.05
        if wfb >= 1000:
            self.var_stat_wfb_rate.set(f"{wfb / 1000:.2f} Mbps")
        else:
            self.var_stat_wfb_rate.set(f"{wfb:.1f} kbps")

    # ── video probing ─────────────────────────────────────────────────

    def _probe_video_dimensions(self):
        """Use ffprobe to get width and height of the input video."""
        if not self.input_file or not os.path.isfile(self.input_file):
            return
        try:
            result = subprocess.run(
                ["ffprobe", "-v", "quiet", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height",
                 "-of", "csv=p=0:s=x",
                 self.input_file],
                capture_output=True, text=True, timeout=5
            )
            parts = result.stdout.strip().split("x")
            if len(parts) == 2:
                self._video_width = int(parts[0])
                self._video_height = int(parts[1])
        except Exception as e:
            print(f"[probe] failed: {e}")

    def _effective_resolution(self) -> tuple[int, int]:
        """Return the resolution after scaling (what the encoder sees)."""
        res = self.var_resolution.get()
        if res != "native":
            w, h = res.split("x")
            return (int(w), int(h))
        return (self._video_width, self._video_height)

    # ── ROI preview tab ────────────────────────────────────────────────

    def _build_preview_tab(self, parent):
        # Top controls row
        ctrl = ttk.Frame(parent)
        ctrl.pack(fill="x", padx=6, pady=(6, 2))

        ttk.Checkbutton(ctrl, text="Enable ROI",
                        variable=self.var_roi_enable,
                        command=self._on_roi_toggle).pack(side="left")

        ttk.Label(ctrl, text="  Quality offset:").pack(side="left", padx=(12, 2))
        tk.Scale(ctrl, variable=self.var_roi_qoffset,
                 from_=-1.0, to=1.0,
                 orient="horizontal", length=150,
                 resolution=0.05, digits=3,
                 command=lambda _: self._on_roi_param_change()).pack(
            side="left", padx=2)

        ttk.Button(ctrl, text="Refresh",
                   command=self._extract_preview_frame).pack(side="right", padx=4)

        # ROI coordinate display
        coord_frame = ttk.Frame(parent)
        coord_frame.pack(fill="x", padx=6, pady=2)
        for label, var in [("X:", self.var_roi_x), ("Y:", self.var_roi_y),
                           ("W:", self.var_roi_w), ("H:", self.var_roi_h)]:
            ttk.Label(coord_frame, text=label).pack(side="left", padx=(8, 0))
            ttk.Label(coord_frame, textvariable=var, width=5,
                      relief="sunken").pack(side="left", padx=(0, 4))

        # Canvas for video preview + ROI overlay
        self.preview_canvas = tk.Canvas(parent, bg="#1a1a1a",
                                        highlightthickness=0)
        self.preview_canvas.pack(fill="both", expand=True, padx=6, pady=6)

        # Mouse events for ROI interaction
        self.preview_canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.preview_canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.preview_canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.preview_canvas.bind("<Configure>", self._on_canvas_resize)

    # ── frame extraction ───────────────────────────────────────────────

    def _extract_preview_frame(self):
        """Extract a single frame from the input video and display on canvas."""
        if not self.input_file or not os.path.isfile(self.input_file):
            return

        eff_w, eff_h = self._effective_resolution()
        if eff_w <= 0 or eff_h <= 0:
            return

        canvas_w = self.preview_canvas.winfo_width()
        canvas_h = self.preview_canvas.winfo_height()
        if canvas_w < 10 or canvas_h < 10:
            self.root.after(100, self._extract_preview_frame)
            return

        # Fit video into canvas preserving aspect ratio
        scale_x = canvas_w / eff_w
        scale_y = canvas_h / eff_h
        self._canvas_scale = min(scale_x, scale_y)
        thumb_w = max(1, int(eff_w * self._canvas_scale))
        thumb_h = max(1, int(eff_h * self._canvas_scale))

        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-i", self.input_file,
            "-vf", f"scale={thumb_w}:{thumb_h}",
            "-frames:v", "1",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-",
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=10)
            if result.returncode == 0 and result.stdout:
                b64_data = base64.b64encode(result.stdout).decode("ascii")
                self._preview_image = tk.PhotoImage(data=b64_data)

                self.preview_canvas.delete("all")
                cx = canvas_w // 2
                cy = canvas_h // 2
                self._img_offset_x = cx - thumb_w // 2
                self._img_offset_y = cy - thumb_h // 2
                self.preview_canvas.create_image(
                    cx, cy, image=self._preview_image,
                    anchor="center", tags="preview_img")

                if self.var_roi_enable.get():
                    self._draw_roi_rectangle()
        except Exception as e:
            print(f"[preview] frame extraction failed: {e}")

    # ── ROI drawing ────────────────────────────────────────────────────

    def _draw_roi_rectangle(self):
        """Draw the ROI rectangle and resize handles on the canvas."""
        self.preview_canvas.delete("roi")

        if not self.var_roi_enable.get():
            return

        eff_w, eff_h = self._effective_resolution()
        if eff_w <= 0 or eff_h <= 0:
            return

        x = self.var_roi_x.get()
        y = self.var_roi_y.get()
        w = self.var_roi_w.get()
        h = self.var_roi_h.get()

        # Video coords → canvas coords
        cx1 = self._img_offset_x + x * self._canvas_scale
        cy1 = self._img_offset_y + y * self._canvas_scale
        cx2 = cx1 + w * self._canvas_scale
        cy2 = cy1 + h * self._canvas_scale

        self._roi_rect_id = self.preview_canvas.create_rectangle(
            cx1, cy1, cx2, cy2,
            outline="#00ff00", width=2,
            fill="#00ff00", stipple="gray12",
            tags="roi",
        )

        # 8 resize handles (corners + edge midpoints)
        hs = ROI_HANDLE_SIZE
        handle_positions = [
            (cx1, cy1, "nw"), (cx2, cy1, "ne"),
            (cx1, cy2, "sw"), (cx2, cy2, "se"),
            ((cx1 + cx2) / 2, cy1, "n"), ((cx1 + cx2) / 2, cy2, "s"),
            (cx1, (cy1 + cy2) / 2, "w"), (cx2, (cy1 + cy2) / 2, "e"),
        ]
        self._roi_handles = []
        for hx, hy, corner in handle_positions:
            hid = self.preview_canvas.create_rectangle(
                hx - hs, hy - hs, hx + hs, hy + hs,
                fill="white", outline="#00ff00", width=1,
                tags=("roi", f"handle_{corner}"),
            )
            self._roi_handles.append(hid)

    # ── canvas mouse interaction ───────────────────────────────────────

    def _on_canvas_press(self, event):
        if not self.var_roi_enable.get():
            return

        # Check resize handles first
        for corner in ["nw", "ne", "sw", "se", "n", "s", "w", "e"]:
            items = self.preview_canvas.find_withtag(f"handle_{corner}")
            for item in items:
                bbox = self.preview_canvas.bbox(item)
                if (bbox and bbox[0] <= event.x <= bbox[2]
                        and bbox[1] <= event.y <= bbox[3]):
                    self._drag_data = {
                        "action": "resize", "corner": corner,
                        "start_x": event.x, "start_y": event.y,
                        "orig_roi": (self.var_roi_x.get(), self.var_roi_y.get(),
                                     self.var_roi_w.get(), self.var_roi_h.get()),
                    }
                    return

        # Check if inside the rectangle → move
        if self._roi_rect_id:
            bbox = self.preview_canvas.bbox(self._roi_rect_id)
            if (bbox and bbox[0] <= event.x <= bbox[2]
                    and bbox[1] <= event.y <= bbox[3]):
                self._drag_data = {
                    "action": "move",
                    "start_x": event.x, "start_y": event.y,
                    "orig_roi": (self.var_roi_x.get(), self.var_roi_y.get(),
                                 self.var_roi_w.get(), self.var_roi_h.get()),
                }

    def _on_canvas_drag(self, event):
        if not self._drag_data:
            return

        dx_canvas = event.x - self._drag_data["start_x"]
        dy_canvas = event.y - self._drag_data["start_y"]
        dx_video = int(dx_canvas / self._canvas_scale)
        dy_video = int(dy_canvas / self._canvas_scale)

        ox, oy, ow, oh = self._drag_data["orig_roi"]
        eff_w, eff_h = self._effective_resolution()
        min_size = 16

        if self._drag_data["action"] == "move":
            new_x = max(0, min(ox + dx_video, eff_w - ow))
            new_y = max(0, min(oy + dy_video, eff_h - oh))
            self.var_roi_x.set(new_x)
            self.var_roi_y.set(new_y)

        elif self._drag_data["action"] == "resize":
            corner = self._drag_data["corner"]
            nx, ny, nw, nh = ox, oy, ow, oh

            if "w" in corner:
                nx = max(0, ox + dx_video)
                nw = ow - (nx - ox)
            if "e" in corner:
                nw = max(min_size, ow + dx_video)
            if "n" in corner:
                ny = max(0, oy + dy_video)
                nh = oh - (ny - oy)
            if "s" in corner:
                nh = max(min_size, oh + dy_video)

            nw = max(min_size, min(nw, eff_w - nx))
            nh = max(min_size, min(nh, eff_h - ny))

            self.var_roi_x.set(nx)
            self.var_roi_y.set(ny)
            self.var_roi_w.set(nw)
            self.var_roi_h.set(nh)

        self._draw_roi_rectangle()

    def _on_canvas_release(self, event):
        self._drag_data = {}
        self._on_roi_param_change()

    def _on_canvas_resize(self, event):
        if self._canvas_resize_id:
            self.root.after_cancel(self._canvas_resize_id)
        self._canvas_resize_id = self.root.after(300, self._extract_preview_frame)

    # ── ROI helpers ────────────────────────────────────────────────────

    def _on_roi_toggle(self):
        if self.var_roi_enable.get():
            self._clamp_roi_to_video()
            self._draw_roi_rectangle()
        else:
            self.preview_canvas.delete("roi")
        self._on_roi_param_change()

    def _on_roi_param_change(self):
        if self.var_auto_apply.get() and self.running:
            self._schedule_debounce()

    def _on_resolution_change(self, _event=None):
        self._clamp_roi_to_video()
        self._extract_preview_frame()
        self._extract_mask_preview_frame()
        if self.var_auto_apply.get() and self.running:
            self._schedule_debounce()

    def _clamp_roi_to_video(self):
        """Ensure ROI rectangle fits within the effective video dimensions."""
        eff_w, eff_h = self._effective_resolution()
        if eff_w <= 0 or eff_h <= 0:
            return

        x, y, w, h = (self.var_roi_x.get(), self.var_roi_y.get(),
                       self.var_roi_w.get(), self.var_roi_h.get())

        # Default ROI to center quarter of frame if out of bounds
        if w <= 0 or h <= 0 or x + w > eff_w or y + h > eff_h:
            w = eff_w // 4
            h = eff_h // 4
            x = (eff_w - w) // 2
            y = (eff_h - h) // 2

        self.var_roi_x.set(max(0, min(x, eff_w - 16)))
        self.var_roi_y.set(max(0, min(y, eff_h - 16)))
        self.var_roi_w.set(max(16, min(w, eff_w - self.var_roi_x.get())))
        self.var_roi_h.set(max(16, min(h, eff_h - self.var_roi_y.get())))

    # ── mask zones tab ─────────────────────────────────────────────────

    def _build_mask_tab(self, parent):
        # Toolbar
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", padx=6, pady=(6, 2))

        ttk.Checkbutton(toolbar, text="Enable Masks",
                        variable=self.var_mask_enable,
                        command=self._on_mask_toggle).pack(side="left")
        ttk.Button(toolbar, text="+ Add",
                   command=self._on_mask_add).pack(side="left", padx=(12, 2))
        ttk.Button(toolbar, text="- Remove",
                   command=self._on_mask_remove).pack(side="left", padx=2)
        ttk.Button(toolbar, text="Refresh",
                   command=self._extract_mask_preview_frame).pack(
            side="right", padx=4)

        # Listbox for mask entries
        list_frame = ttk.Frame(parent)
        list_frame.pack(fill="x", padx=6, pady=2)
        self.mask_listbox = tk.Listbox(list_frame, height=4,
                                       exportselection=False)
        self.mask_listbox.pack(fill="x", expand=True)
        self.mask_listbox.bind("<<ListboxSelect>>", self._on_mask_listbox_select)

        # Canvas for video preview + mask overlay
        self.mask_canvas = tk.Canvas(parent, bg="#1a1a1a",
                                     highlightthickness=0)
        self.mask_canvas.pack(fill="both", expand=True, padx=6, pady=6)

        # Mouse events
        self.mask_canvas.bind("<ButtonPress-1>", self._on_mask_canvas_press)
        self.mask_canvas.bind("<B1-Motion>", self._on_mask_canvas_drag)
        self.mask_canvas.bind("<ButtonRelease-1>", self._on_mask_canvas_release)
        self.mask_canvas.bind("<Configure>", self._on_mask_canvas_resize)

    # ── mask frame extraction ──────────────────────────────────────────

    def _extract_mask_preview_frame(self):
        """Extract a single frame and display on the mask canvas."""
        if not self.input_file or not os.path.isfile(self.input_file):
            return

        eff_w, eff_h = self._effective_resolution()
        if eff_w <= 0 or eff_h <= 0:
            return

        canvas_w = self.mask_canvas.winfo_width()
        canvas_h = self.mask_canvas.winfo_height()
        if canvas_w < 10 or canvas_h < 10:
            self.root.after(100, self._extract_mask_preview_frame)
            return

        scale_x = canvas_w / eff_w
        scale_y = canvas_h / eff_h
        self._mask_canvas_scale = min(scale_x, scale_y)
        thumb_w = max(1, int(eff_w * self._mask_canvas_scale))
        thumb_h = max(1, int(eff_h * self._mask_canvas_scale))

        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-i", self.input_file,
            "-vf", f"scale={thumb_w}:{thumb_h}",
            "-frames:v", "1",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-",
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=10)
            if result.returncode == 0 and result.stdout:
                b64_data = base64.b64encode(result.stdout).decode("ascii")
                self._mask_preview_image = tk.PhotoImage(data=b64_data)

                self.mask_canvas.delete("all")
                cx = canvas_w // 2
                cy = canvas_h // 2
                self._mask_img_offset_x = cx - thumb_w // 2
                self._mask_img_offset_y = cy - thumb_h // 2
                self.mask_canvas.create_image(
                    cx, cy, image=self._mask_preview_image,
                    anchor="center", tags="preview_img")

                self._draw_mask_rectangles()
        except Exception as e:
            print(f"[mask preview] frame extraction failed: {e}")

    # ── mask drawing ───────────────────────────────────────────────────

    def _draw_mask_rectangles(self):
        """Draw all mask rectangles on the mask canvas."""
        self.mask_canvas.delete("mask")

        for i, m in enumerate(self._mask_zones):
            cx1 = self._mask_img_offset_x + m["x"] * self._mask_canvas_scale
            cy1 = self._mask_img_offset_y + m["y"] * self._mask_canvas_scale
            cx2 = cx1 + m["w"] * self._mask_canvas_scale
            cy2 = cy1 + m["h"] * self._mask_canvas_scale

            is_selected = (i == self._mask_selected)
            outline_color = "#ff4444" if is_selected else "#aa0000"
            fill_color = "black"
            outline_width = 2 if is_selected else 1

            self.mask_canvas.create_rectangle(
                cx1, cy1, cx2, cy2,
                outline=outline_color, width=outline_width,
                fill=fill_color,
                tags=("mask", f"mask_{i}"),
            )

            # Label
            self.mask_canvas.create_text(
                cx1 + 4, cy1 + 2, text=str(i + 1),
                anchor="nw", fill="#ff4444", font=("sans", 9, "bold"),
                tags="mask",
            )

            # Resize handles for selected mask only
            if is_selected:
                hs = ROI_HANDLE_SIZE
                handle_positions = [
                    (cx1, cy1, "nw"), (cx2, cy1, "ne"),
                    (cx1, cy2, "sw"), (cx2, cy2, "se"),
                    ((cx1 + cx2) / 2, cy1, "n"),
                    ((cx1 + cx2) / 2, cy2, "s"),
                    (cx1, (cy1 + cy2) / 2, "w"),
                    (cx2, (cy1 + cy2) / 2, "e"),
                ]
                for hx, hy, corner in handle_positions:
                    self.mask_canvas.create_rectangle(
                        hx - hs, hy - hs, hx + hs, hy + hs,
                        fill="white", outline="#ff4444", width=1,
                        tags=("mask", f"mhandle_{corner}"),
                    )

    # ── mask canvas interaction ────────────────────────────────────────

    def _on_mask_canvas_press(self, event):
        # Check resize handles of selected mask first
        if self._mask_selected >= 0:
            for corner in ["nw", "ne", "sw", "se", "n", "s", "w", "e"]:
                items = self.mask_canvas.find_withtag(f"mhandle_{corner}")
                for item in items:
                    bbox = self.mask_canvas.bbox(item)
                    if (bbox and bbox[0] <= event.x <= bbox[2]
                            and bbox[1] <= event.y <= bbox[3]):
                        m = self._mask_zones[self._mask_selected]
                        self._mask_drag_data = {
                            "action": "resize", "corner": corner,
                            "start_x": event.x, "start_y": event.y,
                            "orig": (m["x"], m["y"], m["w"], m["h"]),
                        }
                        return

        # Check if clicked inside any mask (topmost = last in list)
        for i in range(len(self._mask_zones) - 1, -1, -1):
            m = self._mask_zones[i]
            cx1 = self._mask_img_offset_x + m["x"] * self._mask_canvas_scale
            cy1 = self._mask_img_offset_y + m["y"] * self._mask_canvas_scale
            cx2 = cx1 + m["w"] * self._mask_canvas_scale
            cy2 = cy1 + m["h"] * self._mask_canvas_scale
            if cx1 <= event.x <= cx2 and cy1 <= event.y <= cy2:
                self._mask_selected = i
                self._update_mask_listbox()
                self._draw_mask_rectangles()
                self._mask_drag_data = {
                    "action": "move",
                    "start_x": event.x, "start_y": event.y,
                    "orig": (m["x"], m["y"], m["w"], m["h"]),
                }
                return

        # Clicked outside all masks → deselect
        self._mask_selected = -1
        self._update_mask_listbox()
        self._draw_mask_rectangles()

    def _on_mask_canvas_drag(self, event):
        if not self._mask_drag_data or self._mask_selected < 0:
            return

        dx_canvas = event.x - self._mask_drag_data["start_x"]
        dy_canvas = event.y - self._mask_drag_data["start_y"]
        dx_video = int(dx_canvas / self._mask_canvas_scale)
        dy_video = int(dy_canvas / self._mask_canvas_scale)

        ox, oy, ow, oh = self._mask_drag_data["orig"]
        eff_w, eff_h = self._effective_resolution()
        m = self._mask_zones[self._mask_selected]
        min_size = 16

        if self._mask_drag_data["action"] == "move":
            m["x"] = max(0, min(ox + dx_video, eff_w - ow))
            m["y"] = max(0, min(oy + dy_video, eff_h - oh))

        elif self._mask_drag_data["action"] == "resize":
            corner = self._mask_drag_data["corner"]
            nx, ny, nw, nh = ox, oy, ow, oh

            if "w" in corner:
                nx = max(0, ox + dx_video)
                nw = ow - (nx - ox)
            if "e" in corner:
                nw = max(min_size, ow + dx_video)
            if "n" in corner:
                ny = max(0, oy + dy_video)
                nh = oh - (ny - oy)
            if "s" in corner:
                nh = max(min_size, oh + dy_video)

            nw = max(min_size, min(nw, eff_w - nx))
            nh = max(min_size, min(nh, eff_h - ny))

            m["x"], m["y"], m["w"], m["h"] = nx, ny, nw, nh

        self._update_mask_listbox()
        self._draw_mask_rectangles()

    def _on_mask_canvas_release(self, event):
        self._mask_drag_data = {}
        self._on_mask_param_change()

    def _on_mask_canvas_resize(self, event):
        if self._mask_canvas_resize_id:
            self.root.after_cancel(self._mask_canvas_resize_id)
        self._mask_canvas_resize_id = self.root.after(
            300, self._extract_mask_preview_frame)

    # ── mask helpers ───────────────────────────────────────────────────

    def _on_mask_add(self):
        eff_w, eff_h = self._effective_resolution()
        if eff_w <= 0 or eff_h <= 0:
            return
        w = min(200, eff_w // 3)
        h = min(150, eff_h // 3)
        x = (eff_w - w) // 2
        y = (eff_h - h) // 2
        self._mask_zones.append({"x": x, "y": y, "w": w, "h": h})
        self._mask_selected = len(self._mask_zones) - 1
        self._update_mask_listbox()
        self._draw_mask_rectangles()
        self._on_mask_param_change()

    def _on_mask_remove(self):
        if 0 <= self._mask_selected < len(self._mask_zones):
            self._mask_zones.pop(self._mask_selected)
            self._mask_selected = min(self._mask_selected,
                                      len(self._mask_zones) - 1)
            self._update_mask_listbox()
            self._draw_mask_rectangles()
            self._on_mask_param_change()

    def _on_mask_listbox_select(self, event):
        sel = self.mask_listbox.curselection()
        if sel:
            self._mask_selected = sel[0]
        else:
            self._mask_selected = -1
        self._draw_mask_rectangles()

    def _on_mask_toggle(self):
        self._on_mask_param_change()

    def _on_mask_param_change(self):
        if self.var_auto_apply.get() and self.running:
            self._schedule_debounce()

    def _update_mask_listbox(self):
        self.mask_listbox.delete(0, tk.END)
        for i, m in enumerate(self._mask_zones):
            label = f"Mask {i+1}: ({m['x']}, {m['y']}) {m['w']}x{m['h']}"
            self.mask_listbox.insert(tk.END, label)
        if 0 <= self._mask_selected < len(self._mask_zones):
            self.mask_listbox.selection_set(self._mask_selected)

    # ── cleanup ──────────────────────────────────────────────────────────

    def _on_close(self):
        self._stop()
        self.root.destroy()

    # ── main loop ────────────────────────────────────────────────────────

    def run(self):
        self.root.mainloop()


# ─── CLI entry ───────────────────────────────────────────────────────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="FPV Video Link Sim — live encoder parameter tweaker")
    parser.add_argument("--input", "-i", type=str, default=None,
                        help="Path to input video file")
    args = parser.parse_args()
    app = VideoLinkSim(initial_file=args.input)
    app.run()


if __name__ == "__main__":
    main()
