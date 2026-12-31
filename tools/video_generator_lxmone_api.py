from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import os
import re
from typing import Any, List
from urllib.parse import quote, urljoin, urlsplit
import uuid

import aiohttp

from interfaces.video_output import VideoOutput
from utils.image import image_path_to_b64
from utils.rate_limiter import RateLimiter
from utils.text import sanitize_error_text

LXMONE_DEFAULT_BASE_URL = "https://lxmone.xyz/v1"
LXMONE_DEFAULT_VIDEO_MODEL = "seedance-2.6-flash"
LXMONE_VIDEO_MODELS: tuple[str, ...] = (
    "seedance-2.6-flash",
    "seedance-2.6",
    "wan3.0-video",
    "kling-4.5-preview",
    "pixverse-v7",
    "happywan",
)

TERMINAL_FAILURE_STATUSES = frozenset(
    {
        "failed",
        "unverified",
        "cancelled",
        "canceled",
        "expired",
        "rejected",
    }
)
COMPLETED_STATUSES = frozenset({"completed", "succeeded"})

_SIX_RATIOS = frozenset({"16:9", "9:16", "1:1", "4:3", "3:4", "21:9"})
_WAN_RATIOS = frozenset({"16:9", "9:16", "1:1", "4:3", "3:4", "auto"})

_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "seedance-2.6-flash": {
        "min_seconds": 4,
        "max_seconds": 30,
        "default_seconds": 5,
        "resolutions": ("480p", "720p", "1080p"),
        "default_resolution": "720p",
        "aspect_ratios": _SIX_RATIOS,
        "max_reference_images": 10,
        "duration_field": "duration",
    },
    "seedance-2.6": {
        "min_seconds": 4,
        "max_seconds": 30,
        "default_seconds": 5,
        "resolutions": ("720p", "1080p", "4K"),
        "default_resolution": "720p",
        "aspect_ratios": _SIX_RATIOS,
        "max_reference_images": 30,
        "duration_field": "duration",
    },
    "wan3.0-video": {
        "min_seconds": 4,
        "max_seconds": 30,
        "default_seconds": 5,
        "resolutions": ("480p", "720p", "1080p"),
        "default_resolution": "720p",
        "aspect_ratios": _WAN_RATIOS,
        "max_reference_images": 10,
        "duration_field": "duration",
    },
    "kling-4.5-preview": {
        "min_seconds": 10,
        "max_seconds": 45,
        "default_seconds": 10,
        "resolutions": ("480p", "1080p"),
        "default_resolution": "480p",
        "aspect_ratios": _SIX_RATIOS,
        "max_reference_images": 2,
        "duration_field": "duration",
    },
    "pixverse-v7": {
        "min_seconds": 4,
        "max_seconds": 60,
        "default_seconds": 5,
        "resolutions": ("480p", "720p", "1080p", "2K"),
        "default_resolution": "720p",
        "aspect_ratios": _SIX_RATIOS,
        "max_reference_images": 30,
        "duration_field": "duration",
    },
    "happywan": {
        "min_seconds": 4,
        "max_seconds": 45,
        "default_seconds": 5,
        "resolutions": ("480p", "720p", "1080p"),
        "default_resolution": "720p",
        "aspect_ratios": _SIX_RATIOS,
        "max_reference_images": 50,
        "duration_field": "seconds",
    },
}

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_TRANSIENT_POLL_STATUSES = frozenset({408, 500, 502, 503, 504})
_MAX_REDIRECTS = 5
_MAX_BACKOFF_SECONDS = 60.0
_JOB_ID_FORBIDDEN_RE = re.compile(r"[\s/?#\\]")


class LxmoneVideoJobFailed(RuntimeError):
    """Definitive rejection or terminal failure on lxmone.xyz; do not resubmit blindly."""


def _validate_https_url(url: str, *, label: str = "URL") -> str:
    cleaned = (url or "").strip()
    parts = urlsplit(cleaned)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError(f"{label} must be a valid HTTPS URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError(f"{label} must not contain embedded credentials")
    return cleaned


def _url_origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def _redact(value: Any, api_key: str = "") -> str:
    text = str(value)
    if api_key:
        text = text.replace(api_key, "<redacted>")
    return sanitize_error_text(text)


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any] | None = None) -> None:
    if progress is not None:
        progress(stage, message, metadata or {})


def _validate_job_id(job_id: Any) -> str:
    if not isinstance(job_id, str) or not job_id.strip():
        raise RuntimeError("lxmone.xyz video create response missing valid task id")
    cleaned = job_id.strip()
    if ".." in cleaned or _JOB_ID_FORBIDDEN_RE.search(cleaned):
        raise ValueError("Invalid lxmone.xyz video task id")
    return cleaned


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        return min(_MAX_BACKOFF_SECONDS, max(0.0, float(raw)))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return min(_MAX_BACKOFF_SECONDS, max(0.0, delta))
    except (TypeError, ValueError):
        return None


def _validate_mp4_bytes(data: bytes) -> None:
    if not data or len(data) < 12:
        raise ValueError("Downloaded video payload is too small to be a valid MP4 file")
    leading = data[:64].lstrip()
    if leading.startswith((b"<", b"{", b"[")):
        raise ValueError("Downloaded video payload appears to be text/HTML/JSON rather than MP4")
    if data[4:8] != b"ftyp":
        raise ValueError("Downloaded video payload is missing ISO BMFF/MP4 'ftyp' header")
    box_size = int.from_bytes(data[:4], "big")
    if box_size == 1:
        if len(data) < 16:
            raise ValueError("Downloaded MP4 header has truncated 64-bit box size")
    elif box_size < 12:
        raise ValueError(f"Downloaded MP4 header has invalid ftyp box size ({box_size})")


class VideoGeneratorLxmoneAPI:
    """Generate videos via the lxmone.xyz async Videos API (/v1/videos)."""

    def __init__(
        self,
        api_key: str = "",
        model: str = LXMONE_DEFAULT_VIDEO_MODEL,
        base_url: str = LXMONE_DEFAULT_BASE_URL,
        duration: int | None = None,
        resolution: str | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._explicit_api_key = (api_key or "").strip()
        self.model = model
        self.base_url = _validate_https_url(base_url, label="lxmone.xyz base_url").rstrip("/")
        self.duration = duration
        self.resolution = resolution
        self.rate_limiter = rate_limiter

    @property
    def api_key(self) -> str:
        return self._explicit_api_key or os.environ.get("LXMONE_API_KEY", "").strip()

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str = "16:9",
        duration: int | None = None,
        resolution: str | None = None,
        **kwargs: Any,
    ) -> VideoOutput:
        key = self.api_key
        if not key:
            raise ValueError("LXMONE_API_KEY or api_key is required for lxmone.xyz video generation")

        references = list(reference_image_paths or [])
        payload = _build_video_payload(
            model=self.model,
            prompt=prompt,
            reference_image_paths=references,
            aspect_ratio=aspect_ratio,
            duration=duration if duration is not None else self.duration,
            resolution=resolution if resolution is not None else self.resolution,
        )

        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        return await self.submit_video(
            payload,
            progress=kwargs.get("progress"),
            on_submit=kwargs.get("on_submit"),
            idempotency_key=kwargs.get("idempotency_key"),
        )

    async def submit_video(
        self,
        payload: dict[str, Any],
        *,
        progress: Any = None,
        on_submit: Any = None,
        idempotency_key: str | None = None,
    ) -> VideoOutput:
        """Submit a billable video generation request once with an Idempotency-Key."""
        key = self.api_key
        if not key:
            raise ValueError("LXMONE_API_KEY or api_key is required for lxmone.xyz video generation")

        idem_key = (idempotency_key or "").strip() or uuid.uuid4().hex
        headers = {
            **self._headers(key),
            "Idempotency-Key": idem_key,
        }
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)

        _emit_progress(
            progress,
            "video_create",
            f"Creating lxmone.xyz video generation task with {self.model}",
            {
                "model": self.model,
                "duration": payload.get("duration", payload.get("seconds")),
                "resolution": payload.get("resolution"),
                "reference_count": len(payload.get("reference_images", [])),
            },
        )

        # Single-attempt billable POST; never retry automatically and never follow redirects.
        create_status, create_payload, _ = await _post_json(
            f"{self.base_url}/videos",
            headers=headers,
            payload=payload,
            timeout=timeout,
            hard_timeout_seconds=request_timeout_seconds,
            api_key=key,
        )
        if create_status in _REDIRECT_STATUSES:
            raise RuntimeError(
                _redact(f"lxmone.xyz video create returned unexpected HTTP {create_status} redirect", key)
            )
        if create_status >= 400:
            safe_msg = _redact(
                f"lxmone.xyz video create failed with HTTP {create_status}: {create_payload}",
                key,
            )
            if 400 <= create_status < 500 and create_status != 408:
                raise LxmoneVideoJobFailed(safe_msg)
            raise RuntimeError(safe_msg)

        if not isinstance(create_payload, dict):
            raise RuntimeError(_redact(f"lxmone.xyz video create returned non-JSON object: {create_payload}", key))

        raw_job_id = create_payload.get("id") or create_payload.get("task_id") or create_payload.get("request_id")
        job_id = _validate_job_id(raw_job_id)

        if on_submit is not None:
            on_submit(job_id)

        _emit_progress(
            progress,
            "video_task_created",
            "lxmone.xyz video generation task created",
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
        key = self.api_key
        if not key:
            raise ValueError("LXMONE_API_KEY or api_key is required for lxmone.xyz video generation")

        safe_job_id = _validate_job_id(job_id)
        encoded_job_id = quote(safe_job_id, safe=":-_.")
        auth_headers = self._auth_headers(key)
        request_timeout_seconds = _env_float("VIMAX_VIDEO_REQUEST_TIMEOUT_SECONDS", 60.0)
        query_timeout_seconds = _env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0)
        poll_interval_seconds = _env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 10.0)
        timeout = aiohttp.ClientTimeout(total=request_timeout_seconds)

        poll_url = f"{self.base_url}/videos/{encoded_job_id}"
        content_url = f"{self.base_url}/videos/{encoded_job_id}/content"
        base_origin = _url_origin(self.base_url)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + query_timeout_seconds if query_timeout_seconds > 0 else None
        last_payload: Any = initial or {}
        last_status = last_payload.get("status") if isinstance(last_payload, dict) else None
        next_delay = poll_interval_seconds
        backoff_attempt = 0
        content_backoff_attempt = 0

        while deadline is None or loop.time() < deadline:
            await asyncio.sleep(next_delay)
            next_delay = poll_interval_seconds

            try:
                poll_status, poll_payload, poll_headers = await _get_json(
                    poll_url,
                    headers=auth_headers,
                    timeout=timeout,
                    hard_timeout_seconds=request_timeout_seconds,
                    api_key=key,
                )
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                backoff_attempt += 1
                next_delay = _backoff_delay(backoff_attempt, poll_interval_seconds)
                logging.warning("lxmone.xyz video poll transient error for %s: %s", safe_job_id, _redact(exc, key))
                continue

            if poll_status in _REDIRECT_STATUSES:
                raise RuntimeError(
                    _redact(f"lxmone.xyz video poll returned unexpected HTTP {poll_status} redirect", key)
                )

            if poll_status == 429:
                backoff_attempt += 1
                retry_after = _parse_retry_after(_header_ci(poll_headers, "Retry-After"))
                next_delay = (
                    retry_after
                    if retry_after is not None
                    else _backoff_delay(backoff_attempt, poll_interval_seconds)
                )
                logging.warning(
                    "lxmone.xyz video poll rate limited (429) for %s; backing off %.2fs",
                    safe_job_id,
                    next_delay,
                )
                continue

            if poll_status == 409:
                backoff_attempt += 1
                next_delay = _backoff_delay(backoff_attempt, poll_interval_seconds)
                logging.info(
                    "lxmone.xyz video poll returned 409 (pending/not ready) for %s; backing off %.2fs",
                    safe_job_id,
                    next_delay,
                )
                continue

            if poll_status in _TRANSIENT_POLL_STATUSES:
                backoff_attempt += 1
                next_delay = _backoff_delay(backoff_attempt, poll_interval_seconds)
                logging.warning(
                    "lxmone.xyz video poll transient HTTP %s for %s; backing off %.2fs",
                    poll_status,
                    safe_job_id,
                    next_delay,
                )
                continue

            if poll_status >= 400:
                raise LxmoneVideoJobFailed(
                    _redact(
                        f"lxmone.xyz video poll failed with HTTP {poll_status} for job {safe_job_id}: {poll_payload}",
                        key,
                    )
                )

            backoff_attempt = 0
            last_payload = poll_payload
            status_raw = poll_payload.get("status") if isinstance(poll_payload, dict) else ""
            status = str(status_raw or "").strip().lower()
            last_status = status

            _emit_progress(
                progress,
                "video_status",
                f"lxmone.xyz video generation status: {status}",
                {"model": self.model, "job_id": safe_job_id, "status": status},
            )

            if status in TERMINAL_FAILURE_STATUSES:
                detail = (
                    poll_payload.get("error") if isinstance(poll_payload, dict) and poll_payload.get("error") else poll_payload
                )
                extra = " Preserve this job_id and do not resubmit automatically." if status == "unverified" else ""
                raise LxmoneVideoJobFailed(
                    _redact(
                        f"lxmone.xyz video generation {status} for job {safe_job_id}: {detail}.{extra}",
                        key,
                    )
                )

            if status in COMPLETED_STATUSES:
                _emit_progress(
                    progress,
                    "video_download_start",
                    "Downloading lxmone.xyz video output",
                    {"model": self.model, "job_id": safe_job_id},
                )
                data, retry_wait = await self._download_completed_video(
                    poll_payload=poll_payload,
                    content_url=content_url,
                    base_origin=base_origin,
                    auth_headers=auth_headers,
                    timeout=timeout,
                    hard_timeout_seconds=request_timeout_seconds,
                    api_key=key,
                    poll_interval_seconds=poll_interval_seconds,
                    backoff_attempt=content_backoff_attempt + 1,
                )
                if retry_wait is not None:
                    content_backoff_attempt += 1
                    next_delay = retry_wait
                    continue

                _validate_mp4_bytes(data)
                _emit_progress(
                    progress,
                    "video_completed",
                    "lxmone.xyz video generation completed and downloaded",
                    {"model": self.model, "job_id": safe_job_id},
                )
                return VideoOutput(fmt="bytes", ext="mp4", data=data)

        raise RuntimeError(
            _redact(
                f"lxmone.xyz video generation timed out after {query_timeout_seconds:g}s "
                f"for job {safe_job_id}; last_status={last_status}; last_payload={last_payload}",
                key,
            )
        )

    async def _download_completed_video(
        self,
        *,
        poll_payload: Any,
        content_url: str,
        base_origin: tuple[str, str, int],
        auth_headers: dict[str, str],
        timeout: aiohttp.ClientTimeout,
        hard_timeout_seconds: float,
        api_key: str,
        poll_interval_seconds: float,
        backoff_attempt: int,
    ) -> tuple[bytes, float | None]:
        direct_url = _extract_direct_video_url(poll_payload)
        if direct_url is not None:
            try:
                dl_status, dl_bytes, _ = await _download_bytes(
                    direct_url,
                    base_origin=base_origin,
                    auth_headers=auth_headers,
                    timeout=timeout,
                    hard_timeout_seconds=hard_timeout_seconds,
                    api_key=api_key,
                )
                if 200 <= dl_status < 300:
                    _validate_mp4_bytes(dl_bytes)
                    return dl_bytes, None
                logging.warning(
                    "Direct video URL returned HTTP %s; falling back to /content endpoint",
                    dl_status,
                )
            except Exception as exc:
                logging.warning(
                    "Direct video download failed (%s); falling back to /content endpoint",
                    _redact(exc, api_key),
                )

        dl_status, dl_bytes, dl_headers = await _download_bytes(
            content_url,
            base_origin=base_origin,
            auth_headers=auth_headers,
            timeout=timeout,
            hard_timeout_seconds=hard_timeout_seconds,
            api_key=api_key,
        )
        if dl_status == 409:
            return b"", _backoff_delay(backoff_attempt, poll_interval_seconds)
        if dl_status == 429:
            retry_after = _parse_retry_after(_header_ci(dl_headers, "Retry-After"))
            return b"", (
                retry_after
                if retry_after is not None
                else _backoff_delay(backoff_attempt, poll_interval_seconds)
            )
        if dl_status >= 400:
            snippet = dl_bytes[:300].decode("utf-8", errors="replace")
            raise RuntimeError(
                _redact(f"lxmone.xyz video content download failed with HTTP {dl_status}: {snippet}", api_key)
            )
        return dl_bytes, None

    def _auth_headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}

    def _headers(self, key: str) -> dict[str, str]:
        return {
            **self._auth_headers(key),
            "Content-Type": "application/json",
        }


def _header_ci(headers: dict[str, str], name: str) -> str | None:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return val
    return None


def _backoff_delay(attempt: int, base_interval: float) -> float:
    base = max(0.5, base_interval) if base_interval > 0 else 0.0
    if base == 0.0:
        return 0.0
    return min(_MAX_BACKOFF_SECONDS, base * (2 ** min(attempt - 1, 4)))


def _extract_direct_video_url(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    candidates: list[Any] = [
        payload.get("url"),
        payload.get("video_url"),
    ]
    metadata = payload.get("metadata")
    if isinstance(metadata, dict):
        candidates.append(metadata.get("direct_url"))
    unsigned = payload.get("unsigned_urls")
    if isinstance(unsigned, list) and unsigned:
        candidates.append(unsigned[0])
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip().lower().startswith("https://"):
            try:
                return _validate_https_url(candidate, label="Direct video URL")
            except ValueError:
                continue
    return None


def _build_video_payload(
    *,
    model: str,
    prompt: str,
    reference_image_paths: List[str],
    aspect_ratio: str,
    duration: int | None,
    resolution: str | None,
) -> dict[str, Any]:
    spec = _MODEL_SPECS.get(model)
    resolved_duration = _resolve_duration(model, duration, spec)
    resolved_resolution = _resolve_resolution(model, resolution, spec)

    if spec is not None:
        if aspect_ratio not in spec["aspect_ratios"]:
            raise ValueError(f"{model} does not support aspect ratio {aspect_ratio!r}")
        max_refs = spec["max_reference_images"]
        if len(reference_image_paths) > max_refs:
            raise ValueError(f"{model} supports at most {max_refs} reference images")
        duration_field = spec["duration_field"]
    else:
        duration_field = "duration"

    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        duration_field: resolved_duration,
        "resolution": resolved_resolution,
        "aspect_ratio": aspect_ratio,
    }

    if reference_image_paths:
        payload["reference_images"] = [_encode_reference_image(path) for path in reference_image_paths]

    return payload


def _resolve_duration(model: str, explicit: int | None, spec: dict[str, Any] | None) -> int:
    raw = explicit
    if raw is None:
        env_raw = os.environ.get("VIMAX_LXMONE_VIDEO_DURATION", "").strip()
        if env_raw:
            if not re.fullmatch(r"\d+", env_raw):
                raise ValueError(f"{model} requires a whole-number duration in seconds, got {env_raw!r}")
            raw = int(env_raw)
        else:
            raw = spec["default_seconds"] if spec is not None else 5

    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{model} requires an integer duration in seconds, got {raw!r}")

    if spec is not None:
        low, high = spec["min_seconds"], spec["max_seconds"]
        if not (low <= raw <= high):
            raise ValueError(f"{model} requires a duration of {low} to {high} whole seconds, got {raw!r}")
    elif raw <= 0:
        raise ValueError(f"{model} requires a positive integer duration in seconds, got {raw!r}")

    return raw


def _resolve_resolution(model: str, explicit: str | None, spec: dict[str, Any] | None) -> str:
    value = explicit
    if not value:
        env_val = os.environ.get("VIMAX_LXMONE_VIDEO_RESOLUTION", "").strip()
        value = env_val or (spec["default_resolution"] if spec is not None else "720p")

    if spec is not None and value not in spec["resolutions"]:
        allowed = ", ".join(spec["resolutions"])
        raise ValueError(f"{model} requires one of {allowed} resolution, got {value!r}")
    return value


def _encode_reference_image(path: str) -> str:
    stripped = (path or "").strip()
    lower = stripped.lower()
    if lower.startswith("https://"):
        return _validate_https_url(stripped, label="Reference image URL")
    if lower.startswith("http://"):
        raise ValueError("Reference image URL must use HTTPS")
    if lower.startswith("data:"):
        return stripped
    return image_path_to_b64(stripped, mime=True)


async def _post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
    api_key: str = "",
) -> tuple[int, Any, dict[str, str]]:
    _validate_https_url(url, label="lxmone.xyz video create URL")

    async def request() -> tuple[int, Any, dict[str, str]]:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(url, headers=headers, json=payload, allow_redirects=False) as response:
                text = await response.text()
                try:
                    body: Any = json.loads(text)
                except json.JSONDecodeError:
                    body = {"message": text}
                return response.status, body, dict(response.headers)

    try:
        return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)
    except aiohttp.ClientError as exc:
        raise aiohttp.ClientError(_redact(exc, api_key)) from None


async def _get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
    api_key: str = "",
) -> tuple[int, Any, dict[str, str]]:
    _validate_https_url(url, label="lxmone.xyz video poll URL")

    async def request() -> tuple[int, Any, dict[str, str]]:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.get(url, headers=headers, allow_redirects=False) as response:
                text = await response.text()
                try:
                    body: Any = json.loads(text)
                except json.JSONDecodeError:
                    body = {"message": text}
                return response.status, body, dict(response.headers)

    try:
        return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)
    except aiohttp.ClientError as exc:
        raise aiohttp.ClientError(_redact(exc, api_key)) from None


async def _download_bytes(
    url: str,
    *,
    base_origin: tuple[str, str, int],
    auth_headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    hard_timeout_seconds: float,
    api_key: str = "",
    max_redirects: int = _MAX_REDIRECTS,
) -> tuple[int, bytes, dict[str, str]]:
    current_url = _validate_https_url(url, label="Video download URL")
    allow_auth = _url_origin(current_url) == base_origin

    async def request() -> tuple[int, bytes, dict[str, str]]:
        nonlocal current_url, allow_auth
        for _ in range(max_redirects + 1):
            same_origin = _url_origin(current_url) == base_origin
            allow_auth = allow_auth and same_origin
            req_headers = dict(auth_headers) if allow_auth else {}

            # trust_env=False strips .netrc credentials and ambient proxy auth on downloads.
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
                async with session.get(current_url, headers=req_headers, allow_redirects=False) as response:
                    if response.status in _REDIRECT_STATUSES:
                        location = response.headers.get("Location")
                        if not location:
                            raise RuntimeError(
                                _redact(
                                    f"Video download redirect HTTP {response.status} missing Location header",
                                    api_key,
                                )
                            )
                        current_url = _validate_https_url(
                            urljoin(current_url, location),
                            label="Video redirect URL",
                        )
                        continue
                    return response.status, await response.read(), dict(response.headers)

        raise RuntimeError(f"Video download exceeded maximum redirect hops ({max_redirects})")

    try:
        return await asyncio.wait_for(request(), timeout=hard_timeout_seconds + 5)
    except aiohttp.ClientError as exc:
        raise aiohttp.ClientError(_redact(exc, api_key)) from None
