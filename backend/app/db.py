"""SQLite persistence (SQLAlchemy 2.x). Tables are created on start-up."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Base(DeclarativeBase):
    pass


class Brand(Base):
    __tablename__ = "brands"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    tagline: Mapped[str] = mapped_column(String(200), default="")
    cta: Mapped[str] = mapped_column(String(200), default="")
    accent: Mapped[str] = mapped_column(String(9), default="#4D8DFF")
    accent2: Mapped[str] = mapped_column(String(9), default="#8FD3FF")
    bg: Mapped[str] = mapped_column(String(9), default="#06101F")
    hashtags: Mapped[list] = mapped_column(JSON, default=list)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), default="founder_edit")
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    source_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    brand: Mapped[Brand] = relationship()
    assets: Mapped[list["Asset"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    jobs: Mapped[list["Job"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # source | render | export
    path: Mapped[str] = mapped_column(Text)
    original_name: Mapped[str] = mapped_column(String(255), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    project: Mapped[Project] = relationship(back_populates="assets")


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    type: Mapped[str] = mapped_column(String(32), default="founder_edit")
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    step: Mapped[str] = mapped_column(String(48), default="")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=2)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="jobs")


class JobEvent(Base):
    __tablename__ = "job_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    kind: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class QualityReport(Base):
    __tablename__ = "quality_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class PlanItem(Base):
    """One planned post on the content calendar. Drafts go to review; nothing is ever posted for you."""
    __tablename__ = "plan_items"
    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD (Asia/Kolkata)
    slot: Mapped[str] = mapped_column(String(8), default="")  # HH:MM suggestion
    format: Mapped[str] = mapped_column(String(24), default="reel")
    idea: Mapped[str] = mapped_column(Text, default="")
    angle: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="idea", index=True)  # idea|drafting|review|approved|rejected|posted
    project_id: Mapped[str] = mapped_column(String(16), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    brand: Mapped[Brand] = relationship()


class CostEntry(Base):
    """Spend log. Estimated entries come from the provider's own estimate endpoint."""
    __tablename__ = "cost_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    provider: Mapped[str] = mapped_column(String(32))
    project_id: Mapped[str] = mapped_column(String(16), default="")
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    inr: Mapped[float] = mapped_column(Float, default=0.0)
    counted: Mapped[bool] = mapped_column(Boolean, default=True)  # False = not billed (plan usage, failed, refunded)
    note: Mapped[str] = mapped_column(Text, default="")


class Setting(Base):
    """Non-secret app settings (secrets live in .env only)."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


class Consent(Base):
    """Consent record for any real person's likeness used as input to AI generation."""
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    project_id: Mapped[str] = mapped_column(String(16), index=True)
    subject: Mapped[str] = mapped_column(String(200))
    statement: Mapped[str] = mapped_column(Text)


DEFAULT_SETTINGS = {
    "monthly_budget_inr": 1000.0,
    "usd_inr": 88.0,  # used to convert Higgsfield USD estimates; edit in Settings
    "automation_enabled": False,
    "automation_time": "09:00",  # Asia/Kolkata
    "automation_last_run": "",
}


def get_setting(key: str):
    with SessionLocal() as s:
        row = s.get(Setting, key)
        return row.value.get("v") if row else DEFAULT_SETTINGS.get(key)


def all_settings() -> dict:
    return {k: get_setting(k) for k in DEFAULT_SETTINGS}


def set_setting(key: str, value) -> None:
    with SessionLocal() as s:
        row = s.get(Setting, key)
        if row:
            row.value = {"v": value}
        else:
            s.add(Setting(key=key, value={"v": value}))
        s.commit()


engine = None
SessionLocal = None


def init(url: str | None = None) -> None:
    global engine, SessionLocal
    config.ensure_dirs()
    engine = create_engine(url or config.DATABASE_URL, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):  # WAL lets the worker write while the API reads
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    seed()


DEFAULT_BRANDS = [
    dict(slug="infinity-web-apps", name="Infinity Web & Apps", tagline="Websites. Mobile Apps. Digital Growth.",
         cta="Book a free 15-minute demo", accent="#3F82FF", accent2="#8FD3FF", bg="#06101F",
         hashtags=["#websitedesign", "#smallbusiness", "#localbusiness"]),
    dict(slug="orbit-ai", name="Orbit AI", tagline="Multi-agent AI business automation",
         cta="Join the early-access list", accent="#8C72FF", accent2="#62E3E8", bg="#0C0920",
         hashtags=["#aiautomation", "#smallbusiness", "#businessautomation"]),
]


def seed() -> None:
    with SessionLocal() as s:
        for b in DEFAULT_BRANDS:
            if not s.query(Brand).filter_by(slug=b["slug"]).first():
                s.add(Brand(**b))
        s.commit()


def audit(action: str, **detail) -> None:
    with SessionLocal() as s:
        s.add(AuditLog(action=action, detail=detail))
        s.commit()
