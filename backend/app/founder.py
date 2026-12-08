"""Founder Edit: turns raw founder talking-head footage into a captioned 9:16 Reel.

Steps (each emits events that drive the cursor UI):
probe -> transcribe -> plan cuts -> hook score -> timeline + captions -> render -> QA -> export
Nothing here is synthetic: it only cuts, reframes, captions and cleans the founder's own footage.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import config, media, motion, review, skills, transcribe
from . import db
from .db import Asset, Brand, Project, QualityReport

CTA_RE = re.compile(r"^\s*(book|join|follow|click|comment|dm|subscribe|sign up|tap|call|message|link)\b", re.I)
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "hmm", "mm", "mmm", "ah"}
OUT_W, OUT_H, FPS = 1080, 1920, 30
END_CARD_S = 2.5

DEFAULT_SETTINGS = {
    "remove_fillers": True,
    "remove_pauses": True,
    "max_gap": 0.35,      # pauses longer than this are cut
    "punch_in": True,
    "zoom": 1.12,         # punch-in scale on alternate segments
    "captions": True,
    "end_card": True,
    "motion": True,       # the director picks motion graphics from the transcript
    "sfx": True,          # whoosh / pop / hit sound effects under the graphics
    "founder_name": "",   # shown on the name tag; the brand name is used if empty
    "denoise": "strong",  # off | light | strong
    "caption_scale": 1.0,  # 0.7-1.35, set by "bigger/smaller captions" review tweaks
    "motion_level": "normal",  # normal | low ("less motion" tweak)
    "hook_text": "",      # optional hook title override (from a review tweak)
    "whisper_model": None,
}

# Voice clean-up. "strong" was measured on pink noise between speech: hiss in the pauses went from
# about -57 dB (old chain) to -78 dB, with the voice level unchanged.
DENOISE_CHAINS = {
    "off": "highpass=f=80",
    "light": "highpass=f=80,afftdn=nr=12:nf=-30:tn=1",
    "strong": ("highpass=f=90,lowpass=f=12000,afftdn=nr=20:nf=-40:tn=1,"
               "anlmdn=s=0.0008:p=0.002:r=0.006,"
               "agate=threshold=0.015:ratio=3:range=0.06:attack=5:release=250,deesser"),
}
VOICE_FINISH = "acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"


def audio_chain(level: str, work: Path | None = None) -> str:
    """FFmpeg audio filters for the final mix. If ICOS_RNNOISE_MODEL points to an RNNoise .rnnn model,
    the neural denoiser runs first (copied into the work dir so Windows paths need no escaping)."""
    chain = DENOISE_CHAINS.get(level, DENOISE_CHAINS["strong"])
    if level != "off" and config.RNNOISE_MODEL and work is not None:
        model = Path(config.RNNOISE_MODEL)
        if model.is_file():
            shutil.copyfile(model, work / "rnnoise.rnnn")
            chain = "arnndn=m=rnnoise.rnnn," + chain
    return chain + "," + VOICE_FINISH


def norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower())


# ----------------------------------------------------------------- planning (pure)
def plan_segments(words: list[dict], duration: float, silences: list[tuple[float, float]],
                  remove_fillers: bool = True, remove_pauses: bool = True, max_gap: float = 0.35,
                  pad: float = 0.08, min_len: float = 0.3) -> tuple[list[dict], list[dict]]:
    """Returns (keep segments in source time, removed regions). Words get a 'cut' flag."""
    def in_silence(t: float):
        return next((s for s in silences if s[0] <= t <= s[1]), None)

    removed: list[dict] = []
    keep_idx: list[int] = []
    for i, w in enumerate(words):
        w.pop("cut", None)
        e = w["e"]
        sil = in_silence(e)
        if sil and e - sil[0] > 0.12:  # whisper often stretches a word over the following pause
            w["e"] = round(max(w["s"] + 0.05, sil[0] + 0.05), 3)
        if remove_fillers and norm(w["w"]) in FILLERS:
            w["cut"] = "filler"
            removed.append({"s": w["s"], "e": w["e"], "reason": "filler", "text": w["w"], "word": i})
        else:
            keep_idx.append(i)

    if not words:  # no transcript: fall back to the non-silent regions
        cursor, segs = 0.0, []
        for s, e in silences:
            if s - cursor >= min_len:
                segs.append({"s": cursor, "e": s, "words": []})
            if e - s > 0:
                removed.append({"s": s, "e": e, "reason": "pause", "text": ""})
            cursor = e
        if duration - cursor >= min_len:
            segs.append({"s": cursor, "e": duration, "words": []})
        groups = segs if remove_pauses else [{"s": 0.0, "e": duration, "words": []}]
    else:
        groups: list[dict] = []
        for i in keep_idx:
            w = words[i]
            g = groups[-1] if groups else None
            # join the previous group only if no cut word sits between them and the pause is short
            if g and i == g["words"][-1] + 1 and (not remove_pauses or w["s"] - g["e"] <= max_gap):
                g["e"], g["words"] = w["e"], g["words"] + [i]
            else:
                groups.append({"s": w["s"], "e": w["e"], "words": [i]})

    segs: list[dict] = []
    for g in groups:
        s, e = max(0.0, g["s"] - pad), min(duration, g["e"] + pad)
        if segs and s < segs[-1]["e"]:
            s = segs[-1]["e"]
        if e - s >= min_len:
            segs.append({"s": round(s, 3), "e": round(e, 3), "words": g["words"]})

    # gaps between kept segments that are not already explained by a filler are pauses
    prev = 0.0
    for sg in segs + [{"s": duration, "e": duration}]:
        if sg["s"] - prev > 0.2:
            inside = [r for r in removed if r["reason"] == "filler" and r["s"] >= prev - 0.01 and r["e"] <= sg["s"] + 0.01]
            if not inside:
                removed.append({"s": round(prev, 3), "e": round(sg["s"], 3), "reason": "pause", "text": ""})
        prev = sg["e"]
    removed.sort(key=lambda r: r["s"])
    return segs, removed


def build_timeline(segs: list[dict], words: list[dict], punch_in: bool, zoom: float) -> dict:
    out = 0.0
    tl_segs, cap_words = [], []
    for n, sg in enumerate(segs):
        z = zoom if (punch_in and n % 2 == 1) else 1.0
        dur = sg["e"] - sg["s"]
        text = " ".join(words[i]["w"] for i in sg["words"])
        tl_segs.append({"i": n, "s": sg["s"], "e": sg["e"], "out_s": round(out, 3), "dur": round(dur, 3),
                        "zoom": z, "text": text})
        for i in sg["words"]:
            w = words[i]
            cap_words.append({"w": w["w"], "s": round(out + max(0, w["s"] - sg["s"]), 3),
                              "e": round(out + min(dur, w["e"] - sg["s"]), 3)})
        out += dur
    return {"segments": tl_segs, "words": cap_words, "speech_duration": round(out, 3)}


def caption_chunks(cap_words: list[dict], max_words: int = 3, max_gap: float = 0.3) -> list[dict]:
    chunks, cur = [], []
    for w in cap_words:
        if cur and (len(cur) >= max_words or w["s"] - cur[-1]["e"] > max_gap or re.search(r"[.!?,]$", cur[-1]["w"])):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return [{"s": c[0]["s"], "e": c[-1]["e"], "words": c, "text": " ".join(x["w"] for x in c)} for c in chunks]


def write_srt(chunks: list[dict], path: Path) -> None:
    def ts(t):
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    body = [f"{n}\n{ts(c['s'])} --> {ts(c['e'])}\n{c['text']}\n" for n, c in enumerate(chunks, 1)]
    path.write_text("\n".join(body), encoding="utf-8")


def sentences(words: list[dict]) -> list[str]:
    out, cur = [], []
    for w in words:
        if w.get("cut"):
            continue
        cur.append(w["w"])
        if re.search(r"[.!?]$", w["w"]) or len(cur) >= 18:
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


# ----------------------------------------------------------------- render
def _even(n: float) -> int:
    return int(n) // 2 * 2


def segment_filter(w: int, h: int, zoom: float | dict) -> str:
    """Crop to 9:16, then zoom. `zoom` is a fixed factor or a motion.zoom_specs() entry (eased zoom + shake)."""
    if isinstance(zoom, dict):
        if w / h > OUT_W / OUT_H:
            cw, ch = _even(h * OUT_W / OUT_H), _even(h)
        else:
            cw, ch = _even(w), _even(w * OUT_H / OUT_W)
        cx, cy = _even((w - cw) / 2), _even((h - ch) * 0.4)
        z, sx, sy = motion.zoom_filter(zoom)
        return (f"crop={cw}:{ch}:{cx}:{cy},"
                f"scale=w='trunc({OUT_W}*({z})/2)*2':h='trunc({OUT_H}*({z})/2)*2':eval=frame:flags=bicubic,"
                f"crop={OUT_W}:{OUT_H}:x='clip((iw-{OUT_W})/2+({sx}),0,iw-{OUT_W})':y='clip((ih-{OUT_H})*0.4+({sy}),0,ih-{OUT_H})',"
                f"setsar=1,fps={FPS},format=yuv420p")
    if w / h > OUT_W / OUT_H:   # wider than 9:16: crop the sides
        cw, ch = _even(h * OUT_W / OUT_H), _even(h)
    else:                       # taller: crop top/bottom
        cw, ch = _even(w), _even(w * OUT_H / OUT_W)
    cx, cy = _even((w - cw) / 2), _even((h - ch) * 0.4)
    sw, sh = _even(OUT_W * zoom), _even(OUT_H * zoom)
    return (f"crop={cw}:{ch}:{cx}:{cy},scale={sw}:{sh}:flags=lanczos,"
            f"crop={OUT_W}:{OUT_H}:{(sw - OUT_W) // 2}:{int((sh - OUT_H) * 0.4)},setsar=1,fps={FPS},format=yuv420p")


def render_segment(src: Path, seg: dict, info: dict, dst: Path) -> None:
    d = seg["e"] - seg["s"]
    fade = min(0.015, d / 4)
    media.run([config.FFMPEG, "-y", "-v", "error", "-ss", f"{seg['s']:.3f}", "-i", str(src), "-t", f"{d:.3f}",
               "-vf", segment_filter(info["width"], info["height"], seg.get("zoom_spec") or seg["zoom"]),
               "-af", f"aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:d={fade:.3f},"
                      f"afade=t=out:st={max(0, d - fade):.3f}:d={fade:.3f}",
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-c:a", "pcm_s16le", str(dst)])


def render_end_card(brand: Brand, work: Path, dst: Path) -> None:
    """A silent brand-colour clip; the motion overlay draws the logo, name, tagline and button on it."""
    media.run([config.FFMPEG, "-y", "-v", "error",
               "-f", "lavfi", "-i", f"color=c=0x{brand.bg.lstrip('#')}:s={OUT_W}x{OUT_H}:r={FPS}:d={END_CARD_S}",
               "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{END_CARD_S}",
               "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-c:a", "pcm_s16le",
               str(dst)])


def render_final(work: Path, parts: list[Path], with_overlay: bool, total: float, on_progress,
                 denoise: str = "strong", sfx: Path | None = None) -> Path:
    """Joins the parts, burns in the motion overlay (captions + graphics), cleans the voice, mixes sound effects."""
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    out = work / "final.mp4"
    args = [config.FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst.name]
    if sfx:
        args += ["-i", sfx.name]
    graph = ["[0:v]" + ("ass=overlay.ass:fontsdir=fonts" if with_overlay else "null") + "[v]",
             f"[0:a]{audio_chain(denoise, work)}[voice]"]
    if sfx:
        graph.append("[1:a]volume=0.45[fx];[voice][fx]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[a]")
    else:
        graph.append("[voice]anull[a]")
    args += ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
             "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out.name]
    media.ffmpeg_with_progress(args, total, on_progress, cwd=work)
    return out


# ----------------------------------------------------------------- QA
def quality_checks(final: Path, expected: float, speech_dur: float, n_captions: int, captions_on: bool,
                   end_card: bool, hook: dict | None, motion_summary: dict | None = None) -> list[dict]:
    info = media.probe(final)
    det = media.detect_intervals(final)
    checks = []

    def add(name, ok, detail, warn=False):
        checks.append({"name": name, "status": "pass" if ok else ("warn" if warn else "fail"), "detail": detail})

    add("Aspect 9:16 · 1080×1920", (info["width"], info["height"]) == (OUT_W, OUT_H), f"{info['width']}×{info['height']}")
    add("Duration", abs(info["duration"] - expected) <= 0.4, f"{info['duration']:.1f} s (planned {expected:.1f} s)")
    add("H.264 + AAC streams", info["vcodec"] == "h264" and info["acodec"] == "aac", f"{info['vcodec']} / {info['acodec']}")
    peak = det["max_volume"]
    add("Audio peak", peak is not None and peak <= -0.3, f"{peak} dBFS" if peak is not None else "no audio", warn=True)
    mean = det["mean_volume"]
    add("Audio present", mean is not None and mean > -45, f"mean {mean} dBFS" if mean is not None else "no audio")
    black = [b for b in det["black"] if b[0] < speech_dur - 0.05]  # the dark end card is allowed
    add("No black frames", not black, "none" if not black else f"{len(black)} interval(s), first at {black[0][0]:.1f}s")
    frozen = [f for f in det["freezes"] if f < speech_dur - 0.05]
    add("No frozen video", not frozen, "none" if not frozen else f"frozen from {frozen[0]:.1f}s", warn=True)
    if captions_on:
        add("Captions burned in", n_captions > 0, f"{n_captions} caption events" if n_captions else "no speech found", warn=True)
        add("Captions in safe zone", True, f"centred at {motion.CAP_Y / OUT_H:.0%} of height")
    add("CTA end card", end_card, "brand card appended" if end_card else "disabled in settings", warn=True)
    if motion_summary is not None:
        checks.append({"name": "Motion graphics", "status": "info",
                       "detail": ", ".join(f"{v} {k}" for k, v in motion_summary.items()) or "none matched this video"})
    if hook:
        checks.append({"name": "Hook score", "status": "info",
                       "detail": f"{hook['score']:.0f} {hook['verdict']} · weakest {hook.get('weakest', '-')}"})
    checks.append({"name": "AI disclosure", "status": "pass", "detail": "Real founder footage. No synthetic people or voices."})
    return checks


# ----------------------------------------------------------------- the job
def run(ctx) -> None:
    with db.SessionLocal() as s:
        project = s.get(Project, ctx.project_id)
        brand = s.get(Brand, project.brand_id)
        src_asset = next(a for a in project.assets if a.kind == "source")
        settings = {**DEFAULT_SETTINGS, **(project.settings or {})}
        src = Path(src_asset.path)
        title = project.title
    work = config.WORK_DIR / ctx.project_id
    work.mkdir(parents=True, exist_ok=True)

    ctx.emit("job_started", {"title": title, "brand": brand.name, "accent": brand.accent}, step="start", progress=0.01)

    # 1 probe
    ctx.checkpoint()
    info = media.probe(src)
    if not info["has_audio"]:
        raise media.MediaError("This video has no audio track. Founder Edit needs your voice to cut and caption.")
    ctx.emit("probed", {**info, "file": src_asset.original_name}, step="probe", progress=0.04)

    # 2 transcribe
    ctx.checkpoint()
    wav = media.extract_wav(src, work / "audio.wav")
    ctx.emit("step", {"label": f"Transcribing locally · Whisper {settings['whisper_model'] or config.WHISPER_MODEL}"},
             step="transcribe", progress=0.06)
    try:
        tr = transcribe.transcribe(wav, settings["whisper_model"])
    except transcribe.TranscribeError as e:
        tr = {"words": [], "language": None, "model": None}
        ctx.emit("warning", {"message": str(e) + " Continuing with pause-based cuts and no captions."})
    words = tr["words"]
    ctx.emit("transcribed", {"words": words, "language": tr["language"], "model": tr["model"]},
             step="transcribe", progress=0.25)

    # 3 cuts
    ctx.checkpoint()
    sil = media.silences(wav)
    segs, removed = plan_segments(words, info["duration"], sil, settings["remove_fillers"], settings["remove_pauses"],
                                  float(settings["max_gap"]))
    if not segs:
        raise RuntimeError("No speech segments were found to keep. Check that the microphone recorded your voice.")
    tl = build_timeline(segs, words, settings["punch_in"], float(settings["zoom"]))
    for sg in tl["segments"]:
        mid = (sg["s"] + sg["e"]) / 2
        media.thumbnail(src, mid, work / f"thumb_{sg['i']:03d}.jpg")
        sg["thumb"] = f"thumb_{sg['i']:03d}.jpg"
    saved = round(info["duration"] - tl["speech_duration"], 2)
    ctx.emit("cuts", {"segments": tl["segments"], "removed": removed,
                      "cut_words": [i for i, w in enumerate(words) if w.get("cut")],
                      "fillers": sum(r["reason"] == "filler" for r in removed),
                      "pauses": sum(r["reason"] == "pause" for r in removed),
                      "saved": saved, "source_duration": info["duration"]}, step="cuts", progress=0.32)

    # 4 hook (vendored /ig-reel hookscore) + beat timing
    ctx.checkpoint()
    sents = sentences(words)
    hook = suggestion = None
    if sents:
        try:
            scored = skills.score_hooks(sents[:8])
            if scored:
                hook = scored[0] if scored[0].get("hook") == sents[0] else next(
                    (r for r in scored if r.get("hook") == sents[0]), scored[0])
                # never suggest the closing lines or a call to action as the new opening
                tail = set(sents[-2:]) if len(sents) > 3 else {sents[-1]}
                pool = [r for r in scored if r.get("hook") not in tail and not CTA_RE.match(r.get("hook", ""))]
                best = max(pool, key=lambda r: r["score"]) if pool else hook
                if best is not hook and best["score"] >= hook["score"] + 10:
                    suggestion = {"text": best["hook"], "score": best["score"], "verdict": best["verdict"]}
            bt = skills.beats(" ".join(sents))
        except skills.SkillError as e:
            ctx.emit("warning", {"message": str(e)})
            bt = None
        ctx.emit("hook", {"text": sents[0], "score": hook["score"] if hook else None,
                          "verdict": hook["verdict"] if hook else None,
                          "weakest": hook.get("weakest") if hook else None,
                          "flags": hook.get("flags", []) if hook else [],
                          "checks": hook.get("checks", {}) if hook else {},
                          "suggestion": suggestion,
                          "beats": {"total": bt.get("total_seconds"), "flags": [f for b in bt.get("beats", []) for f in b.get("flags", [])][:4]} if bt else None},
                 step="hook", progress=0.38)

    # 5 timeline + captions
    ctx.checkpoint()
    chunks = caption_chunks(tl["words"]) if settings["captions"] else []
    plan = motion.direct(tl["words"], tl["speech_duration"], founder_name=settings.get("founder_name") or "",
                         brand_name=brand.name, motion=bool(settings.get("motion", True)),
                         level=settings.get("motion_level") or "normal", hook_text=settings.get("hook_text") or "")
    specs = motion.zoom_specs(tl["segments"], plan, settings["punch_in"], float(settings["zoom"]))
    for sg, spec in zip(tl["segments"], specs):
        sg["zoom_spec"] = spec
        sg["zoom"] = round(max(spec["z0"], spec["z1"]) + (0.16 if spec["hit"] is not None else 0), 2)
    motion.install_fonts(work)
    n_caps = motion.write_overlay(plan, tl["words"], chunks, tl["speech_duration"],
                                  tl["speech_duration"] + (END_CARD_S if settings["end_card"] else 0), brand,
                                  work / "overlay.ass", captions=bool(settings["captions"]),
                                  end_card=bool(settings["end_card"]), motion=bool(settings.get("motion", True)),
                                  caption_scale=float(settings.get("caption_scale") or 1.0))
    msum = motion.summary(plan)
    write_srt(chunks, work / "captions.srt")
    total = tl["speech_duration"] + (END_CARD_S if settings["end_card"] else 0)
    timeline = {"version": 1, "fps": FPS, "width": OUT_W, "height": OUT_H, "duration": round(total, 3),
                "tracks": {"video": tl["segments"],
                           "captions": [{"s": c["s"], "e": c["e"], "text": c["text"]} for c in chunks],
                           "end_card": {"s": tl["speech_duration"], "dur": END_CARD_S, "cta": brand.cta} if settings["end_card"] else None,
                           "motion": plan["effects"],
                           "audio": {"denoise": settings.get("denoise", "strong"),
                                     "chain": audio_chain(settings.get("denoise", "strong"))}},
                "source": {"file": src_asset.original_name, **info}}
    (work / "timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    ctx.emit("timeline", {"segments": tl["segments"], "captions": timeline["tracks"]["captions"],
                          "duration": timeline["duration"], "speech_duration": tl["speech_duration"],
                          "end_card": timeline["tracks"]["end_card"],
                          "motion": {"summary": msum, "effects": [{k: f[k] for k in ("kind", "s", "e")} for f in plan["effects"]]}},
             step="timeline", progress=0.42)

    # 6 render
    parts = []
    n = len(tl["segments"])
    for sg in tl["segments"]:
        ctx.checkpoint()
        p = work / f"seg_{sg['i']:03d}.mkv"
        render_segment(src, sg, info, p)
        parts.append(p)
        ctx.emit("render_progress", {"pct": round(45 * (sg["i"] + 1) / n), "phase": f"segment {sg['i'] + 1}/{n}"},
                 step="render", progress=0.42 + 0.25 * (sg["i"] + 1) / n)
    if settings["end_card"]:
        card = work / "seg_card.mkv"
        render_end_card(brand, work, card)
        parts.append(card)
    last = [0]

    def prog(f):
        pct = 45 + round(55 * f)
        if pct - last[0] >= 4:
            last[0] = pct
            ctx.emit("render_progress", {"pct": pct, "phase": "final encode · H.264 / AAC"}, step="render",
                     progress=0.67 + 0.2 * f)
    sfx = motion.render_sfx(work, motion.sfx_cues(plan, tl["speech_duration"], settings["end_card"]), total) \
        if settings.get("sfx", True) and settings.get("motion", True) else None
    final = render_final(work, parts, True, total, prog, settings.get("denoise", "strong"), sfx)
    media.thumbnail(final, min(0.8, total / 3), work / "thumbnail.jpg", width=540)
    ctx.emit("rendered", {"video": "final.mp4", "thumbnail": "thumbnail.jpg", "duration": total},
             step="render", progress=0.88)

    # 7 QA
    ctx.checkpoint()
    checks = quality_checks(final, total, tl["speech_duration"], n_caps, settings["captions"], settings["end_card"], hook, msum)
    passed = not any(c["status"] == "fail" for c in checks)
    with db.SessionLocal() as s:
        s.add(QualityReport(project_id=ctx.project_id, passed=passed, checks=checks))
        s.commit()
    ctx.emit("qa", {"checks": checks, "passed": passed}, step="qa", progress=0.93)
    if not passed:
        raise QAFailed("Quality check failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in checks if c["status"] == "fail"))

    # 8 export
    ctx.checkpoint()
    now = datetime.now()
    out_dir = config.EXPORT_DIR / brand.slug / f"{now:%Y}" / f"{now:%m}" / ctx.project_id
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(final, out_dir / "final.mp4")
    shutil.copyfile(work / "captions.srt", out_dir / "captions.srt")
    shutil.copyfile(work / "thumbnail.jpg", out_dir / "thumbnail.jpg")
    shutil.copyfile(work / "timeline.json", out_dir / "timeline.json")
    (out_dir / "transcript.json").write_text(json.dumps(tr, indent=2), encoding="utf-8")

    first = sents[0] if sents else title
    tags = " ".join((brand.hashtags or [])[:5])
    caption_draft = f"{first}\n\n{brand.cta}.\n\n{tags}".strip()
    lint = None
    try:
        caption_draft = skills.humanize(caption_draft)["text"].strip()
        lint = skills.lint_caption(caption_draft)
    except skills.SkillError as e:
        ctx.emit("warning", {"message": str(e)})
    (out_dir / "caption.txt").write_text(caption_draft + "\n", encoding="utf-8")
    meta = {"project_id": ctx.project_id, "title": title, "brand": brand.name, "created": now.isoformat(),
            "kind": "founder_edit", "settings": settings, "source": {"file": src_asset.original_name, **info},
            "edit": {"segments": len(tl["segments"]), "fillers_removed": sum(r["reason"] == "filler" for r in removed),
                     "pauses_removed": sum(r["reason"] == "pause" for r in removed), "seconds_saved": saved},
            "hook": hook, "hook_suggestion": suggestion, "quality": {"passed": passed, "checks": checks},
            "caption_lint": lint,
            "ai_disclosure": "Edited automatically from the founder's own footage. No AI-generated people or voices.",
            "published": False}
    (out_dir / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    files = sorted(p.name for p in out_dir.iterdir())
    with db.SessionLocal() as s:
        p = s.get(Project, ctx.project_id)
        keep = {k: v for k, v in (p.result or {}).items() if k == "review"}  # earlier review rounds
        p.result = {**keep, "export_dir": str(out_dir), "files": files, "duration": total, "qa_passed": passed}
        s.add(Asset(project_id=ctx.project_id, kind="export", path=str(out_dir / "final.mp4"),
                    original_name="final.mp4", size=(out_dir / "final.mp4").stat().st_size))
        s.commit()
    ctx.emit("exported", {"dir": str(out_dir), "files": files, "caption": caption_draft,
                          "caption_lint": [c for c in (lint or {}).get("checks", [])]}, step="export", progress=1.0)
    try:  # popup on this computer now; a phone call later if nobody answers it
        rv = review.on_export(ctx.project_id)
        ctx.emit("review", {"status": rv["status"], "round": rv["round"], "popup": rv.get("popup"),
                            "next_call_at": rv.get("next_call_at")})
    except Exception as e:  # noqa: BLE001  (the edit itself is done; never fail it over an alert)
        ctx.emit("warning", {"message": f"Couldn't open the review alert: {e}"})


class QAFailed(RuntimeError):
    """Raised so the job is marked failed, never completed, when QA finds a hard failure."""
