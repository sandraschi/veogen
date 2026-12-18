"""FLUX 3.1 Video on the Black Forest Labs API (BFL). Optional second video provider.

- One endpoint, one job shape: POST {BFL_API_URL}/flux-3.1-video with the x-key header answers
  an id and a polling_url; poll it until status is Ready; download result.sample (the signed
  URL expires after 1 hour).
- One clip of 5-20 s, MP4 24 fps, always with synchronized audio. Aspect ratio 16:9, 9:16,
  1:1, 21:9, 2:1, 4:3, 3:4, 9:21 or auto; resolution hd/fhd/qhd/uhd; mode quality or fast.
- references: up to 8 image/video/audio URLs that guide subject, motion or voice. start_frame
  is one opening image and cannot be combined with references.
- Job records reuse the google_media store (outputs/videos/{id}.json and {id}.mp4), so the
  Jobs page lists, plays and deletes them with no extra route.

Docs checked 2026-12-12 and 2026-12-18: docs.bfl.ai/flux_3_1/flux31_video_overview, bfl.ai/pricing.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

VIDEO_MIN_SECONDS = 5
VIDEO_MAX_SECONDS = 20
VIDEO_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "21:9", "2:1", "4:3", "3:4", "9:21", "auto")
VIDEO_RESOLUTIONS = ("hd", "fhd", "qhd", "uhd")
VIDEO_MODES = ("quality", "fast")
MAX_REFERENCES = 8
POLL_SECONDS = 2.0
POLL_TIMEOUT_SECONDS = 900
DOWNLOAD_ATTEMPTS = 5

# USD list prices per second of output, read from bfl.ai/pricing on 2026-12-18. A launch discount
# applies at the moment (50% off to 2026-12-23, then 25% to 2027-01-06); estimates use list prices.
_PRICES_USD = {
    ("quality", False): {"hd": 0.12, "fhd": 0.22, "qhd": 0.28, "uhd": 0.41},
    ("quality", True): {"hd": 0.13, "fhd": 0.23, "qhd": 0.30, "uhd": 0.44},
    ("fast", False): {"hd": 0.10, "fhd": 0.20, "qhd": 0.26, "uhd": 0.39},
    ("fast", True): {"hd": 0.11, "fhd": 0.21, "qhd": 0.28, "uhd": 0.42},
}
_VIDEO_SUFFIXES = (".mp4", ".mov", ".webm", ".m4v", ".mkv")
_AUDIO_SUFFIXES = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")


class MediaError(RuntimeError):
    """A generation failure with a message that is safe and useful to show the user."""


def _key() -> str:
    key = (os.environ.get("BFL_API_KEY") or settings.BFL_API_KEY or "").strip()
    if not key:
        raise MediaError("No FLUX (BFL) API key configured (set BFL_API_KEY)")
    return key


def _default_client() -> httpx.Client:
    return httpx.Client(timeout=120)


client_factory: Callable[[], Any] = _default_client


def configured() -> bool:
    return bool((os.environ.get("BFL_API_KEY") or settings.BFL_API_KEY or "").strip())


def _reference(url: str) -> Dict[str, str]:
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in _VIDEO_SUFFIXES:
        kind = "video"
    elif suffix in _AUDIO_SUFFIXES:
        kind = "audio"
    else:
        kind = "image"
    return {"type": kind, "url": url}


def _as_json(resp: Any) -> Dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _detail(body: Dict[str, Any]) -> str:
    for key in ("detail", "error", "message"):
        value = body.get(key)
        if value:
            return str(value)
    return ""


def _submit(client: Any, key: str, payload: Dict[str, Any]) -> str:
    url = f"{settings.BFL_API_URL.rstrip('/')}/{settings.BFL_VIDEO_MODEL}"
    resp = client.post(url, headers={"x-key": key, "Content-Type": "application/json"}, json=payload)
    body = _as_json(resp)
    if resp.status_code >= 400 or not body.get("polling_url"):
        detail = _detail(body) or resp.text[:300]
        raise MediaError(f"BFL refused the request (HTTP {resp.status_code}): {detail}")
    return str(body["polling_url"])


def _wait_for_sample(client: Any, key: str, polling_url: str) -> str:
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
    while True:
        resp = client.get(polling_url, headers={"x-key": key})
        body = _as_json(resp)
        status = body.get("status")
        if status in ("Pending", "Generating"):
            if time.monotonic() > deadline:
                raise MediaError(f"The FLUX video was not ready after {POLL_TIMEOUT_SECONDS} s")
            time.sleep(POLL_SECONDS)
            continue
        if status == "Ready":
            sample = (body.get("result") or {}).get("sample")
            if not sample:
                raise MediaError("BFL reported Ready but returned no video address")
            return str(sample)
        if not body and resp.status_code >= 500 and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)  # a failed task can answer HTTP 503 without a body
            continue
        reason = status or f"HTTP {resp.status_code}"
        detail = _detail(body)
        raise MediaError(f"BFL task ended as {reason}" + (f": {detail}" if detail else ""))


def _download(client: Any, url: str, dest: Path) -> None:
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            resp = client.get(url)
            resp.raise_for_status()
            dest.write_bytes(resp.content)
            break
        except Exception as e:  # noqa: BLE001 - the last one is raised
            if attempt == DOWNLOAD_ATTEMPTS:
                raise MediaError(f"Downloading the FLUX video failed: {e}") from e
            logger.warning("Fetching the FLUX video failed (%s of %s): %s", attempt, DOWNLOAD_ATTEMPTS, e)
            time.sleep(POLL_SECONDS)
    if not dest.is_file() or dest.stat().st_size == 0:
        raise MediaError("The generated video came back empty")


def render_clip(client: Any, key: str, payload: Dict[str, Any], dest: Path) -> None:
    """Blocking: submit, wait, download to dest. Raises MediaError on any failure."""
    polling_url = _submit(client, key, payload)
    sample = _wait_for_sample(client, key, polling_url)
    _download(client, sample, dest)


async def generate_video(
    prompt: str,
    duration: int = 6,
    aspect_ratio: str = "16:9",
    resolution: str = "hd",
    mode: str = "quality",
    style: Optional[str] = None,
    negative_prompt: Optional[str] = None,
    references: Optional[List[str]] = None,
    start_frame: Optional[str] = None,
) -> Dict[str, Any]:
    """One FLUX 3.1 Video clip. Durations outside 5-20 s are clamped; the result reports the real one."""
    if mode not in VIDEO_MODES:
        return {"status": "error", "message": f"mode must be one of {', '.join(VIDEO_MODES)}"}
    if resolution not in VIDEO_RESOLUTIONS:
        return {"status": "error", "message": f"resolution must be one of {', '.join(VIDEO_RESOLUTIONS)} for BFL"}
    if aspect_ratio not in VIDEO_ASPECT_RATIOS:
        return {"status": "error", "message": f"aspect_ratio must be one of {', '.join(VIDEO_ASPECT_RATIOS)}"}
    text = prompt.strip()
    if not text:
        return {"status": "error", "message": "prompt must not be empty"}
    refs = [_reference(u.strip()) for u in (references or []) if u and u.strip()]
    if len(refs) > MAX_REFERENCES:
        return {"status": "error", "message": f"at most {MAX_REFERENCES} references are allowed"}
    if refs and start_frame:
        return {"status": "error", "message": "start_frame cannot be combined with references"}
    seconds = max(VIDEO_MIN_SECONDS, min(int(duration), VIDEO_MAX_SECONDS))
    if style:
        text += f"\nStyle: {style}."
    if negative_prompt:
        text += f"\nAvoid: {negative_prompt}."  # BFL has no negative prompt field

    payload: Dict[str, Any] = {
        "prompt": text,
        "mode": mode,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "duration": seconds,
    }
    if refs:
        payload["references"] = refs
    if start_frame:
        payload["start_frame"] = start_frame

    # The job store belongs to google_media; the Jobs page reads both providers from it.
    from app.services import google_media as gm

    job: Dict[str, Any] = {
        "job_id": uuid.uuid4().hex,
        "status": "processing",
        "prompt": prompt,
        "duration": seconds,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution,
        "style": style,
        "model": settings.BFL_VIDEO_MODEL,
        "mode": mode,
        "reference_count": len(refs),
        "estimated_usd": round(seconds * _PRICES_USD[(mode, bool(refs))][resolution], 2),
        "created_at": gm._now(),
        "completed_at": None,
        "error": None,
    }
    job_id = job["job_id"]
    dest = gm.video_path(job_id)
    gm._running.add(job_id)
    try:
        key = _key()
        client = client_factory()
        gm._save_job(job)
        await asyncio.to_thread(render_clip, client, key, payload, dest)
        job["status"] = "completed"
    except Exception as e:  # noqa: BLE001 - recorded on the job and returned to the caller
        logger.exception("bfl video %s failed", job_id)
        job["status"] = "failed"
        job["error"] = str(e) or type(e).__name__
    finally:
        gm._running.discard(job_id)
    job["completed_at"] = gm._now()
    gm._save_job(job)
    if job["status"] == "failed":
        return {"status": "error", "job_id": job_id, "message": job["error"]}
    return {
        **job,
        "status": "success",
        "message": f"Video ready: {seconds} s, {resolution}, {mode} mode",
        "file_path": str(dest),
        "video_url": f"/api/v1/video/download/{job_id}?inline=true",
        "api_used": settings.BFL_VIDEO_MODEL,
    }
