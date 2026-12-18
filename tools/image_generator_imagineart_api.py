from __future__ import annotations

from io import BytesIO
from typing import Any, List

from PIL import Image

from interfaces.image_output import ImageOutput
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from tools.imagineart_client import DEFAULT_BASE_URL, ImagineArtClient, env_float, output_url
from utils.rate_limiter import RateLimiter

# Image models with a matching "<model>-edit" variant that takes reference
# images as image_urls (at most 3). Text-only models such as imagineart-1.5
# have no edit variant.
_EDITABLE_MODELS = {
    "imagineart-2.0",
    "nano-banana-2.0",
    "nano-banana-2.1",
    "nano-banana-3",
    "nano-banana-pro",
    "seedream-5.5",
    "grok-imagine-2.0",
    "gpt-image-2.0",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
}
# Reference-image caps from the catalog: the ImagineArt and Grok edit
# variants take 3, the other edit variants take 10.
_MAX_REFERENCE_IMAGES = {"imagineart-2.0-edit": 3, "grok-imagine-2.0-edit": 3}
_DEFAULT_MAX_REFERENCE_IMAGES = 10


class ImageGeneratorImagineArtAPI:
    """Generate images through the ImagineArt API.

    The default model is ImagineArt 2.0. When reference images are given,
    the matching edit variant (for example imagineart-2.0-edit) is used and
    local files are uploaded first; without references the base model runs.
    Any other catalog image model can be selected with ``model``.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "imagineart-2.0",
        base_url: str = DEFAULT_BASE_URL,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.rate_limiter = rate_limiter
        self._client = ImagineArtClient(api_key=api_key, base_url=self.base_url)

    async def generate_single_image(
        self,
        prompt: str,
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str | None = "16:9",
        **kwargs: Any,
    ) -> ImageOutput:
        references = list(reference_image_paths or [])
        model = self._resolve_model(references)
        max_references = _MAX_REFERENCE_IMAGES.get(model, _DEFAULT_MAX_REFERENCE_IMAGES)
        if len(references) > max_references:
            raise ValueError(
                f"{model} accepts at most {max_references} reference images, got {len(references)}"
            )
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire()

        model_input: dict[str, Any] = {"prompt": prompt}
        if aspect_ratio:
            model_input["aspect_ratio"] = aspect_ratio
        # Only forwarded when explicitly requested: ImagineArt rejects
        # fields the selected model does not list.
        for field in ("style", "resolution"):
            if kwargs.get(field) is not None:
                model_input[field] = kwargs[field]
        if references:
            model_input["image_urls"] = [
                await self._client.upload_image(path) for path in references
            ]

        progress = kwargs.get("progress")
        generation = await self._client.generate(
            "image",
            model,
            model_input,
            poll_interval_seconds=env_float("VIMAX_IMAGE_POLL_INTERVAL_SECONDS", 3.0),
            timeout_seconds=env_float("VIMAX_IMAGE_QUERY_TIMEOUT_SECONDS", 600.0),
            progress=progress,
        )
        raw = await self._client.download(output_url(generation, "image"))
        try:
            with Image.open(BytesIO(raw)) as opened:
                opened.load()
                image = opened.copy()
                image_format = (opened.format or "PNG").lower()
        except Exception as exc:
            raise ValueError("ImagineArt image response contained invalid image data") from exc
        if landscape_guard_requested(
            size=kwargs.get("size"),
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        ):
            ensure_not_portrait(image)
        extension = "jpg" if image_format == "jpeg" else image_format
        return ImageOutput(fmt="pil", ext=extension, data=image)

    def _resolve_model(self, references: List[str]) -> str:
        if references:
            if self.model.endswith("-edit"):
                return self.model
            if self.model in _EDITABLE_MODELS:
                return f"{self.model}-edit"
            raise ValueError(
                f"{self.model} does not accept reference images on ImagineArt; "
                "use a model with an edit variant such as imagineart-2.0"
            )
        return self.model.removesuffix("-edit")
