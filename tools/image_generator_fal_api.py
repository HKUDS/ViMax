from __future__ import annotations

from typing import Any, List

from interfaces.image_output import ImageOutput
from tools import fal_queue
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from utils.image import image_path_to_b64

MAX_REFERENCES = 14


class ImageGeneratorFalAPI:
    """Generate images through fal.ai, e.g. fal-ai/nano-banana-pro/edit.

    Edit endpoints need reference images. With none, the trailing /edit is dropped
    to reach the text-to-image endpoint of the same model.
    """

    def __init__(self, api_key: str, model: str = "fal-ai/nano-banana-pro/edit", resolution: str = "1K") -> None:
        self.api_key = api_key
        self.model = model.strip("/")
        self.resolution = resolution

    async def generate_single_image(
        self,
        prompt: str,
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str | None = "16:9",
        **kwargs: Any,
    ) -> ImageOutput:
        references = list(reference_image_paths or [])
        if len(references) > MAX_REFERENCES:
            raise ValueError(f"fal.ai Nano Banana supports at most {MAX_REFERENCES} reference images")
        endpoint = self.model if references or not self.model.endswith("/edit") else self.model[: -len("/edit")]
        arguments: dict[str, Any] = {
            "prompt": prompt,
            "num_images": 1,
            "aspect_ratio": aspect_ratio or "auto",
            "resolution": kwargs.get("resolution", self.resolution),
            "output_format": "png",
        }
        if references:
            arguments["image_urls"] = [image_path_to_b64(path, mime=True) for path in references]

        result = await fal_queue.run_queued(self.api_key, endpoint, arguments, progress=kwargs.get("progress"))
        images = result.get("images") or []
        if not images or not images[0].get("url"):
            raise ValueError(f"fal.ai image response missing images[0].url: {result}")
        output = ImageOutput(fmt="url", ext="png", data=images[0]["url"])
        if landscape_guard_requested(
            size=kwargs.get("size"),
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        ):
            width, height = images[0].get("width"), images[0].get("height")
            if width and height and height > width:
                raise ValueError("fal.ai returned a portrait-oriented image")
        return output
