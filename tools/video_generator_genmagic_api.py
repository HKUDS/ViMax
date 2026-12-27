from __future__ import annotations

import asyncio
import json
import os
from typing import Any, List

import aiohttp

from interfaces.video_output import VideoOutput
from tools.video_generator_openrouter_api import VideoJobFailed
from utils.image import image_path_to_b64
from utils.rate_limiter import RateLimiter

DEFAULT_GENMAGIC_BASE_URL = "https://genmagic.co/api/v1"
DEFAULT_GENMAGIC_VIDEO_MODEL = "google/veo-3.1-lite"


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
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


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any] | None = None) -> None:
    if progress is not None:
        progress(stage, message, metadata or {})


class VideoGeneratorGenMagicAPI:
    """Generate videos through GenMagic's asynchronous /api/v1/videos API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_GENMAGIC_VIDEO_MODEL,
        base_url: str = DEFAULT_GENMAGIC_BASE_URL,
        duration: int | None = None,
        resolution: str | None = None,
        generate_audio: bool | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        resolved_key = (api_key or os.environ.get("GENMAGIC_API_KEY", "")).strip()
        if not resolved_key:
            raise ValueError("GenMagic API key is required (pass api_key or set GENMAGIC_API_KEY)")
        self.api_key = resolved_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.duration = duration
        self.resolution = resolution
        self.generate_audio = generate_audio
        self.rate_limiter = rate_limiter

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str = "16:9",
        **kwargs: Any,
    ) -> VideoOutput:
        progress = kwargs.get("progress")
        duration = kwargs.get("duration") or self.duration or _env_int("VIMAX_GENMAGIC_VIDEO_DURATION", 6)
        resolution = kwargs.get("resolution") or self.resolution or os.environ.get(
            "VIMAX_GENMAGIC_VIDEO_RESOLUTION", "720p"
        )
        generate_audio = (
            kwargs["generate_audio"]
            if "generate_audio" in kwargs
            else self.generate_audio
            if self.generate_audio is not None
            else _env_bool("VIMAX_GENMAGIC_GENERATE_AUDIO", True)
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "duration": int(duration),
            "resolution": resolution,
            "generate_audio": bool(generate_audio),
        }

        references = list(reference_image_paths or [])
        if len(references) == 1:
            payload["image"] = image_path_to_b64(references[0], mime=True)
        elif len(references) == 2:
            payload["image"] = image_path_to_b64(references[0], mime=True)
            payload["last_frame"] = image_path_to_b64(references[1], mime=True)
        elif len(references) > 2:
            payload["references"] = [image_path_to_b64(path, mime=True) for path in references]

        return await self.submit_video(payload, progress=progress)

    async def submit_video(
        self,
        payload: dict[str, Any],
        *,
        progress: Any = None,
        on_submit: Any = None,
    ) -> VideoOutput:
        """Submit once. Adaptive callers may persist the returned job ID before polling."""
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()
        headers = self._headers()
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)
        _emit_progress(
            progress,
            "video_create",
            f"Creating GenMagic video task with {self.model}",
            {
                "model": self.model,
                "duration": payload.get("duration"),
                "resolution": payload.get("resolution"),
            },
        )
        create_status, create_payload = await _post_json(
            f"{self.base_url}/videos",
            headers=headers,
            payload=payload,
            timeout=timeout,
            hard_timeout_seconds=request_timeout_seconds,
        )
        if create_status >= 400:
            if 400 <= create_status < 500 and create_status not in {408, 429}:
                raise VideoJobFailed(
                    f"GenMagic video create failed with HTTP {create_status}: {create_payload}"
                )
            raise RuntimeError(
                f"GenMagic video create failed with HTTP {create_status}: {create_payload}"
            )

        job_id = create_payload.get("id")
        if on_submit and job_id:
            on_submit(job_id)
        if not job_id:
            raise RuntimeError(f"GenMagic video create response missing id: {create_payload}")

        _emit_progress(
            progress,
            "video_task_created",
            "GenMagic video task created",
            {"model": self.model, "job_id": job_id, "status": create_payload.get("status")},
        )
        return await self.poll_video(job_id, progress=progress, initial=create_payload)

    async def poll_video(
        self,
        job_id: str,
        *,
        progress: Any = None,
        initial: dict[str, Any] | None = None,
    ) -> VideoOutput:
        headers = self._headers()
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        query_timeout_seconds = _env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0)
        poll_interval_seconds = _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 10.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)
        poll_url = f"{self.base_url}/videos/{job_id}"
        deadline = (
            asyncio.get_running_loop().time() + query_timeout_seconds
            if query_timeout_seconds > 0
            else None
        )
        last_payload = initial or {}
        last_status = last_payload.get("status")

        while deadline is None or asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(poll_interval_seconds)
            poll_status, poll_payload = await _get_json(
                poll_url,
                headers=headers,
                timeout=timeout,
                hard_timeout_seconds=request_timeout_seconds,
            )
            if poll_status >= 400:
                if 400 <= poll_status < 500 and poll_status not in {408, 429}:
                    raise VideoJobFailed(
                        f"GenMagic video poll failed with HTTP {poll_status}: {poll_payload}"
                    )
                raise RuntimeError(
                    f"GenMagic video poll failed with HTTP {poll_status}: {poll_payload}"
                )

            last_payload = poll_payload
            status = poll_payload.get("status")
            last_status = status
            _emit_progress(
                progress,
                "video_status",
                f"GenMagic video generation status: {status}",
                {"model": self.model, "job_id": job_id, "status": status},
            )

            if status == "completed":
                video_url = poll_payload.get("url")
                if not isinstance(video_url, str) or not video_url:
                    raise RuntimeError(
                        f"GenMagic video completed without download url for job {job_id}: {poll_payload}"
                    )
                _emit_progress(
                    progress,
                    "video_download_start",
                    "Downloading GenMagic video output",
                    {"model": self.model, "job_id": job_id},
                )
                download_status, data = await _get_bytes(
                    video_url,
                    headers=headers if video_url.startswith(self.base_url + "/") else {},
                    timeout=timeout,
                    hard_timeout_seconds=request_timeout_seconds,
                )
                if download_status >= 400:
                    raise RuntimeError(
                        f"GenMagic video download failed with HTTP {download_status}: {data[:500]!r}"
                    )
                _emit_progress(
                    progress,
                    "video_completed",
                    "GenMagic video generation completed and downloaded",
                    {"model": self.model, "job_id": job_id},
                )
                return VideoOutput(fmt="bytes", ext="mp4", data=data)

            if status in {"failed", "cancelled", "expired"}:
                raise VideoJobFailed(
                    f"GenMagic video generation {status} for job {job_id}: "
                    f"{poll_payload.get('error') or poll_payload}"
                )

        raise RuntimeError(
            f"GenMagic video generation timed out after {query_timeout_seconds:g}s for job {job_id}; "
            f"last_status={last_status}; last_payload={last_payload}"
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "X-GenMagic-Client": "vimax",
        }


async def _post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
) -> tuple[int, dict[str, Any]]:
    async def request() -> tuple[int, dict[str, Any]]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, headers=headers, json=payload, allow_redirects=False) as response:
                text = await response.text()
                try:
                    body = json.loads(text)
                except json.JSONDecodeError:
                    body = {"message": text}
                return response.status, body

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)


async def _get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
) -> tuple[int, dict[str, Any]]:
    async def request() -> tuple[int, dict[str, Any]]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                text = await response.text()
                try:
                    body = json.loads(text)
                except json.JSONDecodeError:
                    body = {"message": text}
                return response.status, body

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)


async def _get_bytes(
    url: str,
    *,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
) -> tuple[int, bytes]:
    async def request() -> tuple[int, bytes]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                return response.status, await response.read()

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)
