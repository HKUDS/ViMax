# https://ai.google.dev/gemini-api/docs/image-generation

import logging
import asyncio
from PIL import Image
from typing import List, Optional
from google import genai
from google.genai import types
from google.genai.errors import ClientError
from tenacity import retry, stop_after_attempt, wait_exponential
from interfaces.image_output import ImageOutput
from tools.image_orientation import ensure_not_portrait, landscape_guard_requested
from tools.image_response import image_from_response_part
from utils.retry import after_func, client_error_code
from utils.rate_limiter import RateLimiter


class ImageGeneratorNanobananaGoogleAPI:
    def __init__(
        self,
        api_key: str,
        rate_limiter: Optional[RateLimiter] = None,
        model: str = "gemini-2.5-flash-image",
    ):
        self.model = model
        self.rate_limiter = rate_limiter
        self.client = genai.Client(
            api_key=api_key,
        )

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10), after=after_func, reraise=True)
    async def generate_single_image(
        self,
        prompt: str,
        reference_image_paths: List[str] = [],
        aspect_ratio: Optional[str] = "16:9",
        **kwargs,
    ) -> ImageOutput:

        """
            aspect_ratio: The aspect ratio of the image.
        """

        logging.info(f"Calling {self.model} to generate image...")

        # Apply rate limiting if configured
        if self.rate_limiter:
            await self.rate_limiter.acquire()

        reference_images = []
        for path in reference_image_paths:
            with Image.open(path) as img:
                reference_images.append(img.convert("RGB"))

        # Retry logic for rate limit errors
        max_retries = 3
        retry_delay = 5

        image_config = types.ImageConfig(aspect_ratio=aspect_ratio) if aspect_ratio else None
        config = types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            **({"image_config": image_config} if image_config is not None else {}),
        )

        for attempt in range(max_retries):
            try:
                response = await self.client.aio.models.generate_content(
                    model=self.model,
                    contents=reference_images + [prompt],
                    config=config,
                )
                break
            except ClientError as e:
                if client_error_code(e) == 429 and attempt < max_retries - 1:
                    wait_time = retry_delay * (2 ** attempt)
                    logging.warning(f"Rate limit hit (429), retrying in {wait_time}s... (attempt {attempt + 1}/{max_retries})")
                    await asyncio.sleep(wait_time)
                else:
                    raise

        image = None
        text = ""
        candidates = getattr(response, "candidates", None) or []
        content = getattr(candidates[0], "content", None) if candidates else None
        for part in getattr(content, "parts", None) or []:
            if part.text is not None:
                text += part.text
            elif part.inline_data is not None:
                image = image_from_response_part(part)

        if image is None:
            logging.error(f"No image generated. The response text is: {text}")
            raise ValueError("No image generated")

        if landscape_guard_requested(
            size=kwargs.get("size"),
            aspect_ratio=aspect_ratio,
            enforce_landscape=kwargs.get("enforce_landscape", True),
            allow_portrait=kwargs.get("allow_portrait", False),
        ):
            ensure_not_portrait(image)

        return ImageOutput(fmt="pil", ext="png", data=image)

