import asyncio
import base64
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import yaml
from aiohttp import test_utils, web
from PIL import Image

from agent_runtime.config import (
    api_provider_from_base_url,
    image_api_key,
    llm_api_key,
    load_agent_config,
    video_api_key,
    video_provider,
)
from agent_runtime.framing import shared_ratios
from agent_runtime.vimax_adapters import _build_image_generator, _build_video_generator
from interfaces.video_output import VideoOutput
from tools import ImageGeneratorOrvadoAPI, RenderBackend, VideoGeneratorOrvadoAPI
from tools import image_generator_orvado_api as img_api
from tools import video_generator_orvado_api as vid_api
from tools.image_generator_orvado_api import OrvadoImageAPIError, _is_retryable_image_error
from tools.video_generator_orvado_api import OrvadoVideoJobFailed
from utils.provider_presets import PROVIDER_PRESETS, resolve_chat_model_config

REPO_ROOT = Path(__file__).resolve().parent.parent


def _png_bytes(size: tuple[int, int] = (16, 9), color: str = "blue") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _encoded_png(size: tuple[int, int] = (16, 9), color: str = "blue") -> str:
    return base64.b64encode(_png_bytes(size, color)).decode("ascii")


class OrvadoPresetAndConfigTests(unittest.TestCase):
    def setUp(self):
        load_agent_config.cache_clear()

    def tearDown(self):
        load_agent_config.cache_clear()

    def test_orvado_provider_preset_resolves_defaults_and_env_key(self):
        self.assertIn("orvado", PROVIDER_PRESETS)
        self.assertEqual(PROVIDER_PRESETS["orvado"]["base_url"], "https://orvado.dev/v1")
        self.assertEqual(PROVIDER_PRESETS["orvado"]["env_key"], "ORVADO_API_KEY")
        self.assertEqual(PROVIDER_PRESETS["orvado"]["default_model"], "gpt-6.1-sol")

        with patch.dict(os.environ, {"ORVADO_API_KEY": "orv-env-key"}, clear=True):
            resolved = resolve_chat_model_config({"model_provider": "orvado"})
        self.assertEqual(resolved["model_provider"], "openai")
        self.assertEqual(resolved["base_url"], "https://orvado.dev/v1")
        self.assertEqual(resolved["model"], "gpt-6.1-sol")
        self.assertEqual(resolved["api_key"], "orv-env-key")

    def test_orvado_yaml_templates_are_valid_and_safe(self):
        agent_cfg = yaml.safe_load((REPO_ROOT / "configs" / "orvado.yaml").read_text(encoding="utf-8"))
        for section in ("llm", "image", "video"):
            self.assertEqual(agent_cfg[section]["base_url"], "https://orvado.dev/v1")
            self.assertEqual(agent_cfg[section]["api_key"], "")

        for name in ("idea2video_orvado.yaml", "script2video_orvado.yaml"):
            with self.subTest(name=name):
                cfg = yaml.safe_load((REPO_ROOT / "configs" / name).read_text(encoding="utf-8"))
                self.assertEqual(cfg["chat_model"]["init_args"]["model_provider"], "orvado")
                self.assertFalse(cfg["chat_model"]["init_args"].get("api_key"))
                self.assertEqual(cfg["image_generator"]["class_path"], "tools.ImageGeneratorOrvadoAPI")
                self.assertEqual(cfg["video_generator"]["class_path"], "tools.VideoGeneratorOrvadoAPI")
                for section in ("image_generator", "video_generator"):
                    key = cfg[section]["init_args"].get("api_key")
                    self.assertFalse(key)
                    self.assertNotIn("<", str(key or ""))
                backend = RenderBackend.from_config(cfg)
                self.assertIsInstance(backend.image_generator, ImageGeneratorOrvadoAPI)
                self.assertIsInstance(backend.video_generator, VideoGeneratorOrvadoAPI)

    def test_api_provider_detection_and_single_key_scoping(self):
        self.assertEqual(api_provider_from_base_url("https://orvado.dev/v1"), "orvado")
        self.assertEqual(api_provider_from_base_url("https://ORVADO.DEV/v1/"), "orvado")
        self.assertEqual(api_provider_from_base_url("https://orvado.dev.evil.example/v1"), "")

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "configs"
            config_dir.mkdir()
            (config_dir / "agent.local.yaml").write_text(
                (REPO_ROOT / "configs" / "orvado.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"ORVADO_API_KEY": "single-key"}, clear=True):
                self.assertEqual(llm_api_key(tmp), "single-key")
                self.assertEqual(image_api_key(tmp), "single-key")
                self.assertEqual(video_api_key(tmp), "single-key")
                self.assertEqual(video_provider(tmp), "orvado")
                self.assertIsInstance(_build_image_generator(tmp), ImageGeneratorOrvadoAPI)
                self.assertIsInstance(_build_video_generator(tmp), VideoGeneratorOrvadoAPI)
                self.assertEqual(shared_ratios(tmp), ["16:9", "9:16", "1:1", "21:9"])

    def test_orvado_env_key_does_not_leak_to_other_providers(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ORVADO_API_KEY": "orv-secret"}, clear=True):
            self.assertEqual(llm_api_key(tmp), "")
            self.assertEqual(image_api_key(tmp), "")
            self.assertEqual(video_api_key(tmp), "")


class OrvadoImageGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_nano_banana_generates_from_url_response(self):
        captured = {}

        async def fake_post(url, *, headers, payload, timeout):
            captured.update(url=url, headers=headers, payload=payload)
            return 200, {"data": [{"url": "https://cdn.example/image.png"}]}

        async def fake_get_bytes(url, *, headers, timeout):
            captured["download_url"] = url
            captured["download_headers"] = headers
            return 200, _png_bytes((16, 9))

        progress = []
        generator = ImageGeneratorOrvadoAPI(api_key="orv-key", model="nano-banana-3")
        with patch.object(img_api, "_post_json", fake_post), patch.object(img_api, "_get_bytes", fake_get_bytes):
            result = await generator.generate_single_image(
                "misty pine forest",
                aspect_ratio="16:9",
                resolution="2K",
                output_format="png",
                progress=lambda stage, message, metadata: progress.append((stage, message, metadata)),
            )

        self.assertEqual(captured["url"], "https://orvado.dev/v1/images/generations")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer orv-key")
        self.assertEqual(captured["payload"]["model"], "nano-banana-3")
        self.assertEqual(captured["payload"]["aspect_ratio"], "16:9")
        self.assertEqual(captured["payload"]["resolution"], "2k")
        self.assertEqual(captured["payload"]["output_format"], "png")
        self.assertEqual(captured["payload"]["response_format"], "url")
        self.assertIn("landscape image", captured["payload"]["prompt"])
        self.assertEqual(captured["download_url"], "https://cdn.example/image.png")
        self.assertEqual(captured["download_headers"], {})
        self.assertEqual(result.data.size, (16, 9))
        self.assertEqual(result.ext, "png")
        self.assertEqual([item[0] for item in progress], ["image_generation", "image_completed"])

    async def test_gpt_image_maps_keyframe_size_and_decodes_b64(self):
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png((16, 9))}]}))
        generator = ImageGeneratorOrvadoAPI(api_key="orv-key", model="gpt-image-2.6-sunburst")
        with patch.object(img_api, "_post_json", post):
            result = await generator.generate_single_image(
                "minimal ceramic mug",
                aspect_ratio="16:9",
                size="1600x900",
                quality="high",
            )

        payload = post.await_args.kwargs["payload"]
        self.assertEqual(payload["model"], "gpt-image-2.6-sunburst")
        self.assertEqual(payload["size"], "1536x1024")
        self.assertEqual(payload["quality"], "high")
        self.assertNotIn("aspect_ratio", payload)
        self.assertEqual(result.data.size, (16, 9))

    async def test_portrait_request_skips_landscape_guard(self):
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png((9, 16))}]}))
        generator = ImageGeneratorOrvadoAPI(api_key="orv-key", model="nano-banana-3")
        with patch.object(img_api, "_post_json", post):
            result = await generator.generate_single_image("vertical neon alley", aspect_ratio="9:16")

        payload = post.await_args.kwargs["payload"]
        self.assertEqual(payload["prompt"], "vertical neon alley")
        self.assertEqual(payload["aspect_ratio"], "9:16")
        self.assertEqual(result.data.size, (9, 16))

    async def test_reference_images_use_multipart_edits_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref_a = Path(tmp) / "ref_a.png"
            ref_b = Path(tmp) / "ref_b.jpg"
            Image.new("RGB", (16, 9), "red").save(ref_a)
            Image.new("RGB", (16, 9), "green").save(ref_b)
            post_multipart = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png((16, 9))}]}))
            generator = ImageGeneratorOrvadoAPI(api_key=None, model="nano-banana-3")
            with patch.dict(os.environ, {"ORVADO_API_KEY": "env-orv-key"}, clear=True), \
                 patch.object(img_api, "_post_multipart", post_multipart):
                await generator.generate_single_image(
                    "combine references",
                    [str(ref_a), str(ref_b)],
                    aspect_ratio="16:9",
                    resolution="1K",
                )

        self.assertEqual(post_multipart.await_args.args, ("https://orvado.dev/v1/images/edits",))
        kwargs = post_multipart.await_args.kwargs
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer env-orv-key"})
        self.assertEqual(kwargs["fields"]["model"], "nano-banana-3")
        self.assertEqual(kwargs["fields"]["resolution"], "1k")
        self.assertEqual([item[0] for item in kwargs["files"]], ["ref_a.png", "ref_b.jpg"])

    async def test_validates_reference_limit_resolution_and_missing_key(self):
        generator = ImageGeneratorOrvadoAPI(api_key="orv-key", model="nano-banana-3")
        with self.assertRaisesRegex(ValueError, "at most 4 reference"):
            await generator.generate_single_image("too many", ["a.png"] * 5)
        with self.assertRaisesRegex(ValueError, "1K, 2K, or 4K"):
            await generator.generate_single_image("bad res", resolution="3K")

        no_key_gen = ImageGeneratorOrvadoAPI(api_key=None)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "ORVADO_API_KEY"):
                await no_key_gen.generate_single_image("hello")

    async def test_non_retryable_client_error_is_not_repeated(self):
        post = AsyncMock(return_value=(400, {"error": {"message": "bad request"}}))
        generator = ImageGeneratorOrvadoAPI(api_key="orv-key")
        with patch.object(img_api, "_post_json", post):
            with self.assertRaises(OrvadoImageAPIError):
                await generator.generate_single_image("bad request")
        self.assertEqual(post.await_count, 1)

    def test_retry_policy_matches_transient_errors(self):
        self.assertTrue(_is_retryable_image_error(OrvadoImageAPIError(429, {})))
        self.assertTrue(_is_retryable_image_error(OrvadoImageAPIError(503, {})))
        self.assertTrue(_is_retryable_image_error(ValueError("Generated image is portrait-oriented (9x16)")))
        self.assertFalse(_is_retryable_image_error(OrvadoImageAPIError(401, {})))


class OrvadoVideoGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_submit_poll_and_download_for_kling_and_seedance(self):
        cases = [
            ("kling-4.0", [], {}, {"duration": 5, "resolution": "720p"}, False),
            (
                "seedance-2.6-flash",
                ["https://cdn.example/first.png", "https://cdn.example/last.png"],
                {
                    "VIMAX_ORVADO_VIDEO_DURATION": "8",
                    "VIMAX_ORVADO_VIDEO_RESOLUTION": "1080p",
                    "VIMAX_ORVADO_GENERATE_AUDIO": "false",
                },
                {"duration": 8, "resolution": "1080p", "generate_audio": False},
                True,
            ),
            ("magi-2", [], {}, {"duration": 5, "resolution": "1080p"}, False),
            ("custom-future-model", [], {"VIMAX_ORVADO_VIDEO_DURATION": "7"}, {"duration": 7, "resolution": "720p"}, False),
        ]
        for model, refs, env, expected_opts, has_content in cases:
            with (
                self.subTest(model=model),
                patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0", "ORVADO_API_KEY": "env-key", **env}, clear=True),
                patch.object(vid_api, "_post_json", return_value=(202, {"id": "at_123/a", "status": "queued"})) as submit,
                patch.object(vid_api, "_get_json", return_value=(200, {"id": "at_123/a", "status": "completed", "result": {"videos": [{"url": "https://cdn.example/out.mp4"}]}})) as poll,
                patch.object(vid_api, "_get_bytes", return_value=(200, b"mp4-bytes")) as download,
            ):
                generator = VideoGeneratorOrvadoAPI(api_key=None, model=model)
                output = await generator.generate_single_video("slow dolly shot", refs, aspect_ratio="16:9")
                self.assertIsInstance(output, VideoOutput)
                self.assertEqual(output.data, b"mp4-bytes")
                self.assertEqual(submit.await_args.args, ("https://orvado.dev/v1/async/videos",))
                headers = submit.await_args.kwargs["headers"]
                self.assertEqual(headers["Authorization"], "Bearer env-key")
                self.assertTrue(headers["Idempotency-Key"].startswith("vimax-"))
                payload = submit.await_args.kwargs["payload"]
                self.assertEqual(payload["model"], model)
                for key, val in expected_opts.items():
                    self.assertEqual(payload[key], val)
                if has_content:
                    self.assertEqual(
                        payload["content"],
                        [
                            {"type": "image_url", "image_url": {"url": "https://cdn.example/first.png"}, "role": "first_frame"},
                            {"type": "image_url", "image_url": {"url": "https://cdn.example/last.png"}, "role": "last_frame"},
                        ],
                    )
                self.assertEqual(poll.await_args.args, ("https://orvado.dev/v1/async/videos/at_123%2Fa",))
                self.assertEqual(download.await_args.args, ("https://cdn.example/out.mp4",))
                self.assertEqual(download.await_args.kwargs["headers"], {})

    async def test_local_reference_paths_are_encoded_as_data_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / "first.png"
            Image.new("RGB", (16, 9), "blue").save(frame)
            with (
                patch.object(
                    vid_api,
                    "_post_json",
                    return_value=(200, {"id": "at_fast", "status": "completed", "result": {"videos": [{"url": "https://cdn.example/fast.mp4"}]}}),
                ) as submit,
                patch.object(vid_api, "_get_json") as poll,
                patch.object(vid_api, "_get_bytes", return_value=(200, b"clip")),
            ):
                generator = VideoGeneratorOrvadoAPI(api_key="orv-key", model="kling-4.0")
                output = await generator.generate_single_video("animate frame", [str(frame)])

        self.assertEqual(output.data, b"clip")
        poll.assert_not_awaited()
        content = submit.await_args.kwargs["payload"]["content"]
        self.assertEqual(content[0]["role"], "first_frame")
        self.assertTrue(content[0]["image_url"]["url"].startswith("data:image/png;base64,"))

    async def test_validates_options_before_submitting(self):
        cases = [
            ("kling-4.0", "", [], {}, "16:9", "non-empty prompt"),
            ("kling-4.0-flash", "walk", ["https://cdn.example/a.png"], {}, "16:9", "does not support input images"),
            ("runway-gen-4-turbo", "walk", [], {}, "16:9", "requires a first_frame"),
            ("kling-4.0", "walk", [], {"VIMAX_ORVADO_VIDEO_DURATION": "2"}, "16:9", "duration"),
            ("kling-4.0", "walk", [], {"VIMAX_ORVADO_VIDEO_RESOLUTION": "4k"}, "16:9", "resolution"),
            ("kling-4.0", "walk", [], {}, "4:3", "aspect ratio"),
        ]
        for model, prompt, refs, env, ratio, pattern in cases:
            with self.subTest(model=model, pattern=pattern), \
                 patch.dict(os.environ, env, clear=True), \
                 patch.object(vid_api, "_post_json") as submit:
                generator = VideoGeneratorOrvadoAPI(api_key="orv-key", model=model)
                with self.assertRaisesRegex(ValueError, pattern):
                    await generator.generate_single_video(prompt, refs, aspect_ratio=ratio)
                submit.assert_not_awaited()


class OrvadoVideoPollTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.orders, self.reads, self.answers = 0, 0, []

        async def create(request):
            self.orders += 1
            return web.json_response({"id": "at_job_1", "status": "queued"}, status=202)

        async def read(request):
            self.reads += 1
            status, body = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if status is None:
                request.transport.close()
            return web.Response(status=status or 200, text=body)

        async def content(request):
            return web.Response(body=b"clip")

        app = web.Application()
        app.router.add_post("/v1/async/videos", create)
        app.router.add_get("/v1/async/videos/at_job_1", read)
        app.router.add_get("/files/clip.mp4", content)
        self.server = test_utils.TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.clip_url = str(self.server.make_url("/files/clip.mp4"))
        self.generator = VideoGeneratorOrvadoAPI(
            api_key="orv-key",
            base_url=str(self.server.make_url("/v1")),
        )
        self.enterContext(patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0.01"}, clear=True))

    async def test_lost_status_reads_keep_polling_without_resubmitting(self):
        completed = f'{{"id":"at_job_1","status":"completed","result":{{"videos":[{{"url":"{self.clip_url}"}}]}}}}'
        for lost in [(503, "{}"), (502, "<html>"), (429, "{}"), (408, "{}"), (200, "<html>"), (200, "{}"), (None, "")]:
            with self.subTest(lost=lost):
                self.orders, self.answers = 0, [lost, (200, '{"id":"at_job_1","status":"running"}'), (200, completed)]
                output = await self.generator.generate_single_video("walk")
                self.assertEqual((output.data, self.orders), (b"clip", 1))

    async def test_terminal_poll_errors_and_failed_statuses_stop_immediately(self):
        for final in [(401, "{}"), (404, "{}")]:
            with self.subTest(http=final[0]):
                self.orders, self.reads, self.answers = 0, 0, [final]
                with self.assertRaisesRegex(RuntimeError, f"HTTP {final[0]} for task at_job_1"):
                    await self.generator.generate_single_video("walk")
                self.assertEqual((self.orders, self.reads), (1, 1))

        self.orders, self.reads = 0, 0
        self.answers = [(200, '{"id":"at_job_1","status":"failed","error":{"code":"CONTENT_POLICY","message":"Blocked"}}')]
        with self.assertRaisesRegex(OrvadoVideoJobFailed, r"CONTENT_POLICY.*Blocked"):
            await self.generator.generate_single_video("walk")
        self.assertEqual((self.orders, self.reads), (1, 1))

    async def test_lost_reads_respect_query_timeout(self):
        self.answers = [(503, "{}")]
        with patch.dict(os.environ, {"VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS": "0.2"}):
            with self.assertRaisesRegex(RuntimeError, r"timed out after 0\.2s for task at_job_1.*HTTP 503"):
                await self.generator.generate_single_video("walk")
        self.assertEqual(self.orders, 1)

    async def test_download_retries_without_resubmitting_creation(self):
        completed = f'{{"id":"at_job_1","status":"completed","result":{{"videos":[{{"url":"{self.clip_url}"}}]}}}}'
        self.answers = [(200, completed)]
        with patch.object(vid_api, "_get_bytes", side_effect=[(503, b""), TimeoutError(), (200, b"clip")]) as download:
            output = await self.generator.generate_single_video("walk")
        self.assertEqual((output.data, self.orders, self.reads, download.await_count), (b"clip", 1, 1, 3))


if __name__ == "__main__":
    unittest.main()
