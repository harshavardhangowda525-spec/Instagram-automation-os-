"""API for Script Studio, AI Video Studio, Planner + review queue, Costs and Settings."""
from __future__ import annotations

import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from . import claude_local, config, db, planner
from .aivideo import stages_for, stage_args
from .db import AuditLog, Brand, Consent, CostEntry, Job, PlanItem, Project
from .providers.higgsfield import MODELS, UPLOAD_TYPES, HiggsfieldError, HiggsfieldProvider
from .providers.base import ProviderNotReady
from .studio_jobs import FORMATS, IST

router = APIRouter(prefix="/api")
hf = HiggsfieldProvider()
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
KEY_RX = re.compile(r"^[A-Za-z0-9_\-.:]{8,256}$")


def _brand_id(s, slug: str) -> int:
    b = s.query(Brand).filter_by(slug=slug).first()
    if not b:
        raise HTTPException(400, f"Unknown brand '{slug}'")
    return b.id


# ------------------------------------------------------------------ Claude
@router.get("/claude")
def claude_status():
    return claude_local.status()


# ------------------------------------------------------------------ Script Studio
class ScriptIn(BaseModel):
    brand: str = "infinity-web-apps"
    format: str = "reel"
    brief: str = Field(..., min_length=3, max_length=8000)
    title: str = Field("", max_length=200)


@router.get("/scripts/formats")
def script_formats():
    return [{"key": k, "skill": v[0], "label": v[1]} for k, v in FORMATS.items()]


@router.post("/scripts", status_code=201)
def create_script(body: ScriptIn):
    if body.format not in FORMATS:
        raise HTTPException(400, f"Unknown format. Use one of: {', '.join(FORMATS)}")
    if not claude_local.find_bin():
        raise HTTPException(400, claude_local.status()["status"])
    with db.SessionLocal() as s:
        bid = _brand_id(s, body.brand)
    pid = planner.create_script_project(bid, body.format, body.brief.strip(), body.title.strip())
    db.audit("script.create", project=pid, format=body.format)
    return {"id": pid}


# ------------------------------------------------------------------ Planner + review queue
class PlanIn(BaseModel):
    brand: str = "infinity-web-apps"
    brief: str = Field(..., min_length=3, max_length=8000)
    start: str = ""


class ItemIn(BaseModel):
    brand: str = "infinity-web-apps"
    day: str
    slot: str = "19:00"
    format: str = "reel"
    idea: str = Field(..., min_length=2, max_length=500)
    angle: str = Field("", max_length=2000)


class ItemPatch(BaseModel):
    day: str | None = None
    slot: str | None = None
    format: str | None = None
    idea: str | None = Field(None, max_length=500)
    angle: str | None = Field(None, max_length=2000)
    status: str | None = None


def _item_json(i: PlanItem) -> dict:
    return {"id": i.id, "brand": i.brand.slug, "brand_name": i.brand.name, "day": i.day, "slot": i.slot,
            "format": i.format, "idea": i.idea, "angle": i.angle, "status": i.status, "project_id": i.project_id}


@router.post("/plans", status_code=201)
def create_plan(body: PlanIn):
    start = body.start or datetime.now(IST).date().isoformat()
    if not DAY.match(start):
        raise HTTPException(400, "start must be YYYY-MM-DD")
    if not claude_local.find_bin():
        raise HTTPException(400, claude_local.status()["status"])
    pid = db.new_id()
    with db.SessionLocal() as s:
        bid = _brand_id(s, body.brand)
        s.add(Project(id=pid, brand_id=bid, title=f"Week of {start}", kind="plan", status="queued",
                      settings={"brief": body.brief.strip(), "start": start}))
        s.add(Job(project_id=pid, type="plan", max_attempts=1))
        s.commit()
    return {"id": pid}


@router.get("/plan")
def list_plan(start: str = "", days: int = 14):
    start = start or datetime.now(IST).date().isoformat()
    if not DAY.match(start):
        raise HTTPException(400, "start must be YYYY-MM-DD")
    end = date.fromordinal(date.fromisoformat(start).toordinal() + max(1, min(days, 62)) - 1).isoformat()
    with db.SessionLocal() as s:
        rows = (s.query(PlanItem).filter(PlanItem.day >= start, PlanItem.day <= end)
                .order_by(PlanItem.day, PlanItem.slot).all())
        return {"start": start, "end": end, "items": [_item_json(i) for i in rows]}


@router.post("/plan/items", status_code=201)
def add_item(body: ItemIn):
    if not DAY.match(body.day) or (body.slot and not HHMM.match(body.slot)):
        raise HTTPException(400, "Use day YYYY-MM-DD and slot HH:MM")
    with db.SessionLocal() as s:
        it = PlanItem(brand_id=_brand_id(s, body.brand), day=body.day, slot=body.slot,
                      format=body.format if body.format in FORMATS else "reel", idea=body.idea, angle=body.angle)
        s.add(it)
        s.commit()
        return _item_json(s.get(PlanItem, it.id))


@router.patch("/plan/items/{iid}")
def patch_item(iid: str, body: ItemPatch):
    with db.SessionLocal() as s:
        it = s.get(PlanItem, iid)
        if not it:
            raise HTTPException(404, "Not found")
        if body.day is not None:
            if not DAY.match(body.day):
                raise HTTPException(400, "day must be YYYY-MM-DD")
            it.day = body.day
        if body.slot is not None:
            if body.slot and not HHMM.match(body.slot):
                raise HTTPException(400, "slot must be HH:MM")
            it.slot = body.slot
        if body.format is not None and body.format in FORMATS:
            it.format = body.format
        if body.idea is not None:
            it.idea = body.idea
        if body.angle is not None:
            it.angle = body.angle
        if body.status is not None:
            if body.status not in ("idea", "approved", "rejected", "posted"):
                raise HTTPException(400, "status must be idea, approved, rejected or posted")
            it.status = body.status
        s.commit()
        return _item_json(it)


@router.delete("/plan/items/{iid}")
def delete_item(iid: str):
    with db.SessionLocal() as s:
        it = s.get(PlanItem, iid)
        if not it:
            raise HTTPException(404, "Not found")
        s.delete(it)
        s.commit()
    return {"deleted": iid}


@router.post("/plan/items/{iid}/draft", status_code=201)
def draft_item(iid: str):
    if not claude_local.find_bin():
        raise HTTPException(400, claude_local.status()["status"])
    try:
        return {"id": planner.draft_item(iid)}
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/automation/run-now")
def automation_run_now():
    return {"drafted": planner.run_daily()}


@router.get("/review")
def review_queue():
    with db.SessionLocal() as s:
        rows = s.query(Project).filter_by(kind="script", status="done").order_by(Project.created_at.desc()).limit(60)
        return [{"id": p.id, "title": p.title, "brand": p.brand.slug, "brand_name": p.brand.name,
                 "format": (p.result or {}).get("format"), "review": (p.result or {}).get("review", "pending"),
                 "human_score": ((p.result or {}).get("detect") or {}).get("human_score"),
                 "created_at": p.created_at.isoformat()} for p in rows]


class ReviewIn(BaseModel):
    decision: str


@router.post("/review/{pid}")
def review_decide(pid: str, body: ReviewIn):
    if body.decision not in ("approved", "rejected", "posted", "pending"):
        raise HTTPException(400, "decision must be approved, rejected, posted (you posted it yourself) or pending")
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        if not p or p.kind != "script":
            raise HTTPException(404, "Not found")
        p.result = {**(p.result or {}), "review": body.decision}
        for it in s.query(PlanItem).filter_by(project_id=pid):
            it.status = {"pending": "review"}.get(body.decision, body.decision)
        s.add(AuditLog(action="review.decide", detail={"project": pid, "decision": body.decision}))
        s.commit()
    return {"id": pid, "review": body.decision}


# ------------------------------------------------------------------ Costs
def month_spent_inr() -> float:
    start = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with db.SessionLocal() as s:
        rows = s.query(CostEntry).filter(CostEntry.counted.is_(True)).all()
        return round(sum(r.inr for r in rows if (r.ts if r.ts.tzinfo else r.ts.replace(tzinfo=timezone.utc)) >= start), 2)


@router.get("/costs")
def costs():
    budget = float(db.get_setting("monthly_budget_inr") or 0)
    spent = month_spent_inr()
    with db.SessionLocal() as s:
        rows = s.query(CostEntry).order_by(CostEntry.ts.desc()).limit(150).all()
        entries = [{"ts": r.ts.isoformat(), "provider": r.provider, "project_id": r.project_id, "usd": r.usd,
                    "inr": r.inr, "counted": r.counted, "note": r.note} for r in rows]
    by = {}
    for e in entries:
        if e["counted"]:
            by[e["provider"]] = round(by.get(e["provider"], 0) + e["inr"], 2)
    return {"budget_inr": budget, "spent_inr": spent, "remaining_inr": round(budget - spent, 2),
            "by_provider": by, "entries": entries, "usd_inr": db.get_setting("usd_inr")}


# ------------------------------------------------------------------ AI Video Studio (Higgsfield)
@router.get("/video/models")
def video_models():
    return {"models": {k: {"label": m["label"], "kind": m["kind"], "id": m["id"]} for k, m in MODELS.items()},
            "provider": hf.validate_configuration()}


@router.post("/video/quote", status_code=201)
async def video_quote(brand: str = Form("infinity-web-apps"), mode: str = Form("ugc"), prompt: str = Form(""),
                      image_prompt: str = Form(""), motion_prompt: str = Form(""), duration: int = Form(6),
                      source_project: str = Form(""), person_in_image: bool = Form(False),
                      consent_subject: str = Form(""), consent_ok: bool = Form(False),
                      image: UploadFile | None = File(None)):
    if mode not in ("image", "animate", "ugc"):
        raise HTTPException(400, "mode must be image, animate or ugc")
    if config.higgsfield_key_state() != "set":
        raise HTTPException(400, "Add your Higgsfield API key id and secret in Settings first.")
    if not (prompt or image_prompt or motion_prompt).strip():
        raise HTTPException(400, "Write a prompt first.")
    if len(prompt) + len(image_prompt) + len(motion_prompt) > 4000:
        raise HTTPException(400, "Prompts are too long (4000 characters max).")
    pid = db.new_id()
    st = {"mode": mode, "prompt": prompt.strip(), "image_prompt": image_prompt.strip(),
          "motion_prompt": motion_prompt.strip(), "duration": 10 if duration == 10 else 6}
    with db.SessionLocal() as s:
        bid = _brand_id(s, brand)
    if mode == "animate":
        if image and image.filename:
            ext = Path(image.filename).suffix.lower()
            if ext not in UPLOAD_TYPES:
                raise HTTPException(400, "Use a JPG, PNG or WEBP image.")
            if person_in_image and not (consent_ok and consent_subject.strip()):
                raise HTTPException(400, "This image shows a real person: name them and confirm you have their "
                                         "consent to animate their likeness with AI.")
            data = await image.read(25 * 1024 * 1024 + 1)
            if len(data) > 25 * 1024 * 1024:
                raise HTTPException(413, "Image is larger than 25 MB.")
            (config.UPLOAD_DIR / pid).mkdir(parents=True, exist_ok=True)
            (config.WORK_DIR / pid).mkdir(parents=True, exist_ok=True)
            (config.UPLOAD_DIR / pid / f"input{ext}").write_bytes(data)
            shutil.copy2(config.UPLOAD_DIR / pid / f"input{ext}", config.WORK_DIR / pid / f"input{ext}")
            st["image_file"] = f"input{ext}"
            if person_in_image:
                st["consent"] = {"subject": consent_subject.strip()[:200], "confirmed": True}
        elif re.fullmatch(r"[a-f0-9]{12}", source_project or ""):
            with db.SessionLocal() as s:
                src = s.get(Project, source_project)
                out = ((src.result or {}).get("outputs") or {}).get("soul-image") if src else None
            if not out:
                raise HTTPException(400, "That project has no AI image to animate.")
            st["image_url"], st["source_project"] = out["url"], source_project
        else:
            raise HTTPException(400, "Upload an image, or pick one of your AI images to animate.")

    # Estimate every paid request up front with Higgsfield's own /estimate endpoint.
    stages, rate = stages_for(mode), float(db.get_setting("usd_inr") or 88)
    est, unknown = [], False
    for stage in stages:
        img = st.get("image_url") or "https://upload.wikimedia.org/wikipedia/commons/3/3f/Placeholder_view_vector.svg"
        try:
            usd = hf.estimate_cost({"model": stage, "args": stage_args(st, stage, img)})["usd"]
            est.append({"stage": stage, "label": MODELS[stage]["label"], "usd": usd, "inr": round(usd * rate, 2)})
        except (HiggsfieldError, ProviderNotReady) as e:
            unknown = True
            est.append({"stage": stage, "label": MODELS[stage]["label"], "usd": None, "inr": None, "error": str(e)[:300]})
    total_inr = round(sum(x["inr"] or 0 for x in est), 2)
    budget, spent = float(db.get_setting("monthly_budget_inr") or 0), month_spent_inr()
    estimate = {"stages": est, "total_usd": round(sum(x["usd"] or 0 for x in est), 4), "total_inr": total_inr,
                "usd_inr": rate, "unknown": unknown, "budget_inr": budget, "spent_inr": spent,
                "fits": spent + total_inr <= budget}
    title = (prompt or image_prompt or motion_prompt).strip().split("\n")[0][:120]
    with db.SessionLocal() as s:
        s.add(Project(id=pid, brand_id=bid, title=title, kind="ai_video", status="awaiting_approval", settings=st,
                      result={"estimate": estimate}))
        if st.get("consent"):
            s.add(Consent(project_id=pid, subject=st["consent"]["subject"],
                          statement="User confirmed they have this person's consent to animate their likeness with AI."))
        s.add(AuditLog(action="video.quote", detail={"project": pid, "mode": mode, "total_inr": total_inr}))
        s.commit()
    return {"id": pid, "estimate": estimate}


class ApproveIn(BaseModel):
    accept_unknown_cost: bool = False


@router.post("/video/{pid}/approve")
def video_approve(pid: str, body: ApproveIn):
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        if not p or p.kind != "ai_video":
            raise HTTPException(404, "Not found")
        if p.status != "awaiting_approval":
            raise HTTPException(409, "This request was already approved or cancelled.")
        est = (p.result or {}).get("estimate") or {}
        if est.get("unknown") and not body.accept_unknown_cost:
            raise HTTPException(400, "Higgsfield could not estimate this request. Tick 'accept unknown cost' to go ahead.")
        budget, spent = float(db.get_setting("monthly_budget_inr") or 0), month_spent_inr()
        if spent + (est.get("total_inr") or 0) > budget:
            raise HTTPException(402, f"This would take you over your monthly budget (₹{spent:.0f} spent of ₹{budget:.0f}). "
                                     "Raise the budget in Settings if you want to go ahead.")
        for x in est.get("stages", []):
            s.add(CostEntry(provider="higgsfield", project_id=pid, usd=x.get("usd") or 0, inr=x.get("inr") or 0,
                            counted=True, note=f"{x['stage']} · Higgsfield estimate at approval"))
        p.status = "queued"
        s.add(Job(project_id=pid, type="ai_video", max_attempts=3))
        s.add(AuditLog(action="video.approve", detail={"project": pid, "total_inr": est.get("total_inr")}))
        s.commit()
    return {"id": pid, "status": "queued"}


@router.post("/video/{pid}/discard")
def video_discard(pid: str):
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        if not p or p.kind != "ai_video" or p.status != "awaiting_approval":
            raise HTTPException(409, "Only a quote that hasn't been approved can be discarded.")
        p.status = "cancelled"
        s.commit()
    return {"id": pid, "status": "cancelled"}


# ------------------------------------------------------------------ Settings
class SettingsIn(BaseModel):
    monthly_budget_inr: float | None = Field(None, ge=0, le=10_000_000)
    usd_inr: float | None = Field(None, gt=1, lt=1000)
    automation_enabled: bool | None = None
    automation_time: str | None = None
    higgsfield_key_id: str | None = None
    higgsfield_key_secret: str | None = None
    clear_higgsfield: bool = False


@router.get("/settings")
def get_settings():
    return {**db.all_settings(), "higgsfield_key": config.higgsfield_key_state(), "claude": claude_local.status(),
            "env_file": str(config.ROOT / ".env"), "export_dir": str(config.EXPORT_DIR)}


@router.post("/settings")
def save_settings(body: SettingsIn):
    if body.monthly_budget_inr is not None:
        db.set_setting("monthly_budget_inr", round(body.monthly_budget_inr, 2))
    if body.usd_inr is not None:
        db.set_setting("usd_inr", round(body.usd_inr, 4))
    if body.automation_enabled is not None:
        db.set_setting("automation_enabled", body.automation_enabled)
    if body.automation_time is not None:
        if not HHMM.match(body.automation_time):
            raise HTTPException(400, "automation_time must be HH:MM (24h, IST)")
        db.set_setting("automation_time", body.automation_time)
    if body.clear_higgsfield:
        config.write_env({"HIGGSFIELD_API_KEY": "", "HF_API_KEY_ID": "", "HF_API_KEY_SECRET": ""})
        db.audit("settings.higgsfield_key", change="cleared")
    kid, sec = (body.higgsfield_key_id or "").strip(), (body.higgsfield_key_secret or "").strip()
    if kid or sec:
        if ":" in kid and not sec:  # pasted as "id:secret"
            kid, _, sec = kid.partition(":")
        if not (KEY_RX.match(kid) and KEY_RX.match(sec)) or ":" in kid + sec:
            raise HTTPException(400, "That doesn't look like a Higgsfield key id and secret. Paste both, without spaces.")
        config.write_env({"HIGGSFIELD_API_KEY": "", "HF_API_KEY_ID": kid, "HF_API_KEY_SECRET": sec})
        db.audit("settings.higgsfield_key", change="saved")  # the key itself is never logged
    return get_settings()
