"""Builds a synthetic 'founder' test clip: espeak-ng speech with real pauses and fillers,
on a moving 1280x720 (landscape) picture so the 9:16 reframe and the cuts are exercised.
This is test material only; it is not a real person.

Usage: python backend/tests/make_fixture.py OUT.mp4
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LINES = [
    ("Patients often book with the clinic that replies first.", 1.2),
    ("Umm,", 0.5),
    ("when your phone is busy during treatment, they may call the next clinic.", 1.0),
    ("Uh,", 0.4),
    ("We build clinic websites with online booking and WhatsApp replies.", 1.1),
    ("Book a free fifteen minute demo.", 0.6),
]


def have_tools() -> bool:
    return all(shutil.which(t) for t in ("espeak-ng", "ffmpeg"))


def build(out: Path) -> Path:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        parts = []
        for n, (text, pause) in enumerate(LINES):
            w = td / f"l{n}.wav"
            subprocess.run(["espeak-ng", "-v", "en-us", "-s", "150", "-w", str(w), text], check=True)
            parts.append(w)
            s = td / f"s{n}.wav"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono",
                            "-t", str(pause), str(s)], check=True)
            parts.append(s)
        lst = td / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        voice = td / "voice.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-ar", "48000", "-ac", "1", str(voice)], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30",
                        "-i", str(voice), "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(out)], check=True)
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "founder_test.mp4")))
