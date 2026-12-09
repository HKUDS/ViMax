from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, List, Optional, TypeVar

from google import genai
from google.genai.errors import ClientError

from interfaces.video_output import VideoOutput
from utils.rate_limiter import RateLimiter
from utils.retry import client_error_code

T = TypeVar("T")

_POLLING_STATUSES = frozenset({"in_progress", "queued"})
_FAILED_STATUSES = frozenset({"failed", "cancelled", "incomplete", "budget_exceeded"})


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _is_retryable_client_error(exc: ClientError) -> bool:
    code = client_error_code(exc)
    return code is not None and (code == 429 or code >= 500)


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any] | None = None) -> None:
    if progress is not None:
        progress(stage, message, metadata or {})


class VideoGeneratorOmniGoogleAPI:
    """Generate videos via Google's Gemini Interactions API (e.g. gemini-omni-1.2-flash)."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-omni-1.2-flash",
        rate_limiter: Optional[RateLimiter] = None,
        poll_interval: Optional[float] = None,
        max_wait_seconds: Optional[float] = None,
        max_poll_attempts: int = 200,
        retry_delay_seconds: float = 5.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.rate_limiter = rate_limiter
        self.poll_interval = (
            max(0.0, poll_interval)
            if poll_interval is not None
            else _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 3.0)
        )
        self.max_wait_seconds = (
            max(0.0, max_wait_seconds)
            if max_wait_seconds is not None
            else _env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0)
        )
        self.max_poll_attempts = max(1, int(max_poll_attempts))
        self.retry_delay_seconds = max(0.0, retry_delay_seconds)
        self.client = genai.Client(
            api_key=api_key,
            http_options={"api_version": "v1beta"},
        )

    async def generate_single_video(
        self,
        prompt: str,
        reference_image_paths: List[str] = [],
        resolution: str = "720p",
        aspect_ratio: str = "16:9",
        duration: int = 8,
        **kwargs: Any,
    ) -> VideoOutput:
        if not hasattr(getattr(self.client, "aio", None), "interactions"):
            raise RuntimeError(
                "Google Omni video generation requires a google-genai version with Interactions API support"
            )

        seconds = kwargs.get("seconds", duration)
        try:
            duration_seconds = max(1, int(seconds))
        except (TypeError, ValueError):
            duration_seconds = 8

        progress = kwargs.get("progress")
        references = list(reference_image_paths or [])
        input_payload = await _build_input_payload(prompt, references)
        response_format = {
            "type": "video",
            "aspect_ratio": aspect_ratio,
            "resolution": resolution,
            "duration": f"{duration_seconds}s",
        }

        logging.info("Calling %s via Interactions API to generate video...", self.model)
        _emit_progress(
            progress,
            "video_create",
            f"Submitting video generation request to {self.model}",
            {
                "model": self.model,
                "duration": duration_seconds,
                "resolution": resolution,
                "frame_count": len(references),
            },
        )

        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        interaction = await self._call_with_retries(
            lambda: self.client.aio.interactions.create(
                model=self.model,
                input=input_payload,
                response_format=response_format,
            )
        )
        _emit_progress(
            progress,
            "video_task_created",
            "Google Omni video generation interaction created",
            {"model": self.model, "interaction_id": getattr(interaction, "id", ""), "status": getattr(interaction, "status", None)},
        )
        interaction = await self._poll_until_done(interaction, progress)
        return await self._extract_video_output(interaction)

    async def _call_with_retries(self, operation: Callable[[], Awaitable[T]]) -> T:
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                return await operation()
            except ClientError as exc:
                if attempt == max_attempts - 1 or not _is_retryable_client_error(exc):
                    raise
                wait_time = self.retry_delay_seconds * (2 ** attempt)
                logging.warning(
                    "Google Omni API error (%s); retrying in %.1fs (attempt %d/%d)",
                    client_error_code(exc),
                    wait_time,
                    attempt + 1,
                    max_attempts,
                )
                await asyncio.sleep(wait_time)
        raise RuntimeError("Unreachable retry loop exit")

    async def _poll_until_done(self, interaction: Any, progress: Any) -> Any:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.max_wait_seconds if self.max_wait_seconds > 0 else None
        attempts = 0

        while getattr(interaction, "status", None) in _POLLING_STATUSES:
            if attempts >= self.max_poll_attempts or (deadline is not None and loop.time() >= deadline):
                raise TimeoutError(
                    f"Timed out waiting for {self.model} interaction {getattr(interaction, 'id', '')}"
                )
            attempts += 1
            _emit_progress(
                progress,
                "video_poll",
                f"Waiting for {self.model} video output",
                {"model": self.model, "interaction_id": getattr(interaction, "id", ""), "status": getattr(interaction, "status", None)},
            )
            await asyncio.sleep(self.poll_interval)
            interaction = await self._call_with_retries(
                lambda: self.client.aio.interactions.get(interaction.id)
            )

        status = getattr(interaction, "status", None)
        errors = getattr(interaction, "errors", None)
        if status in _FAILED_STATUSES or errors:
            raise RuntimeError(f"Video generation failed (status={status}): {errors}")
        return interaction

    async def _extract_video_output(self, interaction: Any) -> VideoOutput:
        video_content = getattr(interaction, "output_video", None)
        if video_content is None:
            video_content = _find_video_content(getattr(interaction, "steps", None) or [])
        if video_content is None:
            raise RuntimeError("Video generation completed but no video content was returned")

        raw_data = getattr(video_content, "data", None)
        if raw_data is not None:
            video_bytes = raw_data if isinstance(raw_data, bytes) else base64.b64decode(raw_data)
            return VideoOutput(fmt="bytes", ext="mp4", data=video_bytes)

        uri = getattr(video_content, "uri", None)
        if isinstance(uri, str) and uri:
            if uri.startswith(("http://", "https://")):
                return VideoOutput(fmt="url", ext="mp4", data=uri)
            video_bytes = await asyncio.to_thread(self.client.files.download, file=uri)
            return VideoOutput(fmt="bytes", ext="mp4", data=video_bytes)

        raise RuntimeError("Video generation returned video content without data or uri")


async def _build_input_payload(prompt: str, reference_image_paths: List[str]) -> Any:
    if not reference_image_paths:
        return prompt

    blocks: list[dict[str, Any]] = []
    for path_str in reference_image_paths:
        path = Path(path_str)
        mime_type = mimetypes.guess_type(path.name)[0] or "image/png"
        raw_bytes = await asyncio.to_thread(path.read_bytes)
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        blocks.append({"type": "image", "data": encoded, "mime_type": mime_type})

    prompt_text = prompt
    if len(reference_image_paths) == 2:
        prompt_text = (
            "(Use the first attached image as the starting frame and the second attached image as the ending frame.)\n"
            + prompt
        )
    blocks.append({"type": "text", "text": prompt_text})
    return blocks


def _find_video_content(steps: Any) -> Any:
    for step in reversed(list(steps)):
        if getattr(step, "type", None) != "model_output":
            continue
        for item in reversed(getattr(step, "content", None) or []):
            if getattr(item, "type", None) == "video":
                return item
    return None
