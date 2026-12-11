"""Regression tests for rate-limiter lock behavior, media resource cleanup,
packaging metadata, config templates, and test-suite isolation."""

import asyncio
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import suppress
from pathlib import Path
from array import array

import imageio_ffmpeg
import yaml

from utils.rate_limiter import RateLimiter
from utils.video import concatenate_video_files, video_edge_frame

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestRateLimiterLocking(unittest.IsolatedAsyncioTestCase):
    async def test_waiting_acquirer_does_not_hold_the_lock(self):
        limiter = RateLimiter(max_requests_per_minute=1)
        await limiter.acquire()  # consume the only slot in the window
        waiter = asyncio.create_task(limiter.acquire())
        await asyncio.sleep(0.05)  # waiter is now waiting for the window to free
        try:
            try:
                await asyncio.wait_for(limiter.lock.acquire(), timeout=0.25)
                limiter.lock.release()
            except asyncio.TimeoutError:
                self.fail("rate limiter sleeps while holding its lock, blocking every other caller")
        finally:
            waiter.cancel()
            with suppress(asyncio.CancelledError):
                await waiter

    async def test_min_delay_smoothing_still_applies(self):
        limiter = RateLimiter(max_requests_per_minute=600)  # min delay 0.1s
        loop = asyncio.get_running_loop()
        start = loop.time()
        await limiter.acquire()
        await limiter.acquire()
        self.assertGreaterEqual(loop.time() - start, 0.08)


class TestVideoConcatenationCleanup(unittest.TestCase):
    def test_mixed_clips_keep_frame_order_and_audio_timing(self):
        ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b, out = root / "shot 'one'.mp4", root / "two.mp4", root / "output.mp4"
            subprocess.run([*ffmpeg, "-f", "lavfi", "-i", "color=red:s=64x48:r=12:d=1", str(a)], check=True)
            subprocess.run([*ffmpeg, "-f", "lavfi", "-i", "color=blue:s=48x64:r=24:d=1",
                            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.7", str(b)], check=True)
            concatenate_video_files([a, b], out)
            first, last = video_edge_frame(out), video_edge_frame(out, last=True)
            self.assertEqual(first.size, (64, 64))
            self.assertGreater(first.getpixel((32, 32))[0], 230)
            self.assertGreater(last.getpixel((32, 32))[2], 230)
            pcm = array("h", subprocess.check_output([*ffmpeg, "-i", str(out), "-map", "0:a:0",
                                                     "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]))
            self.assertAlmostEqual(len(pcm) / 8000, 2, delta=0.15)
            self.assertLess(max(map(abs, pcm[2000:6000])), 20)
            self.assertGreater(max(map(abs, pcm[10000:12000])), 500)

            # Failed exports must neither clobber an existing film nor leave temporary segments.
            original = out.read_bytes()
            with self.assertRaises(subprocess.CalledProcessError):
                concatenate_video_files([a], out, codec="no-such-encoder")
            self.assertEqual(out.read_bytes(), original)
            self.assertEqual(set(root.iterdir()), {a, b, out})


class TestPackagingMetadata(unittest.TestCase):
    def test_pyproject_is_consistent(self):
        with open(REPO_ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)
        readme = data["project"]["readme"]
        self.assertTrue((REPO_ROOT / readme).exists(), f"readme points at missing file: {readme}")
        self.assertNotIn("index", data, "top-level [[index]] is not valid pyproject TOML and is silently ignored")
        dev_group = data.get("dependency-groups", {}).get("dev", [])
        self.assertTrue(any("pytest" in str(item) for item in dev_group), "pytest must be a declared dev dependency so the suite runs from the venv")


class TestProviderConfigTemplates(unittest.TestCase):
    def test_minimax_templates_do_not_ship_truthy_placeholders(self):
        for name in ("idea2video_minimax.yaml", "script2video_minimax.yaml"):
            with open(REPO_ROOT / "configs" / name, encoding="utf-8") as f:
                config = yaml.safe_load(f)
            chat_key = config["chat_model"]["init_args"].get("api_key")
            self.assertFalse(chat_key, f"{name}: a truthy api_key placeholder defeats the MINIMAX_API_KEY env fallback")
            for section in ("image_generator", "video_generator"):
                key = config[section]["init_args"].get("api_key")
                self.assertNotIn("<", str(key or ""), f"{name}: {section} ships an angle-bracket placeholder that would be sent as a bearer token")


class TestSuiteIsolation(unittest.TestCase):
    def test_importing_minimax_tests_does_not_stub_global_modules(self):
        code = (
            "import sys; import tests.test_minimax_integration; "
            "mod = sys.modules.get('cv2'); "
            "from unittest.mock import MagicMock; "
            "exit(1 if isinstance(mod, MagicMock) else 0)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.returncode, 0,
            "importing tests.test_minimax_integration replaces sys.modules entries at import time, "
            "making every later-collected test module see MagicMock stubs instead of real libraries",
        )


if __name__ == "__main__":
    unittest.main()
