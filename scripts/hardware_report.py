"""Writes HARDWARE_REPORT.md for THIS computer and classifies which workflows can run locally.
Run: python scripts/hardware_report.py   (start.bat / start.sh run it for you)
Downloads nothing and installs nothing.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sh(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception:
        return ""


def ram_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = M(); m.l = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 1024**3
        if sys.platform == "darwin":
            return int(sh(["sysctl", "-n", "hw.memsize"])) / 1024**3
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                return int(line.split()[1]) / 1024**2
    except Exception:
        return None
    return None


def gpus() -> list[tuple[str, float]]:
    out = sh(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]) if shutil.which("nvidia-smi") else ""
    res = []
    for line in out.splitlines():
        name, _, mem = line.partition(",")
        try:
            res.append((name.strip(), float(mem) / 1024))
        except ValueError:
            pass
    return res


def main() -> None:
    ram = ram_gb()
    disk = shutil.disk_usage(ROOT)
    g = gpus()
    vram = max((m for _, m in g), default=0.0)
    apple = sys.platform == "darwin" and platform.machine() == "arm64"
    ff = sh(["ffmpeg", "-version"]).splitlines()[0] if shutil.which("ffmpeg") else "NOT FOUND"
    node = sh(["node", "--version"]) or "not found (only needed for the Remotion renderer in a later phase)"

    def cls(need_vram: float, cloud_ok=True) -> str:
        if vram >= need_vram:
            return "Fully supported locally"
        if vram >= need_vram * 0.6 or (apple and (ram or 0) >= 32):
            return "Supported with optimization"
        return "Cloud generation recommended" if cloud_ok else "Unsupported"

    rows = [
        ("Founder Edit (cut, captions, zoom, render)", "Fully supported locally" if ff != "NOT FOUND" else "Unsupported until FFmpeg is installed", "CPU is enough"),
        ("Transcription · faster-whisper base.en", "Fully supported locally", "~145 MB model download on first use"),
        ("Transcription · small.en / medium.en", "Fully supported locally" if (vram >= 4 or (ram or 0) >= 16) else "Supported with optimization", "slower on CPU"),
        ("Motion graphics (Remotion)", "Fully supported locally" if shutil.which("node") else "Supported once Node.js 18+ is installed", "CPU render"),
        ("Portrait animation · LivePortrait", cls(8), "needs ~8 GB VRAM"),
        ("Lip sync · MuseTalk", cls(8), "needs ~8 GB VRAM"),
        ("Text/image-to-video · LTX-Video", cls(12), "needs 12 GB+ VRAM"),
        ("Text/image-to-video · Wan 2.2", cls(24), "needs 24 GB+ VRAM; 80 GB+ for 14B models"),
        ("Cloud video (Higgsfield / fal.ai)", "Cloud generation recommended", "needs API key + verified pricing"),
    ]
    md = [f"# Hardware report\n\nGenerated {datetime.now():%Y-%m-%d %H:%M} by `scripts/hardware_report.py` on this computer. "
          "Nothing was downloaded or installed.\n",
          "| Item | Value |", "| --- | --- |",
          f"| OS | {platform.system()} {platform.release()} ({platform.machine()}) |",
          f"| CPU | {platform.processor() or platform.machine()} · {os.cpu_count()} threads |",
          f"| RAM | {ram:.1f} GB |" if ram else "| RAM | unknown |",
          f"| Free disk (project drive) | {disk.free / 1024**3:.1f} GB of {disk.total / 1024**3:.1f} GB |",
          f"| GPU | {', '.join(f'{n} ({m:.0f} GB)' for n, m in g) if g else ('Apple Silicon (unified memory)' if apple else 'No NVIDIA GPU detected')} |",
          f"| CUDA | {'available (nvidia-smi found)' if g else 'not available'} |",
          f"| Python | {sys.version.split()[0]} |", f"| Node.js | {node} |", f"| FFmpeg | {ff} |",
          "\n## What can run here\n", "| Workflow | Status | Notes |", "| --- | --- | --- |",
          *[f"| {a} | {b} | {c} |" for a, b, c in rows],
          "\nLarge model weights (LivePortrait, MuseTalk, LTX-Video, Wan) are never downloaded automatically. "
          "Each needs your approval after its storage size is shown.\n"]
    (ROOT / "HARDWARE_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("Wrote HARDWARE_REPORT.md")


if __name__ == "__main__":
    main()
