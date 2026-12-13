import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import openai
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from agents.storyboard_artist import StoryboardArtist, VisDescDecompositionResponse
from interfaces import CharacterInScene, ShotBriefDescription
from utils.structured_output import ainvoke_structured_output


class _SampleSchema(BaseModel):
    name: str = Field(description="Sample name")
    count: int = Field(description="Sample count")


class _EndpointStatusError(RuntimeError):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


class _FakeStructuredChatModel:
    """Offline fake chat model simulating json_schema, function_calling, and prompt modes."""

    def __init__(
        self,
        *,
        on_json_schema=None,
        on_function_calling=None,
        on_prompt=None,
        accept_method_kwarg: bool = True,
    ):
        self.on_json_schema = on_json_schema
        self.on_function_calling = on_function_calling
        self.on_prompt = on_prompt
        self.accept_method_kwarg = accept_method_kwarg
        self.calls: list[tuple[str, object]] = []

    def with_structured_output(self, schema, **kwargs):
        if not self.accept_method_kwarg and ("method" in kwargs or "strict" in kwargs):
            raise TypeError("unexpected keyword argument 'method'")
        method = kwargs.get("method", "default")
        include_raw = kwargs.get("include_raw", False)
        parent = self

        class _Runnable:
            async def ainvoke(self_inner, messages):
                parent.calls.append((method, messages))
                handler = (
                    parent.on_json_schema
                    if method in ("json_schema", "default")
                    else parent.on_function_calling
                )
                result = handler(schema, messages, include_raw)
                if include_raw and isinstance(result, BaseModel):
                    return {"raw": AIMessage(content="{}"), "parsed": result, "parsing_error": None}
                return result

        return _Runnable()

    async def ainvoke(self, messages):
        self.calls.append(("prompt", messages))
        return self.on_prompt(messages)


def _sample_character() -> CharacterInScene:
    return CharacterInScene(
        idx=0,
        identifier_in_scene="Alice",
        is_visible=True,
        static_features="short dark hair",
        dynamic_features="red coat",
    )


def _sample_shot_brief() -> ShotBriefDescription:
    return ShotBriefDescription(
        idx=0,
        is_last=True,
        cam_idx=0,
        visual_desc="Alice smiles in the cafe.",
        audio_desc="Soft cafe ambience.",
    )


def _sample_decomposition_payload() -> dict:
    return {
        "ff_desc": "Alice seated at a cafe table, smiling.",
        "ff_vis_char_idxs": [0],
        "lf_desc": "Alice leaning forward, still smiling.",
        "lf_vis_char_idxs": [0],
        "motion_desc": "Static camera. The woman in a red coat leans forward.",
        "variation_type": "small",
        "variation_reason": "Minor posture shift only.",
    }


def _system_text(messages) -> str:
    first = messages[0]
    if isinstance(first, tuple):
        return str(first[1])
    return str(getattr(first, "content", first))


class StoryboardStructuredOutputPathsTests(unittest.IsolatedAsyncioTestCase):
    async def test_storyboard_uses_json_schema_path_without_prompt_schema_text(self):
        shot = _sample_shot_brief()
        decomp = VisDescDecompositionResponse(**_sample_decomposition_payload())

        def handler(schema, msgs, include_raw):
            if schema is VisDescDecompositionResponse:
                return decomp
            return schema(storyboard=[shot])

        model = _FakeStructuredChatModel(on_json_schema=handler)
        artist = StoryboardArtist(model)

        storyboard = await artist.design_storyboard("INT. CAFE - DAY\nAlice smiles.", [_sample_character()])
        shot_desc = await artist.decompose_visual_description(shot, [_sample_character()])

        self.assertEqual(storyboard, [shot])
        self.assertEqual(shot_desc.ff_desc, decomp.ff_desc)
        self.assertEqual([name for name, _ in model.calls], ["json_schema", "json_schema"])
        for _, msgs in model.calls:
            self.assertNotIn("output schema", _system_text(msgs).lower())

    async def test_storyboard_falls_back_from_json_schema_to_function_calling(self):
        shot = _sample_shot_brief()
        decomp = VisDescDecompositionResponse(**_sample_decomposition_payload())

        def reject_json_schema(schema, msgs, include_raw):
            raise _EndpointStatusError("json_schema not supported by provider", 400)

        def accept_function_calling(schema, msgs, include_raw):
            if schema is VisDescDecompositionResponse:
                return decomp
            return schema(storyboard=[shot])

        model = _FakeStructuredChatModel(
            on_json_schema=reject_json_schema,
            on_function_calling=accept_function_calling,
        )
        artist = StoryboardArtist(model)

        storyboard = await artist.design_storyboard("INT. CAFE - DAY\nAlice smiles.", [_sample_character()])
        shot_desc = await artist.decompose_visual_description(shot, [_sample_character()])

        self.assertEqual(storyboard, [shot])
        self.assertEqual(shot_desc.lf_desc, decomp.lf_desc)
        self.assertEqual(
            [name for name, _ in model.calls],
            ["json_schema", "function_calling", "json_schema", "function_calling"],
        )

    async def test_storyboard_falls_back_to_prompt_parser_with_trailing_comma_tolerance(self):
        shot = _sample_shot_brief()
        decomp = _sample_decomposition_payload()
        decomp["motion_desc"] = 'Zoom in on the code: const tags = ["cafe", ]; const props = {fps: 24, };'
        decomp_json = json.dumps(decomp).rstrip("}") + ",}"
        decomp_reply = f'[Note] On a 12" monitor:\n```json\n{decomp_json}\n```'

        def reject_json_schema(schema, msgs, include_raw):
            raise _EndpointStatusError("response_format json_schema unsupported", 400)

        def reject_function_calling(schema, msgs, include_raw):
            raise _EndpointStatusError("tool_choice unsupported", 422)

        def prompt_reply(msgs):
            if "decompose" in _system_text(msgs).lower() or "<VISUAL_DESC>" in str(msgs[-1]):
                return AIMessage(content=decomp_reply)
            return AIMessage(content=json.dumps({"storyboard": [shot.model_dump()]}))

        model = _FakeStructuredChatModel(
            on_json_schema=reject_json_schema,
            on_function_calling=reject_function_calling,
            on_prompt=prompt_reply,
        )
        artist = StoryboardArtist(model)

        storyboard = await artist.design_storyboard("INT. CAFE - DAY\nAlice smiles.", [_sample_character()])
        shot_desc = await artist.decompose_visual_description(shot, [_sample_character()])

        self.assertEqual(storyboard, [shot])
        self.assertEqual(shot_desc.motion_desc, decomp["motion_desc"])
        self.assertEqual(
            [name for name, _ in model.calls],
            [
                "json_schema",
                "function_calling",
                "prompt",
                "json_schema",
                "function_calling",
                "prompt",
            ],
        )
        self.assertIn("json", _system_text(model.calls[2][1]).lower())
        self.assertIn("json", _system_text(model.calls[5][1]).lower())

    async def test_storyboard_falls_back_when_model_lacks_with_structured_output(self):
        shot = _sample_shot_brief()
        model = SimpleNamespace(
            ainvoke=AsyncMock(return_value=AIMessage(content=json.dumps({"storyboard": [shot.model_dump()]})))
        )
        artist = StoryboardArtist(model)

        storyboard = await artist.design_storyboard("INT. CAFE - DAY\nAlice smiles.", [_sample_character()])
        self.assertEqual(storyboard, [shot])
        model.ainvoke.assert_awaited_once()
        self.assertIn("json", _system_text(model.ainvoke.await_args.args[0]).lower())


class StructuredOutputHelperTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_response_parse_failure_does_not_switch_methods(self):
        bad_payload = AIMessage(content='{"wrong": "shape"}')
        model = _FakeStructuredChatModel(
            on_json_schema=lambda *_: {"parsed": None, "raw": bad_payload},
            on_function_calling=lambda *_: _SampleSchema(name="unexpected", count=0),
        )
        with self.assertRaises(OutputParserException):
            await ainvoke_structured_output(model, _SampleSchema, lambda _: [("human", "hi")])
        self.assertEqual([mode for mode, _ in model.calls], ["json_schema"])

    async def test_openai_context_error_is_not_a_capability_error(self):
        calls = []

        def respond(request):
            calls.append(request)
            return httpx.Response(400, json={"error": {
                "message": "Maximum context length exceeded",
                "type": "invalid_request_error", "code": "context_length_exceeded",
            }})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = ChatOpenAI(model="gpt-4o", api_key="offline", base_url="https://offline.invalid/v1",
                               http_async_client=client, max_retries=0)
            with self.assertRaises(openai.BadRequestError):
                await ainvoke_structured_output(model, _SampleSchema, lambda _: [("human", "hi")])
        self.assertEqual(len(calls), 1)

    async def test_openai_unsupported_schema_falls_back_to_tool_call(self):
        modes = []

        def respond(request):
            payload = json.loads(request.content)
            if "response_format" in payload:
                modes.append(payload["response_format"]["type"])
                return httpx.Response(400, json={"error": {
                    "message": "Unsupported parameter", "param": "response_format",
                    "type": "invalid_request_error", "code": "unsupported_parameter",
                }})
            tool_name = payload["tools"][0]["function"]["name"]
            modes.append("tools")
            return httpx.Response(200, json={
                "id": "offline", "model": "gpt-4o", "created": 1, "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "content": None, "tool_calls": [{
                        "id": "tool-1", "type": "function", "function": {
                            "name": tool_name, "arguments": '{"name":"scene","count":2}',
                        },
                    }],
                }}],
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = ChatOpenAI(model="gpt-4o", api_key="offline", base_url="https://offline.invalid/v1",
                               http_async_client=client, max_retries=0)
            result = await ainvoke_structured_output(model, _SampleSchema, lambda _: [("human", "hi")])
        self.assertEqual(result, _SampleSchema(name="scene", count=2))
        self.assertEqual(modes, ["json_schema", "tools"])

    async def test_prompt_fallback_accepts_mixed_text_blocks(self):
        model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(content=[
            '{"name":"scene",', {"type": "text", "text": '"count":2}'},
        ])))
        result = await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", fmt)])
        self.assertEqual(result, _SampleSchema(name="scene", count=2))

    async def test_prompt_fallback_preserves_valid_fenced_json_after_unmatched_quote(self):
        expected = _SampleSchema(name='Display ["cafe", ] and {fps: 24, }', count=2)
        reply = f'[Note] On a 12" monitor:\n```json\n{expected.model_dump_json()}\n```'
        model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(content=reply)))

        result = await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", fmt)])

        self.assertEqual(result, expected)
        model.ainvoke.assert_awaited_once()

    async def test_rescues_include_raw_text_and_tool_call_payloads(self):
        model_text = _FakeStructuredChatModel(
            on_json_schema=lambda s, m, r: {
                "raw": AIMessage(content='{"name": "raw", "count": 4,}'),
                "parsed": None,
                "parsing_error": ValueError("missing parsed"),
            }
        )
        res_text = await ainvoke_structured_output(model_text, _SampleSchema, lambda fmt: [("human", "hi")])
        self.assertEqual(res_text, _SampleSchema(name="raw", count=4))

        model_tool = _FakeStructuredChatModel(
            on_json_schema=lambda s, m, r: {
                "raw": AIMessage(
                    content="",
                    tool_calls=[{"name": "_SampleSchema", "args": {"name": "tool", "count": 5}, "id": "1"}],
                ),
                "parsed": None,
                "parsing_error": ValueError("parse err"),
            }
        )
        res_tool = await ainvoke_structured_output(model_tool, _SampleSchema, lambda fmt: [("human", "hi")])
        self.assertEqual(res_tool, _SampleSchema(name="tool", count=5))

    async def test_does_not_swallow_rate_limit_or_auth_errors(self):
        for status_code in (401, 429):
            with self.subTest(status_code=status_code):
                model = _FakeStructuredChatModel(
                    on_json_schema=lambda s, m, r: (_ for _ in ()).throw(_EndpointStatusError("api error", status_code)),
                    on_function_calling=lambda s, m, r: _SampleSchema(name="unexpected", count=0),
                )
                with self.assertRaises(_EndpointStatusError):
                    await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", "hi")])
                self.assertEqual([c[0] for c in model.calls], ["json_schema"])

    async def test_non_openai_signature_and_env_override(self):
        model = _FakeStructuredChatModel(
            accept_method_kwarg=False,
            on_json_schema=lambda s, m, r: _SampleSchema(name="generic", count=9),
            on_prompt=lambda m: AIMessage(content='{"name": "prompt_only", "count": 8}'),
        )
        res = await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", "hi")])
        self.assertEqual(res, _SampleSchema(name="generic", count=9))

        with patch.dict(os.environ, {"VIMAX_STRUCTURED_OUTPUT_METHOD": "prompt"}):
            res_prompt = await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", fmt)])
        self.assertEqual(res_prompt, _SampleSchema(name="prompt_only", count=8))

        with patch.dict(os.environ, {"VIMAX_STRUCTURED_OUTPUT_METHOD": "invalid_mode"}):
            with self.assertRaises(ValueError):
                await ainvoke_structured_output(model, _SampleSchema, lambda fmt: [("human", fmt)])
