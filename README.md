# Infinity Content OS — Founder Edit

A local-first AI content studio. This first build gives you **Founder Edit**: upload a raw talking-head video and the Infinity agent edits it on screen, with the same live cursor and motion design as the approved prototype (`design/live-production-prototype.html`).

It also includes the 13 skills from [instagram-agent-skill](https://github.com/Jakeschincariol/instagram-agent-skill) (MIT).

Everything runs on your computer. Nothing is published automatically.

## What the agent does to your video

1. Probes the file and transcribes it locally with word timestamps (faster-whisper).
2. Cuts filler words (um, uh, like…) and long pauses. The transcript shows every cut in red.
3. Scores possible opening hooks with the `ig-hook-scorer` skill and suggests the strongest line. It suggests; it never rewrites what you said.
4. Reframes to 9:16 at 1080×1920 and adds a subtle punch-in zoom on alternating segments.
5. Burns in word-by-word captions with the active word in your brand colour, and adds a branded end card.
6. Cleans the audio (high-pass, denoise, loudness normalised to −14 LUFS).
7. Runs quality checks: duration, resolution, audio levels, and black or frozen frames. If they fail, the job fails instead of exporting a bad file.
8. Exports to `exports/{brand}/{year}/{month}/{project_id}/`:
   - `final.mp4`, `captions.srt`, `thumbnail.jpg`
   - `caption.txt`, drafted with the humanizer and caption-linter skills
   - `timeline.json`, `transcript.json`, `metadata.json` (with an AI-disclosure note; `published: false`)

Jobs survive restarts. You can pause the agent, cancel a job or retry it, and uploading the same file twice is detected.

## Run it

**Windows:** install [Python 3.10+](https://www.python.org/downloads/) (tick "Add python.exe to PATH") and FFmpeg:

```bash
winget install Gyan.FFmpeg
```

Then double-click **`start.bat`**.

**macOS / Linux:**

```bash
./start.sh
```

The script creates a `.venv`, installs dependencies, copies `.env.example` to `.env`, writes `HARDWARE_REPORT.md` for your machine and opens **http://127.0.0.1:8420**.

Manual start: `pip install -r backend/requirements.txt`, then `python -m backend.app`.

The first transcription downloads the Whisper model once (`base.en` is about 145 MB). To change it, set `ICOS_WHISPER_MODEL` in `.env`:

| Model | Trade-off |
| --- | --- |
| `tiny.en` | fastest |
| `base.en` | default |
| `small.en` | better accuracy |
| `medium.en` | best, but slow on CPU |

## Higgsfield

Put your key in `.env` as `HIGGSFIELD_API_KEY=...`. It stays on the server and is never sent to the browser.

Founder Edit does not need it. The Higgsfield adapter (`backend/app/providers/higgsfield.py`) is configuration-only for now. It reports *not ready* rather than faking results, until its endpoints and pricing are checked against Higgsfield's official API docs. Wiring it up is the next phase (see `docs/IMPLEMENTATION_PLAN.md`).

## Skills

The skills are vendored unchanged in `.claude/skills/ig-*`, with the licence and source commit in `third_party/instagram-agent-skill/`.

- **In the studio:** hook scoring, the beat sheet, caption lint, the humanizer and the AI-tell detector run as local scripts. You can also call them through `POST /api/skills/{hookscore|beats|caption|humanize|detect}`.
- **In Claude Code:** opening this folder in Claude Code makes all 13 skills available. Copy `third_party/instagram-agent-skill/voice.template.md` to set your voice.

## Tests

```bash
pip install -r backend/requirements-dev.txt
```

```bash
pytest
```

The end-to-end test builds a synthetic clip with espeak-ng and renders a real edit. It skips itself if espeak-ng isn't installed.

## Known limitations (honest list)

- So far the edit has been tested on synthetic speech, not on real founder footage yet. Expect to tune pause and filler thresholds on your first real videos.
- Repeated takes ("let me say that again") are not removed yet; only fillers and pauses are.
- The 9:16 reframe is a centre crop with no face tracking, so keep yourself near the centre of the frame.
- Pause takes effect at the next step boundary, not in the middle of a render.
- The UI is a static page served by FastAPI. The Next.js port, Remotion graphics, daily automation and cost controls come in later phases.
- The server binds to `127.0.0.1` and has no login. Add authentication before exposing it on a network.

See `docs/ARCHITECTURE.md` and `docs/IMPLEMENTATION_PLAN.md`.
