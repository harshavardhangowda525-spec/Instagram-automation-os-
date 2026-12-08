"""Review alerts for finished Founder Edits.

When an edit is exported: a popup opens on this computer with the video in a phone frame and
Approve / Ask for changes / Reject. If nobody answers within ICOS_CALL_AFTER_MIN minutes (default 10),
the Sarvam voice agent phones ICOS_MY_PHONE and you answer by voice: "approve it", "reject it",
"make the captions bigger", "call me in 30 minutes". No calls in quiet hours (default 23:00-08:00,
this computer's clock). Nothing is ever posted to Instagram: approved just marks it ready.

State lives in project.result["review"]:
  {status: pending|calling|approved|rejected|changes|rework|parked, round, ready_at, next_call_at,
   calls: [{id, at, attempt_id, outcome, said}], via, changes, applied, notes, decided_at}
"""
from __future__ import annotations

import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone

from . import db, notify, sarvam
from .db import AuditLog, Job, Project

log = logging.getLogger("icos.review")
OPEN = ("pending", "calling")
CALL_TIMEOUT = timedelta(minutes=15)  # no report after this = treat as unanswered


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime | None) -> str | None:
    return t.astimezone(timezone.utc).isoformat() if t else None


def parse(t: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(t) if t else None
    except ValueError:
        return None


def call_after() -> timedelta:
    try:
        return timedelta(minutes=max(1.0, float(os.getenv("ICOS_CALL_AFTER_MIN", "10"))))
    except ValueError:
        return timedelta(minutes=10)


def max_calls() -> int:
    try:
        return max(1, int(os.getenv("ICOS_MAX_CALLS", "3")))
    except ValueError:
        return 3


def quiet_hours() -> tuple[int, int] | None:
    """(start_minute, end_minute) of the day in local time, or None when calls are allowed any time."""
    raw = os.getenv("ICOS_QUIET_HOURS", "23:00-08:00").strip().lower()
    if raw in ("", "off", "none", "0"):
        return None
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})?\s*-\s*(\d{1,2}):?(\d{2})?", raw)
    if not m:
        return (23 * 60, 8 * 60)
    a = int(m.group(1)) % 24 * 60 + int(m.group(2) or 0)
    b = int(m.group(3)) % 24 * 60 + int(m.group(4) or 0)
    return (a, b)


def quiet_until(t: datetime) -> datetime | None:
    """If `t` falls in quiet hours (local clock), when they end; else None."""
    q = quiet_hours()
    if not q:
        return None
    local = t.astimezone()
    mins = local.hour * 60 + local.minute
    a, b = q
    inside = (a <= mins < b) if a < b else (mins >= a or mins < b)
    if not inside:
        return None
    end = local.replace(hour=b // 60, minute=b % 60, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=1)
    return end.astimezone(timezone.utc)


# ------------------------------------------------------------------ tweaks ("ask for changes")
CHIPS = {
    "bigger_captions": ("Bigger captions", {"caption_scale": 1.18}),
    "smaller_captions": ("Smaller captions", {"caption_scale": 0.86}),
    "less_motion": ("Less motion", {"motion_level": "low"}),
    "no_motion": ("No motion graphics", {"motion": False}),
    "less_zoom": ("Less zoom", {"zoom": 1.05}),
    "no_zoom": ("No zooms", {"punch_in": False}),
    "no_sfx": ("No sound effects", {"sfx": False}),
    "no_end_card": ("No end card", {"end_card": False}),
    "keep_pauses": ("Keep more pauses", {"max_gap": 0.7}),
    "lighter_denoise": ("Lighter noise removal", {"denoise": "light"}),
    "no_captions": ("No captions", {"captions": False}),
}
RULES = [  # (pattern, chip) - read from free text, typed or spoken
    (r"\b(bigger|larger|increase|big)\b.{0,20}\b(caption|subtitle|text|font)s?\b|\b(caption|subtitle|text|font)s?\b.{0,20}\b(bigger|larger)\b", "bigger_captions"),
    (r"\b(smaller|tinier|reduce)\b.{0,20}\b(caption|subtitle|text|font)s?\b|\b(caption|subtitle|text|font)s?\b.{0,20}\b(smaller|too big)\b", "smaller_captions"),
    (r"\b(no|remove|without|drop|turn off)\b.{0,12}\b(motion|graphics|animations?|(?<!sound )effects)\b", "no_motion"),
    (r"\b(less|fewer|reduce|too much|too many|calmer|tone down)\b.{0,20}\b(motion|graphics|animations?|(?<!sound )effects|busy)\b|\btoo busy\b", "less_motion"),
    (r"\b(no|remove|without|stop)\b.{0,10}\b(zoom|zooms|zooming|punch)", "no_zoom"),
    (r"\b(less|fewer|reduce|too much|too many)\b.{0,12}\b(zoom|zooms|zooming)\b", "less_zoom"),
    (r"\b(no|remove|without|mute|drop)\b.{0,14}\b(sound effects?|sfx|whoosh|swoosh|sounds)\b", "no_sfx"),
    (r"\b(no|remove|without|drop)\b.{0,10}\b(end card|outro|ending card)\b", "no_end_card"),
    (r"\b(keep|more|don'?t cut)\b.{0,12}\b(pauses?|breathing|gaps?)\b|\b(too fast|too choppy|choppy)\b", "keep_pauses"),
    (r"\b(less|lighter|reduce)\b.{0,14}\b(noise (removal|cancell?ation|reduction)|denoise)\b|\b(voice|audio) sounds? (robotic|weird|muffled)\b", "lighter_denoise"),
    (r"\b(no|remove|without|drop)\b.{0,8}\b(captions|subtitles)\b", "no_captions"),
]
HOOK_RX = re.compile(r"\b(?:hook|title|opening line|headline)\b[^\"'“]{0,30}[\"'“]([^\"'”]{3,80})[\"'”]", re.I)


def tweaks_from(text: str, chips: list[str]) -> tuple[dict, list[str]]:
    """Settings changes for the chips and the free text. Returns (settings_delta, labels)."""
    delta, labels = {}, []
    picked = [c for c in chips if c in CHIPS]
    low = (text or "").lower()
    picked += [chip for rx, chip in RULES if re.search(rx, low)]
    if "no_motion" in picked and "less_motion" in picked:
        picked.remove("less_motion")
    if "no_zoom" in picked and "less_zoom" in picked:
        picked.remove("less_zoom")
    for c in dict.fromkeys(picked):
        label, d = CHIPS[c]
        delta.update(d)
        labels.append(label)
    m = HOOK_RX.search(text or "")
    if m:
        delta["hook_text"] = m.group(1).strip()
        labels.append(f'Hook: "{delta["hook_text"]}"')
    return delta, labels


# ------------------------------------------------------------------ state changes
def _save(s, p: Project, rv: dict) -> None:
    p.result = {**(p.result or {}), "review": rv}


def on_export(pid: str) -> dict:
    """Called by the Founder Edit job when an export is written. Opens the popup."""
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        old = (p.result or {}).get("review") or {}
        t = now()
        rv = {"status": "pending", "round": int(old.get("round", 0)) + 1, "ready_at": iso(t),
              "next_call_at": iso(t + call_after()), "calls": [], "via": None, "changes": "",
              "applied": [], "notes": "", "decided_at": None,
              "history": (old.get("history") or [])[-5:] + ([{k: old.get(k) for k in ("round", "status", "via", "changes", "applied")}] if old else [])}
        _save(s, p, rv)
        s.commit()
    rv["popup"] = notify.popup(pid)
    _patch(pid, popup=rv["popup"])
    return rv


def _patch(pid: str, **kw) -> dict:
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        rv = {**((p.result or {}).get("review") or {}), **kw}
        _save(s, p, rv)
        s.commit()
        return rv


class ReviewError(ValueError):
    pass


def decide(pid: str, decision: str, *, via: str = "desktop", chips: list[str] | None = None,
           text: str = "", minutes: int = 30) -> dict:
    """approve | reject | changes | later | desk. 'changes' re-runs the edit with the tweaks applied."""
    if decision not in ("approve", "reject", "changes", "later", "desk"):
        raise ReviewError("decision must be approve, reject, changes, later or desk")
    text = (text or "").strip()[:1000]
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        if not p or p.kind != "founder_edit":
            raise ReviewError("Not found")
        rv = dict((p.result or {}).get("review") or {})
        if not rv:
            raise ReviewError("This edit isn't waiting for review")
        t = now()
        if decision == "later":
            rv.update(status="pending", next_call_at=iso(t + timedelta(minutes=minutes)), via=via)
        elif decision == "desk":   # "I'll check it on my computer": stop calling, keep it open
            rv.update(status="parked", next_call_at=None, via=via)
        elif decision in ("approve", "reject"):
            rv.update(status="approved" if decision == "approve" else "rejected", via=via,
                      decided_at=iso(t), next_call_at=None, notes=text if decision == "reject" else rv.get("notes", ""))
        else:
            delta, labels = tweaks_from(text, chips or [])
            rv.update(via=via, decided_at=iso(t), changes=text, applied=labels, next_call_at=None)
            if delta:
                if any(j.status in ("queued", "running") for j in p.jobs):
                    raise ReviewError("This edit is already being re-made")
                p.settings = {**(p.settings or {}), **delta}
                s.add(Job(project_id=pid, type="founder_edit", max_attempts=2))
                p.status = "queued"
                rv["status"] = "rework"
            else:   # nothing Infinity can change by itself: keep the note for you
                rv.update(status="changes", notes=text)
        _save(s, p, rv)
        s.add(AuditLog(action="review.decide", detail={"project": pid, "decision": decision, "via": via,
                                                        "applied": rv.get("applied", [])}))
        s.commit()
        return rv


# ------------------------------------------------------------------ phone calls
def _variables(p: Project, rv: dict) -> dict:
    res = p.result or {}
    hook = ""
    try:
        import json
        from pathlib import Path
        meta = json.loads((Path(res.get("export_dir", "")) / "metadata.json").read_text(encoding="utf-8"))
        hook = ((meta.get("hook") or {}).get("hook") or "")[:160]
    except (OSError, ValueError, TypeError):
        pass
    return {"owner_name": os.getenv("ICOS_MY_NAME", "").strip() or (p.settings or {}).get("founder_name") or "there",
            "video_title": p.title, "brand": p.brand.name, "duration_seconds": round(float(res.get("duration") or 0)),
            "quality": "passed all quality checks" if res.get("qa_passed") else "has quality warnings",
            "hook_line": hook, "review_round": rv.get("round", 1)}


def call_now(pid: str) -> dict:
    """Places one call for this edit (used by the scheduler, and by "Call me now")."""
    base = notify.hooks.public_base()
    if not base:
        raise sarvam.SarvamError(notify.hooks.error or "No public link for the call report.")
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        rv = dict((p.result or {}).get("review") or {})
        calls = list(rv.get("calls") or [])
        call_id = f"{pid}-{rv.get('round', 1)}-{len(calls) + 1}"
        variables = _variables(p, rv)
    url = f"{base}/sarvam/webhook?call={call_id}&token={sarvam.token(call_id)}"
    res = sarvam.place_call(call_id, url, variables)
    calls.append({"id": call_id, "at": iso(now()), "attempt_id": res.get("attempt_id", ""), "outcome": "ringing"})
    db.audit("review.call", project=pid, call=call_id)
    return _patch(pid, status="calling", calls=calls, call_error="")


def on_report(call_id: str, payload: dict) -> dict:
    """Applies what was said on a call. Returns what happened (for the webhook reply)."""
    m = re.fullmatch(r"([a-f0-9]{12})-(\d+)-(\d+)", call_id or "")
    if not m:
        return {"ok": False, "why": "unknown call"}
    pid, rnd = m.group(1), int(m.group(2))
    rep = sarvam.read_report(payload)
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        rv = dict(((p.result or {}).get("review") or {})) if p else {}
    if not rv or rv.get("round") != rnd:
        return {"ok": True, "applied": "ignored (old round)"}
    got = sarvam.classify(rep["said"], rep["vars"]) if rep["connected"] else {"decision": "missed", "changes": "", "minutes": 10}
    calls = list(rv.get("calls") or [])
    for c in calls:
        if c["id"] == call_id:
            c.update(outcome=got["decision"], said=(rep["said"] or "")[:600])
    _patch(pid, calls=calls)
    if rv.get("status") not in OPEN:   # already answered on the computer
        return {"ok": True, "applied": "ignored (already decided)"}
    d = got["decision"]
    if d in ("approve", "reject", "later", "desk"):
        decide(pid, d, via="phone", minutes=got["minutes"])
    elif d == "changes":
        try:
            decide(pid, "changes", via="phone", text=got["changes"])
        except ReviewError as e:
            _patch(pid, status="changes", notes=got["changes"], call_error=str(e))
    else:   # missed or unclear: try again later, up to the limit
        _retry_later(pid, calls)
    return {"ok": True, "applied": d}


def _retry_later(pid: str, calls: list) -> None:
    if len(calls) >= max_calls():
        _patch(pid, status="pending", next_call_at=None, call_error=f"No answer after {len(calls)} calls. Review it on the computer.")
    else:
        _patch(pid, status="pending", next_call_at=iso(now() + timedelta(minutes=10)))


def tick(t: datetime | None = None) -> list[str]:
    """One pass of the call scheduler. Returns the project ids it acted on."""
    t = t or now()
    acted = []
    with db.SessionLocal() as s:
        rows = [(p.id, dict((p.result or {}).get("review") or {}))
                for p in s.query(Project).filter_by(kind="founder_edit", status="done")]
    for pid, rv in rows:
        st = rv.get("status")
        if st == "calling":
            last = parse((rv.get("calls") or [{}])[-1].get("at"))
            if last and t - last > CALL_TIMEOUT:
                calls = rv["calls"]
                calls[-1]["outcome"] = calls[-1].get("outcome") if calls[-1].get("outcome") != "ringing" else "no report"
                _retry_later(pid, calls)
                acted.append(pid)
            continue
        due = parse(rv.get("next_call_at"))
        if st != "pending" or not due or due > t:
            continue
        if len(rv.get("calls") or []) >= max_calls():
            _patch(pid, next_call_at=None)
            continue
        if not sarvam.ready():
            if not str(rv.get("call_error") or "").startswith("Calling isn't set up"):  # say it once
                _patch(pid, call_error="Calling isn't set up yet (Settings → Review alerts). Missing: "
                                       + ", ".join(sarvam.missing()))
            continue
        q = quiet_until(t)
        if q:
            _patch(pid, next_call_at=iso(q), call_error="")
            continue
        try:
            call_now(pid)
        except sarvam.SarvamError as e:
            log.warning("call for %s failed: %s", pid, e)
            calls = list(rv.get("calls") or []) + [{"id": f"{pid}-{rv.get('round', 1)}-x", "at": iso(t), "outcome": "failed"}]
            _patch(pid, call_error=str(e), calls=calls,
                   next_call_at=iso(t + timedelta(minutes=10)) if len(calls) < max_calls() else None)
        acted.append(pid)
    return acted


class Desk:
    """Background loop: places calls when edits wait too long."""

    def __init__(self):
        self.stop_evt = threading.Event()

    def start(self):
        self.stop_evt.clear()
        threading.Thread(target=self._loop, name="icos-review", daemon=True).start()

    def stop(self):
        self.stop_evt.set()
        notify.hooks.stop()

    def _loop(self):
        while not self.stop_evt.wait(20):
            try:
                tick()
            except Exception:  # noqa: BLE001
                log.exception("review scheduler failed")


desk = Desk()
