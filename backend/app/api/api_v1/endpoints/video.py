"""Video generation API: one clip per request on Gemini Omni, plus the job list behind the Jobs page."""

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.deps import get_current_user, get_current_user_optional
from app.database import User
from app.services import bfl_media, google_media

router = APIRouter()


class VideoGenerationRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Describe the video to generate")
    duration: int = Field(8, ge=3, le=20, description="Seconds (3-15 on Google, 5-20 on BFL).")
    aspect_ratio: str = Field("16:9", description="Google: 16:9 or 9:16. BFL: also 1:1, 21:9, 2:1, 4:3, 3:4, 9:21, auto.")
    resolution: str = Field("720p", description="Google: 360p/720p/1080p/4k. BFL: hd/fhd/qhd/uhd.")
    style: str = Field("cinematic", description="Stylistic direction")
    negative_prompt: Optional[str] = Field(None, description="Elements that must NOT appear in the video")
    provider: Literal["google", "bfl"] = Field("google", description="Video model provider")
    mode: Literal["quality", "fast"] = Field("quality", description="BFL only: quality or fast")
    references: Optional[List[str]] = Field(None, description="BFL only: up to 8 image/video/audio URLs")
    start_frame: Optional[str] = Field(None, description="BFL only: opening image URL or base64")


class GeneratedVideo(BaseModel):
    url: str
    metadata: Dict[str, Optional[str]]


class VideoGenerateResponse(BaseModel):
    status: str
    job_id: str
    video: GeneratedVideo
    message: Optional[str] = None
    api_used: Optional[str] = None


def _job(job_id: str) -> Dict[str, Any]:
    try:
        return google_media.load_video_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Video not found")


def _delete(job_id: str) -> Dict[str, str]:
    try:
        google_media.delete_video_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Video not found")
    except google_media.MediaError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"message": "Video deleted successfully"}


@router.post("/generate", response_model=VideoGenerateResponse)
async def generate_video(request: VideoGenerationRequest, current_user: User = Depends(get_current_user)):
    """Generate one clip. Answers when it is finished, which can take a few minutes."""
    if request.provider == "bfl":
        result = await bfl_media.generate_video(**request.model_dump(exclude={"provider"}))
    else:
        result = await google_media.generate_video(
            **request.model_dump(exclude={"provider", "mode", "references", "start_frame"})
        )
    if result["status"] != "success":
        raise HTTPException(status_code=502, detail=result["message"])
    metadata = {
        "prompt": request.prompt,
        "style": request.style,
        "duration": str(result["duration"]),
        "aspect_ratio": request.aspect_ratio,
        "resolution": request.resolution,
        "api_used": result["api_used"],
    }
    return VideoGenerateResponse(
        status="success",
        job_id=result["job_id"],
        video=GeneratedVideo(url=result["video_url"], metadata=metadata),
        message=result["message"],
        api_used=result["api_used"],
    )


@router.get("/jobs")
async def list_jobs(limit: int = 50, current_user: User = Depends(get_current_user_optional)) -> Dict[str, Any]:
    return {"jobs": google_media.list_video_jobs(limit)}


@router.get("/list")
async def list_videos(limit: int = 50, current_user: User = Depends(get_current_user)) -> List[Dict[str, Any]]:
    return google_media.list_video_jobs(limit)


@router.get("/status/{video_id}")
async def get_video_status(video_id: str, current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return _job(video_id)


@router.get("/download/{job_id}")
async def download_video(job_id: str, inline: bool = False):
    """The finished file. No login, so it works as a <video> source; job ids are random."""
    job = _job(job_id)
    path = google_media.video_path(job_id)
    if job["status"] != "completed" or not path.is_file():
        raise HTTPException(status_code=404, detail="No finished video for this job")
    disposition = "inline" if inline else "attachment"
    return FileResponse(
        path, media_type="video/mp4", filename=f"veogen_{job_id[:8]}.mp4", content_disposition_type=disposition
    )


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, current_user: User = Depends(get_current_user)) -> Dict[str, str]:
    return _delete(job_id)


@router.delete("/{video_id}")
async def delete_video(video_id: str, current_user: User = Depends(get_current_user)) -> Dict[str, str]:
    return _delete(video_id)
