# Implementation plan

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Founder Edit: local transcription, filler and pause cuts, 9:16, captions, zoom, end card, QA, export. Vendored skills. Live cursor UI. | **Done** |
| 2 | Real-footage tuning: thresholds, repeated-take detection, face-aware reframe, B-roll and keyword emphasis. | Next |
| 3 | Higgsfield: verify the official API and pricing, wire the adapter with a cost estimate before every call, store consent records for any face or voice use. | Needs your API key + approval |
| 4 | Script engine and UGC generator: brand voice files, beat sheets, hooks. Every claim must be sourced or flagged. | Planned |
| 5 | Remotion motion-graphics compositions (the cinematic generator). | Planned |
| 6 | Daily automation (Asia/Kolkata), review queue, cost controls (₹1,000/month default cap). | Planned |
| 7 | Next.js port of the UI, Alembic migrations, authentication before any remote deployment. | Planned |

Large local models (LivePortrait, MuseTalk, LTX-Video, Wan) are optional. They are only downloaded after you approve, once their size and hardware fit (`HARDWARE_REPORT.md`) have been shown.
