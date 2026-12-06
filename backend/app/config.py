"""Runtime settings. Everything is local-first and bound to localhost by default."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv() -> None:
    """Minimal .env loader (no extra dependency). Real env vars win."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.getenv("ICOS_DATA_DIR", ROOT / "data")).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
WORK_DIR = DATA_DIR / "work"
EXPORT_DIR = Path(os.getenv("ICOS_EXPORT_DIR", ROOT / "exports")).resolve()
DATABASE_URL = os.getenv("ICOS_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'icos.db').as_posix()}")

SKILLS_DIR = ROOT / ".claude" / "skills"
STATIC_DIR = ROOT / "backend" / "static"

HOST = os.getenv("ICOS_HOST", "127.0.0.1")
PORT = int(os.getenv("ICOS_PORT", "8420"))

# faster-whisper model: tiny.en (fastest), base.en (default), small.en (better), medium.en
WHISPER_MODEL = os.getenv("ICOS_WHISPER_MODEL", "base.en")
WHISPER_DEVICE = os.getenv("ICOS_WHISPER_DEVICE", "auto")  # auto | cpu | cuda

MAX_UPLOAD_MB = int(os.getenv("ICOS_MAX_UPLOAD_MB", "2048"))
ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}

HIGGSFIELD_API_KEY = os.getenv("HIGGSFIELD_API_KEY", "")

FFMPEG = os.getenv("ICOS_FFMPEG", "ffmpeg")
FFPROBE = os.getenv("ICOS_FFPROBE", "ffprobe")


def ensure_dirs() -> None:
    for p in (DATA_DIR, UPLOAD_DIR, WORK_DIR, EXPORT_DIR):
        p.mkdir(parents=True, exist_ok=True)
