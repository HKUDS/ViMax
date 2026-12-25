import asyncio

import httpx
import pytest

from tools.pixelrouter import _run


def test_pending_receipt_never_resubmits():
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(
            200,
            json={
                "status": "pending" if req.method == "POST" else "completed",
                "sandbox": False,
                "model": "test/art",
                "type": "image",
                "id": "live_" + "0" * 36,
                "output": "https://example.org/art.png",
                "cost_usd": 0.02,
                "retry_after_seconds": 1,
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            job = await _run(
                client, "pr_live_fixture", {"type": "image", "model": "auto"}, 0.1
            )
            assert job["cost_usd"] == 0.02
            with pytest.raises(ValueError):
                await _run(client, "pr_live_fixture", {}, 0)

    asyncio.run(run())
    assert calls == ["POST", "GET"]


def test_frames_require_explicit_upload_consent():
    from tools.pixelrouter import PixelRouterVideo

    with pytest.raises(ValueError, match="upload_references"):
        asyncio.run(
            PixelRouterVideo().generate_single_video("sunrise", ["private.png"])
        )
    with pytest.raises(ValueError, match="Too many"):
        asyncio.run(
            PixelRouterVideo().generate_single_video("sunrise", ["a", "b", "c"])
        )
