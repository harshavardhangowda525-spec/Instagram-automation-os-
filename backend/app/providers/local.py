from __future__ import annotations

from .. import media, skills
from .base import Provider


class LocalFounderEditProvider(Provider):
    key = "local-founder-edit"
    name = "Local · Founder Edit (FFmpeg + faster-whisper)"

    def get_capabilities(self) -> dict:
        return {"operations": ["cut", "caption", "punch-in", "reframe 9:16", "audio clean", "render", "qa"],
                "resolutions": ["1080x1920"], "durations": "any (source length)", "gpu_required": False}

    def validate_configuration(self) -> dict:
        t = media.tools()
        ok = all(t.values())
        return {"available": ok, "cost": "free (runs on this computer)",
                "status": "Ready" if ok else "Install FFmpeg and make sure ffmpeg/ffprobe are on PATH",
                "skills": skills.available()}

    def estimate_cost(self, request: dict) -> dict:
        return {"currency": "INR", "estimate": 0, "note": "Local processing has no API cost."}
