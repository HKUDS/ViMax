import base64
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from google.genai._gaos.google_genai import _normalize_create_body
from google.genai._gaos.types.interactions import CreateModelInteraction, Interaction
from google.genai.errors import ClientError
from PIL import Image

from tools.image_generator_nanobanana_google_api import ImageGeneratorNanobananaGoogleAPI
from tools.video_generator_omni_google_api import VideoGeneratorOmniGoogleAPI


def _make_png_bytes(width: int = 160, height: int = 90) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


class TestImageGeneratorNanobananaGoogleAPI(unittest.IsolatedAsyncioTestCase):
    def test_accepts_model_and_preserves_positional_rate_limiter(self):
        limiter = object()
        gen_default = ImageGeneratorNanobananaGoogleAPI("dummy-key", limiter)
        self.assertIs(gen_default.rate_limiter, limiter)
        self.assertEqual(gen_default.model, "gemini-2.5-flash-image")

        gen_custom = ImageGeneratorNanobananaGoogleAPI(api_key="dummy-key", model="gemini-3.1-flash-image")
        self.assertEqual(gen_custom.model, "gemini-3.1-flash-image")

    async def test_generate_single_image_uses_configured_model_and_retries_429(self):
        gen = ImageGeneratorNanobananaGoogleAPI(api_key="dummy-key", model="gemini-3.1-flash-image")
        png_bytes = _make_png_bytes(320, 180)
        response = SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text=None, inline_data={"data": png_bytes})]))]
        )
        err_429 = ClientError(429, {"error": {"message": "rate limited"}})
        generate = AsyncMock(side_effect=[err_429, response])
        gen.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))

        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.png"
            ref.write_bytes(_make_png_bytes())
            with patch("tools.image_generator_nanobanana_google_api.asyncio.sleep", new=AsyncMock()):
                out = await gen.generate_single_image("a cricket pitch", [str(ref)], aspect_ratio="16:9")

        self.assertEqual(generate.await_count, 2)
        self.assertEqual(generate.await_args.kwargs["model"], "gemini-3.1-flash-image")
        self.assertEqual(out.fmt, "pil")
        self.assertEqual(out.data.size, (320, 180))

    async def test_empty_candidates_raises_value_error(self):
        gen = ImageGeneratorNanobananaGoogleAPI(api_key="dummy-key")
        gen.client = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(return_value=SimpleNamespace(candidates=[]))))
        )
        with patch.object(gen.generate_single_image.retry, "sleep", new=AsyncMock()):
            with self.assertRaisesRegex(ValueError, "No image generated"):
                await gen.generate_single_image("empty")


class TestVideoGeneratorOmniGoogleAPI(unittest.IsolatedAsyncioTestCase):
    async def test_text_to_video_validates_schema_and_returns_bytes(self):
        gen = VideoGeneratorOmniGoogleAPI(api_key="dummy-key", poll_interval=0, retry_delay_seconds=0)
        captured = []
        progress_events = []

        async def fake_create(**kwargs):
            captured.append(kwargs)
            CreateModelInteraction.model_validate(_normalize_create_body(kwargs))
            return Interaction.model_validate({
                "id": "int-1",
                "status": "completed",
                "steps": [{
                    "type": "model_output",
                    "content": [{"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(b"mp4-bytes").decode()}],
                }],
            })

        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=fake_create, get=AsyncMock())))
        out = await gen.generate_single_video(
            prompt="a cricketer practicing at dawn",
            reference_image_paths=[],
            progress=lambda stage, message, metadata: progress_events.append((stage, message, metadata)),
        )

        self.assertEqual(out.fmt, "bytes")
        self.assertEqual(out.data, b"mp4-bytes")
        self.assertEqual(captured[0]["model"], "gemini-omni-1.2-flash")
        self.assertEqual(captured[0]["response_format"]["duration"], "8s")
        self.assertEqual([s for s, _, _ in progress_events], ["video_create", "video_task_created"])

    async def test_first_and_last_frames_poll_until_completed(self):
        gen = VideoGeneratorOmniGoogleAPI(api_key="dummy-key", poll_interval=0, retry_delay_seconds=0)
        captured = []

        async def fake_create(**kwargs):
            captured.append(kwargs)
            CreateModelInteraction.model_validate(_normalize_create_body(kwargs))
            return Interaction.model_validate({"id": "int-2", "status": "in_progress"})

        fake_get = AsyncMock(side_effect=[
            Interaction.model_validate({"id": "int-2", "status": "queued"}),
            Interaction.model_validate({
                "id": "int-2",
                "status": "completed",
                "steps": [{
                    "type": "model_output",
                    "content": [{"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(b"polled-mp4").decode()}],
                }],
            }),
        ])
        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=fake_create, get=fake_get)))

        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "first.png"
            last = Path(tmp) / "last.png"
            first.write_bytes(_make_png_bytes())
            last.write_bytes(_make_png_bytes())
            out = await gen.generate_single_video("transition shot", [str(first), str(last)], seconds=6)

        self.assertEqual(fake_get.await_count, 2)
        self.assertEqual(out.data, b"polled-mp4")
        self.assertEqual(captured[0]["response_format"]["duration"], "6s")
        self.assertEqual(len(captured[0]["input"]), 3)
        self.assertEqual(captured[0]["input"][0]["type"], "image")
        self.assertEqual(captured[0]["input"][1]["type"], "image")
        self.assertIn("starting frame", captured[0]["input"][2]["text"])

    async def test_uri_outputs_handle_http_url_and_files_download(self):
        gen = VideoGeneratorOmniGoogleAPI(api_key="dummy-key", poll_interval=0, retry_delay_seconds=0)

        gen.client = SimpleNamespace(
            aio=SimpleNamespace(interactions=SimpleNamespace(create=AsyncMock(return_value=Interaction.model_validate({
                "id": "int-url",
                "status": "completed",
                "steps": [{"type": "model_output", "content": [{"type": "video", "uri": "https://example.invalid/out.mp4"}]}],
            })))),
            files=SimpleNamespace(download=MagicMock()),
        )
        out_url = await gen.generate_single_video("url output")
        self.assertEqual(out_url.fmt, "url")
        self.assertEqual(out_url.data, "https://example.invalid/out.mp4")

        download = MagicMock(return_value=b"downloaded-mp4")
        gen.client = SimpleNamespace(
            aio=SimpleNamespace(interactions=SimpleNamespace(create=AsyncMock(return_value=Interaction.model_validate({
                "id": "int-file",
                "status": "completed",
                "steps": [{"type": "model_output", "content": [{"type": "video", "uri": "files/video-123"}]}],
            })))),
            files=SimpleNamespace(download=download),
        )
        out_file = await gen.generate_single_video("file output")
        download.assert_called_once_with(file="files/video-123")
        self.assertEqual(out_file.fmt, "bytes")
        self.assertEqual(out_file.data, b"downloaded-mp4")

    async def test_retries_429_and_fails_fast_on_400_or_poll_timeout(self):
        gen = VideoGeneratorOmniGoogleAPI(api_key="dummy-key", poll_interval=0, max_poll_attempts=2, retry_delay_seconds=0)

        # Retry 429 -> recover
        create_429 = AsyncMock(side_effect=[
            ClientError(429, {"error": {"message": "rate limit"}}),
            Interaction.model_validate({
                "id": "int-ok",
                "status": "completed",
                "steps": [{"type": "model_output", "content": [{"type": "video", "data": base64.b64encode(b"ok").decode()}]}],
            }),
        ])
        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=create_429)))
        out = await gen.generate_single_video("retry test")
        self.assertEqual(create_429.await_count, 2)
        self.assertEqual(out.data, b"ok")

        # 400 fails immediately without retry
        create_400 = AsyncMock(side_effect=ClientError(400, {"error": {"message": "bad request"}}))
        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=create_400)))
        with self.assertRaises(ClientError):
            await gen.generate_single_video("bad test")
        self.assertEqual(create_400.await_count, 1)

        # Unbounded polling is capped by max_poll_attempts even when poll_interval=0
        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(
            create=AsyncMock(return_value=Interaction.model_validate({"id": "int-hang", "status": "in_progress"})),
            get=AsyncMock(return_value=Interaction.model_validate({"id": "int-hang", "status": "in_progress"})),
        )))
        with self.assertRaises(TimeoutError):
            await gen.generate_single_video("hang test")

    async def test_failed_status_or_missing_interactions_api_raises(self):
        gen = VideoGeneratorOmniGoogleAPI(api_key="dummy-key", poll_interval=0, retry_delay_seconds=0)
        gen.client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(
            create=AsyncMock(return_value=Interaction.model_validate({
                "id": "int-fail",
                "status": "failed",
                "errors": [{"message": "safety block"}],
            }))
        )))
        with self.assertRaisesRegex(RuntimeError, "Video generation failed"):
            await gen.generate_single_video("fail test")

        gen.client = SimpleNamespace(aio=SimpleNamespace())
        with self.assertRaisesRegex(RuntimeError, "Interactions API"):
            await gen.generate_single_video("old sdk")


if __name__ == "__main__":
    unittest.main()
