import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from PIL import Image
from tools.pixeldojo import ImageGeneratorPixelDojo, VideoGeneratorPixelDojo


class PixelDojoTest(IsolatedAsyncioTestCase):
    async def test_media(self):
        with patch("tools.pixeldojo.PixelDojo") as provider:
            api = provider.return_value
            api.upload.return_value = "https://cdn.example/ref"
            limiter = AsyncMock()
            image = ImageGeneratorPixelDojo(rate_limiter=limiter)
            video = VideoGeneratorPixelDojo(duration=3)
            for ref in [[], ["frame.png"]]:

                def save_image(url, path):
                    Image.new("RGB", (16, 9)).save(path, format="PNG")
                    return path

                api.download.side_effect = save_image
                output = await image.generate_single_image("Boat", ref)
                self.assertEqual(output.data.size, (16, 9))
                self.assertEqual(
                    api.submit.call_args.args, ("p-image-edit" if ref else "p-image",)
                )

                def save_video(url, path):
                    path.write_bytes(b"0000ftypvideo")
                    return path

                api.download.side_effect = save_video
                output = await video.generate_single_video("Boat", ref)
                self.assertEqual(output.data, b"0000ftypvideo")
                self.assertEqual(
                    api.submit.call_args.kwargs.get("image"),
                    api.upload.return_value if ref else None,
                )
                self.assertEqual(api.submit.call_args.kwargs["duration"], 3)
            self.assertEqual(limiter.acquire.await_count, 2)
            with self.assertRaises(ValueError):
                await video.generate_single_video("Boat", ["a", "b", "c"])
            self.assertEqual(api.submit.call_count, 4)

    async def test_first_and_last_frame_order(self):
        with patch("tools.pixeldojo.PixelDojo") as provider:
            api = provider.return_value
            api.upload.side_effect = [
                "https://example.org/first",
                "https://example.org/last",
            ]
            api.download.return_value.read_bytes.return_value = b"0000ftypvideo"
            await VideoGeneratorPixelDojo().generate_single_video(
                "Turn", ["start.png", "end.png"]
            )
            self.assertEqual(
                api.submit.call_args.kwargs["image"], "https://example.org/first"
            )
            self.assertEqual(
                api.submit.call_args.kwargs["last_frame_image"],
                "https://example.org/last",
            )
            api.submit.assert_called_once()

    def test_agent_selects_pixeldojo_without_using_chat_key(self):
        from agent_runtime.vimax_adapters import (
            _build_image_generator,
            _build_video_generator,
        )
        from agent_runtime.config import image_api_key, video_api_key

        env = {"VIMAX_LLM_API_KEY": "chat-only"}
        for kind in ("IMAGE", "VIDEO"):
            env[f"VIMAX_{kind}_BASE_URL"] = "https://pixeldojo.ai/api/v1"
            env[f"VIMAX_{kind}_MODEL"] = "p-" + kind.lower()
        with patch.dict(os.environ, env, clear=True):
            self.assertFalse(image_api_key())
            self.assertFalse(video_api_key())
            os.environ["PIXELDOJO_API_KEY"] = "fixture"
            self.assertIsInstance(_build_image_generator(), ImageGeneratorPixelDojo)
            self.assertIsInstance(_build_video_generator(), VideoGeneratorPixelDojo)
