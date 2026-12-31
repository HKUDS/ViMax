import asyncio
import logging
import os
from typing import List
from urllib.parse import urljoin

import aiohttp

from interfaces.video_output import VideoOutput
from utils.image import image_path_to_b64


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _emit_progress(progress, stage: str, message: str, metadata: dict | None = None) -> None:
    if progress is not None:
        progress(stage, message, metadata or {})


def _retryable_read(status: int) -> bool:
    return status in {408, 409, 425, 429} or 500 <= status < 600


class VideoJobFailed(RuntimeError):
    """Definitive rejection or terminal failure, not a transport timeout."""


class VideoGeneratorOpenRouterAPI:
    def __init__(
        self,
        api_key: str,
        model: str = "google/veo-3.1-lite",
        base_url: str = "https://openrouter.ai/api/v1",
        http_referer: str = "",
        app_title: str = "ViMax",
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.http_referer = http_referer
        self.app_title = app_title

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] = [],
        aspect_ratio: str = "16:9",
        **kwargs,
    ) -> VideoOutput:
        progress = kwargs.get("progress")
        payload = {
            "model": self.model,
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            **_video_options(self.model, aspect_ratio),
        }
        frame_images = _frame_images(reference_image_paths)
        if frame_images:
            payload["frame_images"] = frame_images

        return await self.submit_video(payload, progress=progress)

    async def submit_video(self, payload, *, progress=None, on_submit=None):
        """Submit once. Adaptive callers persist the job ID before the first poll."""
        headers = self._headers()
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)
        _emit_progress(progress, "video_create", f"Creating OpenRouter video generation task with {self.model}", {"model": self.model, "duration": payload["duration"], "resolution": payload["resolution"], "frame_count": len(payload.get("frame_images", []))})

        create_status, create_payload = await _post_json(
            f"{self.base_url}/videos",
            headers=headers,
            payload=payload,
            timeout=timeout,
            hard_timeout_seconds=request_timeout_seconds,
        )
        if create_status >= 400:
            if 400 <= create_status < 500 and create_status != 408:
                raise VideoJobFailed(f"OpenRouter video create failed with HTTP {create_status}: {create_payload}")
            raise RuntimeError(f"OpenRouter video create failed with HTTP {create_status}: {create_payload}")
        job_id = create_payload.get("id")
        polling_url = create_payload.get("polling_url")
        if on_submit and job_id:
            on_submit(job_id)
        if not job_id or not polling_url:
            raise RuntimeError(f"OpenRouter video create response missing id or polling_url: {create_payload}")
        _emit_progress(progress, "video_task_created", "OpenRouter video generation task created", {"model": self.model, "job_id": job_id, "status": create_payload.get("status")})

        return await self.poll_video(job_id, polling_url, progress=progress, initial=create_payload)

    async def poll_video(self, job_id, polling_url=None, *, progress=None, initial=None):
        headers = self._headers()
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        query_timeout_seconds = _env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0)
        poll_interval_seconds = _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 10.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)
        poll_url = _absolute_url(self.base_url, polling_url or f"videos/{job_id}")
        if not poll_url.startswith(self.base_url + "/"):
            raise ValueError("Unexpected video polling endpoint.")
        deadline = asyncio.get_running_loop().time() + query_timeout_seconds if query_timeout_seconds > 0 else None
        last_status = (initial or {}).get("status")
        last_error = None
        while deadline is None or asyncio.get_running_loop().time() < deadline:
            # Both the poll delay and a stalled GET count toward the same job deadline.
            window = asyncio.timeout_at(deadline)
            try:
                async with window:
                    await asyncio.sleep(poll_interval_seconds)
                    poll_status, poll_payload = await _get_json(
                        poll_url,
                        headers=headers,
                        timeout=timeout,
                        hard_timeout_seconds=request_timeout_seconds,
                    )
            except (aiohttp.ClientError, TimeoutError) as exc:
                if window.expired():
                    break
                last_error = type(exc).__name__
            else:
                if _retryable_read(poll_status):
                    last_error = f"HTTP {poll_status}"
                elif poll_status >= 400:
                    raise RuntimeError(f"OpenRouter video poll failed with HTTP {poll_status} for job {job_id}")
                elif not isinstance(poll_payload, dict) or not isinstance(poll_payload.get("status"), str):
                    last_error = f"HTTP {poll_status}: invalid status response"
                else:
                    last_error = None
            if last_error:
                _emit_progress(progress, "video_query_error", "OpenRouter video status read failed", {"model": self.model, "job_id": job_id, "error": last_error})
                continue
            status = poll_payload["status"]
            last_status = status
            _emit_progress(progress, "video_status", f"OpenRouter video generation status: {status}", {"model": self.model, "job_id": job_id, "status": status})

            if status == "completed":
                urls = poll_payload.get("unsigned_urls") or []
                if urls:
                    content_url = urls[0]
                else:
                    content_url = f"{self.base_url}/videos/{job_id}/content?index=0"
                _emit_progress(progress, "video_download_start", "Downloading OpenRouter video output", {"model": self.model, "job_id": job_id})
                data = await self._download_video(content_url, job_id, request_timeout_seconds, poll_interval_seconds, progress)
                _emit_progress(progress, "video_completed", "OpenRouter video generation completed and downloaded", {"model": self.model, "job_id": job_id})
                return VideoOutput(fmt="bytes", ext="mp4", data=data)
            if status in {"failed", "cancelled", "expired"}:
                raise VideoJobFailed(f"OpenRouter video generation {status} for job {job_id}: {poll_payload.get('error') or poll_payload}")

        raise RuntimeError(f"OpenRouter video generation timed out after {query_timeout_seconds:g}s for job {job_id}; last_status={last_status}; last_error={last_error}")

    async def _download_video(self, url, job_id, request_timeout, interval, progress):
        # Retry only the GET for this completed job, never the billable creation request.
        headers = self._headers() if _needs_authorization(url) else {}
        timeout = aiohttp.ClientTimeout(total=request_timeout)
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(min(interval, 2 ** (attempt - 1)))
            try:
                status, data = await _get_bytes(url, headers=headers, timeout=timeout, hard_timeout_seconds=request_timeout)
            except (aiohttp.ClientError, TimeoutError) as exc:
                error = type(exc).__name__
            else:
                if 200 <= status < 300 and data:
                    return data
                error = f"HTTP {status}"
                if status >= 400 and not _retryable_read(status):
                    break
            _emit_progress(progress, "video_download_error", "OpenRouter video download failed", {"model": self.model, "job_id": job_id, "error": error, "attempt": attempt + 1})
        raise RuntimeError(f"OpenRouter video content download failed with {error} for job {job_id}")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.http_referer:
            headers["HTTP-Referer"] = self.http_referer
        if self.app_title:
            headers["X-OpenRouter-Title"] = self.app_title
        return headers


def _video_options(model: str, aspect_ratio: str) -> dict:
    if model not in {"minimax/hailuo-3-max", "alibaba/happywan"}:
        return {
            "duration": _env_int("VIMAX_OPENROUTER_VIDEO_DURATION", 8),
            "resolution": os.environ.get("VIMAX_OPENROUTER_VIDEO_RESOLUTION", "720p"),
            "generate_audio": _env_bool("VIMAX_OPENROUTER_GENERATE_AUDIO", True),
        }

    happywan = model == "alibaba/happywan"
    low, high = (2, 45) if happywan else (5, 15)
    resolutions = ("480p", "720p", "1080p") if happywan else ("480p", "768p")
    raw_duration = os.environ.get("VIMAX_OPENROUTER_VIDEO_DURATION", "8")
    if raw_duration not in {str(n) for n in range(low, high + 1)}:
        raise ValueError(f"{model} requires a duration of {low} to {high} whole seconds, got {raw_duration!r}")
    resolution = os.environ.get("VIMAX_OPENROUTER_VIDEO_RESOLUTION", resolutions[1])
    if resolution not in resolutions:
        raise ValueError(f"{model} requires {' or '.join(resolutions)} resolution, got {resolution!r}")
    if aspect_ratio not in {"21:9", "16:9", "4:3", "1:1", "3:4", "9:16"}:
        raise ValueError(f"{model} does not support aspect ratio {aspect_ratio!r}")
    options = {"duration": int(raw_duration), "resolution": resolution}
    if happywan:
        options["generate_audio"] = _env_bool("VIMAX_OPENROUTER_GENERATE_AUDIO", True)
    return options


def _frame_images(reference_image_paths: List[str]) -> list[dict]:
    if len(reference_image_paths) > 2:
        raise ValueError("OpenRouter video generation supports at most first and last frame images")
    frame_types = ["first_frame", "last_frame"]
    return [
        {
            "type": "image_url",
            "image_url": {"url": image_path_to_b64(path, mime=True)},
            "frame_type": frame_types[index],
        }
        for index, path in enumerate(reference_image_paths)
    ]


def _absolute_url(base_url: str, url: str) -> str:
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return urljoin(f"{base_url.rstrip('/')}/", url if url.startswith("/api/") else url.lstrip("/"))


def _needs_authorization(url: str) -> bool:
    return url.startswith("https://openrouter.ai/api/")


async def _post_json(url: str, *, headers: dict[str, str], payload: dict, timeout: aiohttp.ClientTimeout, hard_timeout_seconds: float) -> tuple[int, dict]:
    async def request() -> tuple[int, dict]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, headers=headers, json=payload, allow_redirects=False) as response:
                return response.status, await response.json(content_type=None)

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)


async def _get_json(url: str, *, headers: dict[str, str], timeout: aiohttp.ClientTimeout, hard_timeout_seconds: float) -> tuple[int, dict | None]:
    async def request() -> tuple[int, dict | None]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                try:
                    payload = await response.json(content_type=None)
                except ValueError:  # an error page instead of JSON
                    return response.status, None
                return response.status, payload if isinstance(payload, dict) else None

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)


async def _get_bytes(url: str, *, headers: dict[str, str], timeout: aiohttp.ClientTimeout, hard_timeout_seconds: float) -> tuple[int, bytes]:
    async def request() -> tuple[int, bytes]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                return response.status, await response.read()

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)
