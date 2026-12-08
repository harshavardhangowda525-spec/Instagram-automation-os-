"""Fast tests: cut planning, captions, skill wrappers. No video rendering."""
from pathlib import Path

import pytest

from backend.app import founder, skills


def W(w, s, e):
    return {"w": w, "s": s, "e": e}


WORDS = [W("Patients", 0.0, 0.4), W("book", 0.45, 0.7), W("first.", 0.75, 1.1),
         W("Umm,", 2.5, 2.9),
         W("call", 3.0, 3.3), W("now.", 3.35, 3.7)]


def test_fillers_and_pauses_are_cut():
    segs, removed = founder.plan_segments([dict(w) for w in WORDS], 4.0, [(1.1, 2.5)])
    assert len(segs) == 2
    assert segs[0]["s"] == 0.0 and segs[0]["e"] < 1.3
    assert segs[1]["s"] >= 2.9  # the filler is not inside a kept segment
    reasons = {r["reason"] for r in removed}
    assert reasons == {"filler", "pause"}


def test_keep_fillers_when_disabled():
    words = [dict(w) for w in WORDS]
    segs, removed = founder.plan_segments(words, 4.0, [], remove_fillers=False, remove_pauses=False)
    assert len(segs) == 1 and segs[0]["words"] == list(range(len(words)))
    assert not any(r["reason"] == "filler" for r in removed)


def test_no_transcript_falls_back_to_silence():
    segs, removed = founder.plan_segments([], 10.0, [(3.0, 5.0)])
    # 0.08 s of padding is kept around speech so word edges are never clipped
    assert [(s["s"], s["e"]) for s in segs] == [(0.0, 3.08), (4.92, 10.0)]
    assert removed[0]["reason"] == "pause"


def test_timeline_maps_words_to_output_time():
    words = [dict(w) for w in WORDS]
    segs, _ = founder.plan_segments(words, 4.0, [])
    tl = founder.build_timeline(segs, words, punch_in=True, zoom=1.12)
    assert tl["segments"][0]["zoom"] == 1.0 and tl["segments"][1]["zoom"] == 1.12
    assert tl["segments"][1]["out_s"] == pytest.approx(tl["segments"][0]["dur"], abs=1e-3)
    assert all(0 <= w["s"] <= tl["speech_duration"] for w in tl["words"])
    assert "Umm," not in [w["w"] for w in tl["words"]]


def test_caption_chunks_and_ass(tmp_path: Path):
    cw = [W("one", 0, .2), W("two", .25, .4), W("three.", .45, .6), W("four", .7, .9)]
    chunks = founder.caption_chunks(cw, max_words=3)
    assert [c["text"] for c in chunks] == ["one two three.", "four"]
    n = founder.write_ass(chunks, "#3F82FF", tmp_path / "c.ass")
    text = (tmp_path / "c.ass").read_text()
    assert n == 4 and "PlayResY: 1920" in text and "&H00FF823F&" in text
    founder.write_srt(chunks, tmp_path / "c.srt")
    assert "00:00:00,000 --> 00:00:00,600" in (tmp_path / "c.srt").read_text()


def test_segment_filter_reframes_landscape_to_vertical():
    f = founder.segment_filter(1920, 1080, 1.0)
    assert f.startswith("crop=606:1080:") and "crop=1080:1920" in f


def test_vendored_skills_run():
    assert all(skills.available().values())
    rows = skills.score_hooks(["Hey guys, today I wanted to talk about websites",
                               "I lost $18,000 because of one missing contract."])
    assert len(rows) == 2
    weak = next(r for r in rows if r["hook"].startswith("Hey"))
    strong = next(r for r in rows if r["hook"].startswith("I lost"))
    assert strong["score"] > weak["score"]
    assert skills.humanize("In today's video — we delve into it.")["text"].count("—") == 0
    lint = skills.lint_caption("Short caption. #one #two")
    assert lint["characters"] > 0 and lint["checks"]


def test_audio_chain_levels():
    strong = founder.audio_chain("strong")
    assert "afftdn" in strong and "anlmdn" in strong and strong.endswith("aresample=48000")
    assert "afftdn" not in founder.audio_chain("off")
    assert founder.audio_chain("bogus") == strong  # unknown values fall back to strong
