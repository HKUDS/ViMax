from __future__ import annotations

import os
from typing import Any, List

import aiohttp

from interfaces.video_output import VideoOutput
from tools import fal_queue
from utils.image import image_path_to_b64


class VideoGeneratorFalAPI:
    """Generate videos through fal.ai, defaulting to Veo 3.1 image-to-video.

    The first reference image is the start frame. With none, the trailing
    /image-to-video is dropped to reach the text-to-video endpoint.
    """

    def __init__(self, api_key: str, model: str = "fal-ai/veo3.1/image-to-video") -> None:
        self.api_key = api_key
        self.model = model.strip("/")

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str = "16:9",
        **kwargs: Any,
    ) -> VideoOutput:
        references = list(reference_image_paths or [])
        suffix = "/image-to-video"
        endpoint = self.model if references or not self.model.endswith(suffix) else self.model[: -len(suffix)]
        arguments: dict[str, Any] = {"prompt": prompt, "aspect_ratio": aspect_ratio}
        if "veo" in endpoint:
            arguments["duration"] = f"{int(os.environ.get('VIMAX_FAL_VIDEO_DURATION', '8'))}s"
            arguments["resolution"] = os.environ.get("VIMAX_FAL_VIDEO_RESOLUTION", "720p")
            arguments["generate_audio"] = os.environ.get("VIMAX_FAL_GENERATE_AUDIO", "true").strip().lower() in {"1", "true", "yes", "on"}
        else:
            arguments.pop("aspect_ratio")
        if references:
            arguments["image_url"] = image_path_to_b64(references[0], mime=True)
            if len(references) > 1 and "kling" in endpoint:
                arguments["tail_image_url"] = image_path_to_b64(references[-1], mime=True)

        result = await fal_queue.run_queued(self.api_key, endpoint, arguments, progress=kwargs.get("progress"))
        url = (result.get("video") or {}).get("url")
        if not url:
            raise ValueError(f"fal.ai video response missing video.url: {result}")
        return VideoOutput(fmt="bytes", ext="mp4", data=await _download(url))


async def _download(url: str) -> bytes:
    timeout = aiohttp.ClientTimeout(total=fal_queue.env_float("VIMAX_FAL_REQUEST_TIMEOUT_SECONDS", 60.0) * 3)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as response:
            if response.status >= 400:
                raise fal_queue.FalAPIError(response.status, "video download failed")
            return await response.read()
