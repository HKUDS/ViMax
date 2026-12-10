import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.genai.errors import ClientError
from tenacity import wait_none

from tools.image_generator_nanobanana_google_api import ImageGeneratorNanobananaGoogleAPI


@pytest.mark.parametrize("codes, expected", [([429, 403], 403), ([403], 403), ([429] * 3, 429)])
def test_google_image_request_budget(codes, expected):
    generate = AsyncMock(side_effect=[ClientError(code, {"error": {"message": "test"}}) for code in codes])
    generator = ImageGeneratorNanobananaGoogleAPI.__new__(ImageGeneratorNanobananaGoogleAPI)
    generator.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    generator.model = "test"
    generator.rate_limiter = None
    attempt = ImageGeneratorNanobananaGoogleAPI.generate_single_image.retry_with(wait=wait_none())
    with pytest.raises(ClientError) as caught:
        asyncio.run(attempt(generator, "test"))
    assert caught.value.code == expected
    assert generate.await_count == len(codes)


def test_google_image_recovers_after_rate_limit():
    from PIL import Image

    frame = Image.new("RGB", (16, 9))
    part = SimpleNamespace(text=None, inline_data=True, as_image=lambda: frame)
    response = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])
    generator = ImageGeneratorNanobananaGoogleAPI.__new__(ImageGeneratorNanobananaGoogleAPI)
    generate = AsyncMock(side_effect=[ClientError(429, {}), response])
    generator.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    generator.model, generator.rate_limiter = "test", None
    attempt = ImageGeneratorNanobananaGoogleAPI.generate_single_image.retry_with(wait=wait_none())
    assert asyncio.run(attempt(generator, "test")).data is frame
    assert generate.await_count == 2
