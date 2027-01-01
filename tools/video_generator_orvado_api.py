from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, List
from urllib.parse import quote
from uuid import uuid4

import aiohttp

from interfaces.video_output import VideoOutput
from utils.image import image_path_to_b64
from utils.rate_limiter import RateLimiter

ORVADO_DEFAULT_BASE_URL = "https://orvado.dev/v1"
ORVADO_DEFAULT_VIDEO_MODEL = "kling-4.0"

_STANDARD_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
_KLING_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "21:9")
_RUNWAY_TEXT_ASPECT_RATIOS = ("16:9", "9:16")

_TERMINAL_FAILURE_STATUSES = frozenset({
    "failed",
    "cancelled",
    "submission_unknown",
    "reconciliation_required",
})


@dataclass(frozen=True)
class _OrvadoVideoSpec:
    durations: tuple[int, ...] | None
    resolutions: tuple[str, ...] | None
    default_resolution: str
    text_aspect_ratios: tuple[str, ...] | None
    image_aspect_ratios: tuple[str, ...] | None
    supports_audio: bool
    supports_generate: bool
    image_roles: tuple[str, ...]
    max_input_images: int


_KLING_40_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(3, 31)),
    resolutions=("720p", "1080p"),
    default_resolution="720p",
    text_aspect_ratios=_KLING_ASPECT_RATIOS,
    image_aspect_ratios=_KLING_ASPECT_RATIOS,
    supports_audio=False,
    supports_generate=True,
    image_roles=("first_frame", "last_frame"),
    max_input_images=2,
)

_KLING_40_FLASH_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(3, 21)),
    resolutions=("720p",),
    default_resolution="720p",
    text_aspect_ratios=_KLING_ASPECT_RATIOS,
    image_aspect_ratios=(),
    supports_audio=False,
    supports_generate=True,
    image_roles=(),
    max_input_images=0,
)

_KLING_45_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(3, 16)),
    resolutions=("480p",),
    default_resolution="480p",
    text_aspect_ratios=_KLING_ASPECT_RATIOS,
    image_aspect_ratios=_KLING_ASPECT_RATIOS,
    supports_audio=False,
    supports_generate=True,
    image_roles=("first_frame", "last_frame"),
    max_input_images=2,
)

_SEEDANCE_26_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(4, 31)),
    resolutions=("720p", "1080p", "4k"),
    default_resolution="720p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame", "reference_image"),
    max_input_images=4,
)

_SEEDANCE_26_FLASH_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(4, 31)),
    resolutions=("720p", "1080p"),
    default_resolution="720p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame", "reference_image"),
    max_input_images=4,
)

_SEEDANCE_25_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(4, 31)),
    resolutions=("480p", "720p", "1080p"),
    default_resolution="720p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame"),
    max_input_images=2,
)

_SEEDANCE_20_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(5, 16)),
    resolutions=("480p", "720p", "1080p", "4k"),
    default_resolution="720p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame"),
    max_input_images=2,
)

_SEEDANCE_20_FAST_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(4, 16)),
    resolutions=("480p", "720p"),
    default_resolution="720p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame"),
    max_input_images=2,
)

_MAGI_2_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(4, 31)),
    resolutions=("1080p",),
    default_resolution="1080p",
    text_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame", "reference_image"),
    max_input_images=4,
)

_RUNWAY_45_SPEC = _OrvadoVideoSpec(
    durations=(5, 10),
    resolutions=("720p",),
    default_resolution="720p",
    text_aspect_ratios=_RUNWAY_TEXT_ASPECT_RATIOS,
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=False,
    supports_generate=True,
    image_roles=("first_frame",),
    max_input_images=1,
)

_RUNWAY_4_TURBO_SPEC = _OrvadoVideoSpec(
    durations=tuple(range(2, 11)),
    resolutions=("720p",),
    default_resolution="720p",
    text_aspect_ratios=(),
    image_aspect_ratios=_STANDARD_ASPECT_RATIOS,
    supports_audio=False,
    supports_generate=False,
    image_roles=("first_frame",),
    max_input_images=1,
)

_GENERIC_SPEC = _OrvadoVideoSpec(
    durations=None,
    resolutions=None,
    default_resolution="720p",
    text_aspect_ratios=None,
    image_aspect_ratios=None,
    supports_audio=True,
    supports_generate=True,
    image_roles=("first_frame", "last_frame", "reference_image"),
    max_input_images=4,
)

ORVADO_VIDEO_SPECS: dict[str, _OrvadoVideoSpec] = {
    "kling-4.0": _KLING_40_SPEC,
    "kling-4.0-flash": _KLING_40_FLASH_SPEC,
    "kling-4.5-preview": _KLING_45_SPEC,
    "kling-4.5-multi": _KLING_45_SPEC,
    "seedance-2.6": _SEEDANCE_26_SPEC,
    "seedance-2.6-flash": _SEEDANCE_26_FLASH_SPEC,
    "seedance-2.5": _SEEDANCE_25_SPEC,
    "seedance-2.0": _SEEDANCE_20_SPEC,
    "seedance-2.0-fast": _SEEDANCE_20_FAST_SPEC,
    "seedance-2.0-mini": _SEEDANCE_20_FAST_SPEC,
    "dreamina-seedance-2-6-261215": _SEEDANCE_26_SPEC,
    "dreamina-seedance-2-5-260628": _SEEDANCE_25_SPEC,
    "dreamina-seedance-2-0-260128": _SEEDANCE_20_SPEC,
    "dreamina-seedance-2-0-fast-260128": _SEEDANCE_20_FAST_SPEC,
    "dreamina-seedance-2-0-mini-260615": _SEEDANCE_20_FAST_SPEC,
    "magi-2": _MAGI_2_SPEC,
    "runway-gen-4.5": _RUNWAY_45_SPEC,
    "runway-gen-4-turbo": _RUNWAY_4_TURBO_SPEC,
}


class OrvadoVideoJobFailed(RuntimeError):
    """Definitive rejection or terminal task failure, not a transient transport error."""


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _env_optional_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any] | None = None) -> None:
    if progress is not None:
        progress(stage, message, metadata or {})


def _retryable_read(status: int) -> bool:
    return status in {408, 409, 425, 429} or 500 <= status < 600


def _encode_image_ref(reference: str) -> str:
    if reference.startswith(("https://", "http://", "data:")):
        return reference
    return image_path_to_b64(reference, mime=True)


def _build_video_payload(
    *,
    model: str,
    prompt: str,
    reference_image_paths: List[str],
    aspect_ratio: str | None,
    duration: Any = None,
    resolution: Any = None,
    generate_audio: Any = None,
) -> dict[str, Any]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Orvado video generation requires a non-empty prompt")

    spec = ORVADO_VIDEO_SPECS.get(model, _GENERIC_SPEC)
    references = list(reference_image_paths or [])

    if not spec.supports_generate and not references:
        raise ValueError(f"Orvado {model} requires a first_frame reference image")
    if len(references) > spec.max_input_images:
        if spec.max_input_images == 0:
            raise ValueError(f"Orvado {model} does not support input images")
        raise ValueError(
            f"Orvado {model} supports at most {spec.max_input_images} reference image"
            f"{'' if spec.max_input_images == 1 else 's'}"
        )

    raw_duration = duration if duration is not None else os.environ.get("VIMAX_ORVADO_VIDEO_DURATION", "5")
    try:
        parsed_duration = int(raw_duration)
        if isinstance(raw_duration, bool) or str(parsed_duration) != str(raw_duration).strip():
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"Orvado video duration must be a whole number of seconds, got {raw_duration!r}") from None
    if spec.durations is not None and parsed_duration not in spec.durations:
        raise ValueError(
            f"Orvado {model} does not support duration {parsed_duration}s; "
            f"supported values: {spec.durations[0]}-{spec.durations[-1]}s"
        )

    raw_resolution = (
        resolution
        if resolution is not None
        else os.environ.get("VIMAX_ORVADO_VIDEO_RESOLUTION") or spec.default_resolution
    )
    normalized_resolution = str(raw_resolution).strip().lower()
    if spec.resolutions is not None and normalized_resolution not in spec.resolutions:
        raise ValueError(
            f"Orvado {model} does not support resolution {raw_resolution!r}; "
            f"supported: {', '.join(spec.resolutions)}"
        )

    allowed_ratios = spec.image_aspect_ratios if references else spec.text_aspect_ratios
    if aspect_ratio and allowed_ratios is not None and aspect_ratio not in allowed_ratios:
        raise ValueError(
            f"Orvado {model} does not support aspect ratio {aspect_ratio!r}; "
            f"supported: {', '.join(allowed_ratios)}"
        )

    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "duration": parsed_duration,
        "resolution": normalized_resolution,
    }
    if aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio

    audio_setting = generate_audio if isinstance(generate_audio, bool) else _env_optional_bool("VIMAX_ORVADO_GENERATE_AUDIO")
    if spec.supports_audio and audio_setting is not None:
        payload["generate_audio"] = audio_setting

    if references:
        content: list[dict[str, Any]] = []
        for idx, ref in enumerate(references):
            role = "first_frame" if idx == 0 else "last_frame" if idx == 1 else "reference_image"
            if role not in spec.image_roles:
                raise ValueError(f"Orvado {model} does not support input image role {role!r}")
            content.append({
                "type": "image_url",
                "image_url": {"url": _encode_image_ref(ref)},
                "role": role,
            })
        payload["content"] = content

    return payload


def _extract_video_url(payload: dict[str, Any], task_id: str) -> str:
    result = payload.get("result")
    videos = result.get("videos") if isinstance(result, dict) else None
    if isinstance(videos, list) and videos and isinstance(videos[0], dict):
        url = videos[0].get("url")
        if isinstance(url, str) and url.strip():
            return url.strip()
    raise OrvadoVideoJobFailed(
        f"Orvado video generation completed without output video URL for task {task_id}"
    )


def _format_task_failure(payload: dict[str, Any], status: str, task_id: str) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        message = error.get("message") or f'task ended with status "{status}"'
        code_part = f" ({code})" if code else ""
        return f"Orvado video generation failed{code_part} for task {task_id}: {message}"
    return f'Orvado video generation failed for task {task_id}: task ended with status "{status}"'


class VideoGeneratorOrvadoAPI:
    """Generate videos through Orvado's Async Videos API (/v1/async/videos)."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = ORVADO_DEFAULT_VIDEO_MODEL,
        base_url: str = ORVADO_DEFAULT_BASE_URL,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.rate_limiter = rate_limiter

    def _resolve_api_key(self) -> str:
        key = self.api_key or os.environ.get("ORVADO_API_KEY", "").strip()
        if not key:
            raise ValueError(
                "Orvado API key is required; pass api_key or set the ORVADO_API_KEY environment variable."
            )
        return key

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str = "16:9",
        **kwargs: Any,
    ) -> VideoOutput:
        payload = _build_video_payload(
            model=self.model,
            prompt=prompt,
            reference_image_paths=list(reference_image_paths or []),
            aspect_ratio=aspect_ratio,
            duration=kwargs.get("duration"),
            resolution=kwargs.get("resolution"),
            generate_audio=kwargs.get("generate_audio"),
        )
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()
        return await self.submit_video(
            payload,
            progress=kwargs.get("progress"),
            on_submit=kwargs.get("on_submit"),
        )

    async def submit_video(
        self,
        payload: dict[str, Any],
        *,
        progress: Any = None,
        on_submit: Any = None,
    ) -> VideoOutput:
        """Submit a video task once with an idempotency key and wait for completion."""
        api_key = self._resolve_api_key()
        headers = self._headers(api_key, idempotency_key=f"vimax-{uuid4()}")
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)

        _emit_progress(
            progress,
            "video_create",
            f"Creating Orvado video generation task with {self.model}",
            {
                "model": self.model,
                "duration": payload.get("duration"),
                "resolution": payload.get("resolution"),
                "frame_count": len(payload.get("content", [])),
            },
        )

        create_status, create_payload = await _post_json(
            f"{self.base_url}/async/videos",
            headers=headers,
            payload=payload,
            timeout=timeout,
            hard_timeout_seconds=request_timeout_seconds,
        )
        if create_status >= 400:
            if 400 <= create_status < 500 and create_status != 408:
                raise OrvadoVideoJobFailed(
                    f"Orvado video create failed with HTTP {create_status}: {create_payload}"
                )
            raise RuntimeError(
                f"Orvado video create failed with HTTP {create_status}: {create_payload}"
            )

        task_id = create_payload.get("id") if isinstance(create_payload, dict) else None
        if not isinstance(task_id, str) or not task_id.strip():
            raise RuntimeError(f"Orvado video create response missing task id: {create_payload}")
        task_id = task_id.strip()

        if on_submit:
            on_submit(task_id)

        initial_status = create_payload.get("status")
        _emit_progress(
            progress,
            "video_task_created",
            "Orvado video generation task created",
            {"model": self.model, "task_id": task_id, "status": initial_status},
        )

        if initial_status == "completed":
            video_url = _extract_video_url(create_payload, task_id)
            return await self._finish_download(video_url, task_id, api_key, progress)
        if initial_status in _TERMINAL_FAILURE_STATUSES:
            raise OrvadoVideoJobFailed(_format_task_failure(create_payload, initial_status, task_id))

        return await self.poll_video(task_id, progress=progress, initial=create_payload)

    async def poll_video(
        self,
        task_id: str,
        *,
        progress: Any = None,
        initial: dict[str, Any] | None = None,
    ) -> VideoOutput:
        api_key = self._resolve_api_key()
        headers = self._headers(api_key)
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        query_timeout_seconds = _env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0)
        poll_interval_seconds = _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 5.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)
        poll_url = f"{self.base_url}/async/videos/{quote(task_id, safe='')}"

        deadline = (
            asyncio.get_running_loop().time() + query_timeout_seconds
            if query_timeout_seconds > 0
            else None
        )
        last_status = (initial or {}).get("status")
        last_error: str | None = None

        while deadline is None or asyncio.get_running_loop().time() < deadline:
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
                    raise RuntimeError(
                        f"Orvado video poll failed with HTTP {poll_status} for task {task_id}"
                    )
                elif not isinstance(poll_payload, dict) or not isinstance(poll_payload.get("status"), str):
                    last_error = f"HTTP {poll_status}: invalid status response"
                else:
                    last_error = None

            if last_error:
                _emit_progress(
                    progress,
                    "video_query_error",
                    "Orvado video status read failed",
                    {"model": self.model, "task_id": task_id, "error": last_error},
                )
                continue

            status = poll_payload["status"]
            last_status = status
            _emit_progress(
                progress,
                "video_status",
                f"Orvado video generation status: {status}",
                {"model": self.model, "task_id": task_id, "status": status},
            )

            if status == "completed":
                video_url = _extract_video_url(poll_payload, task_id)
                return await self._finish_download(video_url, task_id, api_key, progress)
            if status in _TERMINAL_FAILURE_STATUSES:
                raise OrvadoVideoJobFailed(_format_task_failure(poll_payload, status, task_id))
            if status not in {"queued", "running"}:
                raise OrvadoVideoJobFailed(
                    f"Orvado video status response has unknown status {status!r} for task {task_id}"
                )

        raise RuntimeError(
            f"Orvado video generation timed out after {query_timeout_seconds:g}s for task {task_id}; "
            f"last_status={last_status}; last_error={last_error}"
        )

    async def _finish_download(
        self,
        video_url: str,
        task_id: str,
        api_key: str,
        progress: Any,
    ) -> VideoOutput:
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        poll_interval_seconds = _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 5.0)
        _emit_progress(
            progress,
            "video_download_start",
            "Downloading Orvado video output",
            {"model": self.model, "task_id": task_id},
        )
        data = await self._download_video(
            video_url,
            task_id,
            api_key,
            request_timeout_seconds,
            poll_interval_seconds,
            progress,
        )
        _emit_progress(
            progress,
            "video_completed",
            "Orvado video generation completed and downloaded",
            {"model": self.model, "task_id": task_id},
        )
        return VideoOutput(fmt="bytes", ext="mp4", data=data)

    async def _download_video(
        self,
        url: str,
        task_id: str,
        api_key: str,
        request_timeout: float,
        interval: float,
        progress: Any,
    ) -> bytes:
        # Retry only the GET for the finished clip, never the creation request.
        headers = {"Authorization": f"Bearer {api_key}"} if url.startswith(self.base_url + "/") else {}
        timeout = aiohttp.ClientTimeout(total=request_timeout)
        error = "empty response"
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(min(interval, 2 ** (attempt - 1)))
            try:
                status, data = await _get_bytes(
                    url,
                    headers=headers,
                    timeout=timeout,
                    hard_timeout_seconds=request_timeout,
                )
            except (aiohttp.ClientError, TimeoutError) as exc:
                error = type(exc).__name__
            else:
                if 200 <= status < 300 and data:
                    return data
                error = f"HTTP {status}"
                if status >= 400 and not _retryable_read(status):
                    break
            _emit_progress(
                progress,
                "video_download_error",
                "Orvado video download failed",
                {"model": self.model, "task_id": task_id, "error": error, "attempt": attempt + 1},
            )
        raise RuntimeError(f"Orvado video content download failed with {error} for task {task_id}")

    def _headers(self, api_key: str, *, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers


async def _post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
) -> tuple[int, Any]:
    async def request() -> tuple[int, Any]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, headers=headers, json=payload, allow_redirects=False) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = {"message": await response.text()}
                return response.status, body

    return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)


async def _get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
) -> tuple[int, dict[str, Any] | None]:
    async def request() -> tuple[int, dict[str, Any] | None]:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                try:
                    payload = await response.json(content_type=None)
                except ValueError:
                    return response.status, None
                return response.status, payload if isinstance(payload, dict) else None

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
