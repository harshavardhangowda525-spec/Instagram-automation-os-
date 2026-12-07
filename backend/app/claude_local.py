"""Talks to the Claude Code CLI already installed and signed in on this computer.

Runs `claude -p` headless from the project root, so the vendored ig-* skills in .claude/skills are
available to it. It gets read-only tools (Read, Glob, Grep, Skill): it cannot run commands, edit
files or browse. Usage counts against the Claude plan you are signed in with; no API key is used.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

from . import config

TOOLS = "Read,Glob,Grep,Skill"


class ClaudeError(RuntimeError):
    pass


def find_bin() -> str | None:
    if config.CLAUDE_BIN:
        return config.CLAUDE_BIN if os.path.exists(config.CLAUDE_BIN) else shutil.which(config.CLAUDE_BIN)
    for name in (("claude.exe", "claude.cmd", "claude") if sys.platform == "win32" else ("claude",)):
        p = shutil.which(name)
        if p:
            return p
    home = os.path.expanduser("~")
    for p in (os.path.join(home, ".local", "bin", "claude.exe" if sys.platform == "win32" else "claude"),
              os.path.join(home, ".claude", "local", "claude")):
        if os.path.exists(p):
            return p
    return None


_version_cache: dict = {}


def status() -> dict:
    b = find_bin()
    if not b:
        return {"available": False, "status": "Claude Code CLI not found. Install it on this computer and sign in "
                "once by running `claude` in a terminal, or set ICOS_CLAUDE_BIN in .env."}
    if b not in _version_cache:
        try:
            out = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=20)
            _version_cache[b] = out.stdout.strip() or out.stderr.strip()
        except Exception as e:  # noqa: BLE001
            _version_cache[b] = f"error: {e}"
    return {"available": not _version_cache[b].startswith("error"), "path": b, "version": _version_cache[b],
            "status": "Ready · uses your Claude plan"}


def ask(prompt: str, timeout: int | None = None) -> dict:
    """Runs one headless turn. Returns {'text', 'cost_usd', 'duration_ms'}. Prompt goes via stdin."""
    b = find_bin()
    if not b:
        raise ClaudeError(status()["status"])
    cmd = [b, "-p", "--output-format", "json", "--tools", TOOLS, "--no-session-persistence", "--max-turns", "12"]
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout or config.CLAUDE_TIMEOUT, cwd=config.ROOT)
    except subprocess.TimeoutExpired:
        raise ClaudeError("Claude took too long to answer (timeout).")
    out = proc.stdout.strip()
    try:
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
    except json.JSONDecodeError:
        data = {}
    if proc.returncode != 0 or data.get("is_error") or "result" not in data:
        detail = (data.get("result") or proc.stderr or out or "no output").strip()[:600]
        if re.search(r"log ?in|auth|credential|/login", detail, re.I):
            detail += " - open a terminal, run `claude` once and sign in, then retry."
        raise ClaudeError(f"Claude Code failed: {detail}")
    return {"text": data["result"], "cost_usd": float(data.get("total_cost_usd") or 0),
            "duration_ms": data.get("duration_ms", 0)}


def extract_json(text: str):
    """Pulls the first JSON object/array out of a reply (tolerates ```json fences and prose)."""
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    cand = m.group(1) if m else text
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = cand.find(opener), cand.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(cand[i:j + 1])
            except json.JSONDecodeError:
                continue
    return None
