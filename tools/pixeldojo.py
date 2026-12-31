"""Async PixelDojo rendering backends for ViMax."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from interfaces.image_output import ImageOutput
from interfaces.video_output import VideoOutput
from .pixeldojo_client import PixelDojo


class _Generator:
    def __init__(self, api_key=None, rate_limiter=None):
        self.client = PixelDojo(api_key)
        self.rate_limiter = rate_limiter

    async def _generate(self, prompt, paths, aspect_ratio, video, **options):
        paths = list(paths or [])
        if not prompt.strip() or len(paths) > (2 if video else 5):
            raise ValueError(
                "Supply a prompt and up to five image references or two video frames (first, last)."
            )
        if self.rate_limiter:
            await self.rate_limiter.acquire()
        model = "p-video" if video else "p-image-edit" if paths else "p-image"

        def render():
            params = dict(prompt=prompt, aspect_ratio=aspect_ratio or "16:9", **options)
            if paths:
                urls = [self.client.upload(path) for path in paths]
                if video:
                    params["image"] = urls[0]
                    if len(urls) == 2:
                        params["last_frame_image"] = urls[1]
                else:
                    params["images"] = urls
            job = self.client.submit(model, **params)
            url = self.client.wait(job)
            with TemporaryDirectory() as temp:
                path = self.client.download(url, Path(temp) / "result")
                if video:
                    data = path.read_bytes()
                    if data[4:8] != b"ftyp":
                        raise ValueError("PixelDojo returned invalid MP4 data")
                    return VideoOutput(fmt="bytes", ext="mp4", data=data)
                with Image.open(path) as image:
                    return ImageOutput(fmt="pil", ext="png", data=image.convert("RGB"))

        return await asyncio.to_thread(render)


class ImageGeneratorPixelDojo(_Generator):
    async def generate_single_image(
        self, prompt, reference_image_paths=None, aspect_ratio="16:9", **kwargs
    ):
        return await self._generate(prompt, reference_image_paths, aspect_ratio, False)


class VideoGeneratorPixelDojo(_Generator):
    def __init__(self, api_key=None, rate_limiter=None, duration=5, resolution="720p"):
        super().__init__(api_key, rate_limiter)
        self.duration = duration
        self.resolution = resolution

    async def generate_single_video(
        self, prompt, reference_image_paths=None, aspect_ratio="16:9", **kwargs
    ):
        duration = kwargs.get("duration", self.duration)
        resolution = kwargs.get("resolution", self.resolution)
        if (
            type(duration) is not int
            or not 1 <= duration <= 20
            or resolution not in ("720p", "1080p")
        ):
            raise ValueError("Choose 1–20 seconds at 720p or 1080p.")
        return await self._generate(
            prompt,
            reference_image_paths,
            aspect_ratio,
            True,
            duration=duration,
            resolution=resolution,
        )
