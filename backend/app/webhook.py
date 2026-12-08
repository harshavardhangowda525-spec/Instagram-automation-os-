"""The only thing reachable from the internet: Sarvam's call report. Runs on its own port (8421),
never the studio's. Every request needs the per-call token that was put in the URL when the call
was placed, so a stranger who finds the tunnel link can't change anything."""
from __future__ import annotations

import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import review, sarvam

log = logging.getLogger("icos.webhook")
MAX_BODY = 1_000_000

hook_app = FastAPI(title="Infinity webhook", docs_url=None, redoc_url=None, openapi_url=None)


@hook_app.post("/sarvam/webhook")
async def sarvam_webhook(request: Request, call: str = "", token: str = ""):
    if not sarvam.check_token(call, token):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return JSONResponse({"detail": "Too large"}, status_code=413)
    if not sarvam.check_signature(raw, request.headers.get("x-sarvam-signature") or request.headers.get("x-signature")):
        return JSONResponse({"detail": "Bad signature"}, status_code=401)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"detail": "Expected JSON"}, status_code=400)
    if not isinstance(payload, dict):
        payload = {"data": payload}
    try:
        return review.on_report(call, payload)
    except Exception:  # noqa: BLE001
        log.exception("couldn't apply call report %s", call)
        return JSONResponse({"ok": False}, status_code=500)


@hook_app.get("/")
def alive():
    return {"ok": True}
