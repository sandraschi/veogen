"""Video, image and music generation on the Gemini API. The only module that makes these paid calls.

- Video: Gemini Omni Flash (settings.VIDEO_MODEL). One clip of 3-15 s with native audio per call.
- Image: Nano Banana (settings.IMAGEN_MODEL). Generate or edit; OCR goes to the text model.
- Music: Lyria (see lyria_service.py).

Every generated file is saved under OUTPUT_DIR. Videos also get a small JSON record, which is what
the Jobs page lists. Paid calls are never retried, because after a timeout a retry could be billed
again (see new_client). Only fetching a finished video is retried.

Docs (checked 2026-12-16): aistudio.google.com/docs/omni, .../image-generation,
ai.google.dev/gemini-api/docs/deprecations.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.config import settings
from app.services import llm_providers

logger = logging.getLogger(__name__)

VIDEO_MIN_SECONDS = 3
VIDEO_MAX_SECONDS = 15
VIDEO_ASPECT_RATIOS = ("16:9", "9:16")
# USD list prices, paid tier (2026-12-16). Omni bills per output token; these are the per-second equivalents.
VIDEO_USD_PER_SECOND = {"360p": 0.023, "720p": 0.07, "1080p": 0.104, "4k": 0.209}
IMAGE_USD = {"1K": 0.0336, "2K": 0.0504, "4K": 0.113}
FILE_POLL_SECONDS = 5
FILE_TIMEOUT_SECONDS = 600
CLIENT_TIMEOUT_MS = 600_000  # long clips and songs are slow
FILE_MAX_ERRORS = 5  # in a row, while fetching a finished (already billed) video

_running: set[str] = set()


class MediaError(RuntimeError):
    """A generation failure with a message that is safe and useful to show the user."""


# --- client (overridable in tests) ------------------------------------------


def new_client(api_key: str):
    """A client that sends each generation request exactly once."""
    from google import genai
    from google.genai import types

    # v1beta: lyria-4 and transparent images are not served on v1.
    options = types.HttpOptions(api_version="v1beta", timeout=CLIENT_TIMEOUT_MS)
    client = genai.Client(api_key=api_key, http_options=options)
    # google-genai 2.30.1 sends a failed interaction up to 4 times, and still twice with the documented
    # off switch, HttpRetryOptions(attempts=0). test_google_media.py counts the requests.
    client.interactions.sdk_configuration.retry_config = None
    return client


def _default_client():
    key = llm_providers.get_key("google")
    if not key:
        raise MediaError("No Gemini API key configured (Settings -> Text AI -> Google, or GEMINI_API_KEY)")
    return new_client(key)


client_factory: Callable[[], Any] = _default_client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dir(kind: str) -> Path:
    path = Path(settings.OUTPUT_DIR).resolve() / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_url(data: bytes, mime_type: str) -> str:
    return f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"


# --- video ------------------------------------------------------------------


def _retry_free(call: Callable[..., Any], **kwargs: Any) -> Any:
    """For unbilled file requests: one network blip must not lose a clip that was paid for."""
    for attempt in range(1, FILE_MAX_ERRORS + 1):
        try:
            return call(**kwargs)
        except Exception as e:  # noqa: BLE001 - the last one is raised
            if attempt == FILE_MAX_ERRORS:
                raise
            logger.warning("Fetching the video failed (%s of %s): %s", attempt, FILE_MAX_ERRORS, e)
            time.sleep(FILE_POLL_SECONDS)


def _download(client: Any, uri: str, dest: Path) -> None:
    """Wait until the Files API has the finished video, then save it."""
    match = re.search(r"files/([^/:?]+)", uri)
    if not match:
        raise MediaError(f"Unexpected video address from Google: {uri}")
    deadline = time.monotonic() + FILE_TIMEOUT_SECONDS
    while True:
        info = _retry_free(client.files.get, name=f"files/{match.group(1)}")
        state = getattr(info, "state", None)
        state = getattr(state, "name", state)
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise MediaError("Google could not finish processing the video file")
        if time.monotonic() > deadline:
            raise MediaError(f"The video file was not ready after {FILE_TIMEOUT_SECONDS} s")
        time.sleep(FILE_POLL_SECONDS)
    dest.write_bytes(_retry_free(client.files.download, file=info))


def render_clip(client: Any, prompt: str, seconds: int, aspect_ratio: str, resolution: str, dest: Path) -> None:
    """Blocking: one Omni call, saved to dest. Raises on any failure."""
    interaction = client.interactions.create(
        model=settings.VIDEO_MODEL,
        input=prompt,
        response_format={
            "type": "video",
            "duration": f"{seconds}s",
            "aspect_ratio": aspect_ratio,
            "resolution": resolution,
            "delivery": "uri",  # inline delivery is limited to about 4 MB
        },
    )
    video = getattr(interaction, "output_video", None)
    if video is not None and getattr(video, "data", None):
        dest.write_bytes(base64.b64decode(video.data))
    elif video is not None and getattr(video, "uri", None):
        _download(client, video.uri, dest)
    else:
        raise MediaError(f"{settings.VIDEO_MODEL} returned no video. The prompt may have been blocked.")
    if not dest.is_file() or dest.stat().st_size == 0:
        raise MediaError("The generated video came back empty")


def _job_path(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id or ""):
        raise KeyError(job_id)
    return _dir("videos") / f"{job_id}.json"


def video_path(job_id: str) -> Path:
    return _job_path(job_id).with_suffix(".mp4")


def _save_job(job: Dict[str, Any]) -> None:
    path = _job_path(job["job_id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_video_job(job_id: str) -> Dict[str, Any]:
    """Raises KeyError for an unknown id."""
    path = _job_path(job_id)
    if not path.is_file():
        raise KeyError(job_id)
    job = json.loads(path.read_text(encoding="utf-8"))
    if job["status"] == "processing" and job_id not in _running:
        job["status"] = "failed"
        job["error"] = "The server restarted while this video was being generated."
    return job


def list_video_jobs(limit: int = 50) -> List[Dict[str, Any]]:
    jobs = []
    for path in _dir("videos").glob("*.json"):
        try:
            jobs.append(load_video_job(path.stem))
        except (KeyError, ValueError, OSError):
            logger.warning("Skipping unreadable video record %s", path.name)
    return sorted(jobs, key=lambda j: j["created_at"], reverse=True)[:limit]


def delete_video_job(job_id: str) -> None:
    """Delete the record and the file. Raises KeyError if unknown, MediaError while still running."""
    if job_id in _running:
        raise MediaError("This video is still being generated")
    path = _job_path(job_id)
    if not path.is_file():
        raise KeyError(job_id)
    video_path(job_id).unlink(missing_ok=True)
    path.unlink()


async def generate_video(
    prompt: str,
    duration: int = 8,
    aspect_ratio: str = "16:9",
    style: Optional[str] = None,
    resolution: str = "720p",
    negative_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """One clip. Durations outside 3-15 s are clamped; the result reports the real one."""
    if aspect_ratio not in VIDEO_ASPECT_RATIOS:
        return {"status": "error", "message": f"aspect_ratio must be one of {', '.join(VIDEO_ASPECT_RATIOS)}"}
    if resolution not in VIDEO_USD_PER_SECOND:
        return {"status": "error", "message": f"resolution must be one of {', '.join(VIDEO_USD_PER_SECOND)}"}
    seconds = max(VIDEO_MIN_SECONDS, min(int(duration), VIDEO_MAX_SECONDS))
    text = prompt.strip()
    if style:
        text += f"\nStyle: {style}."
    if negative_prompt:
        text += f"\nAvoid: {negative_prompt}."  # Omni has no negative prompt field

    job: Dict[str, Any] = {
        "job_id": uuid.uuid4().hex,
        "status": "processing",
        "prompt": prompt,
        "duration": seconds,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution,
        "style": style,
        "model": settings.VIDEO_MODEL,
        "estimated_usd": round(seconds * VIDEO_USD_PER_SECOND[resolution], 2),
        "created_at": _now(),
        "completed_at": None,
        "error": None,
    }
    job_id = job["job_id"]
    dest = video_path(job_id)
    _running.add(job_id)
    try:
        client = client_factory()
        _save_job(job)
        await asyncio.to_thread(render_clip, client, text, seconds, aspect_ratio, resolution, dest)
        job["status"] = "completed"
    except Exception as e:  # noqa: BLE001 - recorded on the job and returned to the caller
        logger.exception("video %s failed", job_id)
        job["status"] = "failed"
        job["error"] = str(e) or type(e).__name__
    finally:
        _running.discard(job_id)
    job["completed_at"] = _now()
    _save_job(job)
    if job["status"] == "failed":
        return {"status": "error", "job_id": job_id, "message": job["error"]}
    return {
        **job,
        "status": "success",
        "message": f"Video ready: {seconds} s, {resolution}",
        "file_path": str(dest),
        "video_url": f"/api/v1/video/download/{job_id}?inline=true",
        "api_used": settings.VIDEO_MODEL,
    }


# --- image ------------------------------------------------------------------


def _image_input(reference_image: str) -> Dict[str, str]:
    """Base64 or data URL -> an Interactions image block. Raises MediaError if it is not an image."""
    from PIL import Image

    raw = reference_image.split(",", 1)[1] if reference_image.startswith("data:") else reference_image
    try:
        with Image.open(io.BytesIO(base64.b64decode(raw, validate=True))) as img:
            mime = Image.MIME.get(img.format or "", "")
    except (binascii.Error, OSError) as e:
        raise MediaError("The reference image could not be read") from e
    if not mime:
        raise MediaError("Unsupported reference image format")
    return {"type": "image", "mime_type": mime, "data": raw}


def _one_image(client: Any, payload: Any, aspect_ratio: Optional[str], image_size: str) -> Dict[str, Any]:
    from PIL import Image

    response_format = {"type": "image", "mime_type": "image/png", "image_size": image_size}
    if aspect_ratio:
        response_format["aspect_ratio"] = aspect_ratio
    interaction = client.interactions.create(
        model=settings.IMAGEN_MODEL, input=payload, response_format=response_format
    )
    image = getattr(interaction, "output_image", None)
    if image is None or not getattr(image, "data", None):
        raise MediaError(f"{settings.IMAGEN_MODEL} returned no image. The prompt may have been blocked.")
    data = base64.b64decode(image.data)
    with Image.open(io.BytesIO(data)) as img:
        size, mime, ext = f"{img.width}x{img.height}", Image.MIME[img.format], img.format.lower()
    path = _dir("images") / f"{uuid.uuid4().hex}.{ext}"
    path.write_bytes(data)
    return {"data": data, "mime_type": mime, "resolution": size, "file_path": str(path)}


async def generate_image(
    prompt: str,
    style: Optional[str] = None,
    aspect_ratio: str = "1:1",
    image_size: str = "1K",
    num_images: int = 1,
    reference_image: Optional[str] = None,
    mode: str = "generate",
) -> Dict[str, Any]:
    """Generate or edit images, or read the text in one (mode="ocr", no image comes back)."""
    if image_size not in IMAGE_USD:
        return {"status": "error", "message": f"image_size must be one of {', '.join(IMAGE_USD)}"}
    if mode not in ("generate", "edit", "ocr"):
        return {"status": "error", "message": "mode must be generate, edit or ocr"}
    if mode != "generate" and not reference_image:
        return {"status": "error", "message": f"mode '{mode}' needs a reference image"}
    try:
        client = client_factory()
        source = [_image_input(reference_image)] if reference_image else []
        if mode == "ocr":
            ask = f"Return all text visible in this image, and nothing else. {prompt}".strip()
            interaction = await asyncio.to_thread(
                client.interactions.create,
                model=settings.GEMINI_FLASH_MODEL,
                input=[*source, {"type": "text", "text": ask}],
            )
            text = getattr(interaction, "output_text", None) or ""
            return {
                "status": "success",
                "message": text or "No text found in the image",
                "text": text,
                "images": [],
                "api_used": settings.GEMINI_FLASH_MODEL,
            }
        ask = f"{prompt}\nStyle: {style}." if style else prompt
        payload: Any = [*source, {"type": "text", "text": ask}] if source else ask
        # An edit keeps the source's own shape.
        ratio = None if mode == "edit" else aspect_ratio
        jobs = [asyncio.to_thread(_one_image, client, payload, ratio, image_size) for _ in range(num_images)]
        results = await asyncio.gather(*jobs, return_exceptions=True)
    except Exception as e:  # noqa: BLE001 - returned to the caller
        logger.exception("image generation failed")
        return {"status": "error", "message": str(e) or type(e).__name__}

    images = [r for r in results if isinstance(r, dict)]
    failures = [r for r in results if not isinstance(r, dict)]
    if not images:
        logger.error("image generation failed: %s", failures[0])
        return {"status": "error", "message": str(failures[0]) or type(failures[0]).__name__}
    message = f"{len(images)} image(s) ready"
    if failures:  # already paid for the others, so return them
        message += f", {len(failures)} failed: {failures[0]}"
    return {"status": "success", "message": message, "images": images, "api_used": settings.IMAGEN_MODEL}


# --- music ------------------------------------------------------------------


async def generate_music(prompt: str, duration: int = 45, style: Optional[str] = None) -> Dict[str, Any]:
    """One Lyria track of at least 45 s."""
    from app.services.lyria_service import LyriaProvider

    try:
        provider = LyriaProvider(api_key=llm_providers.get_key("google") or None)
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    result = await provider.generate_music(prompt=prompt, duration_seconds=duration, genre=style)
    if result.get("status") != "success":
        return {"status": "error", "message": result.get("error") or "Music generation failed"}
    return {
        "status": "success",
        "message": f"Music ready: {result['duration']} s",
        "music_data": Path(result["file_path"]).read_bytes(),
        "file_path": result["file_path"],
        "duration": result["duration"],
        "style": style,
        "api_used": result["model"],
    }
