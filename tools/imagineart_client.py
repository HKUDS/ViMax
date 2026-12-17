"""Shared HTTP client for the ImagineArt generation API.

ImagineArt generation is asynchronous: submit a job, then poll its status
until the output URLs are ready. URL inputs (reference frames, edit sources)
must be public https URLs, so local files go through the assets upload flow
first. Docs: https://platform.imagine.art/docs
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
from typing import Any

import aiohttp

DEFAULT_BASE_URL = "https://api.imagine.art/v1"
ASSET_URL_TEMPLATE = "https://asset.imagine.art/processed/{id}"


class ImagineArtAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        super().__init__(f"ImagineArt request failed with HTTP {status_code}: {payload}")


class ImagineArtClient:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def generate(
        self,
        kind: str,
        model: str,
        model_input: dict[str, Any],
        *,
        poll_interval_seconds: float,
        timeout_seconds: float,
        progress: Any = None,
    ) -> dict[str, Any]:
        """Submit an image/video generation and poll until it ends.

        Returns the completed generation payload (``images``/``videos`` hold
        the signed output URLs).
        """
        status, body, _ = await _request_json(
            "POST",
            f"{self.base_url}/{kind}/generate",
            headers=self._headers(),
            payload={"model": model, "input": model_input},
        )
        if status >= 400:
            raise ImagineArtAPIError(status, body)
        generation = body.get("data") if isinstance(body, dict) else None
        generation_id = generation.get("id") if isinstance(generation, dict) else None
        if not generation_id:
            raise RuntimeError(f"ImagineArt {kind} generation response missing data.id: {body}")
        _emit_progress(progress, f"{kind}_task_created", f"ImagineArt {kind} generation task created", {"model": model, "job_id": generation_id})

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while True:
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError(
                    f"ImagineArt {kind} generation timed out after {timeout_seconds:g}s for job {generation_id}; "
                    f"last_status={generation.get('status')}"
                )
            await asyncio.sleep(poll_interval_seconds)
            status, body, retry_after = await _request_json(
                "GET",
                f"{self.base_url}/generations/{generation_id}/status",
                headers=self._headers(),
            )
            if status == 429:
                await asyncio.sleep(retry_after if retry_after is not None else poll_interval_seconds)
                continue
            if status >= 400:
                raise ImagineArtAPIError(status, body)
            generation = body.get("data") if isinstance(body, dict) else None
            if not isinstance(generation, dict):
                raise RuntimeError(f"ImagineArt {kind} status response missing data: {body}")
            _emit_progress(
                progress,
                f"{kind}_status",
                f"ImagineArt {kind} generation status: {generation.get('status')}",
                {"model": model, "job_id": generation_id, "status": generation.get("status")},
            )
            if generation.get("status") == "completed":
                return generation
            if generation.get("status") == "failed":
                raise RuntimeError(f"ImagineArt {kind} generation failed for job {generation_id}: {generation}")

    async def upload_image(self, path_or_url: str) -> str:
        """Return a public https URL for a reference image.

        https URLs pass through unchanged; local files are uploaded as
        assets and served from their processed URL.
        """
        if path_or_url.startswith("https://"):
            return path_or_url
        with open(path_or_url, "rb") as file:
            data = file.read()
        content_type = mimetypes.guess_type(path_or_url)[0] or "image/png"
        status, body, _ = await _request_json(
            "POST",
            f"{self.base_url}/assets/files/uploads",
            headers=self._headers(),
            payload={"content_type": content_type, "content_length": len(data)},
        )
        if status >= 400:
            raise ImagineArtAPIError(status, body)
        upload = body.get("data") if isinstance(body, dict) else None
        if not isinstance(upload, dict) or not upload.get("id") or not upload.get("upload_url"):
            raise RuntimeError(f"ImagineArt upload response missing data.id/upload_url: {body}")
        # The upload URL is signed storage; the API key must not be sent to it.
        put_status = await _put_bytes(upload["upload_url"], data=data, content_type=content_type)
        if put_status >= 400:
            raise ImagineArtAPIError(put_status, f"asset upload PUT failed for {path_or_url}")

        deadline = asyncio.get_running_loop().time() + 60
        while True:
            status, body, _ = await _request_json(
                "GET",
                f"{self.base_url}/assets/files/{upload['id']}/status",
                headers=self._headers(),
            )
            # While processing, the status endpoint can briefly answer 500.
            if status < 400:
                asset = body.get("data") if isinstance(body, dict) else None
                asset_status = asset.get("status") if isinstance(asset, dict) else None
                if asset_status == "finished":
                    return ASSET_URL_TEMPLATE.format(id=upload["id"])
                if asset_status == "error":
                    raise RuntimeError(f"ImagineArt asset {upload['id']} could not be processed")
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError(f"ImagineArt asset {upload['id']} was still processing after 60s")
            await asyncio.sleep(2)

    async def download(self, url: str) -> bytes:
        status, data = await _get_bytes(url)
        if status >= 400:
            raise ImagineArtAPIError(status, f"output download failed: {data[:500]!r}")
        return data


def output_url(generation: dict[str, Any], kind: str) -> str:
    outputs = generation.get("images" if kind == "image" else "videos")
    if isinstance(outputs, list) and outputs and isinstance(outputs[0], dict):
        url = outputs[0].get("url")
        if isinstance(url, str) and url:
            return url
    raise RuntimeError(f"ImagineArt {kind} generation completed without an output URL: {generation}")


def _emit_progress(progress: Any, stage: str, message: str, metadata: dict[str, Any]) -> None:
    if progress is not None:
        progress(stage, message, metadata)


async def _request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any, float | None]:
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.request(method, url, headers=headers, json=payload) as response:
            text = await response.text()
            try:
                body = json.loads(text)
            except json.JSONDecodeError:
                body = {"message": text}
            retry_after = response.headers.get("Retry-After")
            try:
                retry_seconds = float(retry_after) if retry_after is not None else None
            except ValueError:
                retry_seconds = None
            return response.status, body, retry_seconds


async def _put_bytes(url: str, *, data: bytes, content_type: str) -> int:
    timeout = aiohttp.ClientTimeout(total=300)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.put(url, data=data, headers={"Content-Type": content_type}) as response:
            await response.read()
            return response.status


async def _get_bytes(url: str) -> tuple[int, bytes]:
    timeout = aiohttp.ClientTimeout(total=300)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as response:
            return response.status, await response.read()


def env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default
