# Architecture

```
browser (static/index.html + studio.js)      Infinity cursor choreography
   │  REST + Server-Sent Events                 driven by job events
   ▼
FastAPI  backend/app/main.py    127.0.0.1:8420 · upload validation · path-safe file serving
   │
   ├─ SQLite (WAL)  db.py       brands, projects, assets, jobs, job_events, quality_reports, audit_log
   ├─ Workers       jobs.py     persistent queue, two lanes (local render | studio/cloud), crash recovery,
   │                             retries, shared pause switch, cancel checkpoints
   │     ├─ founder.py          probe → transcribe → cuts → hook → timeline → render → QA → export
   │     ├─ studio_jobs.py      Script Studio + weekly plan: claude_local.py (`claude -p`) → skill scripts
   │     └─ aivideo.py          approved Higgsfield requests: upload → submit → poll → download → QA → export
   ├─ planner.py                daily auto-drafting scheduler (Asia/Kolkata); drafts only, never posts
   ├─ routes_studio.py          scripts, plan, review, video quote/approve, costs, settings
   │            ├─ media.py      ffmpeg / ffprobe wrappers (silencedetect, blackdetect, freezedetect, progress)
   │            ├─ transcribe.py faster-whisper with word timestamps + VAD
   │            └─ skills.py     vendored instagram-agent-skill scripts run as subprocesses (`--json`)
   └─ providers/                 local (Founder Edit) · higgsfield (official REST API: estimate, submit, poll, upload)
```

## Event-driven UI

Every pipeline step writes a `job_events` row, such as `transcribed`, `cuts`, `hook`, `timeline`, `render_progress`, `qa` and `exported`.

`GET /api/jobs/{id}/events?after=N` streams these rows as Server-Sent Events. The browser queues them and animates the cursor for each one: it strikes words in the transcript, drops clips onto the timeline, toggles the quality checks and so on.

- **Finished jobs** replay the same events quickly.
- **Live jobs** animate in real time and speed up if a backlog builds.

So the cursor always reflects real work. It is never a canned demo.

## Safety rules in code

- **Secrets:** read server-side from `.env` and never sent to the client. The Settings form writes keys to `.env` and only ever reports whether a key is set.
- **Localhost only:** requests with a foreign Host header (DNS rebinding) or a cross-site Origin are rejected.
- **Paid calls:** each Higgsfield request needs an estimate plus your approval, is blocked over the monthly cap, is never auto-re-run, and resumes from its saved request id after a crash.
- **Uploads:** streamed with a size cap and an extension allow-list, then validated with ffprobe.
- **Files:** `/files/{project}/{name}` checks both a regex and that the resolved path stays inside the project directory.
- **Duplicates:** prevented by hashing the file together with the settings.
- **Publishing:** `metadata.json` always has `published: false` and an AI-disclosure note. There is no auto-publish path.
- **Failures:** a failed quality check fails the job instead of producing a bad export. Media errors are not retried in a loop.
