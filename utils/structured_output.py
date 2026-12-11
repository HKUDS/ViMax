"""Helpers for LangChain ``with_structured_output`` with prompt-parser fallback."""

from __future__ import annotations

import logging
import os
from typing import Any, Callable, Optional, Type, TypeVar

from pydantic import BaseModel

from utils.robust_json_parser import TrailingCommaTolerantPydanticOutputParser

T = TypeVar("T", bound=BaseModel)

VALID_STRUCTURED_OUTPUT_METHODS = ("auto", "json_schema", "function_calling", "prompt")
DEFAULT_STRUCTURED_OUTPUT_METHOD = "auto"


def normalize_structured_output_method(method: Optional[str]) -> str:
    """Validate and normalize a structured output strategy name."""
    if method is None or not str(method).strip():
        return DEFAULT_STRUCTURED_OUTPUT_METHOD
    normalized = str(method).strip().lower()
    if normalized not in VALID_STRUCTURED_OUTPUT_METHODS:
        valid = ", ".join(VALID_STRUCTURED_OUTPUT_METHODS)
        raise ValueError(
            f"Unsupported structured output method {method!r}; expected one of: {valid}"
        )
    return normalized


def resolve_structured_output_method(method: Optional[str] = None) -> str:
    """Resolve the structured output strategy from explicit argument or environment."""
    if method is not None:
        return normalize_structured_output_method(method)
    env_value = os.environ.get("VIMAX_STRUCTURED_OUTPUT_METHOD")
    if env_value:
        return normalize_structured_output_method(env_value)
    return DEFAULT_STRUCTURED_OUTPUT_METHOD


def _extract_text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block if isinstance(block, str) else block["text"]
            for block in content
            if isinstance(block, str) or (isinstance(block, dict) and isinstance(block.get("text"), str))
        )
    return "" if content is None else str(content)


def _is_native_method_unsupported(exc: BaseException) -> bool:
    """Return True when an error indicates the provider/model rejects the native method."""
    if getattr(exc, "status_code", None) not in (400, 404, 422):
        return isinstance(exc, NotImplementedError)
    # A 400 can also mean the prompt exceeded the context window. Only
    # change the request format if the provider actually rejected that feature.
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        body = body.get("error", body)
    if isinstance(body, dict):
        detail = " ".join(str(body.get(key) or "") for key in ("message", "param", "code"))
    else:
        detail = str(exc)
    detail = detail.lower()
    features = ("response_format", "json_schema", "structured output", "tool_choice",
                "function_calling", "function calling", "tools", "tool use")
    rejections = ("unsupported", "not supported", "does not support", "do not support",
                  "not available", "not implemented", "unknown parameter", "unrecognized",
                  "extra inputs are not permitted")
    return any(f in detail for f in features) and any(r in detail for r in rejections)


def _rejects_keyword(exc: Exception, *names: str) -> bool:
    message = str(exc).lower()
    return ("unexpected keyword" in message or "unsupported arguments" in message) and any(
        name in message for name in names
    )


def _build_structured_runnable(
    chat_model: Any,
    schema: Type[T],
    native_method: str,
    strict: Optional[bool],
) -> tuple[Any, bool]:
    """Bind ``with_structured_output`` on ``chat_model``, returning ``(runnable, uses_include_raw)``."""
    kwargs: dict[str, Any] = {"method": native_method, "include_raw": True}
    if strict is not None:
        kwargs["strict"] = strict
    try:
        return chat_model.with_structured_output(schema, **kwargs), True
    except (TypeError, ValueError) as exc:
        # Non-OpenAI chat models may only accept `(schema, include_raw=...)` or `(schema)`.
        if not _rejects_keyword(exc, "method", "strict", "include_raw"):
            raise
        try:
            return chat_model.with_structured_output(schema, include_raw=True), True
        except (TypeError, ValueError) as exc:
            if not _rejects_keyword(exc, "include_raw"):
                raise
            return chat_model.with_structured_output(schema), False


def _extract_structured_result(result: Any, schema: Type[T], uses_include_raw: bool) -> T:
    """Validate/parse the output of ``with_structured_output``, rescuing raw payloads locally."""
    if isinstance(result, schema):
        return result

    if uses_include_raw and isinstance(result, dict) and ("raw" in result or "parsed" in result):
        parsed = result.get("parsed")
        if parsed is not None:
            if isinstance(parsed, schema):
                return parsed
            if isinstance(parsed, dict):
                return schema.model_validate(parsed)

        raw = result.get("raw")
        if raw is not None:
            tool_calls = getattr(raw, "tool_calls", None) or []
            if tool_calls and isinstance(tool_calls[0], dict):
                args = tool_calls[0].get("args")
                if isinstance(args, dict):
                    return schema.model_validate(args)
                if isinstance(args, str) and args.strip():
                    parser = TrailingCommaTolerantPydanticOutputParser(pydantic_object=schema)
                    return parser.parse(args)

            raw_text = _extract_text_content(getattr(raw, "content", ""))
            if raw_text.strip():
                parser = TrailingCommaTolerantPydanticOutputParser(pydantic_object=schema)
                return parser.parse(raw_text)

        parsing_error = result.get("parsing_error")
        if isinstance(parsing_error, BaseException):
            raise parsing_error
        raise ValueError(f"Structured output returned empty result for {schema.__name__}")

    if isinstance(result, dict):
        return schema.model_validate(result)
    raise TypeError(f"Unexpected structured output type {type(result).__name__} for {schema.__name__}")


def _methods_for_strategy(chat_model: Any, resolved_method: str) -> list[str]:
    if resolved_method == "prompt" or not hasattr(chat_model, "with_structured_output"):
        return ["prompt"]
    if resolved_method == "auto":
        return ["json_schema", "function_calling", "prompt"]
    return [resolved_method]


async def ainvoke_structured_output(
    chat_model: Any,
    schema: Type[T],
    build_messages: Callable[[str], Any],
    *,
    method: Optional[str] = None,
    strict: Optional[bool] = None,
) -> T:
    """Invoke ``chat_model`` asynchronously and return a validated ``schema`` instance.

    Prefers LangChain's ``with_structured_output`` (``json_schema``, then
    ``function_calling``) and falls back to ``PydanticOutputParser`` with
    prompt-injected ``format_instructions`` when a provider does not support
    native structured output.
    """
    resolved = resolve_structured_output_method(method)
    strategies = _methods_for_strategy(chat_model, resolved)
    parser = TrailingCommaTolerantPydanticOutputParser(pydantic_object=schema)

    for index, strategy in enumerate(strategies):
        is_last = index == len(strategies) - 1
        if strategy == "prompt":
            messages = build_messages(parser.get_format_instructions())
            if not hasattr(chat_model, "ainvoke") and hasattr(chat_model, "__or__"):
                parsed = await (chat_model | parser).ainvoke(messages)
                return parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
            raw_response = await chat_model.ainvoke(messages)
            if isinstance(raw_response, schema):
                return raw_response
            return parser.parse(_extract_text_content(getattr(raw_response, "content", raw_response)))

        messages = build_messages("")
        try:
            runnable, uses_include_raw = _build_structured_runnable(chat_model, schema, strategy, strict)
            result = await runnable.ainvoke(messages)
        except Exception as exc:
            if not is_last and _is_native_method_unsupported(exc):
                logging.warning(
                    "Structured output method '%s' unsupported for %s; falling back to '%s'",
                    strategy,
                    schema.__name__,
                    strategies[index + 1],
                )
                continue
            raise
        return _extract_structured_result(result, schema, uses_include_raw)

    raise RuntimeError(f"No structured output strategy succeeded for {schema.__name__}")
