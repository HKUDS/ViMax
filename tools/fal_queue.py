from __future__ import annotations

import asyncio
import os
from typing import Any

import aiohttp

QUEUE_BASE_URL = "https://queue.fal.run"


class FalAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        super().__init__(f"fal.ai request failed with HTTP {status_code}: {payload}")


def env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def app_path(endpoint_id: str) -> str:
    """Queue status and result URLs take owner/app only, not the full subpath."""
    return "/".join(endpoint_id.strip("/").split("/")[:2])


async def _request(method: str, url: str, *, headers: dict[str, str], payload: dict | None, timeout: float) -> tuple[int, Any]:
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=client_timeout) as session:
        async with session.request(method, url, headers=headers, json=payload) as response:
            return response.status, await response.json(content_type=None)


async def run_queued(api_key: str, endpoint_id: str, arguments: dict[str, Any], *, progress: Any = None) -> dict[str, Any]:
    """Submit to the fal queue, poll until COMPLETED, and return the result payload."""
    headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
    request_timeout = env_float("VIMAX_FAL_REQUEST_TIMEOUT_SECONDS", 60.0)
    query_timeout = env_float("VIMAX_FAL_QUERY_TIMEOUT_SECONDS", 900.0)
    poll_interval = env_float("VIMAX_FAL_POLL_INTERVAL_SECONDS", 3.0)

    status, submitted = await _request("POST", f"{QUEUE_BASE_URL}/{endpoint_id.strip('/')}", headers=headers, payload=arguments, timeout=request_timeout)
    if status >= 400:
        raise FalAPIError(status, submitted)
    status_url = submitted.get("status_url")
    response_url = submitted.get("response_url")
    request_id = submitted.get("request_id")
    if not status_url or not response_url:
        base = f"{QUEUE_BASE_URL}/{app_path(endpoint_id)}/requests/{request_id}"
        status_url, response_url = f"{base}/status", base
    if progress is not None:
        progress("fal_submitted", f"fal.ai request queued for {endpoint_id}", {"request_id": request_id})

    loop = asyncio.get_running_loop()
    deadline = loop.time() + query_timeout if query_timeout > 0 else None
    last_status = submitted.get("status", "IN_QUEUE")
    while deadline is None or loop.time() < deadline:
        poll_status, polled = await _request("GET", status_url, headers=headers, payload=None, timeout=request_timeout)
        if poll_status >= 400:
            raise FalAPIError(poll_status, polled)
        last_status = polled.get("status")
        if last_status == "COMPLETED":
            result_status, result = await _request("GET", response_url, headers=headers, payload=None, timeout=request_timeout)
            if result_status >= 400:
                raise FalAPIError(result_status, result)
            return result
        await asyncio.sleep(poll_interval)
    raise RuntimeError(f"fal.ai request {request_id} timed out after {query_timeout:g}s; last_status={last_status}")
