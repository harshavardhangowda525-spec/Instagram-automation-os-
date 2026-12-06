"""FFmpeg / FFprobe helpers. Arguments are always passed as lists (no shell)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from . import config


class MediaError(RuntimeError):
    pass


def tools() -> dict[str, bool]:
    return {"ffmpeg": shutil.which(config.FFMPEG) is not None, "ffprobe": shutil.which(config.FFPROBE) is not None}


def run(args: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise MediaError(f"{Path(args[0]).name} failed: {proc.stderr.strip()[-800:]}")
    return proc


def probe(path: Path) -> dict:
    out = run([config.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    data = json.loads(out.stdout)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise MediaError("No video stream found. Upload a video file.")
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(sd["rotation"])) % 180
    if rot == 90:
        w, h = h, w
    num, _, den = (v.get("avg_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {
        "duration": float(data.get("format", {}).get("duration") or v.get("duration") or 0),
        "width": w, "height": h, "fps": round(fps, 3),
        "vcodec": v.get("codec_name"), "acodec": a.get("codec_name") if a else None,
        "has_audio": a is not None, "size": int(data.get("format", {}).get("size") or 0),
    }


def extract_wav(src: Path, dst: Path) -> Path:
    run([config.FFMPEG, "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(dst)])
    return dst


def silences(wav: Path, noise_db: float = -35, min_dur: float = 0.45) -> list[tuple[float, float]]:
    proc = subprocess.run([config.FFMPEG, "-v", "info", "-i", str(wav), "-af",
                           f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", proc.stderr)]
    return list(zip(starts, ends))


def thumbnail(src: Path, at: float, dst: Path, width: int = 180) -> Path:
    run([config.FFMPEG, "-y", "-v", "error", "-ss", f"{max(0, at):.3f}", "-i", str(src), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)])
    return dst


def ffmpeg_with_progress(args: list[str], total: float, on_progress: Callable[[float], None],
                         cwd: Path | None = None) -> None:
    """Runs ffmpeg with -progress and reports 0..1. Raises MediaError on failure."""
    cmd = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", cwd=cwd)
    err_tail: list[str] = []

    import threading

    def _drain():
        for line in proc.stderr:  # type: ignore[union-attr]
            err_tail.append(line)
            del err_tail[:-40]

    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    for line in proc.stdout:  # type: ignore[union-attr]
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                us = int(line.split("=", 1)[1])
                on_progress(min(1.0, us / 1e6 / max(total, 0.01)))
            except ValueError:
                pass
    proc.wait()
    t.join(timeout=2)
    if proc.returncode != 0:
        raise MediaError("ffmpeg render failed: " + "".join(err_tail)[-900:])


def detect_intervals(path: Path) -> dict:
    """Black frames, frozen frames and peak level of a rendered file."""
    proc = subprocess.run([config.FFMPEG, "-v", "info", "-i", str(path), "-vf",
                           "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.001:d=2",
                           "-af", "volumedetect", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    err = proc.stderr
    black = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)]
    freezes = re.findall(r"freeze_duration: ([\d.]+)", err)
    peak = re.search(r"max_volume: (-?[\d.]+) dB", err)
    mean = re.search(r"mean_volume: (-?[\d.]+) dB", err)
    return {"black": black, "freezes": [float(f) for f in freezes],
            "max_volume": float(peak.group(1)) if peak else None,
            "mean_volume": float(mean.group(1)) if mean else None}


def find_font() -> str | None:
    """A bold sans font file for drawtext, if one is installed."""
    candidates = [
        "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    return next((c for c in candidates if Path(c).exists()), None)
