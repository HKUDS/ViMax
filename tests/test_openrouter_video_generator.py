import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import test_utils, web
from PIL import Image

from tools import video_generator_openrouter_api as api
from tools.video_generator_openrouter_api import VideoGeneratorOpenRouterAPI
from interfaces.video_output import VideoOutput


class OpenRouterVideoGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_hailuo_max_text_and_keyframe_requests(self):
        model = "minimax/hailuo-3-max"
        generator = VideoGeneratorOpenRouterAPI(api_key="test-key", model=model)
        job_url = "https://openrouter.ai/api/v1/videos/job-h3"
        content_url = f"{job_url}/content?index=0"
        cases = [
            ([], {}, 8, "768p", []),
            (["first.png"], {"VIMAX_OPENROUTER_VIDEO_DURATION": "5"}, 5, "768p", ["first_frame"]),
            (["first.png", "last.png"], {
                "VIMAX_OPENROUTER_VIDEO_DURATION": "15",
                "VIMAX_OPENROUTER_VIDEO_RESOLUTION": "480p",
                "VIMAX_OPENROUTER_GENERATE_AUDIO": "true",
            }, 15, "480p", ["first_frame", "last_frame"]),
        ]
        for paths, env, duration, resolution, frame_types in cases:
            with (
                self.subTest(paths=paths),
                patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0", **env}, clear=True),
                patch.object(api, "image_path_to_b64", side_effect=lambda path, mime: path),
                patch.object(api, "_post_json", return_value=(202, {"id": "job-h3", "polling_url": job_url})) as submit,
                patch.object(api, "_get_json", return_value=(200, {"status": "completed", "unsigned_urls": [content_url]})) as poll,
                patch.object(api, "_get_bytes", return_value=(200, b"mock-video")) as download,
            ):
                output = await generator.generate_single_video("A slow pan", paths, aspect_ratio="3:4")
                self.assertEqual(submit.await_args.args, ("https://openrouter.ai/api/v1/videos",))
                payload = submit.await_args.kwargs["payload"]
                expected = {"model": model, "prompt": "A slow pan", "aspect_ratio": "3:4",
                            "duration": duration, "resolution": resolution}
                if paths:
                    expected["frame_images"] = [
                        {"type": "image_url", "image_url": {"url": path}, "frame_type": frame_type}
                        for path, frame_type in zip(paths, frame_types)
                    ]
                self.assertEqual(payload, expected)
                self.assertEqual(poll.await_args.args, (job_url,))
                self.assertEqual(download.await_args.args, (content_url,))
                self.assertEqual(output.data, b"mock-video")

    async def test_hailuo_max_rejects_unsupported_options_before_submit(self):
        generator = VideoGeneratorOpenRouterAPI(api_key="test-key", model="minimax/hailuo-3-max")
        for env, ratio, error in [
            ({"VIMAX_OPENROUTER_VIDEO_DURATION": "4"}, "16:9", "duration"),
            ({"VIMAX_OPENROUTER_VIDEO_DURATION": "16"}, "16:9", "duration"),
            ({"VIMAX_OPENROUTER_VIDEO_DURATION": "8.5"}, "16:9", "duration"),
            ({"VIMAX_OPENROUTER_VIDEO_RESOLUTION": "720p"}, "16:9", "resolution"),
            ({}, "2:1", "aspect ratio"),
        ]:
            with self.subTest(env=env, ratio=ratio), patch.dict(os.environ, env, clear=True), patch.object(api, "_post_json") as submit:
                with self.assertRaisesRegex(ValueError, error):
                    await generator.generate_single_video("A slow pan", aspect_ratio=ratio)
                submit.assert_not_awaited()

    async def test_happywan_text_first_frame_and_first_last_frames(self):
        model = "alibaba/happywan"
        generator = VideoGeneratorOpenRouterAPI(api_key="test", model=model)
        for paths, settings, expected in [
            ([], {}, (8, "720p", True)),
            (["a"], {"VIMAX_OPENROUTER_VIDEO_DURATION": "2"}, (2, "720p", True)),
            (["a", "b"], {"VIMAX_OPENROUTER_VIDEO_DURATION": "45",
                          "VIMAX_OPENROUTER_VIDEO_RESOLUTION": "1080p",
                          "VIMAX_OPENROUTER_GENERATE_AUDIO": "false"}, (45, "1080p", False)),
        ]:
            with (
                self.subTest(paths=paths),
                patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0", **settings}, clear=True),
                patch.object(api, "image_path_to_b64", side_effect=lambda path, mime: path),
                patch.object(api, "_post_json", return_value=(202, {"id": "wan", "polling_url": "/videos/wan"})) as submit,
                patch.object(api, "_get_json", return_value=(200, {"status": "completed", "unsigned_urls": ["https://cdn.example/out.mp4"]})),
                patch.object(api, "_get_bytes", return_value=(200, b"clip")),
            ):
                clip = await generator.generate_single_video("walk", paths, aspect_ratio="9:16")
                self.assertEqual(clip.data, b"clip")
                self.assertEqual(submit.await_args.args, ("https://openrouter.ai/api/v1/videos",))
                payload = submit.await_args.kwargs["payload"]
                self.assertEqual((payload["model"], payload["aspect_ratio"]), (model, "9:16"))
                self.assertEqual((payload["duration"], payload["resolution"], payload["generate_audio"]), expected)
                frames = [(f["frame_type"], f["image_url"]["url"]) for f in payload.get("frame_images", [])]
                self.assertEqual(frames, list(zip(["first_frame", "last_frame"], paths)))

    async def test_happywan_rejects_unsupported_options_without_submitting(self):
        generator = VideoGeneratorOpenRouterAPI(api_key="test", model="alibaba/happywan")
        for env, ratio in [
            ({"VIMAX_OPENROUTER_VIDEO_DURATION": n}, "16:9") for n in ("1", "46", "8.5")
        ] + [({"VIMAX_OPENROUTER_VIDEO_RESOLUTION": "768p"}, "16:9"), ({}, "2:1")]:
            with self.subTest(env=env, ratio=ratio), patch.dict(os.environ, env, clear=True), patch.object(api, "_post_json") as submit:
                with self.assertRaises(ValueError):
                    await generator.generate_single_video("walk", aspect_ratio=ratio)
                submit.assert_not_awaited()

    async def test_default_duration_is_eight_seconds(self):
        captured = {}

        async def fake_post_json(url, *, headers, payload, timeout, hard_timeout_seconds):
            captured["payload"] = payload
            return 200, {"id": "job-1", "polling_url": "/videos/job-1", "status": "queued"}

        async def fake_get_json(url, *, headers, timeout, hard_timeout_seconds):
            return 200, {"status": "completed", "unsigned_urls": ["https://cdn.example/out.mp4"]}

        async def fake_get_bytes(url, *, headers, timeout, hard_timeout_seconds):
            return 200, b"video"

        async def fake_sleep(seconds):
            return None

        generator = VideoGeneratorOpenRouterAPI(api_key="test-key", model="google/veo-3.1-lite")
        with patch.dict(os.environ, {}, clear=True), \
             patch("tools.video_generator_openrouter_api._post_json", fake_post_json), \
             patch("tools.video_generator_openrouter_api._get_json", fake_get_json), \
             patch("tools.video_generator_openrouter_api._get_bytes", fake_get_bytes), \
             patch("tools.video_generator_openrouter_api.asyncio.sleep", fake_sleep):
            output = await generator.generate_single_video(prompt="hello")

        self.assertIsInstance(output, VideoOutput)
        self.assertEqual(captured["payload"]["duration"], 8)
        self.assertEqual(captured["payload"]["model"], "google/veo-3.1-lite")

    async def test_seedance_fast_uses_supported_openrouter_payload(self):
        captured = {}

        async def fake_post_json(url, *, headers, payload, timeout, hard_timeout_seconds):
            captured["payload"] = payload
            return 200, {"id": "job-2", "polling_url": "/videos/job-2", "status": "queued"}

        async def fake_get_json(url, *, headers, timeout, hard_timeout_seconds):
            return 200, {"status": "completed", "unsigned_urls": ["https://cdn.example/seedance.mp4"]}

        async def fake_get_bytes(url, *, headers, timeout, hard_timeout_seconds):
            return 200, b"seedance-video"

        async def fake_sleep(seconds):
            return None

        with tempfile.TemporaryDirectory() as tmp:
            first_frame = Path(tmp) / "first.png"
            last_frame = Path(tmp) / "last.png"
            Image.new("RGB", (16, 9), "blue").save(first_frame)
            Image.new("RGB", (16, 9), "red").save(last_frame)
            generator = VideoGeneratorOpenRouterAPI(api_key="test-key", model="bytedance/seedance-2.0-fast")
            with patch.dict(os.environ, {}, clear=True), \
                 patch("tools.video_generator_openrouter_api._post_json", fake_post_json), \
                 patch("tools.video_generator_openrouter_api._get_json", fake_get_json), \
                 patch("tools.video_generator_openrouter_api._get_bytes", fake_get_bytes), \
                 patch("tools.video_generator_openrouter_api.asyncio.sleep", fake_sleep):
                output = await generator.generate_single_video(
                    prompt="a cinematic walk",
                    reference_image_paths=[str(first_frame), str(last_frame)],
                )

        payload = captured["payload"]
        self.assertIsInstance(output, VideoOutput)
        self.assertEqual(payload["model"], "bytedance/seedance-2.0-fast")
        self.assertEqual(payload["duration"], 8)
        self.assertEqual(payload["resolution"], "720p")
        self.assertEqual(payload["aspect_ratio"], "16:9")
        self.assertTrue(payload["generate_audio"])
        self.assertEqual(
            [frame["frame_type"] for frame in payload["frame_images"]],
            ["first_frame", "last_frame"],
        )


class OpenRouterVideoPollTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.orders, self.reads, self.answers = 0, 0, []

        async def create(request):
            self.orders += 1
            return web.json_response({"id": "job-1", "polling_url": "/api/v1/videos/job-1", "status": "pending"}, status=202)

        async def read(request):
            self.reads += 1
            status, body = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if status is None:
                request.transport.close()
            return web.Response(status=status or 200, text=body)

        async def content(request):
            return web.Response(body=b"clip")

        app = web.Application()
        app.router.add_post("/api/v1/videos", create)
        app.router.add_get("/api/v1/videos/job-1", read)
        app.router.add_get("/api/v1/videos/job-1/content", content)
        server = test_utils.TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.generator = VideoGeneratorOpenRouterAPI(api_key="test-key", base_url=str(server.make_url("/api/v1")))
        self.enterContext(patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0.01"}, clear=True))

    async def test_lost_status_reads_keep_the_job(self):
        for lost in [(503, "{}"), (502, "<html>"), (429, "{}"), (408, "{}"), (409, "{}"), (425, "{}"),
                     (200, "<html>"), (200, ""), (200, "[]"), (200, "{}"), (None, "")]:
            with self.subTest(lost=lost):
                self.orders, self.answers = 0, [lost, lost, (200, '{"status": "completed"}')]
                output = await self.generator.generate_single_video("walk")
                self.assertEqual((output.data, self.orders), (b"clip", 1))

    async def test_a_final_error_ends_the_poll_at_once(self):
        for final in [(401, "{}"), (404, "<html>")]:
            with self.subTest(final=final):
                self.orders, self.reads, self.answers = 0, 0, [final]
                with self.assertRaisesRegex(RuntimeError, f"HTTP {final[0]} for job job-1"):
                    await self.generator.generate_single_video("walk")
                self.assertEqual((self.orders, self.reads), (1, 1))

    async def test_lost_status_reads_end_with_the_query_timeout(self):
        self.answers = [(503, "{}")]
        with patch.dict(os.environ, {"VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS": "0.3"}):
            with self.assertRaisesRegex(RuntimeError, "timed out after 0.3s for job job-1.*HTTP 503"):
                await self.generator.generate_single_video("walk")
        self.assertEqual(self.orders, 1)

    async def test_query_deadline_also_stops_an_in_flight_read(self):
        async def stalled(*args, **kwargs):
            await asyncio.Event().wait()

        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS": "0.1"}),
            patch.object(api, "_get_json", side_effect=stalled) as read,
            self.assertRaisesRegex(RuntimeError, "timed out after 0.1s for job job-1"),
        ):
            await asyncio.wait_for(self.generator.poll_video("job-1"), timeout=2)
        read.assert_awaited_once()

    async def test_download_retries_only_the_finished_clip(self):
        self.answers = [(200, '{"status":"completed"}')]
        with patch.object(api, "_get_bytes", side_effect=[(503, b""), TimeoutError(), (200, b"clip")]) as download:
            output = await self.generator.generate_single_video("walk")
        self.assertEqual((output.data, self.orders, self.reads, download.await_count), (b"clip", 1, 1, 3))
        self.assertEqual(len({call.args[0] for call in download.await_args_list}), 1)

    async def test_cancelling_a_poll_does_not_retry_or_download(self):
        with (
            patch.object(api, "_get_json", side_effect=asyncio.CancelledError) as read,
            patch.object(api, "_get_bytes") as download,
            self.assertRaises(asyncio.CancelledError),
        ):
            await self.generator.poll_video("job-1")
        read.assert_awaited_once()
        download.assert_not_awaited()

    async def test_download_stops_at_permanent_error_or_retry_limit(self):
        self.answers = [(200, '{"status":"completed"}')]
        for status, attempts in [(403, 1), (503, 3)]:
            with self.subTest(status=status), patch.object(api, "_get_bytes", return_value=(status, b"private response")) as download:
                with self.assertRaisesRegex(RuntimeError, f"HTTP {status} for job job-1") as failure:
                    await self.generator.poll_video("job-1")
                self.assertNotIn("private response", str(failure.exception))
                self.assertEqual(download.await_count, attempts)
        self.assertEqual(self.orders, 0)


if __name__ == "__main__":
    unittest.main()
