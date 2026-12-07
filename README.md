# Infinity Content OS

A local-first AI content studio. The Infinity agent works on screen with the same live cursor and motion design as the approved prototype (`design/live-production-prototype.html`). Every cursor move is driven by a real job event, not a canned demo.

| Tab | What it does | Runs on |
| --- | --- | --- |
| **Founder Edit** | Edits your raw talking-head video: cuts, captions, zooms, end card | this computer (FFmpeg + Whisper), ₹0 |
| **Script Studio** | Reels, carousels, captions, stories, DMs, comments, replies, repurposing, profile and audit, written with the 13 ig-* skills, then hook-scored, humanized and linted | Claude Code on this computer (your Claude plan) |
| **AI Video Studio** | UGC scenes, images, and animating an image with Higgsfield. You see Higgsfield's own cost estimate and approve every request | Higgsfield API (your key) |
| **Planner & Review** | Claude plans the week with /ig-plan; drafts go to a review queue; optional daily auto-drafting at a set time (IST) | Claude Code |
| **Costs & Budget** | Monthly cap (₹1,000 default), spend log. Requests that would go over the cap are blocked | — |
| **Settings** | Paste your Higgsfield key (saved to your local `.env`, never shown again), budget, USD→INR rate, Claude status | — |

It includes the 13 skills from [instagram-agent-skill](https://github.com/Jakeschincariol/instagram-agent-skill) (MIT).

**Nothing is ever published automatically.** Drafts wait in the review queue and AI outputs are labelled AI-generated. You post them yourself.

## Claude on your computer

Script Studio and the Planner run `claude -p` (headless Claude Code) from this folder, so the ig-* skills in `.claude/skills` load automatically. It is given read-only tools (Read, Glob, Grep, Skill): it can't run commands, edit files or browse. Usage counts against the Claude plan you're signed in with, and no API key is needed.

One-time setup: install Claude Code on the same computer, open a terminal, run `claude` and sign in. The sidebar should then show **Claude: Connected**. If `claude` isn't on PATH, set `ICOS_CLAUDE_BIN` in `.env`.

## Higgsfield

Open **Settings** and paste your key id and secret, or `id:secret` in the first box. The key is written to `.env` on your computer and never sent to the browser.

The adapter follows Higgsfield's official API docs (docs.higgsfield.ai):
- Auth is `Authorization: Key id:secret`.
- Costs come from Higgsfield's `/estimate` endpoint.
- Request ids are saved as soon as a request is submitted, so a crash resumes polling instead of paying twice.

Models wired so far are the two whose request formats are verified in the docs: **Soul V2** (text→image) and **Hailuo 2.3** (image→video, 768p, 6 or 10 s). Animating a photo of a real person requires naming them and confirming their consent, and the app keeps a record of that.

## What Founder Edit does to your video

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

## Skills

The skills are vendored unchanged in `.claude/skills/ig-*`, with the licence and source commit in `third_party/instagram-agent-skill/`.

- **In the studio:** Script Studio and the Planner use the skills through Claude. Hook scoring, the beat sheet, caption lint, the humanizer and the AI-tell detector also run as local scripts on every draft and on Founder Edit transcripts.
- **In Claude Code:** opening this folder in Claude Code makes all 13 skills available. Copy `third_party/instagram-agent-skill/voice.template.md` to set your voice.

## Tests

```bash
pip install -r backend/requirements-dev.txt
```

```bash
pytest
```

The end-to-end test builds a synthetic clip with espeak-ng and renders a real edit, and skips itself if espeak-ng isn't installed. The Script Studio, Planner and Higgsfield tests use a fake Claude CLI and a fake Higgsfield server, so running them costs nothing.

## Known limitations (honest list)

- So far the edit has been tested on synthetic speech, not on real founder footage yet. Expect to tune pause and filler thresholds on your first real videos.
- Repeated takes ("let me say that again") are not removed yet; only fillers and pauses are.
- The 9:16 reframe is a centre crop with no face tracking, so keep yourself near the centre of the frame.
- Pause takes effect at the next step boundary, not in the middle of a render.
- The AI Video and Script tabs were tested against a fake Claude CLI and a fake Higgsfield server, not your real account. Your first real Higgsfield request is the real test, so start with a single image (the cheapest option).
- USD estimates are converted at a rate you set (default ₹88/USD). Higgsfield doesn't report the final charge per request, so the spend log records its estimate at approval, and marks failed or blocked requests as not charged.
- The UI is a static page served by FastAPI. The Next.js port and Remotion motion graphics come later.
- The server binds to `127.0.0.1` and has no login. Add authentication before exposing it on a network.

See `docs/ARCHITECTURE.md` and `docs/IMPLEMENTATION_PLAN.md`.
