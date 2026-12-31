"""Offline mocked tests for lxmone.xyz image and video generators and opt-in wiring."""

from __future__ import annotations

import base64
from io import BytesIO
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from agent_runtime import adaptive_provider
from agent_runtime.config import api_provider_from_base_url, image_api_key, load_agent_config, video_api_key
from agent_runtime.framing import shared_ratios
from agent_runtime.vimax_adapters import _build_image_generator, _build_video_generator
from interfaces.image_output import ImageOutput
from interfaces.video_output import VideoOutput
from tools import image_generator_lxmone_api as img_api
from tools import video_generator_lxmone_api as vid_api
from tools.image_generator_lxmone_api import (
    ImageGeneratorLxmoneAPI,
    LxmoneImageAPIError,
)
from tools.protocols import ImageGenerator, VideoGenerator
from tools.render_backend import RenderBackend
from tools.video_generator_lxmone_api import (
    LxmoneVideoJobFailed,
    VideoGeneratorLxmoneAPI,
    _validate_mp4_bytes,
)

VALID_MP4_BYTES = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"


def _encoded_png(size: tuple[int, int] = (16, 9)) -> str:
    buffer = BytesIO()
    Image.new("RGB", size, "blue").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _raw_png(size: tuple[int, int] = (16, 9)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, "green").save(buffer, format="PNG")
    return buffer.getvalue()


class _FakeHTTPResponse:
    def __init__(
        self,
        status: int,
        *,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def read(self) -> bytes:
        return self._body

    async def text(self) -> str:
        return self._body.decode("utf-8", errors="replace")


class _RecordingClientSession:
    """Fake aiohttp.ClientSession recording trust_env, headers, URLs, and allow_redirects."""

    def __init__(self, responses: list[_FakeHTTPResponse], calls: list[dict], *, trust_env: bool = True, **kwargs):
        self._responses = responses
        self._calls = calls
        self._trust_env = trust_env

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def post(self, url: str, *, headers=None, json=None, allow_redirects=True):
        self._calls.append(
            {
                "method": "POST",
                "url": url,
                "headers": dict(headers or {}),
                "json": json,
                "allow_redirects": allow_redirects,
                "trust_env": self._trust_env,
            }
        )
        return self._responses.pop(0)

    def get(self, url: str, *, headers=None, allow_redirects=True):
        self._calls.append(
            {
                "method": "GET",
                "url": url,
                "headers": dict(headers or {}),
                "allow_redirects": allow_redirects,
                "trust_env": self._trust_env,
            }
        )
        return self._responses.pop(0)


class LxmoneImageGeneratorTests(unittest.IsolatedAsyncioTestCase):
    def test_satisfies_image_generator_protocol(self):
        gen = ImageGeneratorLxmoneAPI(api_key="test-key")
        self.assertIsInstance(gen, ImageGenerator)
        self.assertEqual(gen.base_url, "https://lxmone.xyz/v1")
        self.assertEqual(gen.model, "seedream-5.5")

    def test_enforces_https_and_rejects_embedded_credentials(self):
        for bad_url in (
            "http://lxmone.xyz/v1",
            "ftp://lxmone.xyz/v1",
            "https://user:pass@lxmone.xyz/v1",
            "not-a-url",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    ImageGeneratorLxmoneAPI(api_key="test-key", base_url=bad_url)

    async def test_reads_key_from_lxmone_env_var(self):
        post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png()}]}))
        with (
            patch.dict(os.environ, {"LXMONE_API_KEY": "env-lxmone-key"}, clear=True),
            patch.object(img_api, "_post_json", post),
        ):
            gen = ImageGeneratorLxmoneAPI(model="gpt-image-2.6")
            output = await gen.generate_single_image("A lighthouse at dusk", aspect_ratio="16:9")

        self.assertIsInstance(output, ImageOutput)
        self.assertEqual(output.fmt, "pil")
        self.assertEqual(output.data.size, (16, 9))
        self.assertEqual(post.await_args.args, ("https://lxmone.xyz/v1/images/generations",))
        self.assertEqual(post.await_args.kwargs["headers"]["Authorization"], "Bearer env-lxmone-key")

    async def test_missing_api_key_fails_before_network(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(img_api, "_post_json") as post,
        ):
            gen = ImageGeneratorLxmoneAPI()
            with self.assertRaisesRegex(ValueError, "LXMONE_API_KEY"):
                await gen.generate_single_image("A quiet harbor")
            post.assert_not_called()

    async def test_reference_images_route_to_edits_and_validate_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref_path = Path(tmp) / "ref.png"
            Image.new("RGB", (16, 9), "red").save(ref_path)
            post = AsyncMock(return_value=(200, {"data": [{"b64_json": _encoded_png()}]}))
            gen = ImageGeneratorLxmoneAPI(api_key="test-key", model="seedream-5.5")
            with patch.object(img_api, "_post_json", post):
                await gen.generate_single_image(
                    "Blend style",
                    [str(ref_path), "https://cdn.example.net/style.png"],
                    aspect_ratio="16:9",
                    resolution="2K",
                )

                self.assertEqual(post.await_args.args, ("https://lxmone.xyz/v1/images/edits",))
                payload = post.await_args.kwargs["payload"]
                self.assertEqual(payload["model"], "seedream-5.5")
                self.assertEqual(payload["resolution"], "2K")
                self.assertTrue(payload["images"][0].startswith("data:image/png;base64,"))
                self.assertEqual(payload["images"][1], "https://cdn.example.net/style.png")

                with self.assertRaisesRegex(ValueError, "at most 9"):
                    await gen.generate_single_image("Too many", [str(ref_path)] * 10)
                with self.assertRaisesRegex(ValueError, "HTTPS"):
                    await gen.generate_single_image("Insecure ref", ["http://example.com/a.png"])
                post.assert_awaited_once()

    async def test_url_response_302_strips_authorization_and_netrc_trust_env(self):
        calls: list[dict] = []
        responses = [
            _FakeHTTPResponse(
                200,
                body=b'{"data": [{"url": "https://lxmone.xyz/v1/files/img-1"}]}',
            ),
            _FakeHTTPResponse(
                302,
                headers={"Location": "https://cdn.example.net/images/img-1.png?sig=ok"},
            ),
            _FakeHTTPResponse(200, body=_raw_png((16, 9))),
        ]

        def session_factory(*args, **kwargs):
            return _RecordingClientSession(responses, calls, **kwargs)

        gen = ImageGeneratorLxmoneAPI(api_key="my-secret-image-token", model="nano-banana-3")
        with patch.object(img_api.aiohttp, "ClientSession", side_effect=session_factory):
            output = await gen.generate_single_image("Mountain sunrise", aspect_ratio="16:9")

        self.assertEqual(output.data.size, (16, 9))
        self.assertEqual(len(calls), 3)
        # POST /v1/images/generations
        self.assertFalse(calls[0]["allow_redirects"])
        self.assertFalse(calls[0]["trust_env"])
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer my-secret-image-token")
        # Same-origin download step before 302
        self.assertEqual(calls[1]["headers"].get("Authorization"), "Bearer my-secret-image-token")
        self.assertFalse(calls[1]["allow_redirects"])
        self.assertFalse(calls[1]["trust_env"])
        # Cross-host CDN step after 302: Authorization and trust_env (.netrc) MUST be stripped
        self.assertEqual(calls[2]["url"], "https://cdn.example.net/images/img-1.png?sig=ok")
        self.assertNotIn("Authorization", calls[2]["headers"])
        self.assertFalse(calls[2]["trust_env"])
        self.assertFalse(calls[2]["allow_redirects"])

    async def test_image_error_redacts_api_key_and_does_not_retry_401(self):
        secret = "lxm-custom-secret-img-999"
        post = AsyncMock(
            return_value=(401, {"error": {"message": f"Invalid token {secret} and sk-leaked-123"}})
        )
        gen = ImageGeneratorLxmoneAPI(api_key=secret, model="seedream-5.5")
        with patch.object(img_api, "_post_json", post):
            with self.assertRaises(LxmoneImageAPIError) as ctx:
                await gen.generate_single_image("test")

        self.assertEqual(post.await_count, 1)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn("sk-leaked-123", str(ctx.exception))
        self.assertIn("<redacted>", str(ctx.exception))


class LxmoneVideoGeneratorTests(unittest.IsolatedAsyncioTestCase):
    def test_satisfies_video_generator_protocol(self):
        gen = VideoGeneratorLxmoneAPI(api_key="test-key")
        self.assertIsInstance(gen, VideoGenerator)
        self.assertEqual(gen.base_url, "https://lxmone.xyz/v1")
        self.assertEqual(gen.model, "seedance-2.6-flash")

    def test_enforces_https_on_base_url(self):
        for bad_url in ("http://lxmone.xyz/v1", "https://alice:pw@lxmone.xyz/v1", ""):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    VideoGeneratorLxmoneAPI(api_key="test-key", base_url=bad_url)

    async def test_all_curated_video_models_submit_and_validate_options(self):
        cases = [
            ("seedance-2.6-flash", 5, "720p", "duration"),
            ("seedance-2.6", 8, "1080p", "duration"),
            ("wan3.0-video", 6, "720p", "duration"),
            ("kling-4.5-preview", 10, "480p", "duration"),
            ("pixverse-v7", 12, "2K", "duration"),
            ("happywan", 8, "1080p", "seconds"),
        ]
        for model, duration, resolution, dur_field in cases:
            with self.subTest(model=model):
                post = AsyncMock(return_value=(202, {"id": f"job-{model}", "status": "queued"}, {}))
                poll = AsyncMock(
                    return_value=(
                        200,
                        {"status": "completed", "url": "https://cdn.example.net/out.mp4"},
                        {},
                    )
                )
                download = AsyncMock(return_value=(200, VALID_MP4_BYTES, {}))
                gen = VideoGeneratorLxmoneAPI(api_key="test-key", model=model)
                with (
                    patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True),
                    patch.object(vid_api, "_post_json", post),
                    patch.object(vid_api, "_get_json", poll),
                    patch.object(vid_api, "_download_bytes", download),
                ):
                    out = await gen.generate_single_video(
                        "Slow tracking shot",
                        aspect_ratio="16:9",
                        duration=duration,
                        resolution=resolution,
                    )

                self.assertIsInstance(out, VideoOutput)
                self.assertEqual(out.fmt, "bytes")
                self.assertEqual(out.data, VALID_MP4_BYTES)
                payload = post.await_args.kwargs["payload"]
                self.assertEqual(payload["model"], model)
                self.assertEqual(payload[dur_field], duration)
                self.assertEqual(payload["resolution"], resolution)
                self.assertIn("Idempotency-Key", post.await_args.kwargs["headers"])
                self.assertTrue(len(post.await_args.kwargs["headers"]["Idempotency-Key"]) >= 16)

    async def test_invalid_model_options_fail_before_submitting(self):
        invalid_cases = [
            ("kling-4.5-preview", {"duration": 5, "resolution": "480p", "aspect_ratio": "16:9"}),
            ("kling-4.5-preview", {"duration": 10, "resolution": "720p", "aspect_ratio": "16:9"}),
            ("seedance-2.6-flash", {"duration": 3, "resolution": "720p", "aspect_ratio": "16:9"}),
            ("seedance-2.6-flash", {"duration": 5, "resolution": "4K", "aspect_ratio": "16:9"}),
            ("wan3.0-video", {"duration": 5, "resolution": "720p", "aspect_ratio": "21:9"}),
            ("happywan", {"duration": 46, "resolution": "720p", "aspect_ratio": "16:9"}),
        ]
        for model, kwargs in invalid_cases:
            with self.subTest(model=model, kwargs=kwargs):
                gen = VideoGeneratorLxmoneAPI(api_key="test-key", model=model)
                with patch.object(vid_api, "_post_json") as post:
                    with self.assertRaises(ValueError):
                        await gen.generate_single_video("test", **kwargs)
                    post.assert_not_called()

    async def test_single_attempt_billable_post_with_idempotency_key_and_no_redirects(self):
        calls: list[dict] = []
        responses = [
            _FakeHTTPResponse(503, body=b'{"error":"upstream temporarily unavailable"}'),
        ]

        def session_factory(*args, **kwargs):
            return _RecordingClientSession(responses, calls, **kwargs)

        gen = VideoGeneratorLxmoneAPI(api_key="test-key", model="seedance-2.6-flash")
        with patch.object(vid_api.aiohttp, "ClientSession", side_effect=session_factory):
            with self.assertRaises(RuntimeError):
                await gen.generate_single_video(
                    "Ocean wave",
                    idempotency_key="idem-custom-12345",
                )

        # Billable POST MUST be attempted strictly once, never retried, and never follow redirects.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["url"], "https://lxmone.xyz/v1/videos")
        self.assertEqual(calls[0]["headers"]["Idempotency-Key"], "idem-custom-12345")
        self.assertFalse(calls[0]["allow_redirects"])
        self.assertFalse(calls[0]["trust_env"])

    async def test_post_redirect_is_rejected_without_following(self):
        calls: list[dict] = []
        responses = [
            _FakeHTTPResponse(302, headers={"Location": "https://evil.example/v1/videos"}),
        ]

        def session_factory(*args, **kwargs):
            return _RecordingClientSession(responses, calls, **kwargs)

        gen = VideoGeneratorLxmoneAPI(api_key="test-key")
        with patch.object(vid_api.aiohttp, "ClientSession", side_effect=session_factory):
            with self.assertRaisesRegex(RuntimeError, "redirect"):
                await gen.generate_single_video("test")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["allow_redirects"])

    async def test_poll_handles_429_retry_after_and_409_backoff(self):
        sleeps: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        post = AsyncMock(return_value=(202, {"task_id": "vid_abc123", "status": "queued"}, {}))
        poll = AsyncMock(
            side_effect=[
                (429, {"error": "rate limited"}, {"Retry-After": "3"}),
                (409, {"error": "pending"}, {}),
                (200, {"status": "processing"}, {}),
                (200, {"status": "completed", "metadata": {"direct_url": "https://cdn.example.net/v.mp4"}}, {}),
            ]
        )
        download = AsyncMock(return_value=(200, VALID_MP4_BYTES, {}))
        submitted_ids: list[str] = []

        gen = VideoGeneratorLxmoneAPI(api_key="test-key", model="seedance-2.6-flash")
        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "1"}, clear=True),
            patch.object(vid_api, "_post_json", post),
            patch.object(vid_api, "_get_json", poll),
            patch.object(vid_api, "_download_bytes", download),
            patch.object(vid_api.asyncio, "sleep", fake_sleep),
        ):
            output = await gen.generate_single_video("Rainy alley", on_submit=submitted_ids.append)

        self.assertEqual(submitted_ids, ["vid_abc123"])
        self.assertEqual(post.await_count, 1)
        self.assertEqual(poll.await_count, 4)
        self.assertEqual(output.data, VALID_MP4_BYTES)
        # Initial poll delay=1, after 429 Retry-After=3, after 409 backoff=2, after processing=1
        self.assertEqual(sleeps, [1.0, 3.0, 2.0, 1.0])

    async def test_poll_halts_immediately_on_all_terminal_failure_statuses(self):
        terminal_statuses = ("failed", "unverified", "cancelled", "canceled", "expired", "rejected", "FAILED")
        for status in terminal_statuses:
            with self.subTest(status=status):
                post = AsyncMock(return_value=(202, {"id": "job-term", "status": "queued"}, {}))
                poll = AsyncMock(
                    return_value=(200, {"status": status, "error": {"message": f"job {status}"}}, {})
                )
                gen = VideoGeneratorLxmoneAPI(api_key="test-key")
                with (
                    patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True),
                    patch.object(vid_api, "_post_json", post),
                    patch.object(vid_api, "_get_json", poll),
                ):
                    with self.assertRaises(LxmoneVideoJobFailed) as ctx:
                        await gen.generate_single_video("test")

                self.assertEqual(post.await_count, 1)
                self.assertEqual(poll.await_count, 1)
                if status.lower() == "unverified":
                    self.assertIn("do not resubmit", str(ctx.exception).lower())

    async def test_content_fallback_302_strips_authorization_and_netrc_trust_env(self):
        calls: list[dict] = []
        responses = [
            # 1. POST /v1/videos
            _FakeHTTPResponse(202, body=b'{"id": "job-302", "status": "queued"}'),
            # 2. GET /v1/videos/job-302 (no direct url -> forces /content fallback)
            _FakeHTTPResponse(200, body=b'{"id": "job-302", "status": "completed"}'),
            # 3. GET /v1/videos/job-302/content -> 302 to cross-host CDN
            _FakeHTTPResponse(
                302,
                headers={"Location": "https://cdn.example.net/videos/job-302.mp4?sig=xyz"},
            ),
            # 4. GET CDN -> returns valid MP4
            _FakeHTTPResponse(200, body=VALID_MP4_BYTES),
        ]

        def session_factory(*args, **kwargs):
            return _RecordingClientSession(responses, calls, **kwargs)

        gen = VideoGeneratorLxmoneAPI(api_key="super-secret-video-token")
        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True),
            patch.object(vid_api.aiohttp, "ClientSession", side_effect=session_factory),
        ):
            output = await gen.generate_single_video("Desert highway")

        self.assertEqual(output.data, VALID_MP4_BYTES)
        self.assertEqual(len(calls), 4)
        # Step 3: same-origin /content request sends Bearer auth with allow_redirects=False and trust_env=False
        self.assertEqual(calls[2]["url"], "https://lxmone.xyz/v1/videos/job-302/content")
        self.assertEqual(calls[2]["headers"].get("Authorization"), "Bearer super-secret-video-token")
        self.assertFalse(calls[2]["allow_redirects"])
        self.assertFalse(calls[2]["trust_env"])
        # Step 4: cross-host CDN download strips Authorization AND sets trust_env=False (strips .netrc)
        self.assertEqual(calls[3]["url"], "https://cdn.example.net/videos/job-302.mp4?sig=xyz")
        self.assertNotIn("Authorization", calls[3]["headers"])
        self.assertFalse(calls[3]["allow_redirects"])
        self.assertFalse(calls[3]["trust_env"])

    async def test_content_redirect_rejects_http_downgrade_and_never_reattaches_auth(self):
        # 1) HTTP downgrade on 302 is rejected
        calls: list[dict] = []
        responses = [
            _FakeHTTPResponse(302, headers={"Location": "http://cdn.example.net/insecure.mp4"}),
        ]

        def session_factory(*args, **kwargs):
            return _RecordingClientSession(responses, calls, **kwargs)

        with patch.object(vid_api.aiohttp, "ClientSession", side_effect=session_factory):
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                await vid_api._download_bytes(
                    "https://lxmone.xyz/v1/videos/job-1/content",
                    base_origin=("https", "lxmone.xyz", 443),
                    auth_headers={"Authorization": "Bearer secret"},
                    timeout=vid_api.aiohttp.ClientTimeout(total=10),
                    hard_timeout_seconds=10.0,
                )

        # 2) Redirect bounce back to origin after leaving origin does NOT re-attach Authorization
        bounce_calls: list[dict] = []
        bounce_responses = [
            _FakeHTTPResponse(302, headers={"Location": "https://cdn.example.net/hop"}),
            _FakeHTTPResponse(302, headers={"Location": "https://lxmone.xyz/v1/videos/job-1/content"}),
            _FakeHTTPResponse(200, body=VALID_MP4_BYTES),
        ]

        def bounce_factory(*args, **kwargs):
            return _RecordingClientSession(bounce_responses, bounce_calls, **kwargs)

        with patch.object(vid_api.aiohttp, "ClientSession", side_effect=bounce_factory):
            status, body, _ = await vid_api._download_bytes(
                "https://lxmone.xyz/v1/videos/job-1/content",
                base_origin=("https", "lxmone.xyz", 443),
                auth_headers={"Authorization": "Bearer secret"},
                timeout=vid_api.aiohttp.ClientTimeout(total=10),
                hard_timeout_seconds=10.0,
            )
        self.assertEqual(status, 200)
        self.assertEqual(body, VALID_MP4_BYTES)
        self.assertIn("Authorization", bounce_calls[0]["headers"])
        self.assertNotIn("Authorization", bounce_calls[1]["headers"])
        self.assertNotIn("Authorization", bounce_calls[2]["headers"])

    async def test_content_409_triggers_poll_retry_before_download(self):
        sleeps: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        post = AsyncMock(return_value=(202, {"id": "job-409", "status": "queued"}, {}))
        poll = AsyncMock(return_value=(200, {"status": "completed"}, {}))
        download = AsyncMock(
            side_effect=[
                (409, b'{"error":"still finalizing"}', {}),
                (409, b'{"error":"still finalizing"}', {}),
                (409, b'{"error":"still finalizing"}', {}),
                (200, VALID_MP4_BYTES, {}),
            ]
        )
        gen = VideoGeneratorLxmoneAPI(api_key="test-key")
        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "1"}, clear=True),
            patch.object(vid_api, "_post_json", post),
            patch.object(vid_api, "_get_json", poll),
            patch.object(vid_api, "_download_bytes", download),
            patch.object(vid_api.asyncio, "sleep", fake_sleep),
        ):
            output = await gen.generate_single_video("Clouds drifting")

        self.assertEqual(output.data, VALID_MP4_BYTES)
        self.assertEqual(download.await_count, 4)
        self.assertEqual(post.await_count, 1)
        # Initial poll=1s, then exponential backoff across repeated /content 409s: 1s, 2s, 4s
        self.assertEqual(sleeps, [1.0, 1.0, 2.0, 4.0])

    def test_mp4_header_validation(self):
        _validate_mp4_bytes(VALID_MP4_BYTES)
        for bad_bytes in (
            b"",
            b"short",
            b"<!DOCTYPE html><html>502 Bad Gateway</html>",
            b'{"error": "not ready yet"}',
            b"\x00\x00\x00\x18moov0123456789abcdef",
            b"\x00\x00\x00\x04ftypisom0123456789",
        ):
            with self.subTest(bad_bytes=bad_bytes[:20]):
                with self.assertRaises(ValueError):
                    _validate_mp4_bytes(bad_bytes)

    async def test_corrupt_content_payload_raises_validation_error(self):
        post = AsyncMock(return_value=(202, {"id": "job-bad-mp4", "status": "queued"}, {}))
        poll = AsyncMock(return_value=(200, {"status": "completed"}, {}))
        download = AsyncMock(return_value=(200, b"<html>Not a video</html>", {}))
        gen = VideoGeneratorLxmoneAPI(api_key="test-key")
        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True),
            patch.object(vid_api, "_post_json", post),
            patch.object(vid_api, "_get_json", poll),
            patch.object(vid_api, "_download_bytes", download),
        ):
            with self.assertRaisesRegex(ValueError, "MP4|HTML"):
                await gen.generate_single_video("test")

    async def test_secret_redaction_in_errors_and_logs(self):
        secret = "lxm-ultra-secret-key-8888"
        post = AsyncMock(
            return_value=(
                403,
                {"error": {"message": f"Denied for {secret} Bearer sk-another-999"}},
                {},
            )
        )
        gen = VideoGeneratorLxmoneAPI(api_key=secret)
        with patch.object(vid_api, "_post_json", post):
            with self.assertRaises(LxmoneVideoJobFailed) as ctx:
                await gen.generate_single_video("test")

        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn("sk-another-999", str(ctx.exception))
        self.assertIn("<redacted>", str(ctx.exception))

        # Also verify transient poll logging redacts secrets
        poll = AsyncMock(
            side_effect=[
                vid_api.aiohttp.ClientError(f"boom Authorization: Bearer {secret}"),
                (200, {"status": "failed", "error": f"upstream rejected {secret}"}, {}),
            ]
        )
        with (
            patch.dict(os.environ, {"VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0"}, clear=True),
            patch.object(vid_api, "_get_json", poll),
            self.assertLogs(level=logging.WARNING) as logs,
        ):
            with self.assertRaises(LxmoneVideoJobFailed) as ctx2:
                await gen.poll_video("job-log-redact")

        combined_logs = "\n".join(logs.output)
        self.assertNotIn(secret, combined_logs)
        self.assertNotIn(secret, str(ctx2.exception))


class LxmoneOptInWiringTests(unittest.TestCase):
    def setUp(self):
        load_agent_config.cache_clear()

    def tearDown(self):
        load_agent_config.cache_clear()

    def test_render_backend_from_config_opt_in_preset(self):
        config = {
            "image_generator": {
                "provider": "lxmone",
                "init_args": {"model": "nano-banana-3"},
            },
            "video_generator": {
                "provider": "lxmone",
                "init_args": {"model": "wan3.0-video"},
            },
        }
        with patch.dict(os.environ, {"LXMONE_API_KEY": "env-secret-key"}, clear=True):
            backend = RenderBackend.from_config(config)

        self.assertIsInstance(backend.image_generator, ImageGeneratorLxmoneAPI)
        self.assertIsInstance(backend.video_generator, VideoGeneratorLxmoneAPI)
        self.assertEqual(backend.image_generator.model, "nano-banana-3")
        self.assertEqual(backend.video_generator.model, "wan3.0-video")
        self.assertEqual(backend.image_generator.api_key, "env-secret-key")
        self.assertEqual(backend.video_generator.api_key, "env-secret-key")
        # Original config dict must not be mutated
        self.assertNotIn("class_path", config["image_generator"])

    def test_render_backend_from_preset_helper(self):
        backend = RenderBackend.from_preset(
            "lxmone",
            api_key="explicit-key",
            image_model="gpt-image-2.6",
            video_model="pixverse-v7",
        )
        self.assertIsInstance(backend.image_generator, ImageGeneratorLxmoneAPI)
        self.assertIsInstance(backend.video_generator, VideoGeneratorLxmoneAPI)
        self.assertEqual(backend.image_generator.model, "gpt-image-2.6")
        self.assertEqual(backend.video_generator.model, "pixverse-v7")
        self.assertEqual(backend.image_generator.base_url, "https://lxmone.xyz/v1")

        with self.assertRaises(ValueError):
            RenderBackend.from_preset("unknown-provider")

    def test_agent_runtime_provider_detection_and_builders(self):
        self.assertEqual(api_provider_from_base_url("https://lxmone.xyz/v1"), "lxmone")
        self.assertEqual(api_provider_from_base_url("http://lxmone.xyz/v1"), "")
        self.assertEqual(api_provider_from_base_url("https://lxmone.xyz.evil.invalid/v1"), "")

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "configs").mkdir()
            (ws / "configs" / "agent.local.yaml").write_text(
                "\n".join(
                    [
                        "image:",
                        "  model: seedream-5.5",
                        "  base_url: https://lxmone.xyz/v1",
                        "  api_key: img-key",
                        "video:",
                        "  model: seedance-2.6-flash",
                        "  base_url: https://lxmone.xyz/v1",
                        "  api_key: vid-key",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                img_gen = _build_image_generator(ws)
                vid_gen = _build_video_generator(ws)
                ratios = shared_ratios(ws)

        self.assertIsInstance(img_gen, ImageGeneratorLxmoneAPI)
        self.assertEqual(img_gen.model, "seedream-5.5")
        self.assertIsInstance(vid_gen, VideoGeneratorLxmoneAPI)
        self.assertEqual(vid_gen.model, "seedance-2.6-flash")
        self.assertEqual(ratios, ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"])

    def test_lxmone_api_key_precedence_and_no_cross_provider_llm_key_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "configs").mkdir()
            (ws / "configs" / "agent.local.yaml").write_text(
                "\n".join(
                    [
                        "llm:",
                        "  model_provider: openai",
                        "  model: openai/gpt-6.3-astra",
                        "  base_url: https://openrouter.ai/api/v1",
                        "  api_key: openrouter-llm-secret",
                        "image:",
                        "  model: seedream-5.5",
                        "  base_url: https://lxmone.xyz/v1",
                        "video:",
                        "  model: seedance-2.6-flash",
                        "  base_url: https://lxmone.xyz/v1",
                    ]
                ),
                encoding="utf-8",
            )
            # 1. With LXMONE_API_KEY set, image/video use it instead of OpenRouter llm.api_key
            with patch.dict(os.environ, {"LXMONE_API_KEY": "lxmone-env-secret"}, clear=True):
                self.assertEqual(image_api_key(ws), "lxmone-env-secret")
                self.assertEqual(video_api_key(ws), "lxmone-env-secret")
                img_gen = _build_image_generator(ws)
                vid_gen = _build_video_generator(ws)
                self.assertEqual(img_gen.api_key, "lxmone-env-secret")
                self.assertEqual(vid_gen.api_key, "lxmone-env-secret")

            # 2. Without LXMONE_API_KEY, do NOT leak unrelated OpenRouter llm.api_key to lxmone.xyz
            with patch.dict(os.environ, {"VIMAX_LLM_API_KEY": "yunwu-llm-secret"}, clear=True):
                self.assertEqual(image_api_key(ws), "")
                self.assertEqual(video_api_key(ws), "")
                with self.assertRaises(RuntimeError):
                    _build_image_generator(ws)
                with self.assertRaises(RuntimeError):
                    _build_video_generator(ws)

            # 3. VIMAX_IMAGE_API_KEY / VIMAX_VIDEO_API_KEY still take precedence over LXMONE_API_KEY
            with patch.dict(
                os.environ,
                {
                    "LXMONE_API_KEY": "lxmone-env-secret",
                    "VIMAX_IMAGE_API_KEY": "explicit-img-key",
                    "VIMAX_VIDEO_API_KEY": "explicit-vid-key",
                },
                clear=True,
            ):
                self.assertEqual(image_api_key(ws), "explicit-img-key")
                self.assertEqual(video_api_key(ws), "explicit-vid-key")

    def test_adaptive_provider_opt_in_capabilities_for_lxmone(self):
        with patch.dict(
            os.environ,
            {
                "VIMAX_VIDEO_BASE_URL": "https://lxmone.xyz/v1",
                "VIMAX_VIDEO_MODEL": "seedance-2.6-flash",
            },
            clear=True,
        ):
            caps = adaptive_provider.capabilities()
        self.assertTrue(caps["verified"])
        self.assertEqual(caps["provider"], "lxmone")
        self.assertEqual(caps["model"], "seedance-2.6-flash")
        self.assertIn(5, caps["durations"])
        self.assertIn("frames", caps["modes"])

        with patch.dict(
            os.environ,
            {
                "VIMAX_VIDEO_BASE_URL": "https://lxmone.xyz/v1",
                "VIMAX_VIDEO_MODEL": "unlisted-model",
            },
            clear=True,
        ):
            unverified = adaptive_provider.capabilities()
        self.assertFalse(unverified["verified"])


class LxmoneAdaptiveGenerateTests(unittest.IsolatedAsyncioTestCase):
    async def test_adaptive_generate_submits_resumes_and_maps_terminal_failure(self):
        caps = {"verified": True, "provider": "lxmone", "model": "seedance-2.6-flash"}
        request = {"compiled": "Slow zoom in", "ratio": "16:9", "duration": 5, "mode": "text"}
        submitted: list[str] = []

        post = AsyncMock(return_value=(202, {"id": "job-adp-1", "status": "queued"}, {}))
        poll = AsyncMock(
            return_value=(200, {"status": "completed", "url": "https://cdn.example.net/adp.mp4"}, {})
        )
        download = AsyncMock(return_value=(200, VALID_MP4_BYTES, {}))

        with (
            patch.dict(
                os.environ,
                {
                    "VIMAX_VIDEO_API_KEY": "adp-key",
                    "VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0",
                },
                clear=True,
            ),
            patch.object(vid_api, "_post_json", post),
            patch.object(vid_api, "_get_json", poll),
            patch.object(vid_api, "_download_bytes", download),
        ):
            out = await adaptive_provider.generate(caps, request, [], submitted.append)
            self.assertEqual(out.data, VALID_MP4_BYTES)
            self.assertEqual(submitted, ["job-adp-1"])

            resumed = await adaptive_provider.generate(caps, request, [], submitted.append, resume_id="job-adp-1")
            self.assertEqual(resumed.data, VALID_MP4_BYTES)
            self.assertEqual(post.await_count, 1)

        fail_poll = AsyncMock(return_value=(200, {"status": "unverified", "error": "pending check"}, {}))
        with (
            patch.dict(
                os.environ,
                {
                    "VIMAX_VIDEO_API_KEY": "adp-key",
                    "VIMAX_VIDEO_POLL_INTERVAL_SECONDS": "0",
                },
                clear=True,
            ),
            patch.object(vid_api, "_get_json", fail_poll),
        ):
            with self.assertRaises(adaptive_provider.JobRejected):
                await adaptive_provider.generate(caps, request, [], submitted.append, resume_id="job-adp-2")


if __name__ == "__main__":
    unittest.main()
