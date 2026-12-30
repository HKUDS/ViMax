from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from openai import APIConnectionError, APITimeoutError, AsyncOpenAI

from utils.text import sanitize_error_text

from .config import llm_api_key, llm_base_url, llm_model
from .models import ToolCall


LLM_MAX_ATTEMPTS = 3
LLM_RETRY_BACKOFF_SECONDS = (1.0, 4.0)
LLM_REQUEST_TIMEOUT_SECONDS = 300.0


def _is_retryable_llm_error(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if status is not None:
        try:
            status = int(status)
        except (TypeError, ValueError):
            return False
        return status == 429 or status >= 500
    return isinstance(exc, (APIConnectionError, APITimeoutError))


class LLMResponseShapeError(RuntimeError):
    pass


@dataclass(slots=True)
class AssistantMessage:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw_message: dict[str, Any] = field(default_factory=dict)


class OpenAICompatibleLLM:
    def __init__(self, model: str | None = None, base_url: str | None = None, api_key: str | None = None) -> None:
        self.model = model or llm_model()
        self.base_url = base_url or llm_base_url()
        # An explicitly empty workspace key must not inherit the launch directory's key.
        self.api_key = llm_api_key() if api_key is None else api_key
        if not self.api_key:
            raise RuntimeError("VIMAX_LLM_API_KEY is required for the agent LLM client")
        self.client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url, timeout=LLM_REQUEST_TIMEOUT_SECONDS)

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> AssistantMessage:
        shape_attempts = [
            {"tools": tools or None, "tool_choice": "auto" if tools else None},
            {"tools": tools or None, "tool_choice": "auto" if tools else None},
        ]
        if tools:
            shape_attempts.append({"tools": None, "tool_choice": None})

        last_shape_error: Exception | None = None
        for attempt in shape_attempts:
            try:
                response = await self._create_completion_with_retries(messages, attempt["tools"], attempt["tool_choice"])
                return _assistant_message_from_response(response)
            except LLMResponseShapeError as exc:
                last_shape_error = exc
                continue
        assert last_shape_error is not None
        raise last_shape_error

    async def _create_completion_with_retries(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, tool_choice: str | None) -> Any:
        for attempt in range(LLM_MAX_ATTEMPTS):
            try:
                return await self._create_completion(messages, tools, tool_choice)
            except Exception as exc:
                if isinstance(exc, LLMResponseShapeError) or attempt == LLM_MAX_ATTEMPTS - 1 or not _is_retryable_llm_error(exc):
                    raise
                delay = LLM_RETRY_BACKOFF_SECONDS[min(attempt, len(LLM_RETRY_BACKOFF_SECONDS) - 1)]
                logging.warning("LLM call failed (%s); retrying in %.1fs (attempt %d/%d)", sanitize_error_text(exc), delay, attempt + 1, LLM_MAX_ATTEMPTS)
                await asyncio.sleep(delay)

    async def _create_completion(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, tool_choice: str | None) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            kwargs["tools"] = tools
        if tool_choice:
            kwargs["tool_choice"] = tool_choice
        return await self.client.chat.completions.create(**kwargs)


def _assistant_message_from_response(response: Any) -> AssistantMessage:
    message = _extract_message(response)
    text = _extract_text(_message_value(message, "content"))
    calls: list[ToolCall] = []
    raw_calls = _message_value(message, "tool_calls")
    if raw_calls is not None and not isinstance(raw_calls, (list, tuple)):
        raise LLMResponseShapeError("LLM provider response has invalid tool_calls")
    for call in raw_calls or []:
        function = _message_value(call, "function") or {}
        raw_name = _message_value(function, "name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        arguments = _parse_tool_arguments(_message_value(function, "arguments"))
        parse_error = None
        if not name:
            # A nonempty name is required to replay the tool exchange to the provider.
            name = "invalid_tool_call"
            parse_error = "Missing tool name"
        elif arguments is None:
            parse_error = "Tool arguments must be a JSON object"
        google = _message_value(_message_value(call, "extra_content"), "google")
        signature = _message_value(google, "thought_signature")
        raw_id = _message_value(call, "id")
        call_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else f"tool-{uuid4().hex[:12]}"
        calls.append(ToolCall(
            id=call_id,
            name=name,
            arguments=arguments if arguments is not None else {},
            thought_signature=signature if isinstance(signature, str) else None,
            parse_error=parse_error,
        ))
    return AssistantMessage(text=text, tool_calls=calls, raw_message=_dump_message(message))


def _extract_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
                continue
            kind = _message_value(item, "type")
            if kind is not None and kind not in ("text", "output_text"):
                continue
            piece = _message_value(item, "text")
            if isinstance(piece, str):
                parts.append(piece)
        return "".join(parts)
    raise LLMResponseShapeError("LLM provider response has invalid content")


def _parse_tool_arguments(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return None
    return dict(raw) if isinstance(raw, dict) else None


def _extract_message(response: Any) -> Any:
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except json.JSONDecodeError as exc:
            raise LLMResponseShapeError("LLM provider returned a string instead of a chat completion object") from exc
    choices = _message_value(response, "choices")
    if not isinstance(choices, (list, tuple)) or not choices:
        raise LLMResponseShapeError("LLM provider response missing choices")
    first_choice = choices[0]
    message = _message_value(first_choice, "message")
    if message is None:
        raise LLMResponseShapeError("LLM provider response missing choice.message")
    return message


def _message_value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _dump_message(message: Any) -> dict[str, Any]:
    if isinstance(message, dict):
        return message
    if hasattr(message, "model_dump"):
        return message.model_dump()
    return {"content": str(message)}
