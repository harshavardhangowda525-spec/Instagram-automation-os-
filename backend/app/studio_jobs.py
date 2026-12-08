"""Script Studio + Planner jobs: Claude (local CLI) drafts with the ig-* skills, then the skill
scripts score, humanize and lint the draft. Results go to a review queue. Nothing is ever posted."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import claude_local, config, db, skills
from .db import Brand, CostEntry, PlanItem, Project

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:  # Windows without the tzdata package: India has no daylight saving, so a fixed offset is exact
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

FORMATS = {
    "reel": ("ig-reel", "Instagram Reel script", "sections = timed spoken beats (heading = beat label like HOOK / PROBLEM / "
             "PROOF / CTA, body = the exact spoken words plus [ON SCREEN: text] lines)"),
    "carousel": ("ig-carousel", "Instagram carousel", "sections = slides (heading = 'Slide N', body = slide copy)"),
    "caption": ("ig-caption", "Instagram caption", "sections may be empty; put the caption in `caption`"),
    "story": ("ig-story", "Instagram Story sequence", "sections = frames (heading = 'Frame N · sticker', body = frame text)"),
    "dm": ("ig-dm", "Instagram DM sequence", "sections = messages (heading = 'First message' / 'Follow-up 1' ...)"),
    "comment": ("ig-comment", "comments on someone else's post", "sections = comment options"),
    "reply": ("ig-reply", "replies to comments on my post", "sections = one per comment (heading = the comment, body = reply)"),
    "repurpose": ("ig-repurpose", "a week of reels and carousels from one long asset",
                  "sections = one per piece (heading = format + working title, body = hook + outline)"),
    "profile": ("ig-profile", "profile score and rewrite", "sections = rubric parts with score and the rewrite"),
    "audit": ("ig-audit", "content audit of past posts", "sections = findings: keep / stop / try"),
}

HONESTY = ("Rules: never invent statistics, results, client names, testimonials or quotes. If a line needs a fact you "
           "were not given, write it as [NEEDS SOURCE: what is needed] and list it in needs_source. Write in plain, "
           "human language. No em dashes. This runs non-interactively: do not ask questions; make sensible "
           "assumptions from the brief and list them in assumptions.")


def _brand(s, project: Project) -> Brand:
    return s.get(Brand, project.brand_id)


def _export_dir(slug: str, pid: str):
    now = datetime.now(IST)
    d = config.EXPORT_DIR / slug / f"{now:%Y}" / f"{now:%m}" / pid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log_claude_cost(pid: str, usd: float, what: str):
    with db.SessionLocal() as s:  # plan usage: shown for transparency, not billed against the INR budget
        s.add(CostEntry(provider="claude-local", project_id=pid, usd=usd, inr=0.0, counted=False,
                        note=f"{what} · runs on your Claude plan (API-equivalent ${usd:.3f}, not billed separately)"))
        s.commit()


def script_prompt(fmt: str, brief: str, brand: Brand, extra: str = "") -> str:
    skill, label, shape = FORMATS[fmt]
    return f"""Use the /{skill} skill from .claude/skills/{skill}/SKILL.md (read it first) to write: {label}.

Brand: {brand.name} - {brand.tagline}. Call to action: {brand.cta}. Default hashtags: {' '.join(brand.hashtags or [])}.
Brief from the user:
<brief>
{brief}
</brief>
{extra}
{HONESTY}

Reply with ONLY one JSON object, no prose, in this shape:
{{"title": str, "hooks": [3 to 5 alternative opening lines, best first; empty list if not relevant],
 "sections": [{{"heading": str, "body": str}}], "caption": str, "hashtags": [str],
 "assumptions": [str], "needs_source": [str]}}
Where {shape}."""


def run_script(ctx) -> None:
    with db.SessionLocal() as s:
        p = s.get(Project, ctx.project_id)
        brand = _brand(s, p)
        opts = dict(p.settings)
    fmt, brief = opts.get("format", "reel"), opts.get("brief", "")
    skill = FORMATS[fmt][0]
    ctx.emit("job_started", {"format": fmt, "skill": skill, "brief": brief, "brand": brand.name}, step="brief", progress=0.05)
    ctx.checkpoint()

    ctx.emit("step", {"label": f"Claude is writing with /{skill}"}, step="drafting", progress=0.15)
    reply = claude_local.ask(script_prompt(fmt, brief, brand, opts.get("extra", "")))
    _log_claude_cost(ctx.project_id, reply["cost_usd"], f"{fmt} draft")
    draft = claude_local.extract_json(reply["text"])
    if not isinstance(draft, dict):
        draft = {"title": "Draft", "hooks": [], "sections": [{"heading": "Draft", "body": reply["text"].strip()}],
                 "caption": "", "hashtags": [], "assumptions": ["Claude did not return JSON; showing the raw reply."],
                 "needs_source": []}
    draft.setdefault("hooks", []); draft.setdefault("sections", []); draft.setdefault("caption", "")
    draft["sections"] = [x for x in draft["sections"] if isinstance(x, dict)]
    ctx.emit("drafted", {**draft, "cost_usd": reply["cost_usd"]}, step="drafted", progress=0.55)
    ctx.checkpoint()

    hooks = []
    if draft["hooks"]:
        hooks = skills.score_hooks([str(h) for h in draft["hooks"]])
        hooks.sort(key=lambda r: -r.get("score", 0))
        ctx.emit("hooks_scored", {"hooks": hooks}, step="scoring hooks", progress=0.65)

    beats = None
    if fmt == "reel" and draft["sections"]:
        spoken = "\n".join(x.get("body", "") for x in draft["sections"])
        try:
            beats = skills.beats(spoken)
            ctx.emit("beats", {"total_seconds": beats.get("total_seconds"),
                               "beats": [{k: b.get(k) for k in ("n", "start", "dur", "label", "text", "flags")}
                                         for b in beats.get("beats", [])][:30]}, step="timing beats", progress=0.72)
        except skills.SkillError:
            pass
    ctx.checkpoint()

    changes = 0
    for sec in draft["sections"]:
        h = skills.humanize(str(sec.get("body", "")))
        changes += sum(x.get("count", 1) for grp in h.get("report", {}).values() if isinstance(grp, list) for x in grp)
        sec["body"] = h.get("text", sec["body"]).rstrip("\n")
    if draft["caption"]:
        h = skills.humanize(draft["caption"])
        changes += sum(x.get("count", 1) for grp in h.get("report", {}).values() if isinstance(grp, list) for x in grp)
        draft["caption"] = h.get("text", draft["caption"]).rstrip("\n")
    full = "\n\n".join(str(x.get("body", "")) for x in draft["sections"]) + "\n\n" + draft["caption"]
    det = skills.detect(full) if full.strip() else {}
    ctx.emit("humanized", {"changes": changes, "human_score": det.get("human_score"), "verdict": det.get("verdict"),
                           "checks": det.get("checks", {}), "sections": draft["sections"], "caption": draft["caption"]},
             step="humanizing", progress=0.82)

    lint = None
    if draft["caption"]:
        cap = draft["caption"] + ("\n" + " ".join(draft.get("hashtags") or []) if draft.get("hashtags") else "")
        lint = skills.lint_caption(cap)
        ctx.emit("caption_lint", {"checks": lint.get("checks", []), "characters": lint.get("characters")},
                 step="linting caption", progress=0.9)
    ctx.checkpoint()

    out = _export_dir(brand.slug, ctx.project_id)
    md = [f"# {draft.get('title', 'Draft')}", f"_{FORMATS[fmt][1]} · {brand.name} · draft for review, not posted_", ""]
    if hooks:
        md += ["## Hook options (scored)", *[f"- **{h.get('score')}** {h.get('hook')}" for h in hooks], ""]
    for sec in draft["sections"]:
        md += [f"## {sec.get('heading', '')}", str(sec.get("body", "")), ""]
    if draft["caption"]:
        md += ["## Caption", draft["caption"], "", " ".join(draft.get("hashtags") or []), ""]
    if draft.get("needs_source"):
        md += ["## Needs a source before posting", *[f"- {x}" for x in draft["needs_source"]], ""]
    if draft.get("assumptions"):
        md += ["## Assumptions Claude made", *[f"- {x}" for x in draft["assumptions"]], ""]
    (out / "draft.md").write_text("\n".join(md), encoding="utf-8")
    result = {"format": fmt, "draft": draft, "hooks": hooks, "beats": beats, "detect": det, "lint": lint,
              "export_dir": str(out), "review": "pending", "published": False}
    (out / "draft.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    with db.SessionLocal() as s:
        p = s.get(Project, ctx.project_id)
        p.result = result
        item = s.query(PlanItem).filter_by(project_id=ctx.project_id).first()
        if item:
            item.status = "review"
        s.commit()
    ctx.emit("exported", {"dir": str(out), "files": ["draft.md", "draft.json"], "review": "pending"},
             step="ready for review", progress=1.0)


# ------------------------------------------------------------------ weekly plan (ig-plan)
def week_start(today: date | None = None) -> date:
    today = today or datetime.now(IST).date()
    return today + timedelta(days=(7 - today.weekday()) % 7 or 0)


def run_plan(ctx) -> None:
    with db.SessionLocal() as s:
        p = s.get(Project, ctx.project_id)
        brand = _brand(s, p)
        opts = dict(p.settings)
    start = date.fromisoformat(opts.get("start") or datetime.now(IST).date().isoformat())
    days = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    ctx.emit("job_started", {"format": "plan", "skill": "ig-plan", "brief": opts.get("brief", ""), "brand": brand.name,
                             "days": days}, step="brief", progress=0.05)
    ctx.emit("step", {"label": "Claude is planning the week with /ig-plan"}, step="drafting", progress=0.15)
    prompt = f"""Use the /ig-plan skill from .claude/skills/ig-plan/SKILL.md (read it first) to plan one week of Instagram
posts for {brand.name} ({brand.tagline}). CTA: {brand.cta}.
Week: {days[0]} to {days[-1]} (Asia/Kolkata). What the user told you about this week:
<brief>
{opts.get('brief', '')}
</brief>
{HONESTY}
Reply with ONLY one JSON object: {{"items": [{{"day": "YYYY-MM-DD", "slot": "HH:MM", "format": "reel|carousel|story",
"idea": "working title", "angle": "one or two lines: the hook idea and what the post proves"}}],
"engagement": [str], "assumptions": [str]}}. Four to five feed posts, at least three reels, never two of the same
format back to back, days only from the week above."""
    reply = claude_local.ask(prompt)
    _log_claude_cost(ctx.project_id, reply["cost_usd"], "weekly plan")
    data = claude_local.extract_json(reply["text"])
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise RuntimeError("Claude did not return a plan in the expected format. Retry, or add more detail to the brief.")
    items = []
    with db.SessionLocal() as s:
        for it in data["items"][:14]:
            if not isinstance(it, dict) or it.get("day") not in days:
                continue
            fmt = it.get("format") if it.get("format") in ("reel", "carousel", "story") else "reel"
            row = PlanItem(brand_id=brand.id, day=it["day"], slot=str(it.get("slot", ""))[:5], format=fmt,
                           idea=str(it.get("idea", ""))[:500], angle=str(it.get("angle", ""))[:2000])
            s.add(row)
            s.flush()
            items.append({"id": row.id, "day": row.day, "slot": row.slot, "format": fmt, "idea": row.idea, "angle": row.angle})
        p = s.get(Project, ctx.project_id)
        p.result = {"items": items, "engagement": data.get("engagement", []), "assumptions": data.get("assumptions", [])}
        s.commit()
    for i, it in enumerate(items):
        ctx.emit("planned", it, step="placing posts", progress=0.3 + 0.6 * (i + 1) / max(1, len(items)))
    ctx.emit("exported", {"items": len(items), "engagement": data.get("engagement", []),
                          "assumptions": data.get("assumptions", [])}, step="plan ready", progress=1.0)
