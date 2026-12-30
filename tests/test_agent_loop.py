import asyncio
import json
import tempfile
import unittest
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI
from agent_runtime.context_compactor import ContextCompactor
from agent_runtime.llm import AssistantMessage, OpenAICompatibleLLM
from agent_runtime.loop import AgentLoop, build_runtime
from agent_runtime.models import ToolCall, ToolResult
from agent_runtime.prompts import PromptBuilder
from agent_runtime.session_index import SessionIndex
from agent_runtime.tool_executor import ToolExecutor
from agent_runtime.tools import ToolArgumentSchema, ToolRegistry, ToolSpec


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    async def complete(self, messages, tools):
        return self.replies.pop(0)


class FailingLLM:
    async def complete(self, messages, tools):
        raise RuntimeError("provider returned invalid response shape")


class CapturingLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append(deepcopy(messages))
        return self.replies.pop(0)


class AgentLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_steer_during_sampling_replaces_stale_decision_in_same_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([])
            steering = []
            class Model(CapturingLLM):
                async def complete(self, messages, tools):
                    if not self.calls:
                        steering.extend(["Use close-ups", "No dialogue"])
                    return await super().complete(messages, tools)
            llm = Model([AssistantMessage(tool_calls=[ToolCall(name="old_plan")]), AssistantMessage(text="revised")])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
            events = [event async for event in loop.stream_events("Storyboard", steering=steering)]
            self.assertEqual([m["content"] for m in llm.calls[-1] if m["role"] == "user"],
                             ["Storyboard", "Use close-ups", "No dialogue"])
            self.assertNotIn("tool_start", [event["type"] for event in events])
            self.assertEqual(len({event["turn_id"] for event in events}), 1)
            record = json.loads((index.logs_dir / "loop_history.jsonl").read_text().strip())
            self.assertEqual(record["steering_inputs"], ["Use close-ups", "No dialogue"])

    async def test_parallel_gemini_calls_replay_only_the_signed_call_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([ToolSpec("ping", "Ping", lambda args: ToolResult("ping", True, "ok"), schema={})])
            call = {"id": "a", "type": "function", "function": {"name": "ping", "arguments": "{}"}}
            signed = {**call, "extra_content": {"google": {"thought_signature": "opaque-signature"}, "other": "ignore"}}
            requests = []

            def respond(request):
                requests.append(json.loads(request.content))
                message = {"tool_calls": [signed, {**call, "id": "b"}]} if len(requests) == 1 else {"content": "done"}
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **message}}]})

            async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
                with patch("agent_runtime.llm.AsyncOpenAI", return_value=client):
                    llm = OpenAICompatibleLLM(model="gemini-test", api_key="test")
                loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
                events = [event async for event in loop.stream_events("ping twice")]
            self.assertEqual(len(requests), 2)
            replay = next(m for m in requests[1]["messages"] if m["role"] == "assistant")["tool_calls"]
            self.assertEqual(replay[0]["extra_content"], {"google": {"thought_signature": "opaque-signature"}})
            self.assertNotIn("extra_content", replay[1])
            self.assertNotIn("opaque-signature", json.dumps(events))
            self.assertNotIn("opaque-signature", (index.logs_dir / "loop_history.jsonl").read_text())

    async def test_minimax_m4_tool_continuation_is_not_saved_in_chat_history(self):
        for model, base_url, field in (
            ("minimax/minimax-m4", "https://openrouter.ai/api/v1", "reasoning_details"),
            ("MiniMax-M4", "https://api.minimax.io/v1/", "reasoning_content"),
            ("MiniMax-M4-Highspeed", "https://api.minimax.io/v1", "reasoning_content"),
            ("MiniMax-M4", "https://api-us.minimax.io/v1", "reasoning_content"),
            ("MiniMax-M4", "https://example.org/v1", None),
            ("MiniMax-M3", "https://api.minimax.io/v1", None),
        ):
            with self.subTest(model=model, base_url=base_url):
                await self._check_minimax_replay(model, base_url, field)

    async def _check_minimax_replay(self, model, base_url, field):
        marker = "test-resume-marker"
        metadata = {
            "reasoning_details": [{"type": "reasoning.encrypted", "data": marker, "index": 0}],
            "reasoning_content": marker,
        }
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            call = {"id": "ping1", "type": "function", "function": {"name": "ping", "arguments": "{}"}}
            message = {"tool_calls": [call], **metadata} if len(requests) == 1 else {"content": "done"}
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **message}}]})

        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([ToolSpec("ping", "Ping", lambda args: ToolResult("ping", True, "ok"), schema={})])
            transport = httpx.MockTransport(respond)
            async with AsyncOpenAI(api_key="test", base_url=base_url, http_client=httpx.AsyncClient(transport=transport)) as client:
                with patch("agent_runtime.llm.AsyncOpenAI", return_value=client):
                    llm = OpenAICompatibleLLM(model=model, base_url=base_url, api_key="test")
                loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
                events = [event async for event in loop.stream_events("ping once")]
            self.assertEqual([r["model"] for r in requests], [model, model])
            replay, tool = requests[1]["messages"][-2:]
            self.assertEqual(
                {key: replay[key] for key in metadata if key in replay},
                {field: metadata[field]} if field else {},
            )
            self.assertEqual(tool["tool_call_id"], replay["tool_calls"][0]["id"])
            self.assertNotIn(marker, json.dumps([events, loop.history]))
            self.assertNotIn(marker, (index.logs_dir / "loop_history.jsonl").read_text())

    async def test_malformed_calls_return_errors_without_running_default_actions(self):
        requests = []
        executed = []

        def respond(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                calls = [
                    {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}
                    for call_id, name, arguments in [
                        ("bad-json", "render", "{"),
                        ("array", "render", "[]"),
                        ("null", "render", "null"),
                        ("no-name", None, "{}"),
                        ("ok", "render", "{}"),
                    ]
                ]
                message = {"tool_calls": calls}
            else:
                message = {"content": "done"}
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **message}}]})

        def render(args):
            executed.append(args)
            return ToolResult("render", True, "ok")

        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([ToolSpec("render", "Render", render, schema={})])
            async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
                with patch("agent_runtime.llm.AsyncOpenAI", return_value=client):
                    llm = OpenAICompatibleLLM(model="test", api_key="test")
                loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
                events = [event async for event in loop.stream_events("render")]
            self.assertEqual(executed, [{}])
            self.assertEqual(len(requests), 2)
            replies = [m for m in requests[1]["messages"] if m["role"] == "tool"]
            self.assertEqual([m["tool_call_id"] for m in replies], ["bad-json", "array", "null", "no-name", "ok"])
            self.assertEqual([json.loads(m["content"])["ok"] for m in replies], [False] * 4 + [True])
            self.assertTrue(all(m["name"] for m in replies))
            self.assertEqual(next(e["assistant"] for e in events if e["type"] == "done"), "done")

    async def test_no_tool_call_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), FakeLLM([AssistantMessage(text="done")]))
            events = [event async for event in loop.stream_events("hi")]
            self.assertEqual(events[-2]["type"], "done")
            turn_id = events[0]["turn_id"]
            self.assertTrue(all(event.get("turn_id") == turn_id for event in events))
            log_text = (index.logs_dir / "loop_history.jsonl").read_text(encoding="utf-8")
            self.assertIn("assistant_finished_without_tools", log_text)


    async def test_turn_record_follows_session_created_by_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            old = index.create(idea="old")

            def create_actual(args):
                record = index.create(idea="actual")
                return ToolResult("create_actual", True, record["session_id"])

            registry = ToolRegistry([ToolSpec("create_actual", "Create actual session", create_actual, schema={})])
            llm = FakeLLM([AssistantMessage(tool_calls=[ToolCall(name="create_actual", arguments={})]), AssistantMessage(text="finished")])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
            events = [event async for event in loop.stream_events("start new project")]
            active = index.active()
            self.assertNotEqual(active["session_id"], old["session_id"])
            self.assertEqual(len(index.get(active["session_id"])["recent_turn_records"]), 1)
            self.assertEqual(index.get(old["session_id"])["recent_turn_records"], [])
            self.assertEqual(events[-1]["session"]["active_session_id"], active["session_id"])


    async def test_tool_progress_streams_before_tool_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            release = asyncio.Event()

            async def slow_tool(args, runtime):
                runtime.emit_progress("started", stage="running")
                await release.wait()
                return ToolResult("slow_tool", True, "done")

            registry = ToolRegistry([ToolSpec("slow_tool", "Slow tool", slow_tool, schema={})])
            llm = FakeLLM([AssistantMessage(tool_calls=[ToolCall(name="slow_tool", arguments={})]), AssistantMessage(text="finished")])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
            agen = loop.stream_events("start")
            seen = []
            while True:
                event = await asyncio.wait_for(anext(agen), timeout=1)
                seen.append(event["type"])
                if event["type"] == "tool_progress":
                    self.assertFalse(release.is_set())
                    break
            release.set()
            async for event in agen:
                seen.append(event["type"])
            self.assertLess(seen.index("tool_progress"), seen.index("tool_result"))


    async def test_preflight_compact_summarizes_old_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([])
            compactor = ContextCompactor(None, token_threshold=200, buffer_tokens=0, preserve_last_n=2, summary_max_chars=2000)
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), FakeLLM([AssistantMessage(text="after compact")]), compactor)
            loop.history = [
                {"role": "user", "content": "old request " + "x" * 1200},
                {"role": "assistant", "content": "old answer " + "y" * 1200},
                {"role": "user", "content": "recent request"},
                {"role": "assistant", "content": "recent answer"},
            ]
            events = [event async for event in loop.stream_events("continue")]
            self.assertIn("compact", [event.get("phase") for event in events if event["type"] == "status"])
            session = index.active()
            self.assertIn("Reference Context Only", session["compacted_summary"])
            self.assertGreaterEqual(session["compacted_turns"], 1)
            self.assertTrue(session["compaction_snapshots"])
            self.assertEqual(loop.history[0]["role"], "system")
            self.assertIn("after compact", loop.history[-1]["content"])
            self.assertNotIn("old request", index.memory_text())


    async def test_llm_sampling_error_yields_error_without_crashing_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), FailingLLM())
            events = [event async for event in loop.stream_events("start")]
            self.assertTrue(any(event["type"] == "error" and event.get("metadata", {}).get("error_type") == "llm_sampling_failed" for event in events))
            self.assertEqual(events[-2]["type"], "done")
            self.assertEqual(events[-1]["type"], "session")
            self.assertEqual(index.active()["recent_turn_records"][-1]["status"], "failed")

    async def test_tool_call_continues_then_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)

            def hello(args):
                return ToolResult("hello", True, "hello result")

            registry = ToolRegistry([ToolSpec("hello", "Say hello", hello, schema={"name": ToolArgumentSchema(str, False, "x")})])
            llm = FakeLLM([AssistantMessage(tool_calls=[ToolCall(name="hello", arguments={})]), AssistantMessage(text="finished")])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
            events = [event async for event in loop.stream_events("start")]
            self.assertTrue(any(event["type"] == "tool_result" for event in events))
            self.assertEqual(events[-2]["assistant"], "finished")

    async def test_transient_tool_images_reach_next_llm_turn_but_not_events_or_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            data_url = "data:image/jpeg;base64,ZmFrZS1pbWFnZQ=="

            def view(args):
                return ToolResult(
                    "view_image",
                    True,
                    "image loaded",
                    {"path": "idea2video/frame.png"},
                    model_content=[{"type": "image_url", "image_url": {"url": data_url, "detail": "high"}}],
                )

            registry = ToolRegistry([ToolSpec("view_image", "View image", view, schema={"path": ToolArgumentSchema(str, True)})])
            llm = CapturingLLM(
                [
                    AssistantMessage(tool_calls=[ToolCall(name="view_image", arguments={"path": "idea2video/frame.png"})]),
                    AssistantMessage(text="The frame is visible."),
                ]
            )
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), llm)
            events = [event async for event in loop.stream_events("inspect the frame")]

            image_messages = [message for message in llm.calls[1] if message.get("role") == "user" and isinstance(message.get("content"), list)]
            self.assertEqual(len(image_messages), 1)
            self.assertEqual(image_messages[0]["content"][1]["image_url"]["url"], data_url)
            self.assertNotIn(data_url, json.dumps(events))
            self.assertNotIn(data_url, json.dumps(loop.history))
            self.assertNotIn(data_url, (index.logs_dir / "tool_calls.jsonl").read_text(encoding="utf-8"))

    async def test_llm_sampling_and_tool_errors_redact_credentials_in_events_and_logs(self):
        class SecretFailingLLM:
            async def complete(self, messages, tools):
                raise RuntimeError("401 Unauthorized: Authorization: Bearer sk-live-9999 ?key=AIzaSy0123456789abcdef12")

        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = ToolRegistry([
                ToolSpec("boom", "Boom", lambda args: ToolResult(
                    "boom", False, "Failed with x-api-key: topsecret123 sk-tool-777",
                    {"details": [{"message": "Bearer test-token-abc", "api_key": "nested-secret"}], "retryable": True},
                ), schema={})
            ])
            loop = AgentLoop(index, PromptBuilder(f"{tmp}/prompts", index, registry), registry, ToolExecutor(registry, index), SecretFailingLLM())
            events = [event async for event in loop.stream_events("start")]
            serialized = json.dumps(events)
            self.assertNotIn("sk-live-9999", serialized)
            self.assertNotIn("AIzaSy0123456789abcdef12", serialized)
            self.assertIn("<redacted>", serialized)
            log_text = (index.logs_dir / "loop_history.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("sk-live-9999", log_text)
            self.assertNotIn("AIzaSy0123456789abcdef12", log_text)

            loop.llm = CapturingLLM([
                AssistantMessage(tool_calls=[ToolCall(name="boom")]),
                AssistantMessage(text="done"),
            ])
            events = [event async for event in loop.stream_events("run tool")]
            result = next(event["tool_result"] for event in events if event["type"] == "tool_result")
            self.assertIs(result["metadata"]["retryable"], True)
            outputs = [
                json.dumps(events), json.dumps(loop.llm.calls),
                (index.logs_dir / "tool_calls.jsonl").read_text(encoding="utf-8"),
                (index.logs_dir / "loop_history.jsonl").read_text(encoding="utf-8"),
            ]
            for output in outputs:
                self.assertIn("<redacted>", output)
                for secret in ("topsecret123", "sk-tool-777", "test-token-abc", "nested-secret"):
                    self.assertNotIn(secret, output)

    def test_build_runtime_uses_workspace_root_llm_config(self):
        from agent_runtime.config import load_agent_config

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            (ws / "configs").mkdir(parents=True)
            (ws / "configs" / "agent.local.yaml").write_text(
                "llm:\n  api_key: ws-loop-key\n  model: custom-loop-model\n  base_url: https://loop.example.invalid/v1\n",
                encoding="utf-8",
            )
            load_agent_config.cache_clear()
            try:
                with patch.dict("os.environ", {}, clear=True), \
                     patch("agent_runtime.loop.OpenAICompatibleLLM") as llm_cls:
                    build_runtime(ws, adapter_specs=[])
                llm_cls.assert_called_once_with(
                    model="custom-loop-model",
                    base_url="https://loop.example.invalid/v1",
                    api_key="ws-loop-key",
                )
            finally:
                load_agent_config.cache_clear()

    def test_missing_workspace_key_does_not_fall_back_to_launch_directory(self):
        from agent_runtime.config import load_agent_config

        self.addCleanup(load_agent_config.cache_clear)
        load_agent_config.cache_clear()
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True):
            launch = Path(tmp).resolve()
            workspace = launch / "project"
            for root, settings in [(launch, "api_key: launch-only"), (workspace, "model: workspace-only")]:
                (root / "configs").mkdir(parents=True)
                (root / "configs/agent.local.yaml").write_text(f"llm:\n  {settings}\n", encoding="utf-8")
            with chdir(launch), self.assertRaisesRegex(RuntimeError, "API_KEY"):
                build_runtime(workspace, adapter_specs=[])
