"""Review alerts: tweaks from words, reading a phone answer, quiet hours, the review API, and the full
call loop against a fake Sarvam server (no real calls)."""
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.app import review, sarvam


def test_tweaks_from_words():
    d, labels = review.tweaks_from("make the captions bigger and remove the sound effects", [])
    assert d == {"caption_scale": 1.18, "sfx": False}
    assert labels == ["Bigger captions", "No sound effects"]
    d, _ = review.tweaks_from("too busy, less motion please. no zooms", ["no_end_card"])
    assert d["motion_level"] == "low" and d["punch_in"] is False and d["end_card"] is False
    d, labels = review.tweaks_from('change the hook to "Your clinic is losing patients"', [])
    assert d == {"hook_text": "Your clinic is losing patients"}
    assert review.tweaks_from("I just don't love the vibe", [])[0] == {}


@pytest.mark.parametrize("said,vars_,want", [
    ("Yes approve it, looks good", {}, "approve"),
    ("Reject it, don't post this one", {}, "reject"),
    ("Don't approve it", {}, "reject"),
    ("Approve it but make the captions bigger", {}, "changes"),
    ("I'm busy, call me in 20 minutes", {}, "later"),
    ("I'll check it on my computer", {}, "desk"),
    ("hmm what", {}, "unclear"),
    ("", {"decision": "approved"}, "approve"),
    ("", {"decision": "changes", "changes": "less zoom"}, "changes"),
])
def test_classify(said, vars_, want):
    assert sarvam.classify(said, vars_)["decision"] == want


def test_classify_minutes():
    assert sarvam.classify("call me back in 45 minutes")["minutes"] == 45
    assert sarvam.classify("call me later")["minutes"] == 30


def test_read_report_shapes():
    rep = sarvam.read_report({"interaction_transcript": [{"role": "agent", "text": "Approve?"},
                                                         {"role": "user", "text": "Approve it"}],
                              "webhook_config": {"metadata": {"call_id": "abc"}}})
    assert rep["said"].strip() == "Approve it" and rep["call_id"] == "abc" and rep["connected"]
    assert not sarvam.read_report({"interaction_transcript": None})["connected"]
    rep = sarvam.read_report({"data": {"final_agent_variables": {"decision": "reject"}}})
    assert rep["vars"]["decision"] == "reject" and rep["connected"]


def test_quiet_hours(monkeypatch):
    monkeypatch.setenv("ICOS_QUIET_HOURS", "23:00-08:00")
    local = datetime.now().astimezone()
    night = local.replace(hour=23, minute=30, second=0, microsecond=0)
    end = review.quiet_until(night)
    assert end and end.astimezone().hour == 8 and end > night
    assert review.quiet_until(local.replace(hour=14, minute=0)) is None
    assert review.quiet_until(local.replace(hour=3, minute=0)).astimezone().hour == 8
    monkeypatch.setenv("ICOS_QUIET_HOURS", "off")
    assert review.quiet_until(night) is None


# ------------------------------------------------------------------ end to end
class FakeSarvam(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeSarvam.calls.append({"path": self.path, "key": self.headers.get("X-API-Key"), "body": body})
        out = json.dumps({"attempt_id": f"att-{len(FakeSarvam.calls)}"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture()
def world(tmp_path, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeSarvam)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeSarvam.calls = []
    from backend.app import config, db, notify
    monkeypatch.setattr(config, "ROOT", tmp_path)  # .env writes go here, not into the repo
    monkeypatch.setattr(config, "EXPORT_DIR", tmp_path / "exports")
    env = {"ICOS_POPUP": "0", "SARVAM_API_BASE": f"http://127.0.0.1:{srv.server_port}/api",
           "SARVAM_API_KEY": "test-key-123456", "SARVAM_ORG_ID": "org1", "SARVAM_WORKSPACE_ID": "wks1",
           "SARVAM_APP_ID": "app1", "SARVAM_APP_VERSION": "10", "SARVAM_CONNECTION_ID": "conn1",
           "SARVAM_AGENT_PHONE_NUMBER": "+918000000000", "ICOS_MY_PHONE": "+919000000001",
           "ICOS_PUBLIC_WEBHOOK_URL": "https://hooks.example.test", "ICOS_QUIET_HOURS": "off",
           "ICOS_CALL_AFTER_MIN": "10", "SARVAM_WEBHOOK_SECRET": "whsec-test-123456",
           "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(notify.hooks, "start_server", lambda: None)
    db.init(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    from backend.app.db import Brand, Project
    out = tmp_path / "exports" / "b" / "p1"
    out.mkdir(parents=True)
    (out / "final.mp4").write_bytes(b"\x00" * 64)
    (out / "metadata.json").write_text(json.dumps({"hook": {"hook": "Your clinic is losing patients."},
                                                   "quality": {"checks": [{"name": "a", "status": "pass"}]},
                                                   "edit": {"seconds_saved": 7}}))
    with db.SessionLocal() as s:
        b = s.query(Brand).first() or Brand(slug="b", name="Brand")
        s.add(b)
        s.flush()
        p = Project(brand_id=b.id, title="Why clinics lose patients", kind="founder_edit", status="done",
                    settings={"founder_name": "Harsha"},
                    result={"export_dir": str(out), "duration": 25.0, "qa_passed": True})
        s.add(p)
        s.commit()
        pid = p.id
    yield pid
    srv.shutdown()


def _rv(pid):
    from backend.app import db
    from backend.app.db import Project
    with db.SessionLocal() as s:
        return (s.get(Project, pid).result or {}).get("review")


def test_desktop_review_api(world):
    from fastapi.testclient import TestClient

    from backend.app import main
    pid = world
    review.on_export(pid)
    c = TestClient(main.app, base_url="http://127.0.0.1:8420")
    st = c.get(f"/api/projects/{pid}/review").json()
    assert st["review"]["status"] == "pending" and st["hook"] == "Your clinic is losing patients."
    assert st["calling"]["ready"] and st["calling"]["phone"].endswith("001")
    assert c.get(f"/review/{pid}").status_code == 200
    assert c.get(f"/api/projects/{pid}/video").status_code == 200
    r = c.post(f"/api/projects/{pid}/review", json={"decision": "changes", "chips": ["bigger_captions"], "text": "no end card"})
    assert r.status_code == 200 and r.json()["status"] == "rework"
    from backend.app import db
    from backend.app.db import Project
    with db.SessionLocal() as s:
        p = s.get(Project, pid)
        assert p.settings["caption_scale"] == 1.18 and p.settings["end_card"] is False
        assert p.status == "queued" and p.jobs[-1].type == "founder_edit"
    assert c.post(f"/api/projects/{pid}/review", json={"decision": "nope"}).status_code == 400
    # a note with nothing Infinity can change is kept, not re-edited
    review.on_export(pid)
    with db.SessionLocal() as s:
        s.get(Project, pid).status = "done"
        for j in s.get(Project, pid).jobs:
            j.status = "done"
        s.commit()
    assert review.decide(pid, "changes", text="feels a bit flat")["status"] == "changes"
    assert c.post(f"/api/projects/{pid}/review", json={"decision": "approve"}).json()["status"] == "approved"


def test_alerts_settings_never_return_secrets(world):
    from fastapi.testclient import TestClient

    from backend.app import main
    c = TestClient(main.app, base_url="http://127.0.0.1:8420")
    a = c.get("/api/alerts").json()
    assert a["api_key"] == "set" and "test-key" not in json.dumps(a) and "whsec" not in json.dumps(a)
    assert c.post("/api/alerts", json={"my_phone": "98765"}).status_code == 400
    assert c.post("/api/alerts", json={"quiet_hours": "late"}).status_code == 400
    r = c.post("/api/alerts", json={"my_phone": "+91 98765 43210", "call_after_min": 5, "quiet_hours": "22:30-07:00"})
    assert r.status_code == 200 and os.environ["ICOS_MY_PHONE"] == "+919876543210"
    assert r.json()["call_after_min"] == 5 and r.json()["quiet_hours"] == "22:30-07:00"


def test_phone_call_loop(world):
    from fastapi.testclient import TestClient

    from backend.app.webhook import hook_app
    pid = world
    review.on_export(pid)
    assert review.tick() == []                       # not due yet
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    assert review.tick(later) == [pid]               # 10 minutes passed: call placed
    assert len(FakeSarvam.calls) == 1
    call = FakeSarvam.calls[0]
    assert call["path"] == "/api/outbounds/v1/orgs/org1/workspaces/wks1/outbounds"
    assert call["key"] == "test-key-123456"
    cfg = call["body"]
    assert cfg["app_config"]["app_id"] == "app1" and cfg["app_config"]["app_version"] == 10
    assert cfg["user_config"]["user_phone_number"] == "+919000000001"
    assert cfg["app_config"]["agent_variables"]["video_title"] == "Why clinics lose patients"
    assert cfg["app_config"]["agent_variables"]["owner_name"] == "Harsha"
    url = cfg["webhook_config"]["url"]
    assert url.startswith("https://hooks.example.test/sarvam/webhook?call=")
    assert _rv(pid)["status"] == "calling"

    h = TestClient(hook_app)
    path = url.replace("https://hooks.example.test", "")
    bad = path.rsplit("token=", 1)[0] + "token=" + "0" * 40
    assert h.post(bad, json={}).status_code == 404   # wrong token: nothing changes
    # unanswered call: retried 10 minutes later
    assert h.post(path, json={"interaction_transcript": None}).json()["applied"] == "missed"
    rv = _rv(pid)
    assert rv["status"] == "pending" and rv["calls"][0]["outcome"] == "missed"
    assert review.tick(datetime.now(timezone.utc) + timedelta(minutes=11)) == [pid]
    url2 = FakeSarvam.calls[1]["body"]["webhook_config"]["url"].replace("https://hooks.example.test", "")
    r = h.post(url2, json={"interaction_transcript": [{"role": "assistant", "text": "Approve or reject?"},
                                                      {"role": "user", "text": "Call me back in 15 minutes"}]})
    assert r.json()["applied"] == "later"
    due = datetime.fromisoformat(_rv(pid)["next_call_at"])
    assert timedelta(minutes=14) < due - datetime.now(timezone.utc) < timedelta(minutes=16)
    review.tick(due + timedelta(seconds=1))
    url3 = FakeSarvam.calls[2]["body"]["webhook_config"]["url"].replace("https://hooks.example.test", "")
    r = h.post(url3, json={"final_agent_variables": {"decision": "approve"}})
    assert r.json()["applied"] == "approve"
    rv = _rv(pid)
    assert rv["status"] == "approved" and rv["via"] == "phone" and rv["next_call_at"] is None
    assert review.tick(datetime.now(timezone.utc) + timedelta(hours=2)) == []   # decided: no more calls


def test_no_calls_in_quiet_hours(world, monkeypatch):
    pid = world
    review.on_export(pid)
    monkeypatch.setenv("ICOS_QUIET_HOURS", "00:00-23:59")
    review.tick(datetime.now(timezone.utc) + timedelta(minutes=11))
    assert FakeSarvam.calls == [] and _rv(pid)["status"] == "pending"


def test_desktop_answer_beats_late_phone_report(world):
    from fastapi.testclient import TestClient

    from backend.app.webhook import hook_app
    pid = world
    review.on_export(pid)
    review.tick(datetime.now(timezone.utc) + timedelta(minutes=11))
    review.decide(pid, "reject", text="Bad take")
    url = FakeSarvam.calls[0]["body"]["webhook_config"]["url"].replace("https://hooks.example.test", "")
    r = TestClient(hook_app).post(url, json={"final_agent_variables": {"decision": "approve"}})
    assert "ignored" in r.json()["applied"] and _rv(pid)["status"] == "rejected"


PASTED = """Sarvam API key: sk_test_abc123def456
Agent phone number - +91 80000 00000
Assistant agent ID = agt_9f8e7d
Agent version: 10
Connection ID: conn_42
SARVAM_ORG_ID=SARVAM_ORG_ID
Webhook secret: whsec_zzz999yyy
"""


def test_paste_block_any_names():
    got, _ = sarvam.parse_block(PASTED)
    assert got["SARVAM_API_KEY"] == "sk_test_abc123def456"
    assert got["SARVAM_APP_ID"] == "agt_9f8e7d" and got["SARVAM_APP_VERSION"] == "10"
    assert got["SARVAM_CONNECTION_ID"] == "conn_42" and got["SARVAM_WEBHOOK_SECRET"] == "whsec_zzz999yyy"
    assert "SARVAM_ORG_ID" not in got   # a placeholder, not a value


def test_env_reads_other_names(monkeypatch):
    for k in ("SARVAM_APP_ID", "APP_ID", "SARVAM_ASSISTANT_AGENT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SARVAM_ASSISTANT_AGENT_ID", "agt_1")
    assert sarvam.env("SARVAM_APP_ID") == "agt_1"
    monkeypatch.setenv("SARVAM_ORG_ID", "SARVAM_ORG_ID")
    assert sarvam.env("SARVAM_ORG_ID") == ""


def test_paste_in_settings(world, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import main
    for k in ("SARVAM_API_KEY", "SARVAM_APP_ID", "SARVAM_ORG_ID", "SARVAM_WORKSPACE_ID"):
        monkeypatch.setenv(k, "")
    c = TestClient(main.app, base_url="http://127.0.0.1:8420")
    r = c.post("/api/alerts", json={"paste": PASTED + "Workspace ID: wks_7\nMy phone: +91 90000 00001\n",
                                    "ids": {"SARVAM_ORG_ID": "org_5"}})
    assert r.status_code == 200, r.text
    a = r.json()
    assert "API key" in a["filled"] and a["ids"]["SARVAM_APP_ID"] == "agt_9f8e7d"
    assert a["ids"]["SARVAM_ORG_ID"] == "org_5" and a["ids"]["SARVAM_WORKSPACE_ID"] == "wks_7"
    assert a["ready"] and "sk_test" not in r.text and "whsec" not in r.text
    assert c.post("/api/alerts", json={"paste": "hello there"}).status_code == 400


def test_dotenv_with_pasted_block(tmp_path, monkeypatch):
    from backend.app import config
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("ICOS_PORT=8420\n" + PASTED + "Org ID: org_77\nWorkspace ID: wks_88\n", encoding="utf-8")
    for k in ("SARVAM_API_KEY", "SARVAM_APP_ID", "SARVAM_ORG_ID", "SARVAM_WORKSPACE_ID", "SARVAM_ASSISTANT_AGENT_ID",
              "APP_ID", "API_KEY", "ORG_ID", "WORKSPACE_ID"):
        monkeypatch.setenv(k, "")   # restored after the test, even though the loader writes os.environ
    sarvam.load_pasted_dotenv()
    assert sarvam.env("SARVAM_API_KEY") == "sk_test_abc123def456"
    assert sarvam.env("SARVAM_APP_ID") == "agt_9f8e7d"
    assert sarvam.env("SARVAM_ORG_ID") == "org_77" and sarvam.env("SARVAM_WORKSPACE_ID") == "wks_88"


def test_old_saved_header_still_sends_x_api_key(world, monkeypatch):
    monkeypatch.setenv("SARVAM_AUTH_HEADER", "api-subscription-key")   # what older Settings saved
    pid = world
    review.on_export(pid)
    review.tick(datetime.now(timezone.utc) + timedelta(minutes=11))
    assert FakeSarvam.calls[0]["key"] == "test-key-123456"


def test_voice_key_wins_and_hint_hides_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "sk_models_key_123456")
    monkeypatch.setenv("SARVAM_VOICE_API_KEY", "wk_voice_key_abcdef")
    assert sarvam.env("SARVAM_API_KEY") == "wk_voice_key_abcdef"
    h = sarvam.key_hint()
    assert h["from"] == "SARVAM_VOICE_API_KEY" and h["shows"] == "wk_v…ef" and "voice_key" not in json.dumps(h)
    got, _ = sarvam.parse_block("Voice agents API key: wk_1234567890")
    assert got["SARVAM_API_KEY"] == "wk_1234567890"


def test_pages_and_scripts_are_never_stale(world):
    from fastapi.testclient import TestClient

    from backend.app import main
    c = TestClient(main.app, base_url="http://127.0.0.1:8420")
    for path in ("/", "/static/studio.js", "/static/modules.js", f"/review/{world}"):
        assert c.get(path).headers.get("cache-control") == "no-cache", path


def test_problem_report_and_readable_errors(world, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import main, media
    c = TestClient(main.app, base_url="http://127.0.0.1:8420", raise_server_exceptions=False)
    c.post("/api/client-error", json={"message": "x is undefined", "where": "studio.js:450"})
    r = c.get("/api/diagnostics")
    assert r.status_code == 200 and "ffprobe" in r.text and "x is undefined" in r.text
    assert "test-key-123456" not in r.text

    def boom(path):
        raise KeyError("rotation")
    monkeypatch.setattr(media, "probe", boom)
    r = c.post("/api/projects", files={"file": ("a.mp4", b"\x00" * 10, "video/mp4")}, data={"brand": "infinity-web-apps"})
    assert r.status_code in (400, 500)
    assert "KeyError" in r.json()["detail"] or "brand" in r.json()["detail"]


def test_paste_all_on_one_line():
    one = ("sarvam api key: sk_samvaad_aaaa1111_BBBBccccDDDDeeee, SARVAM_AGENT_PHONE_NUMBER: +918000000000, "
           "SARVAM_ASSISTANT_AGENT_ID:Jarvis-Assi-1234-abcd, SARVAM_ASSISTANT_AGENT_VERSION:10, "
           "SARVAM_CONNECTION_ID:f0e9-b2-6d1d-29d5, SARVAM_ORG_ID:SARVAM_ORG_ID, "
           "SARVAM_WEBHOOK_SECRET: 0123456789abcdef0123456789abcdef, SARVAM_WORKSPACE_ID: 01a1d5b7-aaaa-bbbb-cccc-dddddddddddd")
    got, _ = sarvam.parse_block(one)
    assert got["SARVAM_API_KEY"] == "sk_samvaad_aaaa1111_BBBBccccDDDDeeee"
    assert got["SARVAM_APP_ID"] == "Jarvis-Assi-1234-abcd" and got["SARVAM_APP_VERSION"] == "10"
    assert got["SARVAM_CONNECTION_ID"] == "f0e9-b2-6d1d-29d5"
    assert got["SARVAM_WEBHOOK_SECRET"] == "0123456789abcdef0123456789abcdef"
    assert got["SARVAM_WORKSPACE_ID"] == "01a1d5b7-aaaa-bbbb-cccc-dddddddddddd"
    assert got["SARVAM_AGENT_PHONE_NUMBER"] == "+918000000000" and "SARVAM_ORG_ID" not in got
