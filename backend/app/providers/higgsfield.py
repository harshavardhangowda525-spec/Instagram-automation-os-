"""Higgsfield adapter, built against the official API docs (docs.higgsfield.ai, read 2026-12-07):

- Base URL https://api.higgsfield.ai, header `Authorization: Key <id>:<secret>`.
- Submit:   POST /{model_id}            -> {"status","request_id","status_url","cancel_url"}
- Estimate: POST /estimate/{model_id}   (same body) -> {"usd": "0.094"}
- Status:   GET  /requests/{id}/status  -> queued|in_progress|completed|failed|nsfw|canceled
            outputs: "images":[{"url"}], "video":{"url"}
- Cancel:   POST /requests/{id}/cancel  (only while queued)
- Upload:   POST /files/generate-upload-url {"content_type"} -> PUT bytes to upload_url with upload_headers,
            then pass public_url as the model input.
Failed / nsfw requests are not charged; cancelled queued requests are refunded (per the docs).
The key is read server-side only and never returned to the browser or written to logs.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from .. import config
from .base import Provider, ProviderNotReady

# Only models whose request bodies were verified on their official model pages.
MODELS = {
    "soul-image": {"id": "higgsfield-ai/soul/v2/standard", "label": "Soul V2 · text to image", "kind": "image",
                   "inputs": ["prompt"]},
    "hailuo-i2v": {"id": "minimax/hailuo-2.3/standard/image-to-video", "label": "Hailuo 2.3 · image to video (768p)",
                   "kind": "video", "inputs": ["prompt", "image_url", "duration"], "durations": [6, 10]},
}
TERMINAL = {"completed", "failed", "nsfw", "canceled", "cancelled"}
UPLOAD_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


class HiggsfieldError(RuntimeError):
    def __init__(self, msg: str, status: int = 0, retry_after: int = 0):
        super().__init__(msg)
        self.status, self.retry_after = status, retry_after


def _request(method: str, url: str, body: dict | None = None, headers: dict | None = None, auth: bool = True,
             data: bytes | None = None, timeout: int = 60) -> dict:
    h = dict(headers or {})
    if auth:
        key = config.higgsfield_auth()
        if not key:
            raise ProviderNotReady("Add your Higgsfield API key id and secret in Settings first.")
        h["Authorization"] = f"Key {key}"
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.setdefault("Accept", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw[:1] in (b"{", b"[") else {}
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")[:600]
        try:
            detail = json.loads(txt).get("detail", txt)
        except (json.JSONDecodeError, AttributeError):
            detail = txt
        if e.code in (401, 403):
            detail = "Higgsfield rejected the API key (check the key id and secret in Settings)."
        raise HiggsfieldError(f"Higgsfield {e.code}: {detail}", e.code, int(e.headers.get("Retry-After") or 0))
    except urllib.error.URLError as e:
        raise HiggsfieldError(f"Could not reach Higgsfield: {e.reason}")


def _url(path: str) -> str:
    return config.HIGGSFIELD_API_BASE.rstrip("/") + "/" + path.lstrip("/")


class HiggsfieldProvider(Provider):
    key = "higgsfield"
    name = "Higgsfield (cloud AI image + video)"

    def get_capabilities(self) -> dict:
        return {"operations": ["text-to-image", "image-to-video"], "verified": True,
                "models": {k: {"label": m["label"], "kind": m["kind"]} for k, m in MODELS.items()}}

    def validate_configuration(self) -> dict:
        st = config.higgsfield_key_state()
        return {"available": st == "set", "configured": st == "set", "key_state": st,
                "status": {"set": "Key set · ready", "incomplete": "Key incomplete: needs both id and secret",
                           "missing": "Add your API key in Settings"}[st],
                "cost": "estimated per request by Higgsfield before you approve"}

    @staticmethod
    def body(model: str, args: dict) -> dict:
        m = MODELS[model]
        b = {"prompt": str(args.get("prompt", ""))[:2000]}
        if "image_url" in m["inputs"]:
            b["image_url"] = args["image_url"]
        if "duration" in m["inputs"]:
            d = int(args.get("duration") or m["durations"][0])
            b["duration"] = d if d in m["durations"] else m["durations"][0]
        return b

    def estimate_cost(self, request: dict) -> dict:
        m = MODELS[request["model"]]
        r = _request("POST", _url(f"estimate/{m['id']}"), self.body(request["model"], request["args"]))
        return {"usd": float(r.get("usd") or 0), "raw": r}

    def submit_generation(self, request: dict) -> dict:
        m = MODELS[request["model"]]
        return _request("POST", _url(m["id"]), self.body(request["model"], request["args"]),
                        headers={"Idempotency-Key": request["idempotency_key"]})

    def get_job_status(self, request_id: str, status_url: str | None = None) -> dict:
        url = status_url if status_url and status_url.startswith(config.HIGGSFIELD_API_BASE) else \
            _url(f"requests/{request_id}/status")
        return _request("GET", url)

    def cancel_job(self, request_id: str) -> None:
        _request("POST", _url(f"requests/{request_id}/cancel"))

    def retrieve_output(self, status: dict) -> str:
        if isinstance(status.get("video"), dict) and status["video"].get("url"):
            return status["video"]["url"]
        imgs = status.get("images") or []
        if imgs and isinstance(imgs[0], dict) and imgs[0].get("url"):
            return imgs[0]["url"]
        raise HiggsfieldError("Higgsfield reported completed but returned no output URL.")

    def upload(self, path: Path) -> str:
        ctype = UPLOAD_TYPES.get(path.suffix.lower())
        if not ctype:
            raise HiggsfieldError("Use a JPG, PNG or WEBP image.")
        r = _request("POST", _url("files/generate-upload-url"), {"content_type": ctype})
        _request("PUT", r["upload_url"], headers={"Content-Type": ctype, **(r.get("upload_headers") or {})},
                 auth=False, data=path.read_bytes(), timeout=300)
        return r["public_url"]


def download(url: str, dest: Path, limit_mb: int = 1024) -> Path:
    if not (url.startswith("https://") or url.startswith(config.HIGGSFIELD_API_BASE.rstrip("/") + "/")):
        raise HiggsfieldError("Refusing a non-HTTPS output URL.")
    with urllib.request.urlopen(url, timeout=300) as r, dest.open("wb") as f:
        total = 0
        while chunk := r.read(1 << 20):
            total += len(chunk)
            if total > limit_mb << 20:
                raise HiggsfieldError("Output file is unexpectedly large; download stopped.")
            f.write(chunk)
    return dest
