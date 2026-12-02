import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from agent_runtime.config import api_provider_from_base_url
from tools import fal_queue
from tools.image_generator_fal_api import ImageGeneratorFalAPI
from tools.video_generator_fal_api import VideoGeneratorFalAPI


class FalGeneratorTests(unittest.IsolatedAsyncioTestCase):
    def test_provider_from_base_url(self):
        self.assertEqual(api_provider_from_base_url("https://queue.fal.run"), "fal")
        self.assertEqual(api_provider_from_base_url("https://fal.ai"), "fal")

    def test_app_path_keeps_owner_and_app_only(self):
        self.assertEqual(fal_queue.app_path("fal-ai/veo3.1/image-to-video"), "fal-ai/veo3.1")

    async def test_image_with_reference_uses_edit_endpoint(self):
        captured = {}

        async def fake_run(api_key, endpoint, arguments, progress=None):
            captured.update(endpoint=endpoint, arguments=arguments)
            return {"images": [{"url": "https://v3.fal.media/a.png", "width": 1600, "height": 900}]}

        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.png"
            Image.new("RGB", (4, 4)).save(ref)
            with patch.object(fal_queue, "run_queued", fake_run):
                out = await ImageGeneratorFalAPI("k").generate_single_image("p", [str(ref)])
        self.assertEqual(captured["endpoint"], "fal-ai/nano-banana-pro/edit")
        self.assertTrue(captured["arguments"]["image_urls"][0].startswith("data:image/png;base64,"))
        self.assertEqual((out.fmt, out.data), ("url", "https://v3.fal.media/a.png"))

    async def test_image_without_reference_uses_text_endpoint(self):
        captured = {}

        async def fake_run(api_key, endpoint, arguments, progress=None):
            captured.update(endpoint=endpoint, arguments=arguments)
            return {"images": [{"url": "u", "width": 10, "height": 5}]}

        with patch.object(fal_queue, "run_queued", fake_run):
            await ImageGeneratorFalAPI("k").generate_single_image("p")
        self.assertEqual(captured["endpoint"], "fal-ai/nano-banana-pro")
        self.assertNotIn("image_urls", captured["arguments"])

    async def test_video_downloads_result(self):
        captured = {}

        async def fake_run(api_key, endpoint, arguments, progress=None):
            captured.update(endpoint=endpoint, arguments=arguments)
            return {"video": {"url": "https://v3.fal.media/v.mp4"}}

        async def fake_download(url):
            return b"mp4"

        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "f.png"
            Image.new("RGB", (4, 4)).save(ref)
            with patch.object(fal_queue, "run_queued", fake_run), patch("tools.video_generator_fal_api._download", fake_download):
                out = await VideoGeneratorFalAPI("k").generate_single_video("p", [str(ref)])
        self.assertEqual(captured["endpoint"], "fal-ai/veo3.1/image-to-video")
        self.assertEqual(captured["arguments"]["duration"], "8s")
        self.assertEqual((out.fmt, out.data), ("bytes", b"mp4"))

    async def test_queue_polls_until_completed(self):
        calls = []

        async def fake_request(method, url, *, headers, payload, timeout):
            calls.append((method, url))
            if method == "POST":
                return 200, {"request_id": "r1", "status_url": "https://queue.fal.run/x/requests/r1/status", "response_url": "https://queue.fal.run/x/requests/r1"}
            if url.endswith("/status"):
                return 200, {"status": "COMPLETED" if len([c for c in calls if c[1].endswith("/status")]) > 1 else "IN_PROGRESS"}
            return 200, {"ok": True}

        async def no_sleep(_):
            return None

        with patch.object(fal_queue, "_request", fake_request), patch.object(fal_queue.asyncio, "sleep", no_sleep):
            result = await fal_queue.run_queued("k", "fal-ai/x/y", {"prompt": "p"})
        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls[0], ("POST", "https://queue.fal.run/fal-ai/x/y"))


if __name__ == "__main__":
    unittest.main()
