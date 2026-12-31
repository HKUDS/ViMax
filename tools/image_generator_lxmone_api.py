from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from io import BytesIO
from typing import Any, List
from urllib.parse import urljoin, urlsplit

import aiohttp
from PIL import Image
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from interfaces.image_output import ImageOutput
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from utils.image import image_path_to_b64
from utils.rate_limiter import RateLimiter
from utils.retry import after_func
from utils.text import sanitize_error_text

LXMONE_DEFAULT_BASE_URL = "https://lxmone.xyz/v1"
LXMONE_DEFAULT_IMAGE_MODEL = "seedream-5.5"
LXMONE_IMAGE_MODELS: tuple[str, ...] = (
    "seedream-5.5",
    "nano-banana-3",
    "gpt-image-2.6",
)

_SIX_RATIOS = frozenset({"1:1", "16:9", "9:16", "4:3", "3:4", "21:9"})
_NANO_BANANA_3_RATIOS = frozenset(
    {
        "16:9",
        "9:16",
        "1:1",
        "4:3",
        "3:4",
        "21:9",
        "2:3",
        "3:2",
        "4:5",
        "5:4",
        "1:4",
        "4:1",
        "1:8",
        "8:1",
    }
)

_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "seedream-5.5": {
        "resolutions": frozenset({"1K", "2K"}),
        "aspect_ratios": _SIX_RATIOS,
        "max_references": 9,
    },
    "nano-banana-3": {
        "resolutions": frozenset({"1K", "2K", "4K", "8K"}),
        "aspect_ratios": _NANO_BANANA_3_RATIOS,
        "max_references": 14,
    },
    "gpt-image-2.6": {
        "resolutions": frozenset({"1K", "2K", "4K"}),
        "aspect_ratios": _SIX_RATIOS,
        "max_references": 10,
    },
}

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5


class LxmoneImageAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any, *, api_key: str = "") -> None:
        self.status_code = status_code
        safe_payload = _redact(payload, api_key)
        super().__init__(f"lxmone.xyz image generation failed with HTTP {status_code}: {safe_payload}")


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


def _request_timeout_seconds() -> float:
    raw = os.environ.get("VIMAX_IMAGE_REQUEST_TIMEOUT_SECONDS", "300")
    try:
        return max(1.0, float(raw))
    except ValueError:
        return 300.0


def _is_retryable_image_error(exc: BaseException) -> bool:
    if isinstance(exc, LxmoneImageAPIError):
        return exc.status_code in {408, 409, 425, 429} or exc.status_code >= 500
    if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError)):
        return True
    return isinstance(exc, ValueError) and "portrait-oriented" in str(exc)


class ImageGeneratorLxmoneAPI:
    """Generate and edit images via the lxmone.xyz OpenAI-compatible Images API."""

    def __init__(
        self,
        api_key: str = "",
        model: str = LXMONE_DEFAULT_IMAGE_MODEL,
        base_url: str = LXMONE_DEFAULT_BASE_URL,
        size: str | None = None,
        response_format: str = "b64_json",
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._explicit_api_key = (api_key or "").strip()
        self.model = model
        self.base_url = _validate_https_url(base_url, label="lxmone.xyz base_url").rstrip("/")
        self.size = size
        self.response_format = response_format
        self.rate_limiter = rate_limiter

    @property
    def api_key(self) -> str:
        return self._explicit_api_key or os.environ.get("LXMONE_API_KEY", "").strip()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception(_is_retryable_image_error),
        after=after_func,
        reraise=True,
    )
    async def generate_single_image(
        self,
        prompt: str,
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str | None = "16:9",
        **kwargs: Any,
    ) -> ImageOutput:
        key = self.api_key
        if not key:
            raise ValueError("LXMONE_API_KEY or api_key is required for lxmone.xyz image generation")

        references = list(reference_image_paths or [])
        spec = _MODEL_SPECS.get(self.model)
        if spec is not None:
            max_refs = spec["max_references"]
            if len(references) > max_refs:
                raise ValueError(f"{self.model} supports at most {max_refs} reference images")
            if aspect_ratio and aspect_ratio not in spec["aspect_ratios"]:
                raise ValueError(f"{self.model} does not support aspect ratio {aspect_ratio!r}")
            resolution = kwargs.get("resolution")
            if resolution is not None and resolution not in spec["resolutions"]:
                raise ValueError(
                    f"{self.model} requires one of {sorted(spec['resolutions'])} resolution, got {resolution!r}"
                )

        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        enforce_landscape = landscape_guard_requested(
            size=kwargs.get("size", self.size),
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        )
        request_prompt = _prompt_with_landscape_requirement(prompt, aspect_ratio) if enforce_landscape else prompt

        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": request_prompt,
            "n": 1,
            "response_format": kwargs.get("response_format", self.response_format),
        }
        size = kwargs.get("size", self.size)
        if size:
            payload["size"] = size
        if aspect_ratio:
            payload["aspect_ratio"] = aspect_ratio
        if kwargs.get("resolution") is not None:
            payload["resolution"] = kwargs["resolution"]

        if references:
            payload["images"] = [_encode_reference_image(path) for path in references]
            endpoint = f"{self.base_url}/images/edits"
        else:
            endpoint = f"{self.base_url}/images/generations"

        progress = kwargs.get("progress")
        _emit_progress(
            progress,
            "image_generation",
            f"Generating image with lxmone.xyz ({self.model})",
            {"model": self.model, "reference_count": len(references)},
        )

        timeout = aiohttp.ClientTimeout(total=_request_timeout_seconds())
        status, response = await _post_json(
            endpoint,
            headers=self._headers(key),
            payload=payload,
            timeout=timeout,
            api_key=key,
        )
        if status in _REDIRECT_STATUSES:
            raise RuntimeError(
                _redact(f"lxmone.xyz image API returned unexpected HTTP {status} redirect", key)
            )
        if status >= 400:
            raise LxmoneImageAPIError(status, response, api_key=key)

        image, extension = await _decode_image_response(
            response,
            base_url=self.base_url,
            auth_headers=self._auth_headers(key),
            timeout=timeout,
            api_key=key,
        )
        if enforce_landscape:
            ensure_not_portrait(image)
        _emit_progress(
            progress,
            "image_completed",
            "lxmone.xyz image generation completed",
            {"model": self.model, "width": image.width, "height": image.height},
        )
        return ImageOutput(fmt="pil", ext=extension, data=image)

    def _auth_headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}

    def _headers(self, key: str) -> dict[str, str]:
        return {
            **self._auth_headers(key),
            "Content-Type": "application/json",
        }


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


def _prompt_with_landscape_requirement(prompt: str, aspect_ratio: str | None) -> str:
    ratio = aspect_ratio or "16:9"
    return (
        f"{prompt}\n\nComposition requirement: create a landscape image with an approximate "
        f"{ratio} aspect ratio; the width must be greater than the height."
    )


async def _decode_image_response(
    payload: Any,
    *,
    base_url: str,
    auth_headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    api_key: str = "",
) -> tuple[Image.Image, str]:
    data = payload.get("data") if isinstance(payload, dict) else None
    item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if item is None:
        raise ValueError(_redact(f"lxmone.xyz image response missing data[0]: {payload}", api_key))

    encoded = item.get("b64_json")
    raw: bytes | None = None
    if isinstance(encoded, str) and encoded:
        if encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[-1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("lxmone.xyz image response contained invalid base64 image data") from exc
    else:
        url = item.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError(
                _redact(f"lxmone.xyz image response missing data[0].b64_json and data[0].url: {payload}", api_key)
            )
        dl_status, dl_bytes = await _download_image_bytes(
            url,
            base_origin=_url_origin(base_url),
            auth_headers=auth_headers,
            timeout=timeout,
            api_key=api_key,
        )
        if dl_status >= 400:
            raise LxmoneImageAPIError(dl_status, dl_bytes[:300].decode("utf-8", errors="replace"), api_key=api_key)
        raw = dl_bytes

    try:
        with Image.open(BytesIO(raw)) as opened:
            opened.load()
            fmt = (opened.format or "PNG").upper()
            image = opened.copy()
    except Exception as exc:
        raise ValueError("lxmone.xyz image response contained invalid image data") from exc

    media_type = item.get("media_type")
    if isinstance(media_type, str) and media_type in {"image/jpeg", "image/webp", "image/png"}:
        extension = {"image/jpeg": "jpg", "image/webp": "webp", "image/png": "png"}[media_type]
    else:
        extension = {"JPEG": "jpg", "WEBP": "webp", "PNG": "png"}.get(fmt, "png")
    return image, extension


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any]) -> None:
    if progress is not None:
        progress(stage, message, metadata)


async def _post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: aiohttp.ClientTimeout,
    api_key: str = "",
) -> tuple[int, Any]:
    _validate_https_url(url, label="lxmone.xyz image endpoint")
    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(url, headers=headers, json=payload, allow_redirects=False) as response:
                text = await response.text()
                try:
                    body: Any = json.loads(text)
                except json.JSONDecodeError:
                    body = {"message": text}
                return response.status, body
    except aiohttp.ClientError as exc:
        logging.warning("lxmone.xyz image request failed: %s", _redact(exc, api_key))
        raise aiohttp.ClientError(_redact(exc, api_key)) from None


async def _download_image_bytes(
    url: str,
    *,
    base_origin: tuple[str, str, int],
    auth_headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    api_key: str = "",
    max_redirects: int = _MAX_REDIRECTS,
) -> tuple[int, bytes]:
    current_url = _validate_https_url(url, label="Image download URL")
    allow_auth = _url_origin(current_url) == base_origin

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
                            _redact(f"Image download redirect HTTP {response.status} missing Location header", api_key)
                        )
                    current_url = _validate_https_url(
                        urljoin(current_url, location),
                        label="Image redirect URL",
                    )
                    continue
                return response.status, await response.read()

    raise RuntimeError(f"Image download exceeded maximum redirect hops ({max_redirects})")
