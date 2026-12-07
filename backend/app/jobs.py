"""Persistent job queue with one background worker thread.

- Jobs live in SQLite, so a crash or restart never loses them: running jobs are re-queued on start.
- Retries are capped (Job.max_attempts). QA failures are never retried.
- Pause blocks the worker between steps; cancel stops a job at its next checkpoint.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback

from sqlalchemy import update

from . import db
from .db import Job, JobEvent, Project

log = logging.getLogger("icos.jobs")
TERMINAL = {"done", "failed", "cancelled"}


class Cancelled(Exception):
    pass


class JobContext:
    def __init__(self, worker: "Worker", job_id: str, project_id: str):
        self.worker, self.job_id, self.project_id = worker, job_id, project_id

    def emit(self, kind: str, data: dict | None = None, step: str | None = None, progress: float | None = None):
        with db.SessionLocal() as s:
            s.add(JobEvent(job_id=self.job_id, kind=kind, data=data or {}))
            job = s.get(Job, self.job_id)
            if step:
                job.step = step
            if progress is not None:
                job.progress = progress
            s.commit()

    def checkpoint(self):
        while self.worker.paused.is_set() and not self.worker.stopping.is_set():
            time.sleep(0.25)
        with db.SessionLocal() as s:
            if s.get(Job, self.job_id).cancel_requested:
                raise Cancelled()


def _handlers():
    from . import aivideo, founder, studio_jobs
    return {"founder_edit": founder.run, "script": studio_jobs.run_script, "plan": studio_jobs.run_plan,
            "ai_video": aivideo.run}


def _final_error(exc: Exception) -> bool:
    from .aivideo import AIVideoFailed
    from .claude_local import ClaudeError
    from .founder import QAFailed
    from .media import MediaError
    from .providers.base import ProviderNotReady
    from .providers.higgsfield import HiggsfieldError
    if isinstance(exc, HiggsfieldError):  # retry only rate limits / outages, never bad requests
        return exc.status not in (0, 429, 500, 502, 503, 504)
    return isinstance(exc, (QAFailed, MediaError, AIVideoFailed, ClaudeError, ProviderNotReady))


class Worker:
    """One thread per lane: local rendering never waits behind a slow cloud request, and vice versa."""
    def __init__(self, types: tuple[str, ...], name: str, paused: threading.Event | None = None):
        self.types, self.name = types, name
        self.paused = paused or threading.Event()
        self.stopping = threading.Event()
        self.thread: threading.Thread | None = None
        self.current: str | None = None

    def start(self):
        self.recover()
        self.stopping.clear()
        self.thread = threading.Thread(target=self._loop, name=f"icos-{self.name}", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=5)

    def recover(self):
        """Crash recovery: anything left 'running' by a dead process goes back to the queue."""
        with db.SessionLocal() as s:
            for job in s.query(Job).filter(Job.status == "running", Job.type.in_(self.types)).all():
                job.status = "queued"
                s.add(JobEvent(job_id=job.id, kind="recovered", data={"message": "Worker restarted; job re-queued."}))
            s.commit()

    def _claim(self) -> Job | None:
        with db.SessionLocal() as s:
            job = (s.query(Job).filter(Job.status == "queued", Job.type.in_(self.types))
                   .order_by(Job.created_at).first())
            if not job:
                return None
            n = s.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                          .values(status="running", attempts=Job.attempts + 1)).rowcount
            s.commit()
            return s.get(Job, job.id) if n == 1 else None

    def _set(self, job_id: str, status: str, error: str = ""):
        with db.SessionLocal() as s:
            job = s.get(Job, job_id)
            job.status, job.error = status, error
            proj = s.get(Project, job.project_id)
            proj.status = {"queued": "queued", "running": "working"}.get(status, status)
            if status == "failed" and proj.kind == "script":
                from .db import PlanItem
                for it in s.query(PlanItem).filter_by(project_id=proj.id, status="drafting"):
                    it.status, it.project_id = "idea", ""
            s.commit()

    def _loop(self):
        handlers = _handlers()
        while not self.stopping.is_set():
            if self.paused.is_set():
                time.sleep(0.3)
                continue
            job = self._claim()
            if not job:
                time.sleep(0.5)
                continue
            self.current = job.id
            ctx = JobContext(self, job.id, job.project_id)
            self._set(job.id, "running")
            try:
                handlers[job.type](ctx)
                self._set(job.id, "done")
                ctx.emit("job_done", {}, step="done", progress=1.0)
            except Cancelled:
                self._set(job.id, "cancelled")
                ctx.emit("cancelled", {"message": "Cancelled by you."})
            except Exception as exc:  # noqa: BLE001
                log.error("job %s failed: %s", job.id, traceback.format_exc())
                retry = job.attempts < job.max_attempts and not _final_error(exc)
                self._set(job.id, "queued" if retry else "failed", str(exc))
                ctx.emit("retrying" if retry else "failed",
                         {"error": str(exc)[:1200], "attempt": job.attempts, "max_attempts": job.max_attempts})
            finally:
                self.current = None


worker = Worker(("founder_edit",), "render")
cloud_worker = Worker(("script", "plan", "ai_video"), "studio", paused=worker.paused)  # shares the pause switch
