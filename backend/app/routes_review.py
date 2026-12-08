"""Review popup page + API, and the Review alerts settings (phone calls through Sarvam)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import config, db, notify, review, sarvam
from .db import Project

router = APIRouter()
SAFE_ID = re.compile(r"^[a-f0-9]{12}$")


def _get(s, pid: str) -> Project:
    p = s.get(Project, pid) if SAFE_ID.match(pid) else None
    if not p or p.kind != "founder_edit":
        raise HTTPException(404, "Not found")
    return p


@router.get("/review/{pid}")
def review_page(pid: str):
    return FileResponse(config.STATIC_DIR / "review.html")


@router.get("/api/projects/{pid}/review")
def review_state(pid: str):
    with db.SessionLocal() as s:
        p = _get(s, pid)
        res = p.result or {}
        meta = {}
        try:
            meta = json.loads((Path(res.get("export_dir", "")) / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        job = max(p.jobs, key=lambda j: j.created_at) if p.jobs else None
        return {"id": p.id, "title": p.title, "brand": p.brand.name, "accent": p.brand.accent, "status": p.status,
                "job": {"status": job.status, "progress": job.progress, "step": job.step} if job else None,
                "duration": res.get("duration"), "qa_passed": res.get("qa_passed"),
                "checks": (meta.get("quality") or {}).get("checks", []), "edit": meta.get("edit", {}),
                "hook": (meta.get("hook") or {}).get("hook") if isinstance(meta.get("hook"), dict) else None,
                "video": f"/api/projects/{p.id}/video" if res.get("export_dir") else None,
                "review": res.get("review"), "chips": {k: v[0] for k, v in review.CHIPS.items()},
                "calling": {"ready": sarvam.ready(), "after_min": review.call_after().total_seconds() / 60,
                            "quiet": _quiet_label(), "phone": _masked(sarvam.my_phone())}}


@router.get("/api/projects/{pid}/video")
def review_video(pid: str):
    with db.SessionLocal() as s:
        export_dir = (_get(s, pid).result or {}).get("export_dir")
    mp4 = Path(export_dir or "").resolve() / "final.mp4"
    if not export_dir or config.EXPORT_DIR not in mp4.parents or not mp4.is_file():
        raise HTTPException(404, "Not exported yet")
    return FileResponse(mp4, media_type="video/mp4")


class DecisionIn(BaseModel):
    decision: str
    chips: list[str] = Field(default_factory=list, max_length=20)
    text: str = Field("", max_length=1000)
    minutes: int = Field(30, ge=5, le=240)


@router.post("/api/projects/{pid}/review")
def review_decide(pid: str, body: DecisionIn):
    with db.SessionLocal() as s:
        _get(s, pid)
    try:
        return review.decide(pid, body.decision, via="desktop", chips=body.chips, text=body.text, minutes=body.minutes)
    except review.ReviewError as e:
        raise HTTPException(409 if "already" in str(e) else 400, str(e))


@router.post("/api/projects/{pid}/review/call")
def review_call_now(pid: str):
    with db.SessionLocal() as s:
        rv = (_get(s, pid).result or {}).get("review")
    if not rv:
        raise HTTPException(409, "This edit isn't waiting for review")
    try:
        return review.call_now(pid)
    except sarvam.SarvamError as e:
        raise HTTPException(502, str(e))


@router.post("/api/projects/{pid}/review/popup")
def review_popup(pid: str):
    with db.SessionLocal() as s:
        _get(s, pid)
    return {"opened": notify.popup(pid)}


# ------------------------------------------------------------------ settings
def _masked(phone: str) -> str:
    return (phone[:3] + " ••••• ••" + phone[-3:]) if len(phone) > 8 else ""


def _quiet_label() -> str:
    q = review.quiet_hours()
    if not q:
        return "off"
    f = lambda m: f"{m // 60:02d}:{m % 60:02d}"  # noqa: E731
    return f"{f(q[0])}-{f(q[1])}"


@router.get("/api/alerts")
def alerts_settings():
    return {"popup": notify.popups_on(), "call_after_min": review.call_after().total_seconds() / 60,
            "quiet_hours": _quiet_label(), "max_calls": review.max_calls(), "my_phone": _masked(sarvam.my_phone()),
            "my_name": sarvam.env("ICOS_MY_NAME"),
            "ids": {k: sarvam.env(k) for k in sarvam.FIELDS}, "auth_header": sarvam.env("SARVAM_AUTH_HEADER", "X-API-Key"),
            "api_key": "set" if sarvam.env("SARVAM_API_KEY") else "missing", "key_hint": sarvam.key_hint(),
            "webhook_secret": "set" if sarvam.env("SARVAM_WEBHOOK_SECRET") else "missing",
            "public_url": sarvam.env("ICOS_PUBLIC_WEBHOOK_URL"), "tunnel": notify.hooks.tunnel_url,
            "tunnel_error": notify.hooks.error, "missing": sarvam.missing(), "ready": sarvam.ready()}


class AlertsIn(BaseModel):
    popup: bool | None = None
    call_after_min: float | None = Field(None, ge=1, le=240)
    quiet_hours: str | None = Field(None, max_length=20)
    max_calls: int | None = Field(None, ge=1, le=6)
    my_phone: str | None = Field(None, max_length=20)
    my_name: str | None = Field(None, max_length=40)
    ids: dict[str, str] | None = None
    auth_header: str | None = Field(None, max_length=40)
    api_key: str | None = Field(None, max_length=300)
    webhook_secret: str | None = Field(None, max_length=300)
    public_url: str | None = Field(None, max_length=300)
    clear_keys: bool = False
    paste: str | None = Field(None, max_length=5000)


SAFE_VAL = re.compile(r"^[A-Za-z0-9_.:+\-]{0,120}$")


@router.post("/api/alerts")
def save_alerts(body: AlertsIn):
    up: dict[str, str] = {}
    filled: list[str] = []
    if body.paste and body.paste.strip():   # the whole block, as Sarvam / your notes have it
        got, _unknown = sarvam.parse_block(body.paste)
        if not got:
            raise HTTPException(400, "Couldn't find any Sarvam values in that. Paste lines like SARVAM_API_KEY=… or Agent ID: …")
        ids = dict(body.ids or {})
        for k, v in got.items():
            if k == "SARVAM_API_KEY":
                body.api_key = v
            elif k == "SARVAM_WEBHOOK_SECRET":
                body.webhook_secret = v
            elif k == "ICOS_MY_PHONE":
                body.my_phone = v
            else:
                ids[k] = v
        body.ids = ids
        labels = {**sarvam.FIELDS, "SARVAM_API_KEY": "API key", "SARVAM_WEBHOOK_SECRET": "Webhook secret",
                  "ICOS_MY_PHONE": "Your phone"}
        filled = [labels[k] for k in got]
    if body.popup is not None:
        up["ICOS_POPUP"] = "1" if body.popup else "0"
    if body.call_after_min is not None:
        up["ICOS_CALL_AFTER_MIN"] = f"{body.call_after_min:g}"
    if body.max_calls is not None:
        up["ICOS_MAX_CALLS"] = str(body.max_calls)
    if body.quiet_hours is not None:
        q = body.quiet_hours.strip().lower()
        if q not in ("", "off") and not re.fullmatch(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}", q):
            raise HTTPException(400, "Quiet hours look like 23:00-08:00 (or off)")
        up["ICOS_QUIET_HOURS"] = q.replace(" ", "") or "off"
    if body.my_phone:
        ph = re.sub(r"[\s()-]", "", body.my_phone)
        if not sarvam.E164.match(ph):
            raise HTTPException(400, "Write your number with the country code, like +919876543210")
        up["ICOS_MY_PHONE"] = ph
    if body.my_name is not None:
        up["ICOS_MY_NAME"] = re.sub(r"[^\w .'-]", "", body.my_name).strip()
    for k, v in (body.ids or {}).items():
        if k not in sarvam.FIELDS:
            raise HTTPException(400, f"Unknown field {k}")
        v = v.strip()
        if not v:
            continue
        if not SAFE_VAL.match(v):
            raise HTTPException(400, f"{sarvam.FIELDS[k]} has characters that don't belong in an id")
        if k == "SARVAM_APP_VERSION" and v and not v.isdigit():
            raise HTTPException(400, "Agent version is a number, like 10")
        up[k] = v
    if body.auth_header is not None:
        h = body.auth_header.strip() or "X-API-Key"
        if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", h):
            raise HTTPException(400, "Header name has odd characters")
        up["SARVAM_AUTH_HEADER"] = h
    if body.public_url is not None:
        u = body.public_url.strip().rstrip("/")
        if u and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?", u):
            raise HTTPException(400, "Public link must start with https://")
        up["ICOS_PUBLIC_WEBHOOK_URL"] = u
    for field, key in (("api_key", "SARVAM_API_KEY"), ("webhook_secret", "SARVAM_WEBHOOK_SECRET")):
        v = (getattr(body, field) or "").strip()
        if v:
            if not re.fullmatch(r"[\x21-\x7e]{8,300}", v):
                raise HTTPException(400, "That key has spaces or odd characters. Paste it again.")
            up[key] = v
    if body.clear_keys:
        up.update({"SARVAM_API_KEY": "", "SARVAM_WEBHOOK_SECRET": ""})
    if up:
        config.write_env(up)
        db.audit("settings.alerts", changed=sorted(up))  # names only, never values
    return {**alerts_settings(), "filled": filled}


@router.post("/api/alerts/test-call")
def test_call():
    """Calls you once with a sample edit, to check the setup. The answer is ignored."""
    if not sarvam.ready():
        raise HTTPException(400, "Missing: " + ", ".join(sarvam.missing()))
    base = notify.hooks.public_base()
    if not base:
        raise HTTPException(502, notify.hooks.error or "No public link for the call report.")
    call_id = "test-" + db.new_id()[:8]
    try:
        res = sarvam.place_call(call_id, f"{base}/sarvam/webhook?call={call_id}&token={sarvam.token(call_id)}",
                                {"owner_name": sarvam.env("ICOS_MY_NAME") or "there", "video_title": "Test call",
                                 "brand": "Infinity", "duration_seconds": 25, "quality": "passed all quality checks",
                                 "hook_line": "This is only a test call.", "review_round": 1})
    except sarvam.SarvamError as e:
        raise HTTPException(502, str(e))
    return {"ok": True, "attempt_id": res.get("attempt_id"), "webhook": base}
