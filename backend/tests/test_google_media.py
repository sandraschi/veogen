"""google_media end to end: the real google-genai SDK against a local stub of the Gemini API."""

import asyncio
import base64
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.services import google_media as gm

MP4 = b"\x00\x00\x00\x18ftypmp42-stub"


def _png(width=64, height=32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(buf, "PNG")
    return buf.getvalue()


class Stub:
    """Answers like generativelanguage.googleapis.com for the calls google_media makes."""

    def __init__(self):
        self.requests: list[tuple[str, dict]] = []
        self.empty = False
        self.status = 200
        self.file_errors = 0
        self.delay = 0.0
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, body: bytes, ctype="application/json"):
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if stub.file_errors:
                    stub.file_errors -= 1
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if "alt=media" in self.path:
                    return self._send(MP4, "video/mp4")
                uri = f"{stub.url}/v1beta/files/abc123"
                self._send(
                    json.dumps({"name": "files/abc123", "state": "ACTIVE", "uri": uri, "downloadUri": uri}).encode()
                )

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.requests.append((self.path, body))
                time.sleep(stub.delay)
                if stub.status != 200:
                    self.send_response(stub.status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                kind = (body.get("response_format") or {}).get("type", "text")
                block = {
                    "video": {"type": "video", "uri": f"{stub.url}/v1beta/files/abc123", "mime_type": "video/mp4"},
                    "image": {"type": "image", "data": base64.b64encode(_png()).decode(), "mime_type": "image/png"},
                    "text": {"type": "text", "text": "EXIT 12"},
                }[kind]
                reply = {
                    "id": "int_1",
                    "object": "interaction",
                    "status": "completed",
                    "model": body["model"],
                    "created": "2026-12-16T00:00:00Z",
                    "updated": "2026-12-16T00:00:00Z",
                    "steps": [] if stub.empty else [{"type": "model_output", "content": [block]}],
                }
                self._send(json.dumps(reply).encode())

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stub(tmp_path, monkeypatch):
    s = Stub()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", s.url)
    monkeypatch.setattr(gm.llm_providers, "get_key", lambda _p: "stub-key")
    monkeypatch.setattr(gm.settings, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(gm, "FILE_POLL_SECONDS", 0)
    yield s
    s.server.shutdown()


@pytest.fixture
def api(stub):
    app = import_module("app.main").app
    deps = import_module("app.api.deps")
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(id="u", email="u@example.com")
    with_client = TestClient(app)
    yield with_client
    app.dependency_overrides.pop(deps.get_current_user, None)


def test_video_request_shape_and_file(stub):
    result = asyncio.run(gm.generate_video("a fox", duration=60, style="anime", negative_prompt="text"))
    assert result["status"] == "success", result
    assert Path(result["file_path"]).read_bytes() == MP4
    assert result["duration"] == 15 and result["estimated_usd"] == 1.05
    path, body = stub.requests[0]
    assert path.startswith("/v1beta/interactions")
    assert body["model"] == gm.settings.VIDEO_MODEL == "gemini-omni-1.2-flash"
    assert body["response_format"] == {
        "type": "video",
        "duration": "15s",
        "aspect_ratio": "16:9",
        "resolution": "720p",
        "delivery": "uri",
    }
    assert "anime" in body["input"] and "Avoid: text" in body["input"]


def test_blocked_video_is_a_failed_job_and_is_not_retried(stub):
    stub.empty = True
    result = asyncio.run(gm.generate_video("a fox"))
    assert result["status"] == "error" and "no video" in result["message"]
    assert gm.load_video_job(result["job_id"])["status"] == "failed"
    assert len(stub.requests) == 1


def test_server_errors_are_not_retried(stub):
    """A retry could be billed as a second generation."""
    stub.status = 503
    assert asyncio.run(gm.generate_video("a fox"))["status"] == "error"
    assert len(stub.requests) == 1
    assert asyncio.run(gm.generate_image("a fox"))["status"] == "error"
    assert len(stub.requests) == 2
    assert asyncio.run(gm.generate_music("a fox"))["status"] == "error"
    assert len(stub.requests) == 3


def test_timeouts_are_not_retried(stub, monkeypatch):
    monkeypatch.setattr(gm, "CLIENT_TIMEOUT_MS", 300)
    stub.delay = 1.0
    assert asyncio.run(gm.generate_video("a fox"))["status"] == "error"
    time.sleep(1)
    assert len(stub.requests) == 1


def test_a_blip_while_fetching_does_not_lose_a_paid_clip(stub):
    stub.file_errors = 2
    result = asyncio.run(gm.generate_video("a fox"))
    assert result["status"] == "success", result
    assert Path(result["file_path"]).read_bytes() == MP4
    assert len(stub.requests) == 1


def test_square_video_is_refused_before_any_paid_call(stub):
    assert asyncio.run(gm.generate_video("a fox", aspect_ratio="1:1"))["status"] == "error"
    assert stub.requests == []


def test_missing_key_is_a_clear_error(stub, monkeypatch):
    monkeypatch.setattr(gm.llm_providers, "get_key", lambda _p: "")
    assert "API key" in asyncio.run(gm.generate_video("a fox"))["message"]
    assert "API key" in asyncio.run(gm.generate_image("a fox"))["message"]


def test_images_report_their_real_size(stub):
    result = asyncio.run(gm.generate_image("a fox", aspect_ratio="16:9", image_size="2K", num_images=2))
    assert [i["resolution"] for i in result["images"]] == ["64x32", "64x32"]
    body = stub.requests[0][1]
    assert body["model"] == gm.settings.IMAGEN_MODEL == "gemini-nano-banana-3"
    assert body["response_format"] == {
        "type": "image",
        "mime_type": "image/png",
        "image_size": "2K",
        "aspect_ratio": "16:9",
    }
    assert len(stub.requests) == 2


def test_edit_sends_the_source_and_ocr_returns_text(stub):
    src = base64.b64encode(_png()).decode()
    edited = asyncio.run(gm.generate_image("make it blue", mode="edit", reference_image=src))
    assert edited["status"] == "success"
    body = stub.requests[0][1]
    sent = body["input"][0]["content"]  # the SDK wraps the parts in a user_input step
    assert sent[0] == {"type": "image", "mime_type": "image/png", "data": src}
    assert sent[1] == {"type": "text", "text": "make it blue"}
    assert "aspect_ratio" not in body["response_format"]
    ocr = asyncio.run(gm.generate_image("", mode="ocr", reference_image=f"data:image/png;base64,{src}"))
    assert ocr["text"] == "EXIT 12" and ocr["images"] == []
    assert stub.requests[1][1]["model"] == gm.settings.GEMINI_FLASH_MODEL


def test_bad_reference_image_costs_nothing(stub):
    assert asyncio.run(gm.generate_image("x", mode="edit", reference_image="bm90IGFuIGltYWdl"))["status"] == "error"
    assert asyncio.run(gm.generate_image("x", mode="edit"))["status"] == "error"
    assert stub.requests == []


def test_rest_video_job_lifecycle(api):
    made = api.post("/api/v1/video/generate", json={"prompt": "a fox", "duration": 5}).json()
    assert made["status"] == "success"
    assert api.get(made["video"]["url"]).content == MP4
    job = api.get("/api/v1/video/jobs").json()["jobs"][0]
    assert job["status"] == "completed"
    assert api.get(f"/api/v1/video/status/{job['job_id']}").json()["duration"] == 5
    assert api.delete(f"/api/v1/video/jobs/{job['job_id']}").status_code == 200
    assert api.get("/api/v1/video/jobs").json()["jobs"] == []
    assert api.get(made["video"]["url"]).status_code == 404
    assert api.get("/api/v1/video/download/..%2f..%2fsecret").status_code == 404


def test_rest_rejects_lengths_omni_cannot_make(api, stub):
    assert api.post("/api/v1/video/generate", json={"prompt": "a fox", "duration": 60}).status_code == 422
    assert stub.requests == []


def test_rest_image_and_ocr(api):
    image = api.post("/api/v1/image/generate", json={"prompt": "a fox", "aspect_ratio": "16:9"}).json()["images"][0]
    assert image["url"].startswith("data:image/png;base64,")
    assert image["metadata"]["resolution"] == "64x32"
    src = base64.b64encode(_png()).decode()
    ocr = api.post("/api/v1/image/generate", json={"prompt": "", "mode": "ocr", "reference_image": src})
    assert ocr.status_code == 200 and ocr.json()["message"] == "EXIT 12"


def test_mcp_tools_reach_google(stub, tmp_path, monkeypatch):
    """Through the registered MCP tools, not the helpers behind them."""
    from fastmcp import Client

    mcp_server = import_module("app.mcp_server")
    lyria = import_module("app.services.lyria_service")
    track = tmp_path / "t.mp3"
    track.write_bytes(b"ID3")

    class FakeLyria:
        def __init__(self, api_key=None):
            assert api_key == "stub-key"

        async def generate_music(self, prompt, duration_seconds, genre=None):
            return {"status": "success", "file_path": str(track), "duration": 45, "model": "lyria-4"}

    monkeypatch.setattr(lyria, "LyriaProvider", FakeLyria)

    async def scenario():
        async with Client(mcp_server.mcp) as client:
            video = (await client.call_tool("generate_video", {"prompt": "a fox"})).data
            image = (await client.call_tool("generate_image", {"prompt": "a fox"})).data
            music = (await client.call_tool("generate_music", {"prompt": "calm"})).data
            status = (await client.call_tool("veogen_status", {})).data
        return video, image, music, status

    video, image, music, status = asyncio.run(scenario())
    assert video["success"] and Path(video["file_path"]).read_bytes() == MP4
    assert image["success"] and Path(image["file_path"]).is_file()
    assert music["success"] and music["model"] == "lyria-4"
    assert "not_wired" not in json.dumps(status)
