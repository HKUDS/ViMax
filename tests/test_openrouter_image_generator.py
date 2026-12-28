import base64
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

from agent_runtime.vimax_adapters import _build_image_generator
from tools.image_generator_openrouter_api import (
    ImageGeneratorOpenRouterAPI,
    OpenRouterImageAPIError,
    _is_retryable_image_error,
)


def _encoded_png(size: tuple[int, int] = (16, 9)) -> str:
    buffer = BytesIO()
    Image.new("RGB", size, "blue").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class OpenRouterImageGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_generates_image_with_dedicated_images_api(self):
        captured = {}

        async def fake_post(url, *, headers, payload, timeout):
            captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
            return 200, {"data": [{"b64_json": _encoded_png(), "media_type": "image/png"}]}

        progress = []
        generator = ImageGeneratorOpenRouterAPI(api_key="secret", model="openai/gpt-image-2")
        with patch("tools.image_generator_openrouter_api._post_json", fake_post):
            result = await generator.generate_single_image(
                "a cinematic beach",
                aspect_ratio="16:9",
                progress=lambda stage, message, metadata: progress.append((stage, message, metadata)),
            )

        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/images")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(captured["payload"]["model"], "openai/gpt-image-2")
        self.assertEqual(captured["payload"]["aspect_ratio"], "16:9")
        self.assertIn("landscape image", captured["payload"]["prompt"])
        self.assertEqual(result.data.size, (16, 9))
        self.assertEqual(result.ext, "png")
        self.assertEqual([item[0] for item in progress], ["image_generation", "image_completed"])

    async def test_portrait_request_sets_native_ratio_without_landscape_prompt(self):
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png((9, 16))}]}))
        with patch("tools.image_generator_openrouter_api._post_json", post):
            result = await ImageGeneratorOpenRouterAPI("test").generate_single_image(
                "vertical street", aspect_ratio="9:16")
        self.assertEqual(post.await_args.kwargs["payload"]["aspect_ratio"], "9:16")
        self.assertEqual(post.await_args.kwargs["payload"]["prompt"], "vertical street")
        self.assertEqual(result.data.size, (9, 16))

    async def test_reference_images_use_data_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            reference_path = Path(tmp) / "reference.png"
            Image.new("RGB", (16, 9), "red").save(reference_path)
            post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png()}]}))
            generator = ImageGeneratorOpenRouterAPI(api_key="secret")
            with patch("tools.image_generator_openrouter_api._post_json", post):
                await generator.generate_single_image("edit this", [str(reference_path)])

        payload = post.await_args.kwargs["payload"]
        reference_url = payload["input_references"][0]["image_url"]["url"]
        self.assertTrue(reference_url.startswith("data:image/png;base64,"))

    async def test_nano_banana_3_native_options_and_reference_limit(self):
        model = "google/gemini-nano-banana-3"
        generator = ImageGeneratorOpenRouterAPI(api_key="test", model=model)
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png((4, 5))}]}))
        paths = [f"{i}.png" for i in range(14)]
        with patch("tools.image_generator_openrouter_api._post_json", post), \
             patch("tools.image_generator_openrouter_api.image_path_to_b64", side_effect=lambda p, mime: p):
            result = await generator.generate_single_image("portrait", paths, aspect_ratio="4:5",
                                                          resolution="2K", quality="high", output_compression=80)
            self.assertEqual(result.data.size, (4, 5))
            self.assertEqual(post.await_args.args, ("https://openrouter.ai/api/v1/images",))
            payload = post.await_args.kwargs["payload"]
            self.assertEqual((payload["model"], payload["aspect_ratio"], payload["resolution"]), (model, "4:5", "2K"))
            self.assertEqual([r["image_url"]["url"] for r in payload["input_references"]], paths)
            self.assertNotIn("quality", payload)
            self.assertNotIn("output_compression", payload)
            with self.assertRaisesRegex(ValueError, "14 reference"):
                await generator.generate_single_image("portrait", paths + ["extra.png"])
            with self.assertRaisesRegex(ValueError, "resolution"):
                await generator.generate_single_image("portrait", resolution="3K")
            post.assert_awaited_once()

    async def test_seedream_uses_native_image_parameters(self):
        generator = ImageGeneratorOpenRouterAPI("test", model="bytedance-seed/seedream-5-5")
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png()}]}))
        with patch("tools.image_generator_openrouter_api._post_json", post), \
             patch("tools.image_generator_openrouter_api.image_path_to_b64", side_effect=lambda path, **_: path):
            await generator.generate_single_image("racing car", aspect_ratio="16:9")
            payload = post.await_args.kwargs["payload"]
            self.assertEqual((payload["resolution"], payload["output_format"]), ("1K", "png"))
            self.assertNotIn("quality", payload)
            self.assertNotIn("output_compression", payload)
            await generator.generate_single_image("race", ["track.png", "car.png"], resolution="1.5K")
            edit = post.await_args.kwargs["payload"]
            self.assertEqual(edit["resolution"], "1.5K")
            self.assertEqual([r["image_url"]["url"] for r in edit["input_references"]], ["track.png", "car.png"])
            with self.assertRaisesRegex(ValueError, "10 reference"):
                await generator.generate_single_image("race", ["test.png"] * 11)
            with self.assertRaisesRegex(ValueError, "resolution"):
                await generator.generate_single_image("race", resolution="4K")
            self.assertEqual(post.await_count, 2)

    async def test_non_retryable_client_error_is_not_repeated(self):
        post = AsyncMock(return_value=(400, {"error": {"message": "bad request"}}))
        generator = ImageGeneratorOpenRouterAPI(api_key="secret")
        with patch("tools.image_generator_openrouter_api._post_json", post):
            with self.assertRaises(OpenRouterImageAPIError):
                await generator.generate_single_image("bad request")
        self.assertEqual(post.await_count, 1)

    def test_retry_policy_is_bounded_to_transient_errors_and_portrait_outputs(self):
        self.assertTrue(_is_retryable_image_error(OpenRouterImageAPIError(429, {})))
        self.assertTrue(_is_retryable_image_error(OpenRouterImageAPIError(500, {})))
        self.assertTrue(_is_retryable_image_error(ValueError("Generated image is portrait-oriented (9x16); retrying for a landscape frame")))
        self.assertFalse(_is_retryable_image_error(OpenRouterImageAPIError(401, {})))
        self.assertFalse(_is_retryable_image_error(ValueError("invalid reference image")))

    def test_agent_factory_selects_openrouter_from_image_base_url(self):
        with patch("agent_runtime.vimax_adapters.image_api_key", return_value="secret"), \
             patch("agent_runtime.vimax_adapters.image_model", return_value="openai/gpt-image-2"), \
             patch("agent_runtime.vimax_adapters.image_base_url", return_value="https://openrouter.ai/api/v1"):
            generator = _build_image_generator()
        self.assertIsInstance(generator, ImageGeneratorOpenRouterAPI)
        self.assertEqual(generator.model, "openai/gpt-image-2")


if __name__ == "__main__":
    unittest.main()
