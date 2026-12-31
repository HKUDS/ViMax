from __future__ import annotations

import asyncio
import base64
import json
import os
from io import BytesIO
from typing import Any, List

import aiohttp
from PIL import Image
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from interfaces.image_output import ImageOutput
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from utils.image import image_path_to_b64
from utils.rate_limiter import RateLimiter
from utils.retry import after_func

DEFAULT_GENMAGIC_BASE_URL = "https://genmagic.co/api/v1"
DEFAULT_GENMAGIC_IMAGE_MODEL = "google/gemini-nano-banana-3"
MAX_GENMAGIC_IMAGE_REFERENCES = 16

ASPECT_RATIO_SIZES: dict[str, str] = {
    "16:9": "1536x864",
    "9:16": "864x1536",
    "1:1": "1024x1024",
    "4:3": "1152x864",
    "3:4": "864x1152",
    "21:9": "1792x768",
}


class GenMagicImageAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        super().__init__(f"GenMagic image generation failed with HTTP {status_code}: {payload}")


def _request_timeout_seconds() -> float:
    raw = os.environ.get("VIMAX_IMAGE_REQUEST_TIMEOUT_SECONDS", "300")
    try:
        return max(1.0, float(raw))
    except ValueError:
        return 300.0


def _is_retryable_image_error(exc: BaseException) -> bool:
    if isinstance(exc, GenMagicImageAPIError):
        return exc.status_code in {408, 409, 425, 429} or exc.status_code >= 500
    if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError)):
        return True
    return isinstance(exc, ValueError) and "portrait-oriented" in str(exc)


class ImageGeneratorGenMagicAPI:
    """Generate images through GenMagic's OpenAI-compatible Images API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_GENMAGIC_IMAGE_MODEL,
        base_url: str = DEFAULT_GENMAGIC_BASE_URL,
        size: str | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        resolved_key = (api_key or os.environ.get("GENMAGIC_API_KEY", "")).strip()
        if not resolved_key:
            raise ValueError("GenMagic API key is required (pass api_key or set GENMAGIC_API_KEY)")
        self.api_key = resolved_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.size = size
        self.rate_limiter = rate_limiter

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
        references = list(reference_image_paths or [])
        if len(references) > MAX_GENMAGIC_IMAGE_REFERENCES:
            raise ValueError(
                f"{self.model} supports at most {MAX_GENMAGIC_IMAGE_REFERENCES} reference images"
            )
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        resolved_size = kwargs.get("size") or self.size or (
            ASPECT_RATIO_SIZES.get(aspect_ratio) if aspect_ratio else None
        )
        enforce_landscape = landscape_guard_requested(
            size=resolved_size,
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        )
        request_prompt = (
            _prompt_with_landscape_requirement(prompt, aspect_ratio)
            if enforce_landscape
            else prompt
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": request_prompt,
            "n": 1,
            "response_format": "b64_json",
        }
        if resolved_size:
            payload["size"] = resolved_size
        if references:
            payload["image"] = [image_path_to_b64(path, mime=True) for path in references]

        progress = kwargs.get("progress")
        _emit_progress(
            progress,
            "image_generation",
            f"Generating image with GenMagic ({self.model})",
            {"model": self.model, "reference_count": len(references)},
        )
        timeout = aiohttp.ClientTimeout(total=_request_timeout_seconds())
        status, response = await _post_json(
            f"{self.base_url}/images/generations",
            headers=self._headers(),
            payload=payload,
            timeout=timeout,
        )
        if status >= 400:
            raise GenMagicImageAPIError(status, response)

        image, extension = await _decode_image_response(response, timeout=timeout)
        if enforce_landscape:
            ensure_not_portrait(image)
        _emit_progress(
            progress,
            "image_completed",
            "GenMagic image generation completed",
            {"model": self.model, "width": image.width, "height": image.height},
        )
        return ImageOutput(fmt="pil", ext=extension, data=image)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "X-GenMagic-Client": "vimax",
        }


def _prompt_with_landscape_requirement(prompt: str, aspect_ratio: str | None) -> str:
    ratio = aspect_ratio or "16:9"
    return (
        f"{prompt}\n\nComposition requirement: create a landscape image with an approximate "
        f"{ratio} aspect ratio; the width must be greater than the height."
    )


async def _decode_image_response(
    payload: Any,
    *,
    timeout: aiohttp.ClientTimeout,
) -> tuple[Image.Image, str]:
    data = payload.get("data") if isinstance(payload, dict) else None
    item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if not item:
        raise ValueError(f"GenMagic image response missing data[0]: {payload}")

    encoded = item.get("b64_json")
    raw: bytes | None = None
    if isinstance(encoded, str) and encoded:
        if encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[-1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("GenMagic image response contained invalid base64 image data") from exc
    elif isinstance(item.get("url"), str) and item["url"]:
        dl_status, dl_bytes = await _get_bytes(item["url"], timeout=timeout)
        if dl_status >= 400:
            raise GenMagicImageAPIError(dl_status, {"message": "Failed to download generated image"})
        raw = dl_bytes
    else:
        raise ValueError(f"GenMagic image response missing b64_json and url: {payload}")

    try:
        with Image.open(BytesIO(raw)) as opened:
            opened.load()
            fmt = (opened.format or "PNG").upper()
            image = opened.copy()
    except Exception as exc:
        raise ValueError("GenMagic image response contained unreadable image bytes") from exc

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
) -> tuple[int, Any]:
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, headers=headers, json=payload) as response:
            text = await response.text()
            try:
                body = json.loads(text)
            except json.JSONDecodeError:
                body = {"message": text}
            return response.status, body


async def _get_bytes(
    url: str,
    *,
    timeout: aiohttp.ClientTimeout,
) -> tuple[int, bytes]:
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as response:
            return response.status, await response.read()
