import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from agent_runtime.config import api_provider_from_base_url
from tools import imagineart_client as client
from tools.image_generator_imagineart_api import ImageGeneratorImagineArtAPI
from tools.video_generator_imagineart_api import VideoGeneratorImagineArtAPI


def _png_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (16, 9), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


class ImagineArtGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_image_text_only_request(self):
        calls = []

        async def fake_request(method, url, *, headers, payload=None):
            calls.append((method, url, payload))
            if method == "POST":
                return 202, {"status": "success", "data": {"id": "img-1", "status": "pending"}}, None
            return 200, {"status": "success", "data": {"id": "img-1", "status": "completed",
                                                       "images": [{"url": "https://cdn.example/out.png"}]}}, None

        async def fake_get_bytes(url):
            return 200, _png_bytes()

        generator = ImageGeneratorImagineArtAPI(api_key="test-key")
        with patch.dict(os.environ, {"VIMAX_IMAGE_POLL_INTERVAL_SECONDS": "0"}, clear=True), \
             patch.object(client, "_request_json", fake_request), \
             patch.object(client, "_get_bytes", fake_get_bytes):
            output = await generator.generate_single_image("A lighthouse", [], aspect_ratio="16:9")

        self.assertEqual(calls[0], ("POST", "https://api.imagine.art/v1/image/generate",
                                    {"model": "imagineart-2.0",
                                     "input": {"prompt": "A lighthouse", "aspect_ratio": "16:9"}}))
        self.assertEqual(calls[1][1], "https://api.imagine.art/v1/generations/img-1/status")
        self.assertEqual((output.fmt, output.ext, output.data.size), ("pil", "png", (16, 9)))

    async def test_image_references_use_edit_variant_and_upload_local_files(self):
        calls = []
        uploads = []

        async def fake_request(method, url, *, headers, payload=None):
            calls.append((method, url, payload))
            if url.endswith("/assets/files/uploads"):
                return 200, {"data": {"id": "asset-1", "upload_url": "https://storage.example/put"}}, None
            if "/assets/files/" in url:
                return 200, {"data": {"id": "asset-1", "status": "finished"}}, None
            if method == "POST":
                return 202, {"data": {"id": "img-2", "status": "pending"}}, None
            return 200, {"data": {"id": "img-2", "status": "completed",
                                   "images": [{"url": "https://cdn.example/edit.png"}]}}, None

        async def fake_put_bytes(url, *, data, content_type):
            uploads.append((url, content_type, len(data)))
            return 200

        async def fake_get_bytes(url):
            return 200, _png_bytes()

        with tempfile.TemporaryDirectory() as tmp:
            reference = Path(tmp) / "character.png"
            reference.write_bytes(_png_bytes())
            generator = ImageGeneratorImagineArtAPI(api_key="test-key")
            with patch.dict(os.environ, {"VIMAX_IMAGE_POLL_INTERVAL_SECONDS": "0"}, clear=True), \
                 patch.object(client, "_request_json", fake_request), \
                 patch.object(client, "_put_bytes", fake_put_bytes), \
                 patch.object(client, "_get_bytes", fake_get_bytes):
                await generator.generate_single_image(
                    "Same character, smiling",
                    [str(reference), "https://example.com/other.png"],
                    aspect_ratio="16:9",
                )

        self.assertEqual(uploads[0][:2], ("https://storage.example/put", "image/png"))
        submit = [call for call in calls if call[1].endswith("/image/generate")][0]
        self.assertEqual(submit[2]["model"], "imagineart-2.0-edit")
        self.assertEqual(submit[2]["input"]["image_urls"],
                         ["https://asset.imagine.art/processed/asset-1", "https://example.com/other.png"])

    async def test_image_rejects_references_for_text_only_model(self):
        generator = ImageGeneratorImagineArtAPI(api_key="test-key", model="imagineart-1.5")
        with self.assertRaisesRegex(ValueError, "does not accept reference images"):
            await generator.generate_single_image("A lighthouse", ["ref.png"])

    async def test_video_first_and_last_frames(self):
        calls = []

        async def fake_request(method, url, *, headers, payload=None):
            calls.append((method, url, payload))
            if method == "POST":
                return 202, {"data": {"id": "vid-1", "status": "pending"}}, None
            return 200, {"data": {"id": "vid-1", "status": "completed",
                                   "videos": [{"url": "https://cdn.example/clip.mp4"}]}}, None

        async def fake_get_bytes(url):
            return 200, b"mock-video"

        generator = VideoGeneratorImagineArtAPI(api_key="test-key")
        env = {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0",
               "VIMAX_IMAGINEART_VIDEO_DURATION": "8",
               "VIMAX_IMAGINEART_VIDEO_RESOLUTION": "720P"}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(client, "_request_json", fake_request), \
             patch.object(client, "_get_bytes", fake_get_bytes):
            output = await generator.generate_single_video(
                "A slow pan",
                ["https://example.com/first.png", "https://example.com/last.png"],
                aspect_ratio="16:9",
            )

        self.assertEqual(calls[0], ("POST", "https://api.imagine.art/v1/video/generate",
                                    {"model": "seedance-2.0-frames",
                                     "input": {"prompt": "A slow pan", "aspect_ratio": "16:9",
                                               "duration": 8, "resolution": "720P",
                                               "image_url": "https://example.com/first.png",
                                               "end_image_url": "https://example.com/last.png"}}))
        self.assertEqual((output.fmt, output.ext, output.data), ("bytes", "mp4", b"mock-video"))

    async def test_video_text_only_strips_frames_variant(self):
        calls = []

        async def fake_request(method, url, *, headers, payload=None):
            calls.append((method, url, payload))
            if method == "POST":
                return 202, {"data": {"id": "vid-2", "status": "pending"}}, None
            return 200, {"data": {"id": "vid-2", "status": "completed",
                                   "videos": [{"url": "https://cdn.example/clip.mp4"}]}}, None

        async def fake_get_bytes(url):
            return 200, b"clip"

        generator = VideoGeneratorImagineArtAPI(api_key="test-key", model="kling-4.0-frames")
        with patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True), \
             patch.object(client, "_request_json", fake_request), \
             patch.object(client, "_get_bytes", fake_get_bytes):
            await generator.generate_single_video("Waves", [], aspect_ratio="16:9", duration=5)

        # Kling lists duration as an enum of strings.
        self.assertEqual(calls[0][2], {"model": "kling-4.0",
                                       "input": {"prompt": "Waves", "aspect_ratio": "16:9", "duration": "5"}})

    async def test_failed_generation_raises(self):
        async def fake_request(method, url, *, headers, payload=None):
            if method == "POST":
                return 202, {"data": {"id": "vid-3", "status": "pending"}}, None
            return 200, {"data": {"id": "vid-3", "status": "failed"}}, None

        generator = VideoGeneratorImagineArtAPI(api_key="test-key")
        with patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True), \
             patch.object(client, "_request_json", fake_request):
            with self.assertRaisesRegex(RuntimeError, "generation failed"):
                await generator.generate_single_video("Waves", [])

    async def test_image_rejects_too_many_references(self):
        generator = ImageGeneratorImagineArtAPI(api_key="<redacted>")
        with self.assertRaisesRegex(ValueError, "at most 3 reference images"):
            await generator.generate_single_image(
                "Same character", [f"https://example.com/{i}.png" for i in range(4)]
            )

    async def test_video_rejects_last_frame_for_kling_2_6_pro(self):
        generator = VideoGeneratorImagineArtAPI(api_key="<redacted>", model="kling-2.6-pro")
        with self.assertRaisesRegex(ValueError, "does not accept a last frame"):
            await generator.generate_single_video(
                "A slow pan",
                ["https://example.com/first.png", "https://example.com/last.png"],
            )

    def test_provider_detection(self):
        self.assertEqual(api_provider_from_base_url("https://api.imagine.art/v1"), "imagineart")
        self.assertEqual(api_provider_from_base_url("https://api.imagine.art.evil.com/v1"), "")
        self.assertEqual(api_provider_from_base_url("https://openrouter.ai/api/v1"), "openrouter")


if __name__ == "__main__":
    unittest.main()
