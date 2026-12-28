from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime.mcp_jobs import MCPJobs, run_worker
from agent_runtime.models import ToolResult

try:
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
except ImportError:
    Client = None

ROOT = Path(__file__).resolve().parents[1]


class FakeAdapters:
    def __init__(self, workspace, sessions):
        self.workspace = workspace
        self.sessions = sessions

    async def vimax_narrative_planning(self, args, runtime):
        assert ("script" in args) != ("idea" in args)
        return await self._plan(args, runtime, "script2video" if "script" in args else "idea2video")

    async def vimax_novel_planning(self, args, runtime):
        assert "novel_text" in args
        return await self._plan(args, runtime, "novel2video")

    async def _plan(self, args, runtime, pipeline):
        session = args["session_id"]
        runtime.emit_progress("Planning", stage="plan_storyboard")
        print("Simulated progress on worker stdout")
        await asyncio.sleep(0.5)
        target = self.sessions.working_dir(session) / pipeline / "storyboard.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{"description":"A quiet station"}', encoding="utf-8")
        return ToolResult("plan", True, "", {"session_id": session})

    async def vimax_render_video(self, args, runtime):
        session = args["session_id"]
        root = self.sessions.working_dir(session)
        if not (root / "script2video/storyboard.json").is_file():
            return ToolResult("render", False, "", {"error_type": "dependency_missing", "missing": ["storyboard.json"]})
        runtime.emit_progress("Rendering", stage="keyframes")
        target = root / "script2video/final_video.mp4"
        target.write_bytes(b"simulated video")
        return ToolResult("render", True, "", {"session_id": session, "final_video_path": target.relative_to(self.workspace).as_posix()})


class FakeLLM:
    def __init__(self, **kwargs):
        pass

    async def complete(self, messages, tools):
        from agent_runtime.llm import AssistantMessage
        from agent_runtime.models import ToolCall

        assert {entry["function"]["name"] for entry in tools} == {"list_project_artifacts", "read_project_document"}
        if messages[-1]["role"] == "tool":
            assert "A quiet station" in messages[-1]["content"]
            return AssistantMessage(text="The storyboard opens at a quiet station.")
        return AssistantMessage(tool_calls=[
            ToolCall(id="read", name="read_project_document", arguments={"path": messages[-1]["content"]}),
        ])


@unittest.skipUnless(Client is not None and os.name == "posix", "requires the MCP extra and a POSIX host")
class TestMCPServer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve()
        self.params = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve())],
            cwd=self.workspace,
            env={"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"},
        )

    async def call(self, client, tool, args):
        result = await client.call_tool(tool, args)
        self.assertFalse(result.is_error, result.content)
        return result.structured_content

    async def finish(self, client, job_id):
        async with asyncio.timeout(20):
            while True:
                state = await self.call(client, "vimax_status", {"job_id": job_id})
                if state["status"] not in {"queued", "running"}:
                    return state
                await asyncio.sleep(0.1)

    async def test_confirmation_detached_worker_and_delegated_agent(self):
        async with Client(self.params) as client:
            tools = (await client.list_tools()).tools
            self.assertEqual({t.name for t in tools}, {"vimax_plan", "vimax_render", "vimax_status", "vimax_agent"})
            self.assertTrue(next(t for t in tools if t.name == "vimax_status").annotations.read_only_hint)
            inputs = {"workflow": "script2video", "source": "EXT. STATION - DAY"}
            denied = await self.call(client, "vimax_plan", inputs)
            self.assertEqual(denied["status"], "confirmation_required")
            self.assertEqual(list((self.workspace / ".working_dir").iterdir()), [])
            result = await client.call_tool("vimax_plan", {**inputs, "confirmed": "true"})
            self.assertTrue(result.is_error)
            accepted = await self.call(client, "vimax_plan", {**inputs, "confirmed": True})
            self.assertEqual(accepted["status"], "queued")
            busy = await self.call(client, "vimax_plan", {**inputs, "confirmed": True})
            self.assertEqual(busy["status"], "busy")
            self.assertEqual(busy["job_id"], accepted["job_id"])

        async with Client(self.params) as client:
            planned = await self.finish(client, accepted["job_id"])
            self.assertEqual(planned["status"], "succeeded", planned)
            session = planned["session_id"]
            storyboard = planned["artifacts"][0]
            self.assertTrue(storyboard.endswith("script2video/storyboard.json"))
            self.assertEqual((await self.call(client, "vimax_render", {"session_id": session}))["status"], "confirmation_required")

            agent = await self.call(client, "vimax_agent", {"session_id": session, "prompt": storyboard})
            answer = await self.finish(client, agent["job_id"])
            self.assertEqual(answer["status"], "succeeded", answer)
            self.assertEqual(answer["answer"], "The storyboard opens at a quiet station.")

            render = await self.call(client, "vimax_render", {"session_id": session, "confirmed": True})
            rendered = await self.finish(client, render["job_id"])
            self.assertEqual(rendered["status"], "succeeded", rendered)
            self.assertTrue((self.workspace / rendered["final_video_path"]).is_file())

    async def test_other_workflows_and_render_dependency_failure(self):
        async with Client(self.params) as client:
            for workflow in ("idea2video", "novel2video"):
                job = await self.call(client, "vimax_plan", {"workflow": workflow, "source": "Fiction", "confirmed": True})
                self.assertEqual(job["status"], "queued", job)
                final = await self.finish(client, job["job_id"])
                self.assertEqual(final["status"], "succeeded", final)
                self.assertTrue(final["artifacts"][0].endswith(f"{workflow}/storyboard.json"))
            render = await self.call(client, "vimax_render", {"session_id": final["session_id"], "confirmed": True})
            failed = await self.finish(client, render["job_id"])
            self.assertEqual((failed["status"], failed["error"]), ("failed", "dependency_missing"))
            self.assertEqual((await self.call(client, "vimax_status", {"job_id": "../secret"}))["status"], "not_found")

    def test_scoped_document_read(self):
        from agent_runtime.mcp_agent import _artifact_tools

        jobs = MCPJobs(self.workspace, worker_entry=Path(__file__))
        session = jobs.sessions.create(project_name="Test")["session_id"]
        root = jobs.project_root(session)
        document = root / "script2video/script.txt"
        document.write_text("test", encoding="utf-8")
        hidden = self.workspace / "secret.txt"
        hidden.write_text("private", encoding="utf-8")
        link = document.with_name("link.txt")
        link.symlink_to(hidden)
        handler = _artifact_tools(jobs, session).get_spec("read_project_document").handler
        self.assertTrue(handler({"path": document.relative_to(self.workspace).as_posix()}).ok)
        for forbidden in (str(document), "../secret.txt", "secret.txt", link.relative_to(self.workspace).as_posix()):
            self.assertFalse(handler({"path": forbidden}).ok)


if __name__ == "__main__":
    jobs = MCPJobs(Path.cwd(), worker_entry=Path(__file__).resolve())
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        with (
            patch("agent_runtime.vimax_adapters.ViMaxAdapters", FakeAdapters),
            patch("agent_runtime.mcp_agent.llm_api_key", return_value="test"),
            patch("agent_runtime.mcp_agent.OpenAICompatibleLLM", FakeLLM),
        ):
            raise SystemExit(run_worker(jobs, sys.argv[2], json.load(sys.stdin)))
    from agent_runtime.mcp_server import build_server

    build_server(jobs).run(transport="stdio")
