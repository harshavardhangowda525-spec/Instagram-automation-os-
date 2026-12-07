"""API tests, including a full Founder Edit render when espeak-ng + ffmpeg are available."""
import json
import os

import pytest


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    d = tmp_path_factory.mktemp("icos")
    os.environ["ICOS_DATA_DIR"] = str(d / "data")
    os.environ["ICOS_EXPORT_DIR"] = str(d / "exports")
    os.environ["ICOS_WHISPER_MODEL"] = os.environ.get("ICOS_TEST_WHISPER_MODEL", "tiny.en")
    import importlib

    from backend.app import config
    importlib.reload(config)
    from backend.app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    with TestClient(main.app, base_url="http://127.0.0.1:8420") as c:
        yield c


def test_health_and_brands(client):
    h = client.get("/api/health").json()
    assert h["ok"] and h["host"] == "127.0.0.1"
    slugs = [b["slug"] for b in client.get("/api/brands").json()]
    assert slugs == ["infinity-web-apps", "orbit-ai"]


def test_higgsfield_needs_key(client):
    hg = next(p for p in client.get("/api/providers").json() if p["key"] == "higgsfield")
    assert hg["available"] is False and hg["key_state"] == "missing"


def test_blocks_foreign_host_and_cross_site(client):
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 403
    r = client.post("/api/worker/pause", headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_rejects_bad_uploads(client):
    r = client.post("/api/projects", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400
    r = client.post("/api/projects", files={"file": ("fake.mp4", b"not a video", "video/mp4")})
    assert r.status_code == 400 and "Could not read" in r.json()["detail"]


def test_file_route_blocks_traversal(client):
    assert client.get("/files/..%2F..%2Fetc/passwd").status_code == 404
    assert client.get("/files/abcdefabcdef/..%2Fsecret").status_code == 404
    assert client.get("/files/abcdefabcdef/final.mp4").status_code == 404


def test_skill_endpoint(client):
    r = client.post("/api/skills/hookscore", json={"text": "Nobody tells you your first 30 reels flop."})
    assert r.status_code == 200 and r.json()[0]["score"] > 0
    assert client.post("/api/skills/nope", json={"text": "x"}).status_code == 404


@pytest.mark.skipif(os.environ.get("ICOS_SKIP_RENDER") == "1", reason="render test disabled")
def test_founder_edit_end_to_end(client, tmp_path):
    from backend.tests import make_fixture
    if not make_fixture.have_tools():
        pytest.skip("espeak-ng and ffmpeg are needed to build the test clip")
    clip = make_fixture.build(tmp_path / "founder.mp4")
    with clip.open("rb") as f:
        r = client.post("/api/projects", files={"file": ("founder.mp4", f, "video/mp4")},
                        data={"brand": "orbit-ai", "title": "Test edit"})
    assert r.status_code == 201, r.text
    p = r.json()
    with clip.open("rb") as f:  # same file + settings while queued/running -> duplicate, not a 2nd job
        dup = client.post("/api/projects", files={"file": ("founder.mp4", f, "video/mp4")},
                          data={"brand": "orbit-ai", "title": "Test edit"}).json()
    assert dup.get("duplicate") and dup["id"] == p["id"]

    kinds = []
    with client.stream("GET", f"/api/jobs/{p['job']['id']}/events") as s:
        for line in s.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:])
                if "kind" in ev:
                    kinds.append(ev["kind"])
                    if ev["kind"] == "qa":
                        qa = ev["data"]
                    if ev["kind"] == "exported":
                        exported = ev["data"]
    for k in ["probed", "transcribed", "cuts", "hook", "timeline", "render_progress", "rendered", "qa", "exported", "job_done"]:
        assert k in kinds, f"missing {k}: {kinds}"
    assert qa["passed"], qa
    files = set(exported["files"])
    assert {"final.mp4", "captions.srt", "caption.txt", "thumbnail.jpg", "timeline.json", "metadata.json"} <= files
    assert "/orbit-ai/" in exported["dir"].replace("\\", "/")
    meta = json.loads((__import__("pathlib").Path(exported["dir"]) / "metadata.json").read_text())
    assert meta["published"] is False and "No AI-generated" in meta["ai_disclosure"]
    assert meta["edit"]["fillers_removed"] >= 1 and meta["edit"]["seconds_saved"] > 2
    proj = client.get(f"/api/projects/{p['id']}").json()
    assert proj["status"] == "done"
    assert client.get(f"/files/{p['id']}/final.mp4").status_code == 200
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200
