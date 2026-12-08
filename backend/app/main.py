"""Infinity Content OS · local API + studio UI. Run: python -m backend.app (binds 127.0.0.1)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, media, skills
from .db import Asset, AuditLog, Brand, Job, JobEvent, Project, QualityReport
from .founder import DEFAULT_SETTINGS
from .jobs import TERMINAL, cloud_worker, worker
from .planner import scheduler
from .review import desk
from .routes_review import router as review_router
from .routes_studio import router as studio_router
from .providers import PROVIDERS

import logging
import logging.handlers
import platform
import subprocess
import sys
import traceback
from collections import deque

log = logging.getLogger("icos")
CLIENT_ERRORS: deque = deque(maxlen=20)


def _setup_logging() -> None:
    """Errors go to data/icos.log too, so a problem report can include them."""
    try:
        config.ensure_dirs()
        root = logging.getLogger()
        if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
            fh = logging.handlers.RotatingFileHandler(config.DATA_DIR / "icos.log", maxBytes=1_000_000, backupCount=1,
                                                      encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            fh.setLevel(logging.INFO)
            root.addHandler(fh)
            if root.level > logging.INFO or root.level == logging.NOTSET:
                root.setLevel(logging.INFO)
    except OSError:
        pass


_setup_logging()

SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
SAFE_ID = re.compile(r"^[a-f0-9]{12}$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    worker.start()
    cloud_worker.start()
    scheduler.start()
    desk.start()
    yield
    desk.stop()
    scheduler.stop()
    cloud_worker.stop()
    worker.stop()


app = FastAPI(title="Infinity Content OS", lifespan=lifespan)
app.include_router(studio_router)
app.include_router(review_router)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Say what actually went wrong (in the red error text) instead of a bare 'Internal Server Error'."""
    log.error("%s %s failed:\n%s", request.method, request.url.path, traceback.format_exc())
    return JSONResponse({"detail": f"Something went wrong on this computer: {type(exc).__name__}: {str(exc)[:400]}. "
                                   "Use 'Copy problem report' and send it."}, status_code=500)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Blocks DNS-rebinding (foreign Host header) and cross-site requests from other web pages."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    if host not in LOCAL_HOSTS:
        return JSONResponse({"detail": "This studio only answers on localhost."}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
        o = re.sub(r"^https?://", "", origin).rsplit(":", 1)[0]
        if o not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/") or p.startswith("/review/"):
        # always check for a newer page/script, so an update is used right away (unchanged files: quick 304)
        response.headers["Cache-Control"] = "no-cache"
    return response


def _project(s, pid: str) -> Project:
    if not SAFE_ID.match(pid):
        raise HTTPException(404, "Project not found")
    p = s.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


def _project_json(p: Project) -> dict:
    job = max(p.jobs, key=lambda j: j.created_at) if p.jobs else None
    src = next((a for a in p.assets if a.kind == "source"), None)
    return {"id": p.id, "title": p.title, "kind": p.kind, "status": p.status, "brand": p.brand.slug,
            "brand_name": p.brand.name, "settings": p.settings, "result": p.result,
            "created_at": p.created_at.isoformat(),
            "source": {"name": src.original_name, **(src.meta or {})} if src else None,
            "job": {"id": job.id, "status": job.status, "step": job.step, "progress": job.progress,
                    "attempts": job.attempts, "error": job.error} if job else None}


# ---------------------------------------------------------------- status
@app.get("/api/health")
def health():
    from .transcribe import _model_name
    from . import claude_local
    return {"ok": True, "tools": media.tools(), "claude": claude_local.status(), "skills": skills.available(), "whisper_model": config.WHISPER_MODEL,
            "whisper_loaded": _model_name, "worker": {"paused": worker.paused.is_set(), "current": worker.current},
            "host": config.HOST, "export_dir": str(config.EXPORT_DIR)}


@app.get("/api/providers")
def providers():
    return [p.summary() for p in PROVIDERS]


@app.get("/api/brands")
def brands():
    with db.SessionLocal() as s:
        return [{"slug": b.slug, "name": b.name, "tagline": b.tagline, "cta": b.cta, "accent": b.accent,
                 "accent2": b.accent2, "bg": b.bg} for b in s.query(Brand).order_by(Brand.id)]


# ---------------------------------------------------------------- projects
@app.get("/api/projects")
def list_projects(kind: str = ""):
    with db.SessionLocal() as s:
        q = s.query(Project)
        if kind:
            q = q.filter(Project.kind == kind)
        return [_project_json(p) for p in q.order_by(Project.created_at.desc()).limit(50)]


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    with db.SessionLocal() as s:
        return _project_json(_project(s, pid))


@app.post("/api/projects", status_code=201)
async def create_project(file: UploadFile = File(...), brand: str = Form("infinity-web-apps"),
                         title: str = Form(""), settings: str = Form("{}")):
    name = Path(file.filename or "upload.mp4").name
    ext = Path(name).suffix.lower()
    if ext not in config.ALLOWED_VIDEO_EXT:
        raise HTTPException(400, f"Unsupported file type {ext or '(none)'}. Use one of: "
                                 f"{', '.join(sorted(config.ALLOWED_VIDEO_EXT))}")
    try:
        opts = {**DEFAULT_SETTINGS, **{k: v for k, v in json.loads(settings or "{}").items() if k in DEFAULT_SETTINGS}}
    except json.JSONDecodeError:
        raise HTTPException(400, "settings must be JSON")
    with db.SessionLocal() as s:
        b = s.query(Brand).filter_by(slug=brand).first()
        if not b:
            raise HTTPException(400, f"Unknown brand '{brand}'")
        brand_id = b.id

    pid = db.new_id()
    dest_dir = config.UPLOAD_DIR / pid
    dest_dir.mkdir(parents=True)
    dest = dest_dir / f"source{ext}"
    h, size, limit = hashlib.sha256(), 0, config.MAX_UPLOAD_MB * 1024 * 1024
    with dest.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                shutil.rmtree(dest_dir, ignore_errors=True)
                raise HTTPException(413, f"File is larger than {config.MAX_UPLOAD_MB} MB")
            h.update(chunk)
            out.write(chunk)
    try:
        info = media.probe(dest)
    except media.MediaError as e:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(400, f"Could not read this video: {e}")
    digest = hashlib.sha256((h.hexdigest() + brand + json.dumps(opts, sort_keys=True)).encode()).hexdigest()

    with db.SessionLocal() as s:
        dup = (s.query(Project).join(Job).filter(Project.source_hash == digest, Job.status.in_(["queued", "running"]))
               .first())
        if dup:  # duplicate job prevention: same file + same settings already in progress
            shutil.rmtree(dest_dir, ignore_errors=True)
            return {**_project_json(dup), "duplicate": True}
        p = Project(id=pid, brand_id=brand_id, title=(title or Path(name).stem)[:200], settings=opts,
                    source_hash=digest, status="queued")
        s.add(p)
        s.add(Asset(project_id=pid, kind="source", path=str(dest), original_name=name[:255], size=size, meta=info))
        s.add(Job(project_id=pid, type="founder_edit"))
        s.add(AuditLog(action="project.create", detail={"project": pid, "file": name, "size": size}))
        s.commit()
        return _project_json(s.get(Project, pid))


@app.post("/api/projects/{pid}/retry")
def retry_project(pid: str):
    with db.SessionLocal() as s:
        p = _project(s, pid)
        if any(j.status in ("queued", "running") for j in p.jobs):
            raise HTTPException(409, "This project already has a job in progress")
        if p.kind == "ai_video":
            raise HTTPException(409, "Paid AI requests are not re-run automatically. Create a new quote instead.")
        s.add(Job(project_id=pid, type=p.kind if p.kind in ("script", "plan") else "founder_edit",
                  max_attempts=1 if p.kind in ("script", "plan") else 2))
        p.status = "queued"
        s.commit()
        return _project_json(s.get(Project, pid))


@app.delete("/api/projects/{pid}")
def delete_project(pid: str, exports: bool = False):
    with db.SessionLocal() as s:
        p = _project(s, pid)
        if any(j.status == "running" for j in p.jobs):
            raise HTTPException(409, "Cancel the running job first")
        export_dir = (p.result or {}).get("export_dir")
        for j in p.jobs:
            s.query(JobEvent).filter_by(job_id=j.id).delete()
        s.query(QualityReport).filter_by(project_id=pid).delete()
        s.delete(p)
        s.add(AuditLog(action="project.delete", detail={"project": pid, "exports": exports}))
        s.commit()
    shutil.rmtree(config.UPLOAD_DIR / pid, ignore_errors=True)
    shutil.rmtree(config.WORK_DIR / pid, ignore_errors=True)
    if exports and export_dir:
        ed = Path(export_dir).resolve()
        if config.EXPORT_DIR in ed.parents:
            shutil.rmtree(ed, ignore_errors=True)
    return {"deleted": pid}


# ---------------------------------------------------------------- jobs + events
@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    with db.SessionLocal() as s:
        job = s.get(Job, jid) if SAFE_ID.match(jid) else None
        if not job:
            raise HTTPException(404, "Job not found")
        if job.status == "queued":
            job.status = "cancelled"
            s.get(Project, job.project_id).status = "cancelled"
            s.add(JobEvent(job_id=jid, kind="cancelled", data={"message": "Cancelled before it started."}))
        elif job.status == "running":
            job.cancel_requested = True
        s.commit()
        return {"id": jid, "status": job.status, "cancel_requested": job.cancel_requested}


@app.post("/api/worker/{action}")
def worker_control(action: str):
    if action == "pause":
        worker.paused.set()
    elif action == "resume":
        worker.paused.clear()
    else:
        raise HTTPException(404, "Use pause or resume")
    return {"paused": worker.paused.is_set()}


@app.get("/api/jobs/{jid}/events")
async def job_events(jid: str, after: int = 0):
    if not SAFE_ID.match(jid):
        raise HTTPException(404, "Job not found")

    async def stream():
        last, idle = after, 0
        while True:
            with db.SessionLocal() as s:
                job = s.get(Job, jid)
                if not job:
                    yield "event: end\ndata: {}\n\n"
                    return
                rows = s.query(JobEvent).filter(JobEvent.job_id == jid, JobEvent.id > last).order_by(JobEvent.id).all()
                status = job.status
            for r in rows:
                last = r.id
                payload = {"id": r.id, "kind": r.kind, "data": r.data, "ts": r.ts.isoformat()}
                yield f"id: {r.id}\ndata: {json.dumps(payload)}\n\n"
            if status in TERMINAL and not rows:
                yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                return
            idle = idle + 1 if not rows else 0
            if idle % 30 == 29:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.35)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- files (path-traversal safe)
@app.get("/files/{pid}/{name}")
def project_file(pid: str, name: str):
    if not SAFE_ID.match(pid) or not SAFE_NAME.match(name):
        raise HTTPException(404, "Not found")
    base = (config.WORK_DIR / pid).resolve()
    target = (base / name).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(target)


@app.get("/api/projects/{pid}/download")
def download_export(pid: str, all: bool = False):
    """The finished edit as a browser download: the MP4, or every export file zipped (all=1)."""
    with db.SessionLocal() as s:
        p = _project(s, pid)
        export_dir, title = (p.result or {}).get("export_dir"), p.title
    if not export_dir:
        raise HTTPException(404, "This edit hasn't been exported yet")
    base = Path(export_dir).resolve()
    if config.EXPORT_DIR not in base.parents or not base.is_dir():
        raise HTTPException(404, "Export folder not found")
    stem = (re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower() or "founder-edit")[:60]
    if not all:
        mp4 = base / "final.mp4"
        if not mp4.is_file():
            raise HTTPException(404, "final.mp4 not found")
        return FileResponse(mp4, media_type="video/mp4", filename=f"{stem}.mp4")
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for f in sorted(base.iterdir()):
            if f.is_file():
                z.write(f, f"{stem}/{stem}.mp4" if f.name == "final.mp4" else f"{stem}/{f.name}")
    return StreamingResponse(iter([buf.getvalue()]), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{stem}.zip"'})


# ---------------------------------------------------------------- skills (vendored ig-* scripts)
class SkillIn(BaseModel):
    text: str = Field(..., max_length=20000)
    target: float | None = None
    keywords: list[str] | None = None


@app.post("/api/skills/{name}")
def run_skill(name: str, body: SkillIn):
    try:
        if name == "hookscore":
            return skills.score_hooks(body.text.splitlines())
        if name == "beats":
            return skills.beats(body.text, body.target)
        if name == "caption":
            return skills.lint_caption(body.text, body.keywords)
        if name == "humanize":
            return skills.humanize(body.text)
        if name == "detect":
            return skills.detect(body.text)
    except skills.SkillError as e:
        raise HTTPException(500, str(e))
    raise HTTPException(404, "Skill not found. Use hookscore, beats, caption, humanize or detect.")


# ---------------------------------------------------------------- problem report
class ClientErrorIn(BaseModel):
    message: str = Field("", max_length=2000)
    where: str = Field("", max_length=200)


@app.post("/api/client-error")
def client_error(body: ClientErrorIn):
    CLIENT_ERRORS.append(f"{body.where}: {body.message}")
    log.warning("page error · %s: %s", body.where, body.message)
    return {"ok": True}


def _version(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
        return (out.stdout or out.stderr).strip().splitlines()[0][:120]
    except (OSError, IndexError, subprocess.TimeoutExpired) as e:
        return f"not found ({type(e).__name__})"


@app.get("/api/diagnostics")
def diagnostics():
    """Plain-text report for support. No keys, no file contents."""
    lines = ["Infinity Content OS problem report"]
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.ROOT, capture_output=True, text=True,
                                timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        commit = "?"
    lines += [f"version {commit} · Python {sys.version.split()[0]} · {platform.platform()}",
              f"ffmpeg: {_version([config.FFMPEG, '-version'])}", f"ffprobe: {_version([config.FFPROBE, '-version'])}",
              f"worker paused: {worker.paused.is_set()} · current job: {worker.current}",
              f"upload folder: {config.UPLOAD_DIR} (free {shutil.disk_usage(config.DATA_DIR).free // 2**30} GB)"]
    with db.SessionLocal() as s:
        jobs = s.query(Job).order_by(Job.created_at.desc()).limit(8).all()
        lines.append("recent jobs:")
        for j in jobs:
            lines.append(f"  {j.created_at:%d %b %H:%M} {j.type} {j.status} step={j.step} "
                         f"{round((j.progress or 0) * 100)}% attempts={j.attempts} {(j.error or '')[:300]}")
    lines.append("page errors:")
    lines += [f"  {e}" for e in CLIENT_ERRORS] or ["  none"]
    try:
        tail = (config.DATA_DIR / "icos.log").read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    except OSError:
        tail = []
    secret = re.compile(r"(sk_|key|secret|token)\S*", re.I)
    lines.append("log (last lines):")
    lines += ["  " + secret.sub("[hidden]", t)[:300] for t in tail] or ["  empty"]
    return StreamingResponse(iter(["\n".join(lines) + "\n"]), media_type="text/plain; charset=utf-8")


# ---------------------------------------------------------------- UI
@app.get("/")
def index():
    return FileResponse(config.STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
