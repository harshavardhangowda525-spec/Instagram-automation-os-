"""Script Studio, Planner, review queue, Settings, budget and the Higgsfield flow, against a fake
Claude CLI and a fake Higgsfield server (no real money or plan usage)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

FAKE_CLAUDE = r'''#!PY
import json, sys
prompt = sys.stdin.read()
if "--version" in sys.argv:
    print("9.9.9 (fake)"); sys.exit(0)
if "ig-plan" in prompt:
    import re
    days = re.findall(r"\d{4}-\d{2}-\d{2}", prompt)
    body = {"items": [{"day": days[0], "slot": "19:00", "format": "reel", "idea": "Why clinics lose bookings",
                       "angle": "Show the booking page drop-off"},
                      {"day": days[1], "slot": "19:00", "format": "carousel", "idea": "5 checks for your site",
                       "angle": "Save-worthy checklist"}], "engagement": ["@someone"], "assumptions": ["Clinic niche"]}
else:
    body = {"title": "Booking page leak", "hooks": ["Your website is losing patients at one button.",
            "Nobody checks this page and it costs clinics every week."],
            "sections": [{"heading": "HOOK", "body": "Your website is losing patients at one button."},
                         {"heading": "PROOF", "body": "We leverage a game-changer fix — [NEEDS SOURCE: drop-off rate]."},
                         {"heading": "CTA", "body": "Comment WEB and I will send the checklist."}],
            "caption": "Your booking page is the leak.\n\nComment WEB for the checklist.",
            "hashtags": ["#clinic", "#websitedesign", "#smallbusiness"], "assumptions": ["Dental clinics"],
            "needs_source": ["drop-off rate"]}
print(json.dumps({"type": "result", "is_error": False, "result": "```json\n" + json.dumps(body) + "\n```",
                  "total_cost_usd": 0.012, "duration_ms": 5}))
'''


class FakeHF(BaseHTTPRequestHandler):
    polls: dict = {}
    video = b""
    calls: list = []

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        base = f"http://127.0.0.1:{self.server.server_port}"
        FakeHF.calls.append((self.path, self.headers.get("Authorization"), body))
        if self.headers.get("Authorization") != "Key kid12345:sec67890xyz":
            return self._json({"detail": "bad key"}, 401)
        if self.path.startswith("/estimate/"):
            return self._json({"usd": "0.05"})
        if self.path == "/files/generate-upload-url":
            return self._json({"upload_url": base + "/upload/1", "public_url": base + "/pub/1.jpg", "upload_headers": {}})
        rid = "img1" if "soul" in self.path else "vid1"
        return self._json({"status": "queued", "request_id": rid, "status_url": f"{base}/requests/{rid}/status"})

    def do_PUT(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        if self.path.startswith("/requests/"):
            rid = self.path.split("/")[2]
            FakeHF.polls[rid] = FakeHF.polls.get(rid, 0) + 1
            if FakeHF.polls[rid] < 2:
                return self._json({"status": "in_progress"})
            if rid == "img1":
                return self._json({"status": "completed", "images": [{"url": base + "/out/img.png"}]})
            return self._json({"status": "completed", "video": {"url": base + "/out/vid.mp4"}})
        data = FakeHF.video if self.path.endswith(".mp4") else b"\x89PNG" + b"0" * 4000
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("studio")
    fake = d / "claude"
    fake.write_text(FAKE_CLAUDE.replace("#!PY", "#!" + sys.executable))
    fake.chmod(0o755)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeHF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if shutil.which("ffmpeg"):
        vid = d / "v.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x568:d=3", "-pix_fmt", "yuv420p",
                        str(vid)], check=True)
        FakeHF.video = vid.read_bytes()
    os.environ.update({"ICOS_DATA_DIR": str(d / "data"), "ICOS_EXPORT_DIR": str(d / "exports"),
                       "ICOS_CLAUDE_BIN": str(fake), "HIGGSFIELD_API_BASE": f"http://127.0.0.1:{srv.server_port}",
                       "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
                       "HIGGSFIELD_API_KEY": "", "HF_API_KEY_ID": "", "HF_API_KEY_SECRET": ""})
    import importlib

    from backend.app import config
    importlib.reload(config)
    config.ROOT = d  # Settings writes .env here, not into the repo
    from backend.app import aivideo, main
    importlib.reload(main)
    aivideo.POLL_S = 0.1
    from fastapi.testclient import TestClient
    with TestClient(main.app, base_url="http://127.0.0.1:8420") as c:
        yield c, d
    srv.shutdown()


def wait_done(c, pid, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        p = c.get(f"/api/projects/{pid}").json()
        if p["status"] in ("done", "failed", "cancelled"):
            return p
        time.sleep(0.2)
    raise AssertionError(f"timeout: {p}")


def test_claude_status(env):
    c, _ = env
    st = c.get("/api/claude").json()
    assert st["available"] and "fake" in st["version"]


def test_script_studio_end_to_end(env):
    c, _ = env
    r = c.post("/api/scripts", json={"brand": "infinity-web-apps", "format": "reel",
                                     "brief": "Clinics lose bookings at the booking page"})
    assert r.status_code == 201, r.text
    p = wait_done(c, r.json()["id"])
    assert p["status"] == "done", p["job"]
    res = p["result"]
    assert res["review"] == "pending" and res["published"] is False
    assert res["hooks"] and res["hooks"][0]["score"] >= res["hooks"][-1]["score"]
    body = " ".join(s["body"] for s in res["draft"]["sections"])
    assert "—" not in body and "leverage" not in body  # humanized by ig-human
    assert "NEEDS SOURCE" in body  # honesty marker kept
    assert res["beats"]["beats"] and res["lint"]["checks"]
    kinds = [json.loads(line[5:])["kind"] for line in
             c.get(f"/api/jobs/{p['job']['id']}/events").text.splitlines() if line.startswith("data:") and "kind" in line]
    for k in ("drafted", "hooks_scored", "beats", "humanized", "caption_lint", "exported", "job_done"):
        assert k in kinds
    q = c.get("/api/review").json()
    assert any(x["id"] == p["id"] and x["review"] == "pending" for x in q)
    assert c.post(f"/api/review/{p['id']}", json={"decision": "approved"}).json()["review"] == "approved"
    costs = c.get("/api/costs").json()
    assert costs["spent_inr"] == 0 and any(e["provider"] == "claude-local" and not e["counted"] for e in costs["entries"])


def test_planner_and_automation(env):
    c, _ = env
    r = c.post("/api/plans", json={"brand": "orbit-ai", "brief": "Launching early access", "start": "2027-01-04"})
    assert wait_done(c, r.json()["id"])["status"] == "done"
    items = c.get("/api/plan?start=2027-01-04&days=7").json()["items"]
    assert [i["day"] for i in items] == ["2027-01-04", "2027-01-10"]
    from backend.app import planner
    made = planner.run_daily("2027-01-04")
    assert len(made) == 1
    p = wait_done(c, made[0])
    assert p["status"] == "done"
    items = c.get("/api/plan?start=2027-01-04&days=7").json()["items"]
    assert items[0]["status"] == "review" and items[1]["status"] == "idea"
    assert c.post(f"/api/plan/items/{items[0]['id']}/draft").status_code == 409


def test_settings_keys_are_never_returned(env):
    c, d = env
    r = c.post("/api/settings", json={"higgsfield_key_id": "bad key"})
    assert r.status_code == 400
    r = c.post("/api/settings", json={"higgsfield_key_id": "kid12345", "higgsfield_key_secret": "sec67890xyz",
                                      "monthly_budget_inr": 1000})
    assert r.status_code == 200 and r.json()["higgsfield_key"] == "set"
    assert "sec67890xyz" not in r.text and "sec67890xyz" in (d / ".env").read_text()


def test_ai_video_quote_approve_budget(env):
    c, d = env
    assert c.post("/api/video/quote", data={"mode": "animate", "prompt": "x"}).status_code == 400  # no image
    img = d / "face.png"
    img.write_bytes(b"\x89PNG" + b"0" * 100)
    with img.open("rb") as f:  # a real person requires named consent
        r = c.post("/api/video/quote", data={"mode": "animate", "prompt": "smile", "person_in_image": "true"},
                   files={"image": ("face.png", f, "image/png")})
    assert r.status_code == 400 and "consent" in r.text
    q = c.post("/api/video/quote", data={"mode": "ugc", "brand": "orbit-ai", "image_prompt": "founder at desk",
                                         "motion_prompt": "slow push in", "duration": "6"}).json()
    est = q["estimate"]
    assert est["total_usd"] == 0.1 and est["total_inr"] == 8.8 and not est["unknown"]
    c.post("/api/settings", json={"monthly_budget_inr": 5})
    assert c.post(f"/api/video/{q['id']}/approve", json={}).status_code == 402  # over budget: blocked
    c.post("/api/settings", json={"monthly_budget_inr": 1000})
    assert c.get(f"/api/projects/{q['id']}").json()["status"] == "awaiting_approval"
    assert c.post(f"/api/video/{q['id']}/approve", json={}).status_code == 200
    if not FakeHF.video:
        pytest.skip("ffmpeg needed for the video stage")
    p = wait_done(c, q["id"])
    assert p["status"] == "done", p["job"]
    res = p["result"]
    assert set(res["outputs"]) == {"soul-image", "hailuo-i2v"} and res["published"] is False
    meta = json.loads((__import__("pathlib").Path(res["export_dir"]) / "metadata.json").read_text())
    assert meta["ai_generated"] is True and "AI-generated" in meta["ai_disclosure"]
    i2v = next(b for path, _, b in FakeHF.calls if path.endswith("image-to-video") and not path.startswith("/estimate"))
    assert i2v["image_url"].endswith("/out/img.png") and i2v["duration"] == 6
    assert c.get("/api/costs").json()["spent_inr"] == 8.8
    assert c.post(f"/api/projects/{q['id']}/retry").status_code == 409  # paid requests never auto re-run
