import asyncio
import json
from unittest.mock import AsyncMock, patch

from agent_runtime.llm import AssistantMessage
from agent_runtime.loop import AgentLoop
from agent_runtime.models import ToolCall, ToolResult
from agent_runtime.prompts import PromptBuilder
from agent_runtime.session_index import SessionIndex
from agent_runtime.skills import discover, turn_skills
from agent_runtime.tools import ToolRegistry, ToolSpec
from agent_runtime.tool_executor import ToolExecutor
from main_cli import main


def test_discover_workspace_override_and_load_on_demand(tmp_path):
    folder = tmp_path / ".vimax/skills/material-light"
    folder.mkdir(parents=True)
    file = folder / "SKILL.md"
    file.write_text("---\nname: material-light\ndescription: Window reflections\n---\nBody only after load")
    (folder.parent / "alias").symlink_to(folder)
    entry = discover(tmp_path)["material-light"]
    assert entry.source == "workspace" and "Body" not in str(entry.summary())
    assert entry.body == "Body only after load"
    session = SessionIndex(tmp_path)
    catalog, specs = turn_skills(session, can_edit=False)
    assert "Window reflections" in catalog.body and entry.body not in catalog.body
    assert [s.name for s in specs] == ["load_skill"]
    assert not specs[0].handler({"name": "../../other"}).ok


def test_post_plan_refinement_is_opt_in_and_turn_scoped(tmp_path):
    index = SessionIndex(tmp_path)
    session = index.create()
    shot = index.working_dir(session["session_id"]) / "script2video/shots/0"
    def plan(_):
        shot.mkdir(parents=True)
        (shot / "shot_description.json").write_text('{"idx":0,"ff_desc":"Window","audio_desc":"Rain"}')
        return ToolResult("vimax_narrative_planning", True, "Planned")
    reg = ToolRegistry([ToolSpec("vimax_narrative_planning", "Normal planner", plan)])
    def call(tool, **args):
        return AssistantMessage(tool_calls=[ToolCall(name=tool, arguments=args)])
    edit = call("refine_shot_prompt", shot="script2video/shots/0", file="shot_description.json", field="ff_desc",
                before="Window", after="Window with side-lit glass")
    responses = [edit, call("vimax_narrative_planning"), call("load_skill", name="material-light"), edit,
                 AssistantMessage(text="done"), call("load_skill", name="material-light"), AssistantMessage(text="off")]
    llm = AsyncMock()
    llm.complete.side_effect = responses
    loop = AgentLoop(index, PromptBuilder(tmp_path, index, reg), reg, ToolExecutor(reg, index), llm)
    async def run():
        return [e async for e in loop.stream_events("Plan and enhance", skills=True)], [e async for e in loop.stream_events("Another request")]
    enabled, disabled = asyncio.run(run())
    assert [e["tool_result"]["ok"] for e in enabled if e["type"] == "tool_result"] == [False, True, True, True]
    assert not next(e["tool_result"]["ok"] for e in disabled if e["type"] == "tool_result")
    assert "load_skill" not in str(llm.complete.call_args.kwargs["tools"])
    assert json.loads((shot / "shot_description.json").read_text()) == {"idx": 0, "ff_desc": "Window with side-lit glass", "audio_desc": "Rain"}


def test_cli_uses_shared_jobs_and_requires_separate_approval(tmp_path, capsys):
    prefix = ["--workspace", str(tmp_path)]
    assert main(prefix + ["skills"]) == 0
    assert any(s["name"] == "camera-continuity" for s in json.loads(capsys.readouterr().out)["skills"])
    with patch("main_cli.MCPJobs") as jobs:
        assert main(prefix + ["plan", "idea2video", "--text", "An idea"]) != 0
        assert main(prefix + ["render", "--session", "test"]) != 0
        jobs.assert_not_called()
        jobs.return_value.start.return_value = {"job_id": "test", "status": "queued"}
        assert main(prefix + ["plan", "idea2video", "--text", "An idea", "--confirm"]) == 0
        assert jobs.return_value.start.call_args.args[0] == "plan"
