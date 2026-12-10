import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from tools.video_generator_omni_google_api import VideoGeneratorOmniGoogleAPI


class GoogleOmniVideoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.status = 200
        self.response = {"status": "completed", "steps": [
            {"type": "user_input", "content": [{"type": "video", "data": "AAAA"}]},
            {"type": "model_output", "content": [{"type": "video", "data": "bXA0"}]},
        ]}

        async def handle(request):
            self.requests.append((request.headers.get("x-goog-api-key"), await request.json()))
            return web.json_response(self.response, status=self.status)

        app = web.Application()
        app.router.add_post("/v1beta/interactions", handle)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.enterContext(patch("tools.video_generator_omni_google_api.INTERACTIONS_URL",
                                str(server.make_url("/v1beta/interactions"))))
        self.generator = VideoGeneratorOmniGoogleAPI(api_key="offline-test")

    async def test_shot_requests_and_inline_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "first.jpg", Path(tmp) / "last.png"]
            for path in paths:
                path.write_bytes(path.name.encode())
            for count in range(3):
                frames = paths[:count]
                output = await self.generator.generate_single_video("pan left", list(map(str, frames)), progress=None)
                key, body = self.requests[-1]
                self.assertEqual((output.fmt, output.ext, output.data), ("bytes", "mp4", b"mp4"))
                self.assertEqual(key, "offline-test")
                self.assertEqual(body["model"], "gemini-omni-1.2-flash")
                self.assertEqual(body["response_format"], {"type": "video", "duration": "8s",
                                                          "aspect_ratio": "16:9", "resolution": "720p"})
                self.assertEqual(body["input"][-1], {"type": "text", "text": "pan left"})
                images = body["input"][:-1]
                self.assertEqual([i["mime_type"] for i in images], ["image/jpeg", "image/png"][:count])
                self.assertEqual([base64.b64decode(i["data"]) for i in images], [p.read_bytes() for p in frames])

    async def test_error_and_empty_output_never_resubmit(self):
        for code, body, error in [(403, {}, "403"), (429, {}, "429"), (200, {"status": "failed"}, "failed"),
                                  (200, {"status": "completed", "steps": self.response["steps"][:1]}, "no inline video")]:
            self.status, self.response = code, body
            with self.assertRaisesRegex(RuntimeError, error):
                await self.generator.generate_single_video("test", [])
        self.assertEqual(len(self.requests), 4)

    async def test_invalid_interpolation_duration_fails_before_request(self):
        with self.assertRaisesRegex(ValueError, "between 3 and 10"):
            await self.generator.generate_single_video("test", ["first.png", "last.png"], duration=12)
        self.assertFalse(self.requests)


def test_runtime_routes_google_models(monkeypatch):
    from agent_runtime import vimax_adapters as adapters
    import pytest

    for section in ("IMAGE", "VIDEO"):
        monkeypatch.setenv(f"VIMAX_{section}_BASE_URL", "https://generativelanguage.googleapis.com")
        monkeypatch.setenv(f"VIMAX_{section}_API_KEY", "offline-test")
    monkeypatch.setenv("VIMAX_IMAGE_MODEL", "gemini-test-image")
    with patch.object(adapters, "ImageGeneratorNanobananaGoogleAPI") as image:
        assert adapters._build_image_generator() is image.return_value
        image.assert_called_once_with(api_key="offline-test", model="gemini-test-image")
    monkeypatch.setenv("VIMAX_VIDEO_MODEL", "gemini-omni-1.2-flash")
    assert isinstance(adapters._build_video_generator(), VideoGeneratorOmniGoogleAPI)
    monkeypatch.setenv("VIMAX_VIDEO_MODEL", "veo-3.1-generate-preview")
    with patch.object(adapters, "VideoGeneratorVeoGoogleAPI") as veo:
        assert adapters._build_video_generator() is veo.return_value
    monkeypatch.setenv("VIMAX_VIDEO_MODEL", "unknown-model")
    with pytest.raises(RuntimeError, match="Unsupported Google video model"):
        adapters._build_video_generator()
