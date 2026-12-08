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

# Optional neural voice denoiser: path to an RNNoise model file (.rnnn). Without it, FFmpeg's
# built-in denoisers are used.
RNNOISE_MODEL = os.getenv("ICOS_RNNOISE_MODEL", "")

MAX_UPLOAD_MB = int(os.getenv("ICOS_MAX_UPLOAD_MB", "2048"))
ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}

# Higgsfield (docs.higgsfield.ai): auth header is "Key <id>:<secret>". Accepts either
# HIGGSFIELD_API_KEY="<id>:<secret>" or HF_API_KEY_ID + HF_API_KEY_SECRET.
HIGGSFIELD_API_BASE = os.getenv("HIGGSFIELD_API_BASE", "https://api.higgsfield.ai")

# Local Claude Code CLI (uses the plan you are signed in with; no API key). Override the path if needed.
CLAUDE_BIN = os.getenv("ICOS_CLAUDE_BIN", "")
CLAUDE_TIMEOUT = int(os.getenv("ICOS_CLAUDE_TIMEOUT", "600"))

SECRET_KEYS = ("HIGGSFIELD_API_KEY", "HF_API_KEY_ID", "HF_API_KEY_SECRET")


def higgsfield_auth() -> str:
    """Returns '<id>:<secret>' or '' (read fresh so keys saved from Settings apply without restart)."""
    combined = os.getenv("HIGGSFIELD_API_KEY", "").strip()
    if ":" in combined:
        return combined
    kid, sec = os.getenv("HF_API_KEY_ID", "").strip(), os.getenv("HF_API_KEY_SECRET", "").strip()
    if kid and sec:
        return f"{kid}:{sec}"
    return ""


def higgsfield_key_state() -> str:
    if higgsfield_auth():
        return "set"
    if os.getenv("HIGGSFIELD_API_KEY", "").strip() or os.getenv("HF_API_KEY_ID", "").strip():
        return "incomplete"  # only one half of id:secret was given
    return "missing"


def write_env(updates: dict[str, str]) -> None:
    """Updates keys in the project .env (creating it if needed) and in this process. Values never logged."""
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    done = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in updates and not line.lstrip().startswith("#"):
            lines[i] = f"{key}={updates[key]}"
            done.add(key)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for k, v in updates.items():
        os.environ[k] = v

FFMPEG = os.getenv("ICOS_FFMPEG", "ffmpeg")
FFPROBE = os.getenv("ICOS_FFPROBE", "ffprobe")


def ensure_dirs() -> None:
    for p in (DATA_DIR, UPLOAD_DIR, WORK_DIR, EXPORT_DIR):
        p.mkdir(parents=True, exist_ok=True)
