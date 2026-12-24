from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Iterable
from uuid import uuid4

ORIGINAL_STDOUT = sys.stdout


def event_stdout():
    if sys.stdout.__class__.__name__ == "_DiscardStream":
        return ORIGINAL_STDOUT
    return sys.stdout


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ViMax agent loop.")
    parser.add_argument("--session", default="", help="Existing session id to activate before the run starts.")
    parser.add_argument("--new-session", action="store_true", help="Create and activate a new empty session before the run starts.")
    parser.add_argument("--new-session-name", default="", help="Display name for a newly created session.")
    parser.add_argument("--jsonl", action="store_true", help="Print one JSON event per line.")
    parser.add_argument("--skills", action="store_true", help="Discover optional workspace prompt skills for this run.")
    parser.add_argument("--once", default="", help="Run a single prompt and exit. If omitted and stdin is not a TTY, stdin is consumed as one prompt.")
    parser.add_argument("--stdin-repl", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--web-bridge", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def load_runtime():
    from agent_runtime import build_runtime

    return build_runtime(".")


def load_session_index():
    from agent_runtime.session_index import SessionIndex

    return SessionIndex(".")


def print_event(event: dict[str, Any], *, jsonl: bool) -> None:
    out = event_stdout()
    if jsonl:
        print(json.dumps(event, ensure_ascii=False, default=str), file=out, flush=True)
        return
    event_type = event.get("type")
    if event_type == "turn":
        print(f"· turn: {event.get('turn_id', '')}", file=out, flush=True)
    elif event_type == "token":
        print(event.get("delta", ""), end="", file=out, flush=True)
    elif event_type == "tool_start":
        tool = event.get("tool", {})
        print(f"\n· tool: {tool.get('name')} started", file=out, flush=True)
    elif event_type == "tool_progress":
        progress = event.get("progress", {})
        tool = event.get("tool", {})
        print(f"· tool: {tool.get('name')} {progress.get('stage', 'running')}: {progress.get('message', '')}", file=out, flush=True)
    elif event_type == "tool_result":
        result = event["tool_result"]
        status = "done" if result.get("ok") else "error"
        print(f"· tool: {result.get('name')} {status}", file=out, flush=True)
    elif event_type == "terminal":
        stream = event.get("stream", "stdout")
        print(f"· terminal[{stream}]: {event.get('line', '')}", file=out, flush=True)
    elif event_type == "status":
        print(f"· status: {event.get('phase')}: {event.get('message', '')}", file=out, flush=True)
    elif event_type == "session":
        session = (event.get("session") or {}).get("session") or {}
        if session:
            print(f"· session: {session.get('session_id')} {session.get('stage', '')}", file=out, flush=True)
    elif event_type == "done":
        print("", file=out, flush=True)
    elif event_type == "error":
        print(f"\nerror: {event.get('message', '')}", file=out, flush=True)


def prompt_inputs(args: argparse.Namespace) -> Iterable[str]:
    if args.once:
        yield args.once
        return
    if args.stdin_repl:
        for line in sys.stdin:
            user_input = line.strip()
            if user_input:
                yield user_input
        return
    if not sys.stdin.isatty():
        payload = sys.stdin.read().strip()
        if payload:
            yield payload
        return
    while True:
        try:
            user_input = input("› " if not args.jsonl else "")
        except EOFError:
            break
        if user_input.strip():
            yield user_input.strip()


async def run_prompt(runtime, text, emit, *, steering=None, skills=False):
    turn_id = f"turn-{uuid4().hex[:12]}"
    try:
        if text == "/compact":
            emit({"type": "turn", "turn_id": turn_id, "turn": {"id": turn_id}})
            emit({"type": "status", "turn_id": turn_id, "phase": "compact", "message": "Compacting context"})
            message = await runtime.compact_history(reason="manual")
            emit({"type": "token", "turn_id": turn_id, "delta": message})
            emit({"type": "done", "turn_id": turn_id, "assistant": message, "tool_results": []})
            emit({"type": "session", "turn_id": turn_id, "session": runtime.session_index.snapshot()})
            return
        options = {} if steering is None else {"steering": steering}
        if skills:
            options["skills"] = True
        async for event in runtime.stream_events(text, **options):
            turn_id = event.get("turn_id", turn_id)
            emit(event)
    except Exception as exc:
        emit({"type": "error", "turn_id": turn_id, "message": f"turn failed: {exc}"})
        emit({"type": "done", "turn_id": turn_id, "assistant": "", "tool_results": []})


async def web_repl(runtime, readline, emit):
    """Read control frames while the current turn awaits its model or tools."""
    active = None
    turn_id = None
    steering = []
    steerable = False
    config_version = 0

    def publish(event):
        nonlocal turn_id
        if event["type"] == "turn" and steerable:
            turn_id = event["turn_id"]
        elif event["type"] in ("done", "error"):
            turn_id = None
        emit(event)

    while line := await readline():
        frame = json.loads(line)
        if frame["kind"] == "steer":
            accepted = bool(turn_id and turn_id == frame["turnId"])
            if accepted:
                steering.append(frame["text"])
            emit({"type": "steer_ack", "id": frame["id"], "accepted": accepted})
        elif frame["kind"] == "prompt" and (active is None or active.done()):
            version = frame.get("configVersion", 0)
            if version != config_version:
                from agent_runtime.config import load_agent_config
                load_agent_config.cache_clear()
                try:
                    refreshed = load_runtime()
                except Exception as exc:
                    emit({"type": "error", "message": f"Cannot apply model settings: {exc}"})
                    emit({"type": "done", "assistant": ""})
                    continue
                refreshed.history = runtime.history
                await runtime.llm.client.close()
                runtime = refreshed
                config_version = version
            if "aspectRatio" in frame:
                try:
                    runtime.session_index.set_aspect_ratio(frame["sessionId"], frame["aspectRatio"])
                except (ValueError, KeyError, TypeError) as exc:
                    emit({"type": "error", "message": str(exc)})
                    emit({"type": "done", "assistant": ""})
                    continue
            steerable = frame["text"] != "/compact"
            steering = []
            active = asyncio.create_task(run_prompt(runtime, frame["text"], publish, steering=steering, skills=frame.get("skills") is True))
    if active is not None:
        await active


async def amain(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.session and args.new_session:
        print("error: --session and --new-session cannot be used together", file=sys.stderr)
        return 2
    if args.new_session_name and not args.new_session:
        print("error: --new-session-name requires --new-session", file=sys.stderr)
        return 2
    if args.session or args.new_session:
        try:
            session_index = load_session_index()
            if args.new_session:
                if args.web_bridge:
                    session_index.create(project_name=args.new_session_name, creation_mode="chat")
                elif args.new_session_name:
                    session_index.create(project_name=args.new_session_name)
                else:
                    session_index.create()
            else:
                session_index.set_active(args.session)
        except KeyError:
            print(f"error: unknown session id: {args.session}", file=sys.stderr)
            return 2
        except ValueError as exc:
            print(f"error: invalid session id: {exc}", file=sys.stderr)
            return 2
    if args.web_bridge and (args.session or args.new_session):
        print_event({"type": "workspace_opened", "sessionId": session_index.active()["session_id"]}, jsonl=True)
    runtime = load_runtime()
    interactive = sys.stdin.isatty() and not args.once
    if interactive and not args.jsonl:
        print("ViMax agent ready. Ctrl+C to exit.")
    def emit(event):
        print_event(event, jsonl=args.jsonl)

    if args.web_bridge and args.stdin_repl and not args.once:
        await web_repl(runtime, lambda: asyncio.to_thread(sys.stdin.readline), emit)
    else:
        for user_input in prompt_inputs(args):
            await run_prompt(runtime, user_input, emit, skills=args.skills)
    return 0


def main() -> None:
    try:
        raise SystemExit(asyncio.run(amain()))
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        raise SystemExit(130)


if __name__ == "__main__":
    main()
