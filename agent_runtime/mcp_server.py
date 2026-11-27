from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from .mcp_jobs import MCPJobs

INSTRUCTIONS = (
    "ViMax is a video production tool. Ask the user to confirm the chosen workflow and "
    "source before starting planning. Ask separately before starting a render; planning "
    "approval never authorizes paid image/video generation. Set confirmed=true only after "
    "that explicit user approval. Poll vimax_status using the returned job ID, and present "
    "the resulting artifacts. Do not start another job just to check progress. "
    "Use vimax_agent when the user wants to delegate a chat turn or draft to the ViMax "
    "agent itself; it cannot run the planning or rendering pipelines."
)


def build_server(jobs: MCPJobs) -> MCPServer:
    server = MCPServer("ViMax", instructions=INSTRUCTIONS)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
    def vimax_plan(
        workflow: Literal["idea2video", "script2video", "novel2video"],
        source: Annotated[str, Field(min_length=1, max_length=200_000)],
        confirmed: StrictBool = False,
        project_name: Annotated[str, Field(max_length=64)] = "",
        requirements: Annotated[str, Field(max_length=4096)] = "",
        style: Annotated[str, Field(max_length=1024)] = "",
    ) -> dict[str, Any]:
        """Start text-only storyboard planning in a new ViMax project after explicit user confirmation."""
        if not confirmed:
            return {"status": "confirmation_required", "message": "Ask the user to confirm the workflow and source before planning."}
        if not source.strip():
            return {"status": "invalid_input", "message": "Provide a nonempty idea, script, or novel excerpt."}
        return jobs.start("plan", {
            "workflow": workflow,
            "source": source.strip(),
            "project_name": project_name.strip(),
            "requirements": requirements,
            "style": style,
        })

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
    def vimax_render(session_id: str, confirmed: StrictBool = False) -> dict[str, Any]:
        """Start a background video render for an existing project after separate user confirmation."""
        if not confirmed:
            return {"status": "confirmation_required", "message": "Ask the user to confirm rendering and provider usage separately."}
        try:
            jobs.project(session_id)
        except (ValueError, KeyError):
            return {"status": "not_found", "message": "No project with that ViMax session ID exists in this workspace."}
        return jobs.start("render", {"session_id": session_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
    def vimax_agent(
        prompt: Annotated[str, Field(min_length=1, max_length=32_000)],
        session_id: str = "",
    ) -> dict[str, Any]:
        """Delegate one chat turn to the ViMax agent for ideas, drafts, or project artifact review. Uses the ViMax text model; cannot plan or render."""
        if not prompt.strip():
            return {"status": "invalid_input", "message": "Provide a nonempty prompt."}
        if session_id:
            try:
                jobs.project(session_id)
            except (ValueError, KeyError):
                return {"status": "not_found", "message": "No project with that ViMax session ID exists in this workspace."}
        return jobs.start("agent", {"session_id": session_id, "prompt": prompt.strip()})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def vimax_status(job_id: str = "", session_id: str = "") -> dict[str, Any]:
        """Inspect a job's progress and artifacts by job_id, or list an existing project's artifacts by session_id."""
        if bool(job_id) == bool(session_id):
            return {"status": "invalid_input", "message": "Provide exactly one of job_id or session_id."}
        try:
            state = jobs.read(job_id) if job_id else {"session_id": session_id, "status": jobs.project(session_id)["stage"]}
        except (ValueError, FileNotFoundError, KeyError):
            return {"status": "not_found", "message": "No matching job or project in this workspace."}
        if state["session_id"]:
            try:
                state.update(jobs.artifacts(state["session_id"]))
            except (ValueError, KeyError):
                state.update(artifacts=[], artifacts_truncated=False)
        return state

    return server
