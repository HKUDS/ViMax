"""Optional image and video generators for a RenderBackend YAML config."""

import asyncio
import math
import mimetypes
import os
import re
import time
import uuid

import httpx

from interfaces.image_output import ImageOutput
from interfaces.video_output import VideoOutput

_API = "https://pixelrouter.ai/v1"


async def _run(client, key, body, limit):
    if (
        not key
        or not key.startswith("pr_live_")
        or not math.isfinite(limit)
        or limit <= 0
    ):
        raise ValueError("Set a live Pixel Router key and positive USD cap")
    token = str(uuid.uuid4())
    headers = {"Authorization": "Bearer " + key}
    job_id = None
    deadline = time.monotonic() + (5520 if body["type"] == "video" else 1800)
    try:
        response = await client.post(
            _API + "/generations",
            json={**body, "max_cost": limit},
            headers={**headers, "Idempotency-Key": token},
        )
        while True:
            response.raise_for_status()
            job = response.json()
            if not job_id:
                job_id = job["id"]
                if not re.fullmatch(r"live_[0-9a-f-]{36}", job_id):
                    job_id = None
                    raise ValueError()
            if job["id"] != job_id or job["sandbox"] is not False:
                raise ValueError()
            if job["status"] == "completed":
                if not (
                    0 <= job["cost_usd"] <= limit
                    and job["output"].startswith("https://")
                    and job["type"] == body["type"]
                    and job["model"]
                    and body["model"] in ("auto", job["model"])
                ):
                    raise ValueError()
                return job
            if job["status"] not in ("unknown", "pending"):
                raise ValueError()
            wait = max(
                1,
                int(
                    response.headers.get("Retry-After")
                    or job.get("retry_after_seconds")
                    or 5
                ),
            )
            if time.monotonic() + wait >= deadline:
                raise TimeoutError()
            await asyncio.sleep(wait)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            response = await client.get(
                _API + "/generations/" + job_id,
                headers=headers,
                timeout=min(60, remaining),
            )
    except Exception:
        raise RuntimeError(
            f"Check Pixel Router activity before retrying. Job {job_id}, request {token}"
        ) from None


async def _upload(client, key, path):
    if not key or not key.startswith("pr_live_"):
        raise ValueError("A live Pixel Router key is required")
    mime = mimetypes.guess_type(str(path))[0]
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError("Expected a PNG, JPEG or WebP reference")
    with open(path, "rb") as source:
        data = source.read(8388609)
    if len(data) > 8388608:
        raise ValueError("Image references must be at most 8 MiB")
    response = await client.post(
        _API + "/uploads",
        content=data,
        headers={"Authorization": "Bearer " + key, "Content-Type": mime},
    )
    response.raise_for_status()
    return response.json()["url"]


class _Generator:
    def __init__(
        self, model="auto", max_cost=None, upload_references=False, rate_limiter=None
    ):
        self.model = model
        self.cap = (
            float(max_cost)
            if max_cost is not None
            else (0.1 if self.kind == "image" else 0.8)
        )
        self.upload = upload_references is True
        self.rate_limiter = rate_limiter

    async def _render(self, prompt, paths, ratio, options):
        key = os.getenv("PIXELROUTER_API_KEY")
        if len(paths) > (2 if self.kind == "video" else 4):
            raise ValueError("Too many input frames")
        if paths and not self.upload:
            raise ValueError(
                "Set upload_references to true to share frames via temporary links"
            )
        if self.rate_limiter:
            await self.rate_limiter.acquire()
        body = {
            "type": self.kind,
            "prompt": prompt,
            "model": self.model,
            "aspect_ratio": ratio or "16:9",
        }
        if self.kind == "video":
            body["duration"] = options.get("duration") or 5
        if options.get("resolution"):
            body["resolution"] = options["resolution"]
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            urls = [await _upload(client, key, path) for path in paths]
            if self.kind == "video":
                body.update(dict(zip(("first_frame", "last_frame"), urls)))
            elif urls:
                body["reference_images"] = urls
            return await _run(client, key, body, self.cap)


class PixelRouterImage(_Generator):
    kind = "image"

    async def generate_single_image(
        self, prompt, reference_image_paths=None, aspect_ratio="16:9", **kwargs
    ):
        job = await self._render(
            prompt, reference_image_paths or [], aspect_ratio, kwargs
        )
        return ImageOutput(fmt="url", ext="png", data=job["output"])


class PixelRouterVideo(_Generator):
    kind = "video"

    async def generate_single_video(
        self, prompt, reference_image_paths=None, aspect_ratio="16:9", **kwargs
    ):
        job = await self._render(
            prompt, reference_image_paths or [], aspect_ratio, kwargs
        )
        return VideoOutput(fmt="url", ext="mp4", data=job["output"])
