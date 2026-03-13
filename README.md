# FPV Video Link Simulator — Live Encoder Tweaker

A quick prototype tool for tweaking H.264/H.265 encoding parameters in real
time while watching the output video.  Built for experimenting with FPV video
link settings.

## What it does

1. Reads a video file in an infinite loop (emulating a camera)
2. Encodes it with ffmpeg using configurable H.264/H.265 parameters
3. Streams via UDP to a local ffplay window
4. Lets you change parameters live via a GUI — the encoder restarts
   seamlessly and the video feed continues

## Quick start

```bash
# One-time setup (installs ffmpeg + tkinter if needed), for Ubuntu/Debian:
chmod +x setup.sh && ./setup.sh

# Run
python3 video_sim.py --input /path/to/your/video.mp4
# or just:
python3 video_sim.py
# and use the Browse button
```

## Requirements

- **Python 3.10+** (only uses stdlib — no pip install needed)
- **ffmpeg** + **ffplay** (`sudo apt install ffmpeg`)
- **python3-tk** (`sudo apt install python3-tk`)

## Tweakable parameters

| Parameter       | Range / Values                                      |
| --------------- | --------------------------------------------------- |
| Codec           | H.264, H.265                                        |
| Bitrate         | 100 – 20 000 kbps                                   |
| Preset          | ultrafast → veryslow                                 |
| Tune            | zerolatency, film, grain, …                          |
| Profile         | baseline / main / high (H.264), main / main10 (H.265) |
| GOP size        | 1 – 250                                              |
| FPS             | 1 – 120                                              |
| Resolution      | native, 1080p, 720p, 540p, 360p, 270p, 180p          |
| Rate control    | CBR (target bitrate) or CRF (quality-based)           |
| CRF             | 0 – 51                                                |
| B-frames        | 0 – 8                                                 |
| Threads         | 0 – 16                                                |

Changes are applied via **auto-apply** (debounced 600 ms after last slider
move) or manually with the **Apply now** button.

## Architecture

```
┌─────────────┐      ┌──────────────┐      UDP/MPEG-TS      ┌─────────┐
│  Input video │ ──► │  ffmpeg enc  │ ───────────────────►  │  ffplay │
│  (looped)    │     │  (subprocess)│   127.0.0.1:5000      │  window │
└─────────────┘      └──────┬───────┘                       └─────────┘
                           │ stderr
                    ┌──────▼───────┐
                    │  Stats parser│
                    │  (thread)    │
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │  Tkinter GUI │
                    │  (sliders,   │
                    │   dropdowns) │
                    └──────────────┘
```
