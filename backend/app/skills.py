"""Runs the vendored Instagram agent skill scripts (.claude/skills/ig-*) locally.

The scripts are stdlib-only and are called unchanged through their --json mode,
so updating the vendored skills never needs code changes here.
"""
from __future__ import annotations

import json
import subprocess
import sys

from . import config

SCRIPTS = {
    "hookscore": "ig-reel/hookscore.py",
    "beats": "ig-reel/beats.py",
    "caption": "ig-caption/caption.py",
    "humanize": "ig-human/humanize.py",
    "detect": "ig-human/detect.py",
}


class SkillError(RuntimeError):
    pass


def available() -> dict[str, bool]:
    return {k: (config.SKILLS_DIR / v).exists() for k, v in SCRIPTS.items()}


def run(name: str, text: str, *args: str, timeout: int = 30):
    if name not in SCRIPTS:
        raise SkillError(f"Unknown skill script: {name}")
    script = config.SKILLS_DIR / SCRIPTS[name]
    if not script.exists():
        raise SkillError(f"{script} is missing. Re-copy the ig-* folders into .claude/skills/.")
    proc = subprocess.run([sys.executable, "-I", str(script), "-", *args, "--json"], input=text,
                          capture_output=True, text=True, timeout=timeout, encoding="utf-8")
    if proc.returncode not in (0, 1) or not proc.stdout.strip():
        raise SkillError(f"{name} failed: {proc.stderr.strip()[:400]}")
    return json.loads(proc.stdout)


def score_hooks(lines: list[str]) -> list[dict]:
    """Scores each line as a hook. Returns a list of {hook, score, verdict, weakest, flags}."""
    lines = [ln.strip() for ln in lines if ln.strip()]
    if not lines:
        return []
    out = run("hookscore", "\n".join(lines))
    rows = out if isinstance(out, list) else out.get("hooks", [out]) if isinstance(out, dict) else []
    return [r for r in rows if isinstance(r, dict) and "score" in r]


def beats(script: str, target: float | None = None) -> dict:
    args = ("--target", str(target)) if target else ()
    return run("beats", script, *args)


def lint_caption(caption: str, keywords: list[str] | None = None) -> dict:
    args = ("--keywords", ",".join(keywords)) if keywords else ()
    return run("caption", caption, *args)


def humanize(text: str) -> dict:
    return run("humanize", text)


def detect(text: str) -> dict:
    return run("detect", text)
