#!/bin/bash
# Setup script for FPV Video Link Simulator
set -e

echo "=== FPV Video Link Sim — Setup ==="

# Install ffmpeg if not present
if ! command -v ffmpeg &>/dev/null; then
    echo "[+] Installing ffmpeg..."
    sudo apt-get update -qq
    sudo apt-get install -y ffmpeg
else
    echo "[✓] ffmpeg already installed: $(ffmpeg -version 2>&1 | head -1)"
fi

# Verify ffplay
if ! command -v ffplay &>/dev/null; then
    echo "[!] ffplay not found — it should come with ffmpeg"
    echo "    Try: sudo apt install ffmpeg"
    exit 1
else
    echo "[✓] ffplay found"
fi

# Check tkinter
python3 -c "import tkinter" 2>/dev/null || {
    echo "[+] Installing python3-tk..."
    sudo apt-get install -y python3-tk
}
echo "[✓] tkinter available"

echo ""
echo "=== Setup complete ==="
echo ""
echo "Usage:"
echo "  python3 video_sim.py --input /path/to/your/video.mp4"
echo ""
echo "Or just run it and use the Browse button:"
echo "  python3 video_sim.py"
