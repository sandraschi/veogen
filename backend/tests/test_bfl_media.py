"""bfl_media end to end: the real httpx client against a local stub of the BFL API."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.services import bfl_media as bm

MP4 = b"\x00\x00\x00\x18ftypmp42-stub-bfl"


class Stub:
    """Answers like api.bfl.ai for the calls bfl_media makes."""

    def __init__(self):
        self.submits: list[dict] = []
        self.polls = 0
        self.pending_polls = 1
        self.final_status = "Ready"
        self.submit_status = 200
        self.download_errors = 0
        self.headers_seen: list[str] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                stub.submits.append(json.loads(raw))
                stub.headers_seen.append(self.headers.get("x-key", ""))
                if self.path != "/v1/flux-3.1-video":
                    return self._json(404, {"detail": "not found"})
                if stub.submit_status != 200:
                    return self._json(stub.submit_status, {"detail": "Request Moderated"})
                return self._json(200, {"id": "task-1", "polling_url": f"{stub.url}/poll/task-1"})

            def do_GET(self):
                if self.path.startswith("/poll/"):
                    stub.polls += 1
                    if stub.polls <= stub.pending_polls:
                        return self._json(200, {"id": "task-1", "status": "Pending"})
                    if stub.final_status == "Ready":
                        return self._json(
                            200,
                            {"id": "task-1", "status": "Ready", "result": {"sample": f"{stub.url}/files/clip.mp4"}},
                        )
                    return self._json(200, {"id": "task-1", "status": stub.final_status})
                if self.path == "/files/clip.mp4":
                    if stub.download_errors:
                        stub.download_errors -= 1
                        self.send_response(503)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return None
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(MP4)))
                    self.end_headers()
                    self.wfile.write(MP4)
                    return None
                return self._json(404, {"detail": "not found"})

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stub(tmp_path, monkeypatch):
    s = Stub()
    monkeypatch.setenv("BFL_API_KEY", "stub-key")
    monkeypatch.setattr(bm.settings, "BFL_API_URL", s.url + "/v1")
    monkeypatch.setattr(bm.settings, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(bm, "POLL_SECONDS", 0)
    try:
        yield s
    finally:
        s.close()


def test_generate_video_saves_clip_and_job(stub):
    result = asyncio.run(bm.generate_video("a fox on a pier", duration=6, style="anime", references=["https://x/fox.png"]))
    assert result["status"] == "success", result
    assert result["api_used"] == "flux-3.1-video"
    assert result["resolution"] == "hd"
    assert result["mode"] == "quality"
    assert result["duration"] == 6
    assert result["estimated_usd"] == 0.78  # 6 s * $0.13/s hd reference-to-video, list price
    assert result["video_url"] == f"/api/v1/video/download/{result['job_id']}?inline=true"
    assert open(result["file_path"], "rb").read() == MP4
    assert stub.headers_seen[0] == "stub-key"

    sent = stub.submits[0]
    assert sent["prompt"] == "a fox on a pier\nStyle: anime."
    assert sent["mode"] == "quality" and sent["resolution"] == "hd" and sent["duration"] == 6
    assert sent["references"] == [{"type": "image", "url": "https://x/fox.png"}]

    # The job record lives in the shared store the Jobs page reads.
    from app.services import google_media as gm

    jobs = gm.list_video_jobs()
    assert [j["job_id"] for j in jobs] == [result["job_id"]]
    assert jobs[0]["status"] == "completed"


def test_reference_type_by_extension(stub):
    asyncio.run(
        bm.generate_video(
            "mix",
            references=["https://x/a.png", "https://x/b.mp4", "https://x/c.mp3", "https://x/d.mp4?t=5"],
        )
    )
    sent = stub.submits[0]["references"]
    assert [r["type"] for r in sent] == ["image", "video", "audio", "video"]


def test_duration_is_clamped_to_5_20(stub):
    asyncio.run(bm.generate_video("short", duration=1, resolution="fhd", mode="fast"))
    asyncio.run(bm.generate_video("long", duration=99, resolution="uhd", mode="quality"))
    assert stub.submits[0]["duration"] == 5
    assert stub.submits[0]["resolution"] == "fhd" and stub.submits[0]["mode"] == "fast"
    assert stub.submits[1]["duration"] == 20
    assert stub.submits[1]["resolution"] == "uhd"


def test_start_frame_and_references_are_exclusive(stub):
    result = asyncio.run(bm.generate_video("x", references=["https://x/a.png"], start_frame="https://x/s.png"))
    assert result["status"] == "error"
    assert "start_frame" in result["message"]
    assert stub.submits == []


def test_validation_errors_do_not_call_the_api(stub):
    assert asyncio.run(bm.generate_video("x", resolution="720p"))["status"] == "error"
    assert asyncio.run(bm.generate_video("x", aspect_ratio="5:4"))["status"] == "error"
    assert asyncio.run(bm.generate_video("x", mode="draft"))["status"] == "error"
    assert asyncio.run(bm.generate_video("   "))["status"] == "error"
    too_many = [f"https://x/{i}.png" for i in range(9)]
    assert asyncio.run(bm.generate_video("x", references=too_many))["status"] == "error"
    assert stub.submits == []


def test_start_frame_only_body(stub):
    asyncio.run(bm.generate_video("x", start_frame="https://x/open.png"))
    sent = stub.submits[0]
    assert sent["start_frame"] == "https://x/open.png"
    assert "references" not in sent


def test_moderated_task_is_a_clear_error(stub):
    stub.final_status = "Content Moderated"
    result = asyncio.run(bm.generate_video("x"))
    assert result["status"] == "error"
    assert "Content Moderated" in result["message"]
    # the failed job is still recorded so the Jobs page shows why
    from app.services import google_media as gm

    job = gm.load_video_job(result["job_id"])
    assert job["status"] == "failed"


def test_submit_refusal_is_reported(stub):
    stub.submit_status = 422
    result = asyncio.run(bm.generate_video("x"))
    assert result["status"] == "error"
    assert "422" in result["message"] and "Request Moderated" in result["message"]


def test_download_is_retried(stub):
    stub.download_errors = 2
    result = asyncio.run(bm.generate_video("x"))
    assert result["status"] == "success"
    assert open(result["file_path"], "rb").read() == MP4


def test_missing_key_is_a_clear_error(stub, monkeypatch):
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    monkeypatch.setattr(bm.settings, "BFL_API_KEY", None)
    result = asyncio.run(bm.generate_video("x"))
    assert result["status"] == "error"
    assert "BFL_API_KEY" in result["message"]
    assert bm.configured() is False


def test_mcp_tool_routes_to_bfl(stub):
    from app.mcp_server import generate_video

    out = asyncio.run(generate_video(prompt="fox on pier", provider="bfl", duration=6, resolution="hd"))
    assert out["success"] is True, out
    assert out["model"] == "flux-3.1-video"
    assert stub.submits[0]["prompt"].startswith("fox on pier")


def test_api_route_uses_bfl_provider(stub):
    from importlib import import_module
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    app = import_module("app.main").app
    video_endpoints = import_module("app.api.api_v1.endpoints.video")

    async def override_get_current_user():
        return SimpleNamespace(id="test-user", email="test@example.com", is_active=True)

    app.dependency_overrides[video_endpoints.get_current_user] = override_get_current_user
    test_client = TestClient(app)
    try:
        resp = test_client.post(
            "/api/v1/video/generate",
            json={"prompt": "fox on pier", "provider": "bfl", "duration": 6, "resolution": "hd", "mode": "fast"},
        )
    finally:
        app.dependency_overrides.pop(video_endpoints.get_current_user, None)
        test_client.close()
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["api_used"] == "flux-3.1-video"
    assert payload["video"]["metadata"]["api_used"] == "flux-3.1-video"
    assert stub.submits[0]["mode"] == "fast"
