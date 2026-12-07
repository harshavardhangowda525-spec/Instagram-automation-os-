"""Planner helpers + the daily automation (Asia/Kolkata).

Once a day, at the time set in Settings, today's planned posts that are still ideas are drafted by
Script Studio and land in the review queue. Automation only ever creates drafts; it never posts.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from . import db
from .db import AuditLog, Job, PlanItem, Project
from .studio_jobs import FORMATS, IST

log = logging.getLogger("icos.planner")


def create_script_project(brand_id: int, fmt: str, brief: str, title: str = "", extra: str = "") -> str:
    pid = db.new_id()
    with db.SessionLocal() as s:
        s.add(Project(id=pid, brand_id=brand_id, title=(title or brief.split("\n")[0] or "Draft")[:200], kind="script",
                      settings={"format": fmt, "brief": brief[:8000], "extra": extra[:2000]}, status="queued"))
        s.add(Job(project_id=pid, type="script", max_attempts=1))
        s.commit()
    return pid


def draft_item(item_id: str, source: str = "you") -> str:
    with db.SessionLocal() as s:
        it = s.get(PlanItem, item_id)
        if not it:
            raise KeyError(item_id)
        if it.status != "idea":
            raise ValueError(f"This post is already {it.status}.")
        fmt = it.format if it.format in FORMATS else "reel"
        brief = f"{it.idea}\n\n{it.angle}".strip()
        brand_id, day, slot = it.brand_id, it.day, it.slot
    pid = create_script_project(brand_id, fmt, brief, title=f"{day} · {brief.splitlines()[0][:80]}",
                                extra=f"Planned for {day} {slot} IST.")
    with db.SessionLocal() as s:
        it = s.get(PlanItem, item_id)
        it.status, it.project_id = "drafting", pid
        s.add(AuditLog(action="plan.draft", detail={"item": item_id, "project": pid, "by": source}))
        s.commit()
    return pid


def run_daily(today: str | None = None) -> list[str]:
    today = today or datetime.now(IST).date().isoformat()
    with db.SessionLocal() as s:
        ids = [i.id for i in s.query(PlanItem).filter_by(day=today, status="idea").all()]
    made = []
    for i in ids:
        try:
            made.append(draft_item(i, source="daily automation"))
        except (KeyError, ValueError):
            pass
    db.set_setting("automation_last_run", today)
    db.audit("automation.run", day=today, drafted=len(made))
    return made


class Scheduler:
    def __init__(self):
        self.stop_evt = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self):
        self.stop_evt.clear()
        self.thread = threading.Thread(target=self._loop, name="icos-scheduler", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_evt.set()

    def due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(IST)
        if not db.get_setting("automation_enabled"):
            return False
        hh, _, mm = str(db.get_setting("automation_time") or "09:00").partition(":")
        at = now.replace(hour=int(hh), minute=int(mm or 0), second=0, microsecond=0)
        return now >= at and db.get_setting("automation_last_run") != now.date().isoformat()

    def _loop(self):
        while not self.stop_evt.wait(30):
            try:
                if self.due():
                    run_daily()
            except Exception:  # noqa: BLE001
                log.exception("daily automation failed")


scheduler = Scheduler()
