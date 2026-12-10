import asyncio
import base64
import binascii
import mimetypes
from pathlib import Path

import aiohttp

from interfaces.video_output import VideoOutput


INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


class VideoGeneratorOmniGoogleAPI:
    """Google Gemini Interactions REST API, using foreground, inline video delivery."""

    def __init__(self, api_key: str, model: str = "gemini-omni-1.2-flash"):
        self.api_key = api_key
        self.model = model

    async def generate_single_video(
        self, prompt: str, reference_image_paths: list[str], duration: int = 8,
        aspect_ratio: str = "16:9", resolution: str = "720p", **kwargs,
    ) -> VideoOutput:
        if len(reference_image_paths) > 2:
            raise ValueError("Expected at most a first and last frame for an Omni shot")
        max_seconds = 10 if len(reference_image_paths) == 2 else 15
        if type(duration) is not int or not 3 <= duration <= max_seconds:
            raise ValueError(f"Expected a whole number of seconds between 3 and {max_seconds}")

        parts = [await asyncio.to_thread(_image_part, path) for path in reference_image_paths]
        parts.append({"type": "text", "text": prompt})
        payload = {
            "model": self.model, "input": parts,
            "response_format": {"type": "video", "duration": f"{duration}s",
                                "resolution": resolution, "aspect_ratio": aspect_ratio},
        }
        # Never replay a potentially billable create on an ambiguous network failure.
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as session:
            async with session.post(INTERACTIONS_URL, headers={"x-goog-api-key": self.api_key},
                                    json=payload, allow_redirects=False) as response:
                if response.status != 200 and response.status != 201:
                    raise RuntimeError(f"Google Omni generation failed: HTTP {response.status} ({response.reason})")
                result = await response.json()
        if result.get("status") != "completed":
            raise RuntimeError(f"Google Omni generation did not complete: {result.get('status', 'unknown status')}")
        for step in result.get("steps", []):
            if step.get("type") == "model_output":
                for part in step.get("content", []):
                    if part.get("type") == "video" and part.get("data"):
                        try:
                            video = base64.b64decode(part["data"], validate=True)
                        except (binascii.Error, ValueError, TypeError) as exc:
                            raise RuntimeError("Google Omni returned invalid inline video data") from exc
                        return VideoOutput(fmt="bytes", ext="mp4", data=video)
        raise RuntimeError("Google Omni returned no inline video in its model output")


def _image_part(path: str) -> dict[str, str]:
    mime, _ = mimetypes.guess_type(str(path))
    if mime not in {"image/png", "image/jpeg", "image/webp"}:
        raise ValueError("Omni shot frames must be local PNG, JPEG or WebP files")
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(Path(path).read_bytes()).decode("ascii")}
