"""AI Video / UGC Studio job: runs Higgsfield requests that YOU approved after seeing the estimate.

Modes
  image        Soul V2 text -> image
  animate      your image (or an earlier AI image) -> Hailuo 2.3 video
  ugc          Soul V2 image, then Hailuo animates it (two paid requests, both estimated up front)

Request ids are saved the moment a request is submitted, so a crash or retry resumes polling
instead of paying twice. Outputs are labelled AI-generated and never published.
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime

from . import config, db, media
from .db import Brand, CostEntry, Project
from .providers.higgsfield import MODELS, TERMINAL, HiggsfieldProvider, download
from .studio_jobs import IST

hf = HiggsfieldProvider()
POLL_S = 4.0


class AIVideoFailed(RuntimeError):
    """Final failure (not retried): Higgsfield failed/rejected the request."""


def stages_for(mode: str) -> list[str]:
    return {"image": ["soul-image"], "animate": ["hailuo-i2v"], "ugc": ["soul-image", "hailuo-i2v"]}[mode]


def stage_args(settings: dict, stage: str, image_url: str | None = None) -> dict:
    if stage == "soul-image":
        return {"prompt": settings.get("image_prompt") or settings.get("prompt", "")}
    return {"prompt": settings.get("motion_prompt") or settings.get("prompt", ""), "image_url": image_url or "",
            "duration": settings.get("duration", 6)}


def _save(pid: str, **kv):
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        p.result = {**(p.result or {}), **kv}
        s.commit()
        return dict(p.result)


def _refund(pid: str, stage: str, why: str):
    with db.SessionLocal() as s:
        for c in s.query(CostEntry).filter_by(project_id=pid, provider="higgsfield", counted=True).all():
            if stage in c.note:
                c.counted = False
                c.note += f" · not charged ({why})"
        s.commit()


def run(ctx) -> None:
    from .jobs import Cancelled
    with db.SessionLocal() as s:
        p = s.get(Project, ctx.project_id)
        st, res, brand = dict(p.settings), dict(p.result or {}), s.get(Brand, p.brand_id)
    work = config.WORK_DIR / ctx.project_id
    work.mkdir(parents=True, exist_ok=True)
    stages = stages_for(st["mode"])
    ctx.emit("job_started", {"mode": st["mode"], "stages": [MODELS[x]["label"] for x in stages],
                             "estimate": res.get("estimate"), "prompt": st.get("prompt", "")}, step="starting", progress=0.03)
    image_url = st.get("image_url")  # set when animating an earlier AI image
    outputs = res.get("outputs", {})
    for i, stage in enumerate(stages):
        base = i / len(stages)
        span = 1 / len(stages)
        ctx.checkpoint()
        if stage == "hailuo-i2v" and not image_url:
            if outputs.get("soul-image", {}).get("url"):
                image_url = outputs["soul-image"]["url"]
            elif st.get("image_file"):
                ctx.emit("step", {"label": "Uploading your image to Higgsfield"}, step="uploading", progress=base + .05 * span)
                image_url = hf.upload(config.UPLOAD_DIR / ctx.project_id / st["image_file"])
                ctx.emit("uploaded", {"file": st["image_file"]})
            else:
                raise AIVideoFailed("No input image for the video.")
        req = res.get("requests", {}).get(stage)
        if req and outputs.get(stage):
            continue  # finished on an earlier attempt
        if not req:
            ctx.emit("step", {"label": f"Submitting to {MODELS[stage]['label']}"}, step="submitting", progress=base + .1 * span)
            r = hf.submit_generation({"model": stage, "args": stage_args(st, stage, image_url),
                                      "idempotency_key": f"icos-{ctx.project_id}-{stage}"})
            req = {"request_id": r.get("request_id"), "status_url": r.get("status_url")}
            if not req["request_id"]:
                raise AIVideoFailed(f"Higgsfield did not return a request id: {json.dumps(r)[:300]}")
            res = _save(ctx.project_id, requests={**res.get("requests", {}), stage: req})
            ctx.emit("submitted", {"stage": stage, "label": MODELS[stage]["label"], "request_id": req["request_id"]})
        last, t0 = None, time.time()
        while True:
            try:
                ctx.checkpoint()
            except Cancelled:
                try:
                    hf.cancel_job(req["request_id"])
                    _refund(ctx.project_id, stage, "cancelled while queued")
                except Exception:  # noqa: BLE001  (already processing: cannot be cancelled, will be charged)
                    pass
                raise
            status = hf.get_job_status(req["request_id"], req.get("status_url"))
            state = status.get("status", "unknown")
            if state != last:
                ctx.emit("hf_status", {"stage": stage, "status": state, "elapsed": round(time.time() - t0)})
                last = state
            if state in TERMINAL:
                break
            ctx.emit("tick", {"stage": stage, "elapsed": round(time.time() - t0)},
                     progress=base + span * min(.85, .15 + (time.time() - t0) / 240))
            time.sleep(POLL_S)
        if state != "completed":
            _refund(ctx.project_id, stage, state)
            raise AIVideoFailed({"nsfw": "Higgsfield blocked this request as unsafe content (not charged).",
                                 "failed": f"Higgsfield failed the request (not charged). {status.get('error') or ''}"}
                                .get(state, f"Request ended as {state}."))
        url = hf.retrieve_output(status)
        ext = ".mp4" if MODELS[stage]["kind"] == "video" else (".png" if ".png" in url.split("?")[0] else ".jpg")
        name = f"{stage}{ext}"
        ctx.emit("step", {"label": "Downloading the result"}, step="downloading", progress=base + .9 * span)
        download(url, work / name)
        outputs[stage] = {"file": name, "url": url, "kind": MODELS[stage]["kind"], "expires_at": status.get("expires_at")}
        res = _save(ctx.project_id, outputs=outputs)
        ctx.emit("hf_output", {"stage": stage, "file": name, "kind": MODELS[stage]["kind"]})

    final = outputs[stages[-1]]
    checks = [{"name": "Output downloaded", "ok": (work / final["file"]).stat().st_size > 1000}]
    if final["kind"] == "video":
        info = media.probe(work / final["file"])
        checks += [{"name": f"Video stream · {info.get('width')}x{info.get('height')}", "ok": bool(info.get("width"))},
                   {"name": f"Duration {info.get('duration', 0):.1f}s", "ok": info.get("duration", 0) > 1}]
        media.thumbnail(work / final["file"], min(1.0, info.get("duration", 1) / 2), work / "thumbnail.jpg", width=540)
    passed = all(c["ok"] for c in checks)
    ctx.emit("qa", {"passed": passed, "checks": checks}, step="checking", progress=.96)
    if not passed:
        raise AIVideoFailed("The downloaded output failed the quality check.")

    now = datetime.now(IST)
    out = config.EXPORT_DIR / brand.slug / f"{now:%Y}" / f"{now:%m}" / ctx.project_id
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for o in outputs.values():
        shutil.copy2(work / o["file"], out / o["file"])
        files.append(o["file"])
    meta = {"project_id": ctx.project_id, "brand": brand.slug, "created_at": now.isoformat(), "provider": "higgsfield",
            "models": [MODELS[x]["id"] for x in stages], "prompt": st.get("prompt"), "published": False,
            "ai_generated": True, "estimate": res.get("estimate"), "consent": st.get("consent"),
            "ai_disclosure": "AI-generated with Higgsfield. Label it as AI-generated (Instagram 'AI info') when posting."}
    (out / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    files.append("metadata.json")
    _save(ctx.project_id, export_dir=str(out), files=files, final=final["file"], published=False)
    ctx.emit("exported", {"dir": str(out), "files": files, "final": final["file"], "kind": final["kind"]},
             step="exported", progress=1.0)
