"""Motion graphics for Founder Edit.

Two parts:
- direct(): the "director". Reads the edited transcript (output-time words) and decides which effects
  go where: hook title, number cards, point cards, impact words, highlighted and circled words, icon
  bursts, whip transitions, a name tag, a follow nudge and the animated end card. Every word or number
  shown on screen comes from what the founder said, or from the brand settings; nothing is invented.
- write_overlay(): turns that plan plus the captions into one ASS file that libass (inside FFmpeg)
  renders over the video, using the bundled Inter fonts. Each caption word is measured and placed on
  its own, so single words can pop, be highlighted or be circled.

Also here: zoom_filter() (per-segment eased zoom and screen shake) and the sound-effect track.
"""
from __future__ import annotations

import re
import shutil
from functools import lru_cache
from pathlib import Path

from . import config, media

W, H = 1080, 1920
FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
FONTS = {"black": ("Inter Black", "Inter-Black.ttf", 900), "xbold": ("Inter", "Inter-ExtraBold.ttf", 800),
         "bold": ("Inter", "Inter-Bold.ttf", 700), "display": ("Inter Display", "InterDisplay-Bold.ttf", 700)}


def fn(face: str) -> str:
    """ASS font tags: family plus weight, so libass picks the right bundled file."""
    fam, _, wt = FONTS[face]
    return f"\\fn{fam}\\b{wt}"

CAP_SIZE, CAP_Y, CAP_MAX_W = 96, 1330, 940
TOP_Y = 330                      # centre of the top graphics zone (above the face)

IMPACT = {"never", "always", "biggest", "secret", "mistake", "mistakes", "stop", "free", "everything", "nothing",
          "only", "must", "worst", "best", "huge", "instantly", "guaranteed", "truth", "wrong", "dead", "killing"}
POWER = {"money", "customers", "customer", "clients", "client", "leads", "sales", "website", "websites", "google",
         "growth", "grow", "profit", "results", "time", "brand", "business", "revenue", "app", "apps", "traffic",
         "ranking", "conversion", "conversions", "bookings", "orders", "trust", "fast", "slow", "cheap", "expensive"}
ICON_TOPICS = {
    "money": {"money", "price", "pricing", "cost", "costs", "revenue", "profit", "rupees", "budget", "paid", "pay", "fees"},
    "speed": {"fast", "faster", "slow", "slower", "speed", "seconds", "quick", "quickly", "instantly", "load", "loading"},
    "growth": {"grow", "growth", "sales", "leads", "customers", "clients", "increase", "double", "scale", "more"},
    "warning": {"mistake", "mistakes", "problem", "problems", "wrong", "losing", "lose", "lost", "risk", "careful"},
}
NUMBER_WORDS = {"two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "fifteen",
                "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand",
                "lakh", "lakhs", "crore", "crores", "million", "billion", "percent", "double", "triple", "half"}
UNITS = {"%", "percent", "lakh", "lakhs", "crore", "crores", "k", "x", "times", "hours", "days", "weeks", "months",
         "years", "minutes", "seconds", "rupees", "dollars", "million", "billion", "thousand", "hundred"}
ORDINALS = {"first": 1, "firstly": 1, "second": 2, "secondly": 2, "third": 3, "thirdly": 3, "fourth": 4, "fifth": 5}
COUNTED = {"step", "tip", "reason", "mistake", "rule", "point", "number", "lesson", "way"}
SMALL = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5}
FILLER_LEAD = {"is", "was", "the", "a", "an", "and", "so", "of", "you", "to", "that", "it's", "its"}
DANGLING = FILLER_LEAD | {"for", "with", "on", "in", "at", "by", "my", "your", "our", "their", "more", "very"}


def trim_phrase(words: list[str], cut: bool) -> list[str]:
    """Drops lead-in words, and if the phrase was cut short, words it can't end on ("on the…")."""
    words = [w.rstrip(".!?,") for w in words]
    while words and norm(words[0]) in FILLER_LEAD:
        words.pop(0)
    while cut and words and (norm(words[-1]) in DANGLING or norm(words[-1]) in NUMBER_WORDS):
        words.pop()
    return words


def norm(w: str) -> str:
    return re.sub(r"[^\w'%₹$]", "", w.lower())


def clean(w: str) -> str:
    return w.strip().strip(",;:")


# ======================================================================= the director
def _sentences(words: list[dict]) -> list[list[int]]:
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(i)
        if re.search(r"[.!?]$", w["w"]) or (i + 1 < len(words) and words[i + 1]["s"] - w["e"] > 0.6):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _is_num(w: str) -> bool:
    n = norm(w)
    return bool(re.search(r"\d", n)) or n in NUMBER_WORDS


class _Zone:
    """Keeps graphics that share a screen area from overlapping in time."""
    def __init__(self):
        self.busy: list[tuple[float, float]] = []

    def free(self, s: float, e: float, pad: float = 0.25) -> bool:
        return all(e + pad <= a or s - pad >= b for a, b in self.busy)

    def take(self, s: float, e: float) -> None:
        self.busy.append((s, e))


def direct(words: list[dict], speech: float, *, founder_name: str = "", brand_name: str = "",
           motion: bool = True, level: str = "normal", hook_text: str = "") -> dict:
    """Decide the effects. `words` are caption words in output time: {"w","s","e"}.
    level "low" (asked for as "less motion") keeps the hook, points, numbers and name tag but drops
    icon bursts, uses one impact word at most and marks caption words half as often."""
    calm = level == "low"
    fx: list[dict] = []
    top, mid = _Zone(), _Zone()
    hide: list[tuple[float, float]] = []      # windows where captions are hidden (they'd clash)
    sents = _sentences(words)
    used_words: set[int] = set()
    if not motion or not words:
        return {"effects": [], "hide": [], "highlights": {}, "circles": {}}

    # 1 hook title: the opening line, on screen while it's said
    if speech >= 4 and sents:
        idx = sents[0]
        cut = next((k for k, i in enumerate(idx) if k >= 3 and words[i]["w"].endswith(",")), None)
        idx = idx[: (cut + 1) if cut is not None else 9]
        s0, e0 = 0.0, min(max(words[idx[-1]]["e"] + 0.25, 1.4), 3.4)
        text = [clean(words[i]["w"]) for i in idx]
        if hook_text.strip():   # a hook line asked for in review
            text = [clean(t) for t in hook_text.split()][:9]
        key = max(range(len(text)), key=lambda k: (norm(text[k]) in IMPACT | POWER, len(norm(text[k]))))
        big = next((t for t in text if norm(t) in SMALL and norm(t) not in {"one", "1"}
                    or re.fullmatch(r"\d{1,2}", norm(t))), None)
        fx.append({"kind": "hook", "s": s0, "e": e0, "words": text, "key": key, "big": big})
        top.take(s0, e0)
        hide.append((s0, e0))
        used_words.update(idx)

    # 2 point cards: "first… second… third…", "step one / tip two…"
    points = []
    for i, w in enumerate(words):
        n = norm(w["w"])
        num = ORDINALS.get(n)
        if num is None and n in COUNTED and i + 1 < len(words):
            num = SMALL.get(norm(words[i + 1]["w"]))
            if num:
                i += 1
        if num and (not points or num == points[-1]["n"] + 1):
            rest = [clean(x["w"]) for x in words[i + 1:i + 9]]
            stop = next((k for k, x in enumerate(words[i + 1:i + 9]) if re.search(r"[.!?]$", x["w"])), None)
            rest = rest[: (stop + 1) if stop is not None else 8]
            cut = stop is None or stop >= 7
            rest = trim_phrase(rest[:7], cut)
            if len(rest) >= 2:
                end = next((x["e"] for x in words[i:] if re.search(r"[.!?]$", x["w"])), speech)
                points.append({"n": num, "s": words[i]["s"], "end": end, "text": " ".join(rest)})
    if len(points) >= 2:
        for k, p in enumerate(points):
            nxt = points[k + 1]["s"] if k + 1 < len(points) else speech
            s = p["s"]
            e = min(max(p["end"] + 0.5, s + 2.0), s + 4.5, nxt - 0.35, speech)
            if e - s >= 1.2 and top.free(s, e, pad=0.1):
                fx.append({"kind": "whip", "s": max(0.0, s - 0.3), "e": s + 0.15})
                fx.append({"kind": "point", "s": s, "e": e, "n": p["n"], "of": len(points), "text": p["text"]})
                top.take(s, e)

    # 3 number cards: the exact figure said, with the words that follow it
    i = 0
    while i < len(words):
        if _is_num(words[i]["w"]) and i not in used_words:
            j = i
            while j + 1 < len(words) and (_is_num(words[j + 1]["w"]) or norm(words[j + 1]["w"]) in UNITS) \
                    and not re.search(r"[.!?,]$", words[j]["w"]):
                j += 1
            figure = " ".join(clean(words[k]["w"]).rstrip(".!?") for k in range(i, j + 1))
            label, cut = [], True
            ends = bool(re.search(r"[.!?]$", words[j]["w"]))
            for k in range(j + 1, min(j + 5, len(words)) if not ends else 0):
                label.append(clean(words[k]["w"]))
                if re.search(r"[.!?,]$", words[k]["w"]):
                    cut = False
                    break
            label = trim_phrase(label, cut)
            s, e = words[i]["s"], min(words[i]["s"] + 2.8, speech)
            plain = norm(figure)
            big = {"percent", "lakh", "lakhs", "crore", "crores", "thousand", "million", "billion", "double", "triple", "half"}
            worth = bool(re.search(r"\d", plain)) or any(norm(x) in big for x in figure.split())
            if worth and e - s > 1 and top.free(s, e):
                fx.append({"kind": "number", "s": s, "e": e, "figure": figure, "label": " ".join(label)})
                top.take(s, e)
            used_words.update(range(i, j + 1))
            i = j + 1
            continue
        i += 1

    # 4 name tag, once, early, after the hook
    who = founder_name.strip()
    if (who or brand_name) and speech >= 9:
        start = next((sents[k][0] for k in range(1, len(sents)) if words[sents[k][0]]["s"] >= 2.0), None)
        if start is not None:
            s = words[start]["s"]
            e = min(s + 3.2, speech - 1)
            if e - s > 2 and mid.free(s, e):
                fx.append({"kind": "name", "s": s, "e": e, "name": who or brand_name,
                           "role": f"Founder · {brand_name}" if who and brand_name else ""})
                mid.take(s, e)

    # 5 follow nudge near the end
    if speech >= 14:
        s = speech - 3.4
        if mid.free(s, speech):
            fx.append({"kind": "follow", "s": s, "e": speech - 0.2})
            mid.take(s, speech)

    # 6 impact words: at most two, well apart, never on top of another big graphic
    last = -99.0
    n_imp = 0
    for i, w in enumerate(words):
        if n_imp >= (1 if calm else 2) or norm(w["w"]) not in IMPACT or i in used_words:
            continue
        s = w["s"]
        if s - last >= 8 and s > 2 and top.free(s, s + 0.9) and mid.free(s, s + 0.9) and s + 1 < speech:
            fx.append({"kind": "impact", "s": s, "e": s + 0.9, "word": clean(w["w"]).rstrip(".!?")})
            top.take(s, s + 0.9)
            mid.take(s, s + 0.9)
            hide.append((s - 0.05, s + 0.9))
            used_words.add(i)
            last, n_imp = s, n_imp + 1

    # 7 icon bursts for the topic of a sentence
    last = -99.0
    for i, w in enumerate(words):
        n = norm(w["w"])
        topic = next((t for t, vocab in ICON_TOPICS.items() if n in vocab), None)
        if topic and not calm and w["s"] - last >= 6 and top.free(w["s"], w["s"] + 1.6) and w["s"] > 1:
            fx.append({"kind": "icon", "s": w["s"], "e": w["s"] + 1.6, "icon": topic})
            top.take(w["s"], w["s"] + 1.6)
            last = w["s"]

    # 8 highlighted / circled caption words (one every ~3.5 s, alternating style)
    highlights, circles = {}, {}
    last, flip = -99.0, False
    for i, w in enumerate(words):
        n = norm(w["w"])
        if i in used_words or w["s"] - last < (7 if calm else 3.5) or not (n in POWER or n in IMPACT):
            continue
        (circles if flip else highlights)[i] = True
        flip, last = not flip, w["s"]


    fx.sort(key=lambda f: f["s"])
    return {"effects": fx, "hide": hide, "highlights": highlights, "circles": circles}


def summary(plan: dict) -> dict:
    counts: dict[str, int] = {}
    for f in plan["effects"]:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    counts["highlight"] = len(plan["highlights"])
    counts["circle"] = len(plan["circles"])
    return {k: v for k, v in counts.items() if v}


# ======================================================================= text measuring
@lru_cache(maxsize=None)
def _font(face: str):
    from PIL import ImageFont
    f = ImageFont.truetype(str(FONT_DIR / FONTS[face][1]), 1000)
    asc, desc = f.getmetrics()
    return f, 1000 / (asc + desc)          # libass sizes a font by its line height, Pillow by its em


def text_w(text: str, size: float, face: str = "black") -> float:
    f, em = _font(face)
    return f.getlength(text) * size * em / 1000


def fit(text: str, size: float, max_w: float, face: str = "black", floor: float = 40) -> float:
    while size > floor and text_w(text, size, face) > max_w:
        size -= 4
    return size


def wrap(words: list[str], size: float, max_w: float, face: str = "black") -> list[list[str]]:
    lines, cur = [], []
    for w in words:
        if cur and text_w(" ".join(cur + [w]), size, face) > max_w:
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


# ======================================================================= ASS helpers
def col(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def esc(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def rrect(w: float, h: float, r: float) -> str:
    r = min(r, w / 2, h / 2)
    k = r * 0.45
    return (f"m {r:.0f} 0 l {w - r:.0f} 0 b {w - k:.0f} 0 {w:.0f} {k:.0f} {w:.0f} {r:.0f} l {w:.0f} {h - r:.0f} "
            f"b {w:.0f} {h - k:.0f} {w - k:.0f} {h:.0f} {w - r:.0f} {h:.0f} l {r:.0f} {h:.0f} "
            f"b {k:.0f} {h:.0f} 0 {h - k:.0f} 0 {h - r:.0f} l 0 {r:.0f} b 0 {k:.0f} {k:.0f} 0 {r:.0f} 0")


def ellipse(w: float, h: float) -> str:
    return rrect(w, h, min(w, h) / 2) if abs(w - h) < 1 else (
        f"m {w / 2:.0f} 0 b {w * 0.95:.0f} 0 {w:.0f} {h * 0.25:.0f} {w:.0f} {h / 2:.0f} "
        f"b {w:.0f} {h * 0.75:.0f} {w * 0.95:.0f} {h:.0f} {w / 2:.0f} {h:.0f} "
        f"b {w * 0.05:.0f} {h:.0f} 0 {h * 0.75:.0f} 0 {h / 2:.0f} b 0 {h * 0.25:.0f} {w * 0.05:.0f} 0 {w / 2:.0f} 0")


ICON_PATHS = {   # drawn on a 100×100 box, white
    "speed": "m 58 6 l 18 58 l 48 58 l 40 94 l 82 40 l 52 40 l 58 6",
    "growth": "m 10 78 l 38 50 l 56 66 l 84 34 l 84 50 l 94 50 l 94 16 l 60 16 l 60 26 l 76 26 l 56 48 l 38 32 l 4 66 l 10 78",
    "warning": "m 42 10 l 58 10 l 56 64 l 44 64 l 42 10 m 42 76 l 58 76 l 58 92 l 42 92 l 42 76",
}


class Ass:
    def __init__(self, accent: str, accent2: str, bg: str):
        self.a, self.a2, self.bg = col(accent), col(accent2), col(bg)
        self.ev: list[str] = []

    def add(self, s: float, e: float, text: str, layer: int = 2, style: str = "Txt") -> None:
        if e > s:
            self.ev.append(f"Dialogue: {layer},{ts(s)},{ts(e)},{style},,0,0,0,,{text}")

    def shape(self, s, e, x, y, path, color, extra="", layer=1, alpha="00", an=7):
        """an=7: (x, y) is the top-left corner. an=5: (x, y) is the centre, so scale animations grow from it."""
        self.add(s, e, f"{{\\an{an}\\pos({x:.0f},{y:.0f})\\bord0\\shad0\\1c{color}\\1a&H{alpha}&{extra}\\p1}}{path}", layer, "Shp")

    def text(self, s, e, x, y, txt, size, face="black", color="&HFFFFFF&", extra="", layer=2, an=5, bord=0):
        self.add(s, e, f"{{\\an{an}\\pos({x:.0f},{y:.0f}){fn(face)}\\fs{size:.0f}\\1c{color}\\bord{bord}{extra}}}{esc(txt)}", layer)

    def render(self) -> str:
        head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Txt,Inter,60,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: Cap,Inter Black,{CAP_SIZE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,0,0,0,0,100,100,0,0,1,7,4,5,0,0,0,1
Style: Shp,Inter,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        return head + "\n".join(self.ev) + "\n"


SLAM = "\\fscx260\\fscy260\\alpha&HFF&\\t(0,170,\\fscx92\\fscy92\\alpha&H00&)\\t(170,260,\\fscx100\\fscy100)"
POP = "\\fscx30\\fscy30\\alpha&HFF&\\t(0,140,\\fscx115\\fscy115\\alpha&H00&)\\t(140,220,\\fscx100\\fscy100)"


def _delay(tag: str, ms: int) -> str:
    """Shift every \\t(a,b,...) in tag by ms."""
    return re.sub(r"\\t\((\d+),(\d+),", lambda m: f"\\t({int(m[1]) + ms},{int(m[2]) + ms},", tag)


# ======================================================================= the overlay
def write_overlay(plan: dict, words: list[dict], chunks: list[dict], speech: float, total: float, brand,
                  path: Path, *, captions: bool = True, end_card: bool = True, motion: bool = True,
                  founder_name: str = "", caption_scale: float = 1.0) -> int:
    """Writes the ASS overlay. Returns the number of caption word events."""
    A = Ass(brand.accent, brand.accent2 or "#8FD3FF", brand.bg)
    n_caps = 0
    if captions:
        n_caps = _captions(A, words, chunks, plan, speech, caption_scale)
    if motion:
        for f in plan["effects"]:
            globals()["_fx_" + f["kind"]](A, f)
        # progress bar across the talking part
        A.shape(0, speech, 0, 0, rrect(W, 10, 0), "&HFFFFFF&", alpha="B0", layer=6)
        A.shape(0, speech, 0, 0, rrect(W, 10, 0), A.a,
                extra=f"\\clip(0,0,1,10)\\t(0,{int(speech * 1000)},\\clip(0,0,{W},10))", layer=7)
    if end_card and total > speech:
        _end_card(A, brand, speech, total, animated=motion)
    path.write_text(A.render(), encoding="utf-8")
    return n_caps


def _captions(A: Ass, words, chunks, plan, speech, scale: float = 1.0) -> int:
    hidden = plan.get("hide", [])
    hl, cc = plan.get("highlights", {}), plan.get("circles", {})
    index = {id(w): i for i, w in enumerate(words)}
    n = 0
    for ci, c in enumerate(chunks):
        ws = [w for w in c["words"] if not any(a <= (w["s"] + w["e"]) / 2 <= b for a, b in hidden)]
        if not ws:
            continue
        texts = [clean(w["w"]).upper() for w in ws]
        size = round(CAP_SIZE * min(max(scale, 0.7), 1.35))
        lines = wrap(texts, size, CAP_MAX_W)
        while len(lines) > 2 and size > 56:
            size -= 8
            lines = wrap(texts, size, CAP_MAX_W)
        gap = size * 0.36
        lh = size * 1.14
        y0 = CAP_Y - (len(lines) - 1) * lh / 2
        cs, ce = ws[0]["s"], ws[-1]["e"] + 0.12
        if ci + 1 < len(chunks):   # never two caption lines on screen at once
            ce = max(min(ce, chunks[ci + 1]["s"]), ws[-1]["s"] + 0.05)
        k = 0
        for li, line in enumerate(lines):
            widths = [text_w(t, size) for t in line]
            x = W / 2 - (sum(widths) + gap * (len(line) - 1)) / 2
            y = y0 + li * lh
            for t, wd in zip(line, widths):
                w = ws[k]
                cx = x + wd / 2
                gi = index.get(id(w), -1)
                ws_, we_ = max(cs, w["s"]), max(w["s"] + 0.05, w["e"])
                nxt = ws[k + 1]["s"] if k + 1 < len(ws) else ce
                base = f"{{\\an5\\pos({cx:.0f},{y:.0f})}}"
                entry = "{\\fad(60,0)\\fscx80\\fscy80\\t(0,90,\\fscx100\\fscy100)}" if k == 0 else "{\\fad(60,0)}"
                if gi in hl:   # marker swipe behind the word, word turns dark
                    bw, bh = wd + 30, size * 1.02
                    A.shape(ws_, ce, cx, y, rrect(bw, bh, 12), "&H33D2FF&", layer=1, an=5,
                            extra=f"\\frz2\\clip({cx - bw / 2:.0f},0,{cx - bw / 2 + 1:.0f},{H})"
                                  f"\\t(0,180,\\clip({cx - bw / 2:.0f},0,{cx + bw / 2:.0f},{H}))")
                    A.add(cs, ws_, base + entry + esc(t), 2, "Cap")
                    A.add(ws_, ce, base + "{\\1c&H1F1006&\\bord0\\shad0\\fscx110\\fscy110\\t(0,120,\\fscx100\\fscy100)}" + esc(t), 3, "Cap")
                else:
                    if gi in cc:   # hand-drawn style ring around the word
                        ew, eh = wd + 70, size * 1.5
                        A.shape(ws_, ce, cx, y, ellipse(ew, eh), "&H33D2FF&", layer=1, an=5,
                                extra="\\1a&HFF&\\3c&H33D2FF&\\bord7\\frz-4"
                                      "\\fscx60\\fscy60\\t(0,160,\\fscx100\\fscy100)")
                    A.add(cs, ws_, base + entry + esc(t), 2, "Cap")
                    A.add(ws_, nxt if nxt > ws_ else we_,
                          base + f"{{\\1c{A.a2}\\fscx118\\fscy118\\t(0,90,\\fscx106\\fscy106)}}" + esc(t), 3, "Cap")
                    if nxt < ce:
                        A.add(nxt, ce, base + esc(t), 2, "Cap")
                n += 1
                x += wd + gap
                k += 1
    return n


def _fx_hook(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    words = [w.upper() for w in f["words"]]
    size = 104
    lines = wrap(words, size, 960)
    while len(lines) > 3 and size > 60:
        size -= 8
        lines = wrap(words, size, 960)
    lh = size * 1.18
    y = TOP_Y - (len(lines) - 1) * lh / 2 + (90 if f.get("big") else 0)
    if f.get("big"):
        A.text(s, e, W / 2, y - lh / 2 - 150, f["big"], 300, "display", A.a, "\\fad(0,150)" + POP)
    k = 0
    for li, line in enumerate(lines):
        widths = [text_w(t, size) for t in line]
        gap = size * 0.34
        x = W / 2 - (sum(widths) + gap * (len(line) - 1)) / 2
        cy = y + li * lh
        d = 120 * li
        for t, wd in zip(line, widths):
            cx = x + wd / 2
            if k == f["key"]:
                bw, bh = wd + 40, size * 1.1
                A.shape(s, e, cx - bw / 2, cy - bh / 2, rrect(bw, bh, 14), A.a, layer=3,
                        extra=f"\\fad(0,150)\\clip({cx - bw / 2:.0f},0,{cx - bw / 2 + 1:.0f},{H})"
                              f"\\t({d + 200},{d + 420},\\clip({cx - bw / 2:.0f},0,{cx + bw / 2:.0f},{H}))")
            A.add(s, e, f"{{\\an5\\pos({cx:.0f},{cy:.0f})\\fad(0,150)" + _delay(SLAM, d) + "}" + esc(t), 4, "Cap")
            x += wd + gap
            k += 1


def _card(A: Ass, s, e, x, y, w, h, enter: str) -> None:
    cx, cy = x + w / 2, y + h / 2
    A.shape(s, e, cx, cy, rrect(w + 8, h + 8, 30), A.a, enter, layer=1, an=5)
    A.shape(s, e, cx, cy, rrect(w, h, 26), A.bg, enter, layer=1, alpha="18", an=5)


def _fx_number(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    x, y, w = 70, 150, W - 140
    fig = f["figure"].upper()
    size = fit(fig, 190, w - 80, "display", 70)
    label = f["label"].upper()
    lsize = fit(label, 60, w - 80, "black", 34) if label else 0
    h = size * 1.05 + (lsize * 1.3 if label else 0) + 70
    slide = "\\fad(0,180)"
    _card(A, s, e, x, y, w, h, slide + "\\fscx70\\fscy70\\t(0,200,\\fscx100\\fscy100)")
    ny = y + 35 + size * 0.52
    m = re.fullmatch(r"([₹$]?)([\d,]+)(%?)", fig.replace(" ", ""))
    value = int(m[2].replace(",", "")) if m else 0
    if m and value >= 10:   # roll up to the figure in 4 quick steps
        steps = [value * k // 5 for k in range(1, 5)]
        for k, v in enumerate(steps):
            A.text(s + 0.1 * k, s + 0.1 * (k + 1), W / 2, ny, f"{m[1]}{v:,}{m[3]}", size, "display", A.a2, layer=2)
        A.text(s + 0.4, e, W / 2, ny, fig, size, "display", A.a2,
               "\\fad(0,180)\\fscx118\\fscy118\\t(0,160,\\fscx100\\fscy100)", layer=2)
    else:
        A.text(s, e, W / 2, ny, fig, size, "display", A.a2, "\\fad(0,180)" + POP, layer=2)
    if label:
        A.text(s + 0.35, e, W / 2, y + h - 35 - lsize * 0.6, label, lsize, "black", "&HFFFFFF&",
               "\\fad(150,180)", layer=2)


def _fx_point(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    x, y, w = 60, 140, W - 120
    words = f["text"].split()
    size = 96
    lines = wrap(words, size, w - 100, "display")
    while len(lines) > 2 and size > 52:
        size -= 6
        lines = wrap(words, size, w - 100, "display")
    h = 60 + 50 + 30 + len(lines) * size * 1.1 + 30 + 14 + 50
    enter = f"\\fad(0,180)\\move({x},{y + 140},{x},{y},0,260)"
    A.add(s, e, f"{{\\an7\\move({x - 4},{y + 136},{x - 4},{y - 4},0,260)\\fad(0,180)\\bord0\\shad0\\1c{A.a}\\p1}}"
          + rrect(w + 8, h + 8, 30), 1, "Shp")
    A.add(s, e, f"{{\\an7{enter}\\bord0\\shad0\\1c{A.bg}\\1a&H10&\\p1}}" + rrect(w, h, 26), 1, "Shp")
    A.text(s + 0.15, e, x + 50, y + 70, f"{f['n']:02d} / {f['of']:02d}", 54, "black", A.a, "\\fad(0,180)" + POP, an=4)
    for li, line in enumerate(lines):
        A.text(s + 0.25, e, x + 50, y + 140 + li * size * 1.1 + size * 0.55, " ".join(line), size, "display",
               extra="\\fad(120,180)", an=4)
    by = y + h - 64
    for k in range(f["of"]):
        filled = k < f["n"]
        extra = "\\fad(0,180)"
        if k == f["n"] - 1:
            extra += f"\\clip({x + 50 + k * 130},0,{x + 51 + k * 130},{H})\\t(400,800,\\clip({x + 50 + k * 130},0,{x + 170 + k * 130},{H}))"
        A.shape(s, e, x + 50 + k * 130, by, rrect(110, 14, 7), A.a if filled else "&H52382A&", extra, layer=2)


def _fx_whip(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    ms = int((e - s) * 1000)
    A.add(s, e, f"{{\\an7\\move({W + 100},-200,-900,-200,0,{ms})\\frz-12\\blur30\\bord0\\shad0\\1c{A.a2}\\1a&H30&\\p1}}"
          + rrect(700, H + 400, 0), 8, "Shp")
    A.add(s, e, f"{{\\an7\\move({W + 300},-200,-700,-200,0,{ms})\\frz-12\\blur18\\bord0\\shad0\\1c&HFFFFFF&\\1a&H60&\\p1}}"
          + rrect(160, H + 400, 0), 8, "Shp")


def _fx_impact(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    word = f["word"].upper()
    size = fit(word, 260, 980, "black", 120)
    A.shape(s, e, 0, 0, rrect(W, H, 0), A.bg, "\\fad(60,120)", layer=5, alpha="50")
    A.text(s, e, W / 2, H * 0.45, word, size, "black", A.a2, "\\bord8\\3c&H000000&\\fad(0,120)" + SLAM, layer=6)
    A.shape(s, s + 0.3, 0, 0, rrect(W, H, 0), "&HFFFFFF&", "\\t(0,280,\\1a&HFF&)", layer=9, alpha="10")


def _fx_icon(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    d, cx, cy = 170, W / 2, 210
    A.shape(s, e, cx, cy, ellipse(d, d), A.a2,
            f"\\1a&HFF&\\3c{A.a2}\\bord6\\t(0,700,\\fscx190\\fscy190\\3a&HFF&)", layer=1, an=5)
    A.shape(s, e, cx, cy, ellipse(d, d), A.a, "\\fad(0,200)" + POP, layer=2, an=5)
    if f["icon"] == "money":
        A.text(s, e, cx, cy + 4, "₹", 120, "black", "&HFFFFFF&", "\\fad(0,200)" + _delay(POP, 60), layer=3)
    else:
        sc = 90
        A.shape(s, e, cx, cy, ICON_PATHS[f["icon"]], "&HFFFFFF&",
                f"\\fscx{sc}\\fscy{sc}\\fad(0,200)", layer=3, an=5)


def _fx_name(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    name, role = f["name"], f["role"]
    ns = fit(name, 68, 760, "black", 36)
    rs = fit(role, 42, 760, "bold", 24) if role else 0
    w = max(text_w(name, ns, "black"), text_w(role, rs, "bold") if role else 0) + 110
    h = 70 + ns + (rs * 1.2 if role else 0)
    x, y = 60, 1040
    mv = f"\\move({x - w - 80},{y},{x},{y},0,320)"
    A.add(s, e, f"{{\\an7{mv}\\fad(0,200)\\bord0\\shad0\\1c&HFFFFFF&\\p1}}" + rrect(w, h, 22), 1, "Shp")
    A.add(s, e, f"{{\\an7\\move({x - w - 50},{y + 22},{x + 30},{y + 22},0,320)\\fad(0,200)\\bord0\\shad0\\1c{A.a}\\p1}}"
          + rrect(12, h - 44, 6), 2, "Shp")
    A.add(s + 0.15, e, f"{{\\an4\\move({x - w},{y + 35 + ns / 2},{x + 66},{y + 35 + ns / 2},0,320)\\fad(0,200)"
          f"{fn('black')}\\fs{ns:.0f}\\1c&H1F1006&\\bord0}}" + esc(name), 3)
    if role:
        A.add(s + 0.4, e, f"{{\\an4\\pos({x + 66},{y + 35 + ns + rs * 0.7:.0f})\\fad(150,200)"
              f"{fn('bold')}\\fs{rs:.0f}\\1c{A.a}\\bord0}}" + esc(role), 3)


def _fx_follow(A: Ass, f) -> None:
    s, e = f["s"], f["e"]
    txt = "FOLLOW FOR MORE"
    ts_ = 50
    w = text_w(txt, ts_, "xbold") + 160
    x, y = (W - w) / 2, 1540
    A.add(s, e, f"{{\\an7\\move({x:.0f},{y + 120},{x:.0f},{y},0,300)\\fad(120,200)\\bord0\\shad0\\1c&HFFFFFF&\\p1}}"
          + rrect(w, 96, 48), 1, "Shp")
    A.add(s, e, f"{{\\an7\\move({x + 24:.0f},{y + 138},{x + 24:.0f},{y + 18},0,300)\\fad(120,200)\\bord0\\shad0\\1c{A.a}\\p1}}"
          + ellipse(60, 60), 2, "Shp")
    A.add(s, e, f"{{\\an5\\move({x + 54:.0f},{y + 166},{x + 54:.0f},{y + 46},0,300)\\fad(120,200){fn('black')}"
          f"\\fs56\\1c&HFFFFFF&\\bord0}}+", 3)
    A.add(s, e, f"{{\\an4\\move({x + 100:.0f},{y + 168},{x + 100:.0f},{y + 48},0,300)\\fad(120,200){fn('xbold')}"
          f"\\fs{ts_}\\1c&H1F1006&\\bord0}}" + txt, 3)


def _end_card(A: Ass, brand, s, e, animated: bool) -> None:
    logo = "∞" if "infinity" in brand.name.lower() else brand.name.strip()[:1].upper()
    pop = (lambda d: _delay(POP, d)) if animated else (lambda d: "")
    up = (lambda d: f"\\alpha&HFF&\\t({d},{d + 250},\\alpha&H00&)") if animated else (lambda d: "")
    sz = 250
    A.shape(s, e, W / 2, 600, rrect(sz, sz, 64), A.a, pop(0), layer=2, an=5)
    A.text(s, e, W / 2, 600, logo, 180 if logo == "∞" else 160, "display", "&HFFFFFF&", pop(60), layer=3)
    ns = fit(brand.name, 104, 980, "display", 40)
    A.text(s, e, W / 2, 860, brand.name, ns, "display", extra=up(250))
    if brand.tagline:
        A.text(s, e, W / 2, 960, brand.tagline, fit(brand.tagline, 50, 980, "bold", 26), "bold", "&HC6B09F&", up(400))
    if brand.cta:
        cs = fit(brand.cta, 54, 900, "black", 26)
        bw = text_w(brand.cta, cs, "black") + 120
        pulse = ("\\t(1100,1350,\\fscx107\\fscy107)\\t(1350,1600,\\fscx100\\fscy100)"
                 "\\t(1700,1950,\\fscx107\\fscy107)\\t(1950,2200,\\fscx100\\fscy100)") if animated else ""
        A.shape(s, e, W / 2, 1140, rrect(bw, 136, 68), A.a, pop(650) + pulse, layer=2, an=5)
        A.text(s, e, W / 2, 1140, brand.cta, cs, "black", extra=pop(700) + pulse, layer=3)
        mv = "\\move(540,1290,540,1268,1200,1500)" if animated else "\\pos(540,1275)"
        A.add(s, e, f"{{\\an5{mv}{up(1000)}{fn('xbold')}\\fs46\\1c{A.a2}\\bord0}}LINK IN BIO ↑", 3)


# ======================================================================= zoom & shake per segment
def zoom_specs(segments: list[dict], plan: dict, punch_in: bool, zoom: float) -> list[dict]:
    """Per segment: eased zoom from z0 to z1 over `ease` s starting at `at`, optional punch at `hit`, shakes."""
    fx = plan["effects"]
    specs = []
    for sg in segments:
        a, b = sg["out_s"], sg["out_s"] + sg["dur"]
        inside = [f for f in fx if a <= f["s"] < b]
        spec = {"z0": 1.0, "z1": 1.0, "at": 0.0, "ease": max(sg["dur"], 0.1), "hit": None, "shakes": []}
        if punch_in:
            spec.update(z0=1.0, z1=1.05) if sg["i"] % 2 == 0 else spec.update(z0=zoom, z1=zoom + 0.04)
        for f in inside:
            local = f["s"] - a
            if f["kind"] == "hook":
                spec.update(z0=1.0, z1=1.22, at=0.0, ease=max(f["e"] - f["s"], 0.8))
                spec["shakes"].append(0.42)
            elif f["kind"] == "name":
                spec.update(z0=max(1.15, spec["z0"]), z1=1.0, at=local, ease=0.9)
            elif f["kind"] == "impact":
                spec["hit"] = local
                spec["shakes"].append(local)
        specs.append(spec)
    return specs


def zoom_filter(spec: dict) -> tuple[str, str, str]:
    """FFmpeg expressions (scale factor, x shake, y shake) of segment-local time t."""
    z0, z1, at, ease = spec["z0"], spec["z1"], spec["at"], max(spec["ease"], 0.05)
    u = f"clip((t-{at:.3f})/{ease:.3f},0,1)"
    z = f"({z0:.4f}+({z1 - z0:.4f})*{u}*{u}*(3-2*{u}))"
    if spec["hit"] is not None:
        h = f"clip((t-{spec['hit']:.3f})/0.12,0,1)"
        z += f"+0.16*{h}"
    sx = sy = "0"
    for t0 in spec["shakes"]:
        env = f"between(t,{t0:.3f},{t0 + 0.35:.3f})*(1-(t-{t0:.3f})/0.35)"
        sx += f"+14*{env}*sin(95*(t-{t0:.3f}))"
        sy += f"+9*{env}*cos(80*(t-{t0:.3f}))"
    return z, sx, sy


# ======================================================================= sound effects
SFX = {
    "whoosh": ["-f", "lavfi", "-i", "anoisesrc=d=0.45:c=pink:a=0.6",
               "-af", "highpass=f=400,lowpass=f=5000,afade=t=in:d=0.25,afade=t=out:st=0.25:d=0.2"],
    "pop": ["-f", "lavfi", "-i", "sine=f=1100:d=0.09", "-af", "afade=t=out:st=0.01:d=0.08:curve=exp,volume=0.7"],
    "hit": ["-f", "lavfi", "-i", "aevalsrc='0.9*sin(2*PI*(90-50*t)*t)*exp(-7*t)+0.25*(random(0)-0.5)*exp(-25*t)':d=0.5"],
    "rise": ["-f", "lavfi", "-i", "aevalsrc='0.35*sin(2*PI*(300+500*t)*t)':d=0.8",
             "-af", "afade=t=in:d=0.5,afade=t=out:st=0.6:d=0.2"],
    "ding": ["-f", "lavfi", "-i", "sine=f=1760:d=0.35", "-af", "afade=t=out:d=0.35:curve=exp,volume=0.45"],
}
CUE_FOR = {"hook": [("whoosh", -0.05), ("hit", 0.45)], "whip": [("whoosh", 0.0)], "point": [("ding", 0.15)],
           "number": [("pop", 0.0)], "icon": [("pop", 0.0)], "impact": [("hit", 0.0)], "name": [("whoosh", 0.0)],
           "follow": [("pop", 0.0)]}


def sfx_cues(plan: dict, speech: float, end_card: bool) -> list[tuple[str, float]]:
    cues = [(name, max(0.0, f["s"] + off)) for f in plan["effects"] for name, off in CUE_FOR.get(f["kind"], [])]
    if end_card:
        cues.append(("rise", speech))
    return sorted(cues, key=lambda c: c[1])


def render_sfx(work: Path, cues: list[tuple[str, float]], total: float) -> Path | None:
    """Builds one stereo WAV the length of the video with every sound effect in place."""
    if not cues:
        return None
    for name in {c[0] for c in cues}:
        media.run([config.FFMPEG, "-y", "-v", "error", *SFX[name], "-ar", "48000", "-ac", "2", str(work / f"sfx_{name}.wav")])
    names = sorted({c[0] for c in cues})
    args = [config.FFMPEG, "-y", "-v", "error"]
    for n in names:
        args += ["-i", str(work / f"sfx_{n}.wav")]
    graph, labels = [], []
    for n in names:
        mine = [c for c in cues if c[0] == n]
        idx = names.index(n)
        graph.append(f"[{idx}:a]asplit={len(mine)}" + "".join(f"[{n}{k}]" for k in range(len(mine))) if len(mine) > 1
                     else f"[{idx}:a]anull[{n}0]")
        for k, (_, t) in enumerate(mine):
            ms = int(t * 1000)
            graph.append(f"[{n}{k}]adelay={ms}|{ms}[{n}d{k}]")
            labels.append(f"[{n}d{k}]")
    graph.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,apad=whole_dur={total:.3f},atrim=end={total:.3f}[out]")
    out = work / "sfx.wav"
    media.run(args + ["-filter_complex", ";".join(graph), "-map", "[out]", "-ar", "48000", "-ac", "2", str(out)])
    return out


def install_fonts(work: Path) -> None:
    """Copies the bundled fonts next to the overlay so libass finds them by a relative path."""
    dst = work / "fonts"
    dst.mkdir(exist_ok=True)
    for _, fname, _ in FONTS.values():
        if not (dst / fname).exists():
            shutil.copyfile(FONT_DIR / fname, dst / fname)
