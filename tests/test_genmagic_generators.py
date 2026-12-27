import base64
import os
import tempfile
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch

from PIL import Image

from agent_runtime.config import api_provider_from_base_url
from tools.image_generator_genmagic_api import (
    GenMagicImageAPIError,
    ImageGeneratorGenMagicAPI,
)
from tools.protocols import ImageGenerator, VideoGenerator
from tools.render_backend import RenderBackend
from tools.video_generator_genmagic_api import VideoGeneratorGenMagicAPI
from tools.video_generator_openrouter_api import VideoJobFailed


def _png_b64(width: int = 320, height: int = 180) -> str:
    img = Image.new("RGB", (width, height), (30, 120, 200))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class TestGenMagicImageGenerator(unittest.IsolatedAsyncioTestCase):
    def test_requires_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ImageGeneratorGenMagicAPI()

    def test_env_api_key_fallback_and_protocol(self):
        with patch.dict(os.environ, {"GENMAGIC_API_KEY": "gm_test_key"}):
            gen = ImageGeneratorGenMagicAPI()
        self.assertEqual(gen.api_key, "gm_test_key")
        self.assertIsInstance(gen, ImageGenerator)
        self.assertEqual(api_provider_from_base_url("https://genmagic.co/api/v1"), "genmagic")

    async def test_generate_single_image_sends_references_and_decodes_b64(self):
        gen = ImageGeneratorGenMagicAPI(
            api_key="gm_test_key",
            model="google/gemini-nano-banana-3",
        )
        captured = {}

        async def fake_post_json(url, *, headers, payload, timeout):
            captured["url"] = url
            captured["headers"] = headers
            captured["payload"] = payload
            return 200, {"data": [{"b64_json": _png_b64(320, 180)}]}

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            Image.new("RGB", (16, 16), (255, 0, 0)).save(tmp.name, format="PNG")
            ref_path = tmp.name

        try:
            with patch("tools.image_generator_genmagic_api._post_json", side_effect=fake_post_json):
                output = await gen.generate_single_image(
                    prompt="Cinematic sunlit workshop",
                    reference_image_paths=[ref_path],
                    aspect_ratio="16:9",
                )
        finally:
            os.unlink(ref_path)

        self.assertEqual(captured["url"], "https://genmagic.co/api/v1/images/generations")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer gm_test_key")
        self.assertEqual(captured["headers"]["X-GenMagic-Client"], "vimax")
        self.assertEqual(captured["payload"]["model"], "google/gemini-nano-banana-3")
        self.assertEqual(captured["payload"]["size"], "1536x864")
        self.assertEqual(captured["payload"]["response_format"], "b64_json")
        self.assertEqual(len(captured["payload"]["image"]), 1)
        self.assertTrue(captured["payload"]["image"][0].startswith("data:image/png;base64,"))
        self.assertEqual(output.fmt, "pil")
        self.assertEqual(output.ext, "png")
        self.assertEqual(output.data.size, (320, 180))

    async def test_non_retryable_4xx_raises_immediately(self):
        gen = ImageGeneratorGenMagicAPI(api_key="gm_test_key")
        mock_post = AsyncMock(return_value=(402, {"error": {"code": "insufficient_credits"}}))
        with patch("tools.image_generator_genmagic_api._post_json", mock_post):
            with self.assertRaises(GenMagicImageAPIError) as ctx:
                await gen.generate_single_image("A mountain cabin", [])
        self.assertEqual(ctx.exception.status_code, 402)
        self.assertEqual(mock_post.await_count, 1)


class TestGenMagicVideoGenerator(unittest.IsolatedAsyncioTestCase):
    def test_protocol_and_render_backend_config(self):
        config = {
            "image_generator": {
                "class_path": "tools.ImageGeneratorGenMagicAPI",
                "init_args": {"api_key": "gm_test_key", "model": "black-forest-labs/flux-3-1-image"},
            },
            "video_generator": {
                "class_path": "tools.VideoGeneratorGenMagicAPI",
                "init_args": {"api_key": "gm_test_key", "model": "bytedance/seedance-2.6"},
            },
        }
        backend = RenderBackend.from_config(config)
        self.assertIsInstance(backend.image_generator, ImageGenerator)
        self.assertIsInstance(backend.video_generator, VideoGenerator)
        self.assertEqual(backend.video_generator.model, "bytedance/seedance-2.6")

    async def test_generate_single_video_creates_polls_and_downloads(self):
        gen = VideoGeneratorGenMagicAPI(
            api_key="gm_test_key",
            model="google/veo-3.1-lite",
            duration=6,
            resolution="720p",
        )
        captured = {}

        async def fake_post_json(url, *, headers, payload, timeout, hard_timeout_seconds):
            captured["create_url"] = url
            captured["headers"] = headers
            captured["payload"] = payload
            return 200, {"id": "job_abc123", "status": "queued"}

        poll_responses = iter([
            (200, {"id": "job_abc123", "status": "processing"}),
            (200, {"id": "job_abc123", "status": "completed", "url": "https://cdn.example.com/clip.mp4"}),
        ])

        async def fake_get_json(url, *, headers, timeout, hard_timeout_seconds):
            captured.setdefault("poll_urls", []).append(url)
            return next(poll_responses)

        async def fake_get_bytes(url, *, headers, timeout, hard_timeout_seconds):
            captured["download_url"] = url
            captured["download_headers"] = headers
            return 200, b"\x00\x00\x00\x18ftypmp42"

        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}),
            patch("tools.video_generator_genmagic_api._post_json", side_effect=fake_post_json),
            patch("tools.video_generator_genmagic_api._get_json", side_effect=fake_get_json),
            patch("tools.video_generator_genmagic_api._get_bytes", side_effect=fake_get_bytes),
        ):
            output = await gen.generate_single_video(
                prompt="Slow tracking shot across a misty lake",
                reference_image_paths=[],
                aspect_ratio="16:9",
            )

        self.assertEqual(captured["create_url"], "https://genmagic.co/api/v1/videos")
        self.assertEqual(captured["headers"]["X-GenMagic-Client"], "vimax")
        self.assertEqual(captured["payload"]["model"], "google/veo-3.1-lite")
        self.assertEqual(captured["payload"]["duration"], 6)
        self.assertEqual(captured["payload"]["resolution"], "720p")
        self.assertEqual(captured["poll_urls"], [
            "https://genmagic.co/api/v1/videos/job_abc123",
            "https://genmagic.co/api/v1/videos/job_abc123",
        ])
        self.assertEqual(captured["download_url"], "https://cdn.example.com/clip.mp4")
        self.assertEqual(captured["download_headers"], {})
        self.assertEqual(output.fmt, "bytes")
        self.assertEqual(output.ext, "mp4")
        self.assertEqual(output.data, b"\x00\x00\x00\x18ftypmp42")

    async def test_failed_job_raises_video_job_failed(self):
        gen = VideoGeneratorGenMagicAPI(api_key="gm_test_key")

        async def fake_post_json(url, *, headers, payload, timeout, hard_timeout_seconds):
            return 200, {"id": "job_fail1", "status": "queued"}

        async def fake_get_json(url, *, headers, timeout, hard_timeout_seconds):
            return 200, {"id": "job_fail1", "status": "failed", "error": "provider rejected prompt"}

        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}),
            patch("tools.video_generator_genmagic_api._post_json", side_effect=fake_post_json),
            patch("tools.video_generator_genmagic_api._get_json", side_effect=fake_get_json),
        ):
            with self.assertRaises(VideoJobFailed):
                await gen.generate_single_video("test prompt", [])

    def test_agent_factories_auto_select_genmagic_from_base_url(self):
        from agent_runtime.vimax_adapters import _build_image_generator, _build_video_generator

        env = {
            "VIMAX_IMAGE_API_KEY": "gm_test_key",
            "VIMAX_IMAGE_BASE_URL": "https://genmagic.co/api/v1",
            "VIMAX_IMAGE_MODEL": "google/gemini-nano-banana-3",
            "VIMAX_VIDEO_API_KEY": "gm_test_key",
            "VIMAX_VIDEO_BASE_URL": "https://genmagic.co/api/v1",
            "VIMAX_VIDEO_MODEL": "bytedance/seedance-2.6",
        }
        with patch.dict(os.environ, env, clear=False):
            img_gen = _build_image_generator()
            vid_gen = _build_video_generator()
        self.assertIsInstance(img_gen, ImageGeneratorGenMagicAPI)
        self.assertIsInstance(vid_gen, VideoGeneratorGenMagicAPI)
        self.assertEqual(img_gen.model, "google/gemini-nano-banana-3")
        self.assertEqual(vid_gen.model, "bytedance/seedance-2.6")


if __name__ == "__main__":
    unittest.main()
