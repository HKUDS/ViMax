from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
from io import BytesIO
from pathlib import Path
from typing import Any, List

import aiohttp
from PIL import Image
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from interfaces.image_output import ImageOutput
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from utils.rate_limiter import RateLimiter
from utils.retry import after_func

ORVADO_DEFAULT_BASE_URL = "https://orvado.dev/v1"
ORVADO_DEFAULT_IMAGE_MODEL = "nano-banana-3"
MAX_EDIT_INPUT_IMAGES = 4

_SUPPORTED_GPT_IMAGE_SIZES = frozenset({
    "1024x1024",
    "1024x1536",
    "1536x1024",
    "2048x2048",
    "2048x1152",
    "1152x2048",
    "3840x2160",
    "2160x3840",
})

_ASPECT_RATIO_TO_GPT_IMAGE_SIZE = {
    "1:1": "1024x1024",
    "16:9": "1536x1024",
    "3:2": "1536x1024",
    "4:3": "1536x1024",
    "5:4": "1536x1024",
    "21:9": "1536x1024",
    "9:16": "1024x1536",
    "2:3": "1024x1536",
    "3:4": "1024x1536",
    "4:5": "1024x1536",
}

_SUPPORTED_NANO_BANANA_RESOLUTIONS = frozenset({"1k", "2k", "4k"})


class OrvadoImageAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        super().__init__(f"Orvado image generation failed with HTTP {status_code}: {payload}")


def _request_timeout_seconds() -> float:
    raw = os.environ.get("VIMAX_IMAGE_REQUEST_TIMEOUT_SECONDS", "300")
    try:
        return max(1.0, float(raw))
    except ValueError:
        return 300.0


def _is_retryable_image_error(exc: BaseException) -> bool:
    if isinstance(exc, OrvadoImageAPIError):
        return exc.status_code in {408, 409, 425, 429} or exc.status_code >= 500
    if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError)):
        return True
    return isinstance(exc, ValueError) and "portrait-oriented" in str(exc)


def _is_nano_banana_model(model: str) -> bool:
    return model.startswith(("nano-banana", "gemini-"))


def _normalize_resolution(resolution: Any) -> str | None:
    if resolution is None:
        return None
    normalized = str(resolution).strip().lower()
    if not normalized:
        return None
    if normalized not in _SUPPORTED_NANO_BANANA_RESOLUTIONS:
        raise ValueError(
            f"Orvado image resolution {resolution!r} is not supported; use 1K, 2K, or 4K"
        )
    return normalized


def _resolve_gpt_image_size(size: Any, aspect_ratio: str | None) -> str:
    if isinstance(size, str) and size.strip() in _SUPPORTED_GPT_IMAGE_SIZES:
        return size.strip()
    if aspect_ratio and aspect_ratio in _ASPECT_RATIO_TO_GPT_IMAGE_SIZE:
        return _ASPECT_RATIO_TO_GPT_IMAGE_SIZE[aspect_ratio]
    return "1536x1024"


class ImageGeneratorOrvadoAPI:
    """Generate and edit images through Orvado's OpenAI-compatible Images API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = ORVADO_DEFAULT_IMAGE_MODEL,
        base_url: str = ORVADO_DEFAULT_BASE_URL,
        quality: str = "auto",
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.quality = quality
        self.rate_limiter = rate_limiter

    def _resolve_api_key(self) -> str:
        key = self.api_key or os.environ.get("ORVADO_API_KEY", "").strip()
        if not key:
            raise ValueError(
                "Orvado API key is required; pass api_key or set the ORVADO_API_KEY environment variable."
            )
        return key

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
        if len(references) > MAX_EDIT_INPUT_IMAGES:
            raise ValueError(
                f"Orvado image editing supports at most {MAX_EDIT_INPUT_IMAGES} reference images"
            )

        nano_banana = _is_nano_banana_model(self.model)
        resolution = _normalize_resolution(kwargs.get("resolution")) if nano_banana else None
        output_format = str(kwargs.get("output_format") or "").strip().lower()
        api_key = self._resolve_api_key()

        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        enforce_landscape = landscape_guard_requested(
            size=kwargs.get("size"),
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        )
        request_prompt = (
            _prompt_with_landscape_requirement(prompt, aspect_ratio)
            if enforce_landscape
            else prompt
        )

        progress = kwargs.get("progress")
        _emit_progress(
            progress,
            "image_generation",
            f"Generating image with {self.model}",
            {"model": self.model, "reference_count": len(references)},
        )
        timeout = aiohttp.ClientTimeout(total=_request_timeout_seconds())

        if references:
            fields: dict[str, str] = {
                "model": self.model,
                "prompt": request_prompt,
                "n": "1",
                "response_format": "url",
            }
            if nano_banana:
                if aspect_ratio:
                    fields["aspect_ratio"] = aspect_ratio
                if resolution:
                    fields["resolution"] = resolution
                if output_format == "png":
                    fields["output_format"] = "png"
            else:
                fields["size"] = _resolve_gpt_image_size(kwargs.get("size"), aspect_ratio)
                quality = kwargs.get("quality", self.quality)
                if quality:
                    fields["quality"] = str(quality)

            files = [_read_upload_image(path) for path in references]
            status, response = await _post_multipart(
                f"{self.base_url}/images/edits",
                headers=self._headers(api_key, json_content=False),
                fields=fields,
                files=files,
                timeout=timeout,
            )
        else:
            payload: dict[str, Any] = {
                "model": self.model,
                "prompt": request_prompt,
                "n": 1,
                "response_format": "url",
            }
            if nano_banana:
                if aspect_ratio:
                    payload["aspect_ratio"] = aspect_ratio
                if resolution:
                    payload["resolution"] = resolution
                elif not aspect_ratio and kwargs.get("size"):
                    payload["size"] = str(kwargs["size"])
                if output_format == "png":
                    payload["output_format"] = "png"
            else:
                payload["size"] = _resolve_gpt_image_size(kwargs.get("size"), aspect_ratio)
                quality = kwargs.get("quality", self.quality)
                if quality:
                    payload["quality"] = str(quality)

            status, response = await _post_json(
                f"{self.base_url}/images/generations",
                headers=self._headers(api_key, json_content=True),
                payload=payload,
                timeout=timeout,
            )

        if status >= 400:
            raise OrvadoImageAPIError(status, response)

        image, extension = await _decode_image_response(
            response,
            base_url=self.base_url,
            api_key=api_key,
            timeout=timeout,
        )
        if enforce_landscape:
            ensure_not_portrait(image)
        _emit_progress(
            progress,
            "image_completed",
            "Orvado image generation completed",
            {"model": self.model, "width": image.width, "height": image.height},
        )
        return ImageOutput(fmt="pil", ext=extension, data=image)

    def _headers(self, api_key: str, *, json_content: bool) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {api_key}"}
        if json_content:
            headers["Content-Type"] = "application/json"
        return headers


def _prompt_with_landscape_requirement(prompt: str, aspect_ratio: str | None) -> str:
    ratio = aspect_ratio or "16:9"
    return (
        f"{prompt}\n\nComposition requirement: create a landscape image with an approximate "
        f"{ratio} aspect ratio; the width must be greater than the height."
    )


def _read_upload_image(path: str) -> tuple[str, bytes, str]:
    file_path = Path(path)
    mime_type, _ = mimetypes.guess_type(file_path.name)
    return file_path.name, file_path.read_bytes(), mime_type or "image/png"


async def _decode_image_response(
    payload: Any,
    *,
    base_url: str,
    api_key: str,
    timeout: aiohttp.ClientTimeout,
) -> tuple[Image.Image, str]:
    data = payload.get("data") if isinstance(payload, dict) else None
    item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if item is None:
        raise ValueError(f"Orvado image response missing data[0]: {payload}")

    encoded = item.get("b64_json")
    image_url = item.get("url")
    if isinstance(encoded, str) and encoded:
        if encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[-1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("Orvado image response contained invalid base64 data") from exc
    elif isinstance(image_url, str) and image_url.strip():
        headers = (
            {"Authorization": f"Bearer {api_key}"}
            if image_url.startswith(base_url + "/")
            else {}
        )
        status, raw = await _get_bytes(image_url.strip(), headers=headers, timeout=timeout)
        if status >= 400 or not raw:
            raise OrvadoImageAPIError(status, "failed to download generated image")
    else:
        raise ValueError(f"Orvado image response missing data[0].b64_json and data[0].url: {payload}")

    try:
        with Image.open(BytesIO(raw)) as opened:
            opened.load()
            image_format = (opened.format or "").upper()
            image = opened.copy()
    except Exception as exc:
        raise ValueError("Orvado image response contained invalid image data") from exc

    extension = {"JPEG": "jpg", "JPG": "jpg", "WEBP": "webp"}.get(image_format, "png")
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


async def _post_multipart(
    url: str,
    *,
    headers: dict[str, str],
    fields: dict[str, str],
    files: list[tuple[str, bytes, str]],
    timeout: aiohttp.ClientTimeout,
) -> tuple[int, Any]:
    form = aiohttp.FormData()
    for key, value in fields.items():
        form.add_field(key, value)
    for filename, content, content_type in files:
        form.add_field("image[]", content, filename=filename, content_type=content_type)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, headers=headers, data=form) as response:
            text = await response.text()
            try:
                body = json.loads(text)
            except json.JSONDecodeError:
                body = {"message": text}
            return response.status, body


async def _get_bytes(
    url: str,
    *,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
) -> tuple[int, bytes]:
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, headers=headers) as response:
            return response.status, await response.read()
