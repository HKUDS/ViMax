"""JSON command-line interface to the same local jobs used by MCP."""

import argparse
import json
import os
from pathlib import Path
import sys

from agent_runtime.mcp_jobs import MCPJobs, PIPELINES

MAX_SOURCE_CHARS = 200_000


def execute(args, workspace):
    if args.command == "skills":
        from agent_runtime.skills import discover
        catalog = discover(workspace)
        if args.name:
            if args.name not in catalog:
                raise ValueError("Unknown skill.")
            entry = catalog[args.name]
            return {**entry.summary(), "instructions": entry.body}
        return {"skills": [s.summary() for s in catalog.values()]}
    if args.command in ("plan", "render") and not args.confirm:
        return {"status": "confirmation_required", "message": "Confirm this operation separately with --confirm."}
    if args.command == "plan":
        if args.text is not None:
            source = args.text
        elif args.file == "-":
            source = sys.stdin.read(MAX_SOURCE_CHARS + 1)
        else:
            with Path(args.file).open(encoding="utf-8") as file:
                source = file.read(MAX_SOURCE_CHARS + 1)
        if len(source) > MAX_SOURCE_CHARS or not source.strip():
            raise ValueError(f"Source must contain 1 to {MAX_SOURCE_CHARS} characters.")
        if len(args.name) > 64 or len(args.requirements) > 4096 or len(args.style) > 1024:
            raise ValueError("Project name, requirements or style is too long.")
    jobs = MCPJobs(workspace, worker_entry=Path(__file__).with_name("main_mcp.py").resolve())
    if getattr(args, "session", None):
        jobs.project(args.session)
    if args.command == "plan":
        return jobs.start("plan", {"workflow": args.workflow, "source": source.strip(), "project_name": args.name,
                                   "requirements": args.requirements, "style": args.style})
    if args.command == "render":
        return jobs.start("render", {"session_id": args.session})
    if args.command == "agent":
        if not args.prompt.strip() or len(args.prompt) > 32_000:
            raise ValueError("Prompt must contain 1 to 32000 characters.")
        return jobs.start("agent", {"prompt": args.prompt.strip(), "session_id": args.session, "skills": args.skills})
    if args.job:
        state = jobs.read(args.job)
        if state.get("session_id"):
            state.update(jobs.artifacts(state["session_id"]))
        return state
    return {"session_id": args.session, "status": jobs.project(args.session)["stage"], **jobs.artifacts(args.session)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vimax cli", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(os.environ.get("VIMAX_WORKSPACE_ROOT", ".")))
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="Start text-only planning")
    plan.add_argument("workflow", choices=PIPELINES)
    source = plan.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--file", help="Read source from a UTF-8 file, or - for stdin")
    plan.add_argument("--name", default="")
    plan.add_argument("--requirements", default="")
    plan.add_argument("--style", default="")
    plan.add_argument("--confirm", action="store_true")
    render = sub.add_parser("render", help="Start a separately confirmed render")
    render.add_argument("--session", required=True)
    render.add_argument("--confirm", action="store_true")
    agent = sub.add_parser("agent", help="Delegate a read-only chat turn")
    agent.add_argument("--prompt", required=True)
    agent.add_argument("--session", default="")
    agent.add_argument("--skills", action="store_true")
    status = sub.add_parser("status", help="Inspect a job or project and its artifacts")
    target = status.add_mutually_exclusive_group(required=True)
    target.add_argument("--job")
    target.add_argument("--session")
    sub.add_parser("skills", help="List prompt skills or show one by name").add_argument("name", nargs="?")
    args = parser.parse_args(argv)
    try:
        result = execute(args, args.workspace.resolve())
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        result = {"status": "error", "message": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return int(result.get("status") in {"failed", "interrupted", "busy", "confirmation_required", "error"})


if __name__ == "__main__":
    raise SystemExit(main())
