# Working on this project

## Design first, then build (standing rule from the owner)

For anything new (a feature, a screen, a change to how a video looks):

1. Make a design first and share it for review. The owner wants high-tech, advanced motion graphics and rich textures in designs, and the motion should be visible (animated previews, not only still frames).
2. Wait for the owner's explicit approval, or apply their tweaks and show the design again.
3. Only then start building.

Bug fixes that don't change how something looks or behaves can be fixed straight away.

## Project notes

- Infinity Content OS: local-first FastAPI app (`python -m backend.app`, or `start.bat` / `start.sh`), served at http://127.0.0.1:8420.
- Founder Edit motion graphics live in `backend/app/motion.py` (the director picks effects from the transcript; FFmpeg + libass render them with the bundled Inter font).
- Review alerts (popup + Sarvam phone call): `review.py` (state, tweaks, call scheduler), `sarvam.py`, `notify.py` (popup, webhook server on 8421 + cloudflared), `static/review.html`.
- The owner runs it on Windows. Check Windows behaviour (paths, fonts, time zones) for anything new.
- Nothing is ever posted to Instagram automatically.
- Tests: `pip install -r backend/requirements-dev.txt`, then `pytest`.
