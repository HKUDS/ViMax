from __future__ import annotations

import os
from typing import Any, List

from interfaces.video_output import VideoOutput
from tools.imagineart_client import DEFAULT_BASE_URL, ImagineArtClient, env_float, output_url

# Video models with a matching "<model>-frames" variant that takes a first
# frame as image_url and an optional last frame as end_image_url.
_FRAME_MODELS = {
    "seedance-2.0",
    "seedance-2.0-fast",
    "seedance-2.0-mini",
    "seedance-2.5",
    "seedance-2.5-flash",
    "kling-2.6-pro",
    "kling-3.0-pro",
    "kling-4.0",
    "kling-4.5",
    "minimax-h3",
    "minimax-h3-turbo",
    "happy-wan",
    "magi-2.0",
}
# Frame variants whose input schema has no aspect_ratio field. ImagineArt
# rejects unknown fields, so it must not be sent for these.
_NO_ASPECT_RATIO_MODELS = {
    "kling-4.5-frames",
    "imagineart-frame-1.0",
    "imagineart-video-upscale",
    # These accept only "adaptive" (the frames decide the ratio), so
    # sending the caller's ratio would be rejected; omit it instead.
    "seedance-2.5-frames",
    "seedance-2.5-flash-frames",
}
# Frame variants with no end_image_url input in the catalog.
_NO_END_FRAME_MODELS = {"kling-2.6-pro-frames"}


class VideoGeneratorImagineArtAPI:
    """Generate videos through the ImagineArt API.

    The default model is Seedance 2.0. When reference images are given, the
    matching frames variant (for example seedance-2.0-frames) is used with
    the first image as the opening frame and the second, if any, as the
    closing frame; local files are uploaded first. Without references the
    base text-to-video model runs. Any other catalog video model can be
    selected with ``model``; set VIMAX_IMAGINEART_VIDEO_DURATION (whole
    seconds) and VIMAX_IMAGINEART_VIDEO_RESOLUTION (for example 720P) to
    override the model defaults.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "seedance-2.0",
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._client = ImagineArtClient(api_key=api_key, base_url=self.base_url)

    async def generate_single_video(
        self,
        prompt: str = "",
        reference_image_paths: List[str] | None = None,
        aspect_ratio: str | None = "16:9",
        **kwargs: Any,
    ) -> VideoOutput:
        references = list(reference_image_paths or [])
        if len(references) > 2:
            raise ValueError("ImagineArt video generation supports at most first and last frame images")
        model = self._resolve_model(references)
        if len(references) == 2 and model in _NO_END_FRAME_MODELS:
            raise ValueError(f"{model} does not accept a last frame on ImagineArt")

        model_input: dict[str, Any] = {"prompt": prompt}
        if aspect_ratio and model not in _NO_ASPECT_RATIO_MODELS:
            model_input["aspect_ratio"] = aspect_ratio
        duration = kwargs.get("duration", os.environ.get("VIMAX_IMAGINEART_VIDEO_DURATION"))
        if duration is not None:
            model_input["duration"] = _parse_duration(duration, model)
        resolution = kwargs.get("resolution", os.environ.get("VIMAX_IMAGINEART_VIDEO_RESOLUTION"))
        if resolution is not None:
            model_input["resolution"] = resolution
        if kwargs.get("generate_audio") is not None:
            model_input["generate_audio"] = bool(kwargs["generate_audio"])
        if references:
            model_input["image_url"] = await self._client.upload_image(references[0])
            if len(references) == 2:
                model_input["end_image_url"] = await self._client.upload_image(references[1])

        generation = await self._client.generate(
            "video",
            model,
            model_input,
            poll_interval_seconds=env_float("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", 5.0),
            timeout_seconds=env_float("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", 600.0),
            progress=kwargs.get("progress"),
        )
        data = await self._client.download(output_url(generation, "video"))
        return VideoOutput(fmt="bytes", ext="mp4", data=data)

    def _resolve_model(self, references: List[str]) -> str:
        if references:
            if self.model.endswith("-frames"):
                return self.model
            if self.model in _FRAME_MODELS:
                return f"{self.model}-frames"
            raise ValueError(
                f"{self.model} does not accept frame images on ImagineArt; "
                "use a model with a frames variant such as seedance-2.0"
            )
        return self.model.removesuffix("-frames")


def _parse_duration(value: Any, model: str) -> int | str:
    # Kling up to 4.0 and Magi list duration as an enum of strings; the
    # other catalog video models take an integer.
    try:
        duration = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"ImagineArt video duration must be whole seconds, got {value!r}") from None
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"ImagineArt video duration must be whole seconds, got {value!r}")
    if duration <= 0:
        raise ValueError(f"ImagineArt video duration must be positive, got {value!r}")
    string_duration = model.startswith("magi-") or model.startswith(("kling-2.", "kling-3.", "kling-4.0"))
    return str(duration) if string_duration else duration
