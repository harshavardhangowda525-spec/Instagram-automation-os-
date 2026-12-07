# Implementation plan

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Founder Edit: local transcription, filler and pause cuts, 9:16, captions, zoom, end card, QA, export. Vendored skills. Live cursor UI. | **Done** |
| 2 | Real-footage tuning: thresholds, repeated-take detection, face-aware reframe, B-roll and keyword emphasis. | Next |
| 3 | Higgsfield adapter from the official docs, per-request estimate + approval, budget cap, consent records, AI labels. | **Done** (Soul V2, Hailuo 2.3) |
| 4 | Script Studio with all ig-* skills through local Claude Code; [NEEDS SOURCE] flags instead of invented facts. | **Done** |
| 5 | Remotion motion-graphics compositions (the cinematic generator). | Planned |
| 6 | Planner (/ig-plan), review queue, daily auto-drafting (Asia/Kolkata), cost controls (₹1,000/month cap). | **Done** |
| 7 | Next.js port of the UI, Alembic migrations, authentication before any remote deployment. | Planned |

Large local models (LivePortrait, MuseTalk, LTX-Video, Wan) are optional. They are only downloaded after you approve, once their size and hardware fit (`HARDWARE_REPORT.md`) have been shown.
