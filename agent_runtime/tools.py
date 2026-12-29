from __future__ import annotations

import asyncio
import glob
import inspect
import json
import os
import shutil
import signal
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from threading import Event
from typing import Any, Awaitable, Callable

from .image_tools import ViewImageHandler
from .models import ToolCall, ToolResult

ToolHandler = Callable[..., Awaitable[ToolResult] | ToolResult]
ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass(slots=True)
class ToolArgumentSchema:
    type: type | tuple[type, ...]
    required: bool = False
    default: Any = None


@dataclass(slots=True)
class ToolSpec:
    name: str
    description: str
    handler: ToolHandler
    aliases: tuple[str, ...] = ()
    permission_mode: str = "workspace-write"
    schema: dict[str, ToolArgumentSchema] | None = None
    json_schema: dict[str, Any] | None = None
    concurrency_safe: bool = False


@dataclass(slots=True)
class ToolRuntimeContext:
    requested_name: str
    canonical_name: str
    turn_id: str = ""
    cancel_event: Event | None = None
    progress_callback: ProgressCallback | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def emit_progress(self, message: str, *, stage: str = "running", metadata: dict[str, Any] | None = None) -> None:
        if self.progress_callback is None:
            return
        payload: dict[str, Any] = {
            "type": "tool_progress",
            "tool": {"requested_name": self.requested_name, "name": self.canonical_name},
            "progress": {"stage": stage, "message": message, "metadata": metadata or {}},
        }
        if self.turn_id:
            payload["turn_id"] = self.turn_id
        self.progress_callback(payload)

    def emit_terminal(self, line: str, *, stream: str = "stdout") -> None:
        if self.progress_callback is None:
            return
        if not line:
            return
        payload: dict[str, Any] = {"type": "terminal", "stream": stream, "line": line}
        if self.turn_id:
            payload["turn_id"] = self.turn_id
        self.progress_callback(payload)

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set() if self.cancel_event is not None else False

    def raise_if_cancelled(self, default_reason: str = "Tool execution cancelled") -> None:
        if self.is_cancelled():
            raise RuntimeError(str(self.metadata.get("cancel_reason") or default_reason))


class ToolRegistry:
    def __init__(self, specs: list[ToolSpec] | None = None) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._aliases: dict[str, str] = {}
        for spec in specs or []:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        self._specs[spec.name] = spec
        for alias in spec.aliases:
            self._aliases[alias] = spec.name

    def extended(self, specs: list[ToolSpec]) -> ToolRegistry:
        return ToolRegistry([*self._specs.values(), *specs])

    def list_tools(self) -> list[dict[str, str]]:
        return sorted([{"name": spec.name, "description": spec.description, "permission_mode": spec.permission_mode} for spec in self._specs.values()], key=lambda item: item["name"])

    def list_function_tools(self) -> list[dict[str, Any]]:
        tools = []
        for spec in sorted(self._specs.values(), key=lambda item: item.name):
            parameters = spec.json_schema or _argument_schema_to_json_schema(spec.schema or {})
            tools.append({"type": "function", "function": {"name": spec.name, "description": spec.description, "parameters": parameters}})
        return tools

    def get_spec(self, name: str) -> ToolSpec | None:
        return self._specs.get(self.resolve_name(name))

    def resolve_name(self, name: Any) -> str:
        if not isinstance(name, str):
            return ""
        normalized = name.strip()
        return self._aliases.get(normalized, normalized)

    def validate_arguments(self, name: Any, arguments: Any) -> tuple[dict[str, Any] | None, str | None]:
        spec = self.get_spec(name)
        if spec is None:
            return None, f"Unknown tool: {name}"
        if not isinstance(arguments, dict):
            return None, f"Arguments for {spec.name} must be a JSON object"
        schema = spec.schema or {}
        normalized = dict(arguments)
        for field_name, field_spec in schema.items():
            if field_name not in normalized:
                if field_spec.required and field_spec.default is None:
                    return None, f"Missing required argument '{field_name}' for {spec.name}"
                if field_spec.default is not None:
                    normalized[field_name] = field_spec.default
                continue
            value = normalized[field_name]
            expected = field_spec.type
            if expected is bool and isinstance(value, str) and value.lower() in {"true", "false"}:
                normalized[field_name] = value.lower() == "true"
                continue
            if expected is int and isinstance(value, str):
                try:
                    normalized[field_name] = int(value)
                    continue
                except ValueError:
                    return None, f"Argument '{field_name}' for {spec.name} must be an integer"
            if expected is int and isinstance(normalized[field_name], bool):
                return None, f"Argument '{field_name}' for {spec.name} must be int"
            if not isinstance(normalized[field_name], expected):
                expected_name = ", ".join(t.__name__ for t in expected) if isinstance(expected, tuple) else expected.__name__
                return None, f"Argument '{field_name}' for {spec.name} must be {expected_name}"
        return normalized, None

    def is_concurrency_safe(self, name: str) -> bool:
        spec = self.get_spec(name)
        return bool(spec and spec.concurrency_safe)

    def partition_calls(self, calls: list[ToolCall]) -> list[list[ToolCall]]:
        batches: list[list[ToolCall]] = []
        for call in calls:
            if self.is_concurrency_safe(call.name) and batches and all(self.is_concurrency_safe(item.name) for item in batches[-1]):
                batches[-1].append(call)
            else:
                batches.append([call])
        return batches

    async def execute(self, name: str, arguments: dict[str, Any], runtime: ToolRuntimeContext | None = None) -> ToolResult:
        canonical = self.resolve_name(name)
        spec = self._specs.get(canonical)
        if spec is None:
            return ToolResult(name=name, ok=False, content=f"Unknown tool: {name}", metadata={"error_type": "unknown_tool"})
        handler = spec.handler
        try:
            params = inspect.signature(handler).parameters
            result = handler(arguments, runtime) if runtime is not None and len(params) >= 2 else handler(arguments)
            if inspect.isawaitable(result):
                return await result
            return result
        except Exception as exc:
            return ToolResult(name=canonical, ok=False, content=str(exc), metadata={"error_type": "exception"})


def _argument_schema_to_json_schema(schema: dict[str, ToolArgumentSchema]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    for field_name, field_spec in schema.items():
        field_schema = _type_to_json_schema(field_spec.type)
        if field_spec.default is not None:
            field_schema["default"] = field_spec.default
        properties[field_name] = field_schema
        if field_spec.required and field_spec.default is None:
            required.append(field_name)
    payload: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        payload["required"] = required
    return payload


def _type_to_json_schema(tp: type | tuple[type, ...]) -> dict[str, Any]:
    if isinstance(tp, tuple):
        return {"anyOf": [_type_to_json_schema(item) for item in tp]}
    return {str: {"type": "string"}, int: {"type": "integer"}, bool: {"type": "boolean"}, dict: {"type": "object", "additionalProperties": True}, list: {"type": "array", "items": {}}}.get(tp, {"type": "string"})


def _glob_paths(directory: Path, parts: tuple[str, ...]) -> Iterator[Path]:
    # Match one component at a time so a linked directory is never traversed.
    part, rest = parts[0], parts[1:]
    if part == "**" and rest:
        yield from _glob_paths(directory, rest)
    for name in glob.iglob(part, root_dir=directory):
        child = directory / name
        if child.is_symlink() or child.is_junction():
            continue
        if not rest:
            yield child
        if (part == "**" or rest) and child.is_dir():
            yield from _glob_paths(child, parts if part == "**" else rest)


def _search_files(base: Path) -> Iterator[Path]:
    if not base.is_dir():
        yield base
        return
    for directory, dirs, files in base.walk(follow_symlinks=False):
        dirs[:] = sorted(name for name in dirs if not (directory / name).is_junction())
        for name in sorted(files):
            candidate = directory / name
            if not candidate.is_symlink():
                yield candidate


def build_builtin_registry(workspace_root: str | Path, session_index: Any, adapter_specs: list[ToolSpec] | None = None) -> ToolRegistry:
    root = Path(workspace_root).resolve()
    view_image = ViewImageHandler(root, session_index)

    def safe_path(raw: Any) -> Path:
        path = (root / str(raw)).resolve()
        if root not in path.parents and path != root:
            raise ValueError(f"Path escapes workspace: {raw}")
        return path

    def _legacy_virtual_read(raw_path: Any, *, as_json: bool) -> ToolResult | None:
        """Compatibility for paths older prompts/models may hallucinate.

        The authoritative session state is .vimax/sessions.json and logs are
        .vimax/logs/*.jsonl, but some model turns ask for per-session files like
        .working_dir/<session>/session.json or .vimax/logs/<session>.log.
        """
        path = safe_path(raw_path)
        try:
            rel = path.relative_to(root)
        except ValueError:
            return None
        parts = rel.parts
        if len(parts) == 3 and parts[0] == ".working_dir" and parts[2] == "session.json":
            session_id = parts[1]
            record = session_index.get(session_id)
            if record is None:
                return None
            payload = {
                "session": record,
                "artifact_checklist": session_index.artifact_checklist(session_id),
                "source": ".vimax/sessions.json",
                "virtual_path": rel.as_posix(),
            }
            content = json.dumps(payload, ensure_ascii=False, indent=2)
            return ToolResult("read_json" if as_json else "read_file", True, content, {"virtual_path": True, "source": ".vimax/sessions.json"})
        if len(parts) == 3 and parts[0] == ".vimax" and parts[1] == "logs" and parts[2].endswith(".log"):
            session_id = parts[2][:-4]
            rows: list[dict[str, Any]] = []
            for log_name in ("loop_history", "tool_calls", "revisions"):
                log_path = session_index.logs_dir / f"{log_name}.jsonl"
                if not log_path.exists():
                    continue
                for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if session_id not in line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        item = {"raw": line}
                    item["_log"] = log_name
                    rows.append(item)
            payload = {
                "session_id": session_id,
                "source": ".vimax/logs/*.jsonl",
                "virtual_path": rel.as_posix(),
                "records": rows,
            }
            content = json.dumps(payload, ensure_ascii=False, indent=2)
            return ToolResult("read_json" if as_json else "read_file", True, content, {"virtual_path": True, "source": ".vimax/logs/*.jsonl", "record_count": len(rows)})
        return None

    def read_file(args: dict[str, Any]) -> ToolResult:
        path = safe_path(args["path"])
        if not path.exists():
            virtual = _legacy_virtual_read(args["path"], as_json=False)
            if virtual is not None:
                return virtual
            return ToolResult("read_file", False, f"File not found: {path}")
        return ToolResult("read_file", True, path.read_text(encoding="utf-8"))

    def read_json(args: dict[str, Any]) -> ToolResult:
        path = safe_path(args["path"])
        if not path.exists():
            virtual = _legacy_virtual_read(args["path"], as_json=True)
            if virtual is not None:
                return virtual
            return ToolResult("read_json", False, f"File not found: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return ToolResult("read_json", False, f"Invalid JSON: {exc}", {"error_type": "invalid_json"})
        return ToolResult("read_json", True, json.dumps(payload, ensure_ascii=False, indent=2))

    def write_json(args: dict[str, Any]) -> ToolResult:
        path = safe_path(args["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(args["data"], ensure_ascii=False, indent=2), encoding="utf-8")
        return ToolResult("write_json", True, f"Wrote JSON {path.relative_to(root)}")

    def list_files(args: dict[str, Any]) -> ToolResult:
        path = safe_path(args.get("path", "."))
        if not path.exists():
            return ToolResult("list_files", False, f"Path not found: {path}")
        if not path.is_dir():
            return ToolResult("list_files", False, f"Path is not a directory: {args.get('path', '.')}")
        rows = [str(item.relative_to(root)) for item in sorted(path.iterdir())]
        return ToolResult("list_files", True, "\n".join(rows) or "No entries")

    def glob_files(args: dict[str, Any]) -> ToolResult:
        pattern = str(args["pattern"]).strip()
        parts = Path(pattern).parts
        if (not parts or "\x00" in pattern or ".." in PureWindowsPath(pattern).parts
                or any(PureWindowsPath(part).anchor for part in parts)):
            return ToolResult("glob_files", False, f"Pattern escapes workspace: {pattern}")
        matches: list[str] = []
        for candidate in _glob_paths(root, parts):
            try:
                rel = candidate.resolve(strict=True).relative_to(root)
            except (OSError, RuntimeError, ValueError):
                continue
            matches.append(str(rel))
            if len(matches) >= 200:
                break
        return ToolResult("glob_files", True, "\n".join(matches) or "No matches")

    max_search_file_bytes = 4 * 1024 * 1024

    def search_text(args: dict[str, Any]) -> ToolResult:
        needle = str(args["query"])
        base = safe_path(args.get("path", "."))
        if not base.exists():
            return ToolResult("search_text", False, f"Path not found: {args.get('path', '.')}")
        max_results = min(max(int(args.get("max_results", 100)), 1), 500)
        rows: list[str] = []

        for path in _search_files(base):
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or not resolved.is_file():
                    continue
                if resolved.stat().st_size > max_search_file_bytes:
                    continue
                with resolved.open("rb") as stream:
                    data = stream.read(max_search_file_bytes + 1)
                if len(data) > max_search_file_bytes:
                    continue
                text = data.decode("utf-8")
            except (OSError, RuntimeError, UnicodeDecodeError):
                continue
            rel = resolved.relative_to(root)
            for idx, line in enumerate(text.splitlines(), start=1):
                if needle in line:
                    rows.append(f"{rel}:{idx}: {line}")
                    if len(rows) >= max_results:
                        return ToolResult("search_text", True, "\n".join(rows))
        return ToolResult("search_text", True, "\n".join(rows) or "No matches")

    def memory_read(args: dict[str, Any]) -> ToolResult:
        return ToolResult("memory_read", True, session_index.memory_text())

    def memory_write(args: dict[str, Any]) -> ToolResult:
        session_index.write_memory(str(args["content"]))
        return ToolResult("memory_write", True, "Updated .vimax/memory.md")

    def todo_path() -> Path:
        return root / ".vimax" / "todo.json"

    def todo_read(args: dict[str, Any]) -> ToolResult:
        path = todo_path()
        if not path.exists():
            return ToolResult("todo_read", True, json.dumps({"items": []}, ensure_ascii=False, indent=2), {"items": []})
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return ToolResult("todo_read", False, f"Invalid todo JSON: {exc}", {"error_type": "invalid_json"})
        items = payload.get("items")
        if not isinstance(items, list):
            return ToolResult("todo_read", False, "Invalid todo JSON: expected an items array", {"error_type": "invalid_todo"})
        return ToolResult("todo_read", True, json.dumps({"items": items}, ensure_ascii=False, indent=2), {"items": items})

    def todo_write(args: dict[str, Any]) -> ToolResult:
        items = args.get("items")
        if not isinstance(items, list):
            return ToolResult("todo_write", False, "items must be an array", {"error_type": "invalid_arguments"})
        normalized: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                return ToolResult("todo_write", False, f"items[{index}] must be an object", {"error_type": "invalid_arguments", "index": index})
            content = str(item.get("content", "")).strip()
            if not content:
                return ToolResult("todo_write", False, f"items[{index}].content is required", {"error_type": "invalid_arguments", "index": index})
            status = str(item.get("status", "pending")).strip() or "pending"
            if status not in {"pending", "in_progress", "completed"}:
                return ToolResult("todo_write", False, f"items[{index}].status must be pending, in_progress, or completed", {"error_type": "invalid_arguments", "index": index})
            normalized.append({"content": content, "status": status})
        path = todo_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"items": normalized}, ensure_ascii=False, indent=2), encoding="utf-8")
        return ToolResult("todo_write", True, f"Updated .vimax/todo.json with {len(normalized)} item(s)", {"items": normalized, "item_count": len(normalized)})

    async def sleep_tool(args: dict[str, Any], runtime: ToolRuntimeContext | None = None) -> ToolResult:
        seconds = float(args.get("seconds", 0))
        if seconds < 0 or seconds > 300:
            return ToolResult("sleep", False, "seconds must be between 0 and 300")
        if runtime:
            runtime.emit_progress(f"Sleeping for {seconds:g}s", stage="running")
        await asyncio.sleep(seconds)
        return ToolResult("sleep", True, f"Slept for {seconds:g}s")

    def shell_policy(name: str, command: str) -> ToolResult | None:
        flag = "VIMAX_ENABLE_BASH" if name == "bash" else "VIMAX_ENABLE_RUN_SHELL"
        if os.environ.get(flag) != "1":
            return ToolResult(name, False, f"{name} is disabled by default. Set {flag}=1 to enable it.", {"error_type": "disabled"})
        denied_tokens = ["rm ", "rm -", "sudo", "chmod", "chown", "mkfs", "dd ", ":(){", "curl ", "wget ", "ssh ", "printenv", "env", "export"]
        if any(token in command.lower() for token in denied_tokens):
            return ToolResult(name, False, f"Command rejected by {name} policy.", {"error_type": "command_rejected"})
        return None

    def clean_shell_env(cwd: Path) -> dict[str, str]:
        if os.name == "posix":
            return {"PATH": os.defpath, "HOME": str(cwd), "LANG": "C.UTF-8"}
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        env["HOME"] = str(cwd)
        env["USERPROFILE"] = str(cwd)
        return env

    async def run_bounded_subprocess(
        tool_name: str,
        proc: asyncio.subprocess.Process,
        *,
        timeout: int,
        limit: int,
        runtime: ToolRuntimeContext | None,
        cancel_message: str,
        include_timeout_metadata: bool = False,
    ) -> ToolResult:
        output = bytearray()
        truncated = False

        async def collect() -> None:
            nonlocal truncated
            assert proc.stdout is not None
            while chunk := await proc.stdout.read(8192):
                room = limit - len(output)
                if room > 0:
                    output.extend(chunk[:room])
                if len(chunk) > room:
                    truncated = True
            await proc.wait()

        reader = asyncio.create_task(collect())
        try:
            async with asyncio.timeout(timeout):
                while not reader.done():
                    if runtime and runtime.is_cancelled():
                        return ToolResult(tool_name, False, cancel_message, {"cancelled": True})
                    await asyncio.wait({reader}, timeout=0.1 if runtime and runtime.cancel_event else None)
                await reader
        except TimeoutError:
            metadata: dict[str, Any] = {"error_type": "timeout"}
            if include_timeout_metadata:
                metadata["timeout_seconds"] = timeout
            return ToolResult(tool_name, False, f"Command timed out after {timeout}s", metadata)
        finally:
            # Pipelines and background jobs share this group. Do not leave them running after a turn.
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            if not reader.done():
                # A detached process could outlive the process group and hold its output pipe open.
                try:
                    await asyncio.wait_for(reader, timeout=1)
                except TimeoutError:
                    pass
        content = output.decode(errors="replace") + ("\n...[truncated]" if truncated else "")
        return ToolResult(tool_name, proc.returncode == 0, content, {"returncode": proc.returncode, "truncated": truncated})

    async def run_shell(args: dict[str, Any], runtime: ToolRuntimeContext | None = None) -> ToolResult:
        command = str(args["command"]).strip()
        if (error := shell_policy("run_shell", command)) is not None:
            return error
        timeout_seconds = min(max(int(args.get("timeout_seconds", 30)), 1), 120)
        output_limit = min(max(int(args.get("output_limit", 20000)), 1000), 50000)
        if runtime:
            runtime.emit_progress("Starting shell command", stage="starting", metadata={"command": command, "timeout_seconds": timeout_seconds})
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=root,
            env=clean_shell_env(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=(os.name == "posix"),
        )
        return await run_bounded_subprocess(
            "run_shell",
            proc,
            timeout=timeout_seconds,
            limit=output_limit,
            runtime=runtime,
            cancel_message="Shell command stopped.",
            include_timeout_metadata=True,
        )

    async def bash(args: dict[str, Any], runtime: ToolRuntimeContext | None = None) -> ToolResult:
        command = str(args["command"]).strip()
        if (error := shell_policy("bash", command)) is not None:
            return error
        binary = shutil.which("bash", path=os.defpath) if os.name == "posix" else None
        if not binary:
            return ToolResult("bash", False, "Bash requires a POSIX host with Bash installed (or WSL).", {"error_type": "unavailable"})
        session = session_index.active()
        if not session:
            return ToolResult("bash", False, "Select a project before running Bash.", {"error_type": "no_session"})
        cwd = session_index.working_dir(session["session_id"])
        timeout = min(max(int(args.get("timeout_seconds", 30)), 1), 120)
        limit = min(max(int(args.get("output_limit", 20000)), 1000), 50000)
        proc = await asyncio.create_subprocess_exec(
            binary, "--noprofile", "--norc", "-c", command, cwd=cwd,
            env=clean_shell_env(cwd),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        )
        return await run_bounded_subprocess(
            "bash",
            proc,
            timeout=timeout,
            limit=limit,
            runtime=runtime,
            cancel_message="Bash command stopped.",
        )

    shell_schema = {"command": ToolArgumentSchema(str, True), "timeout_seconds": ToolArgumentSchema(int, False, 30), "output_limit": ToolArgumentSchema(int, False, 20000)}
    specs = [
        ToolSpec("read_file", "Read a UTF-8 text file inside the workspace. Also resolves virtual legacy session paths like .vimax/logs/<session>.log.", read_file, schema={"path": ToolArgumentSchema(str, True)}, concurrency_safe=True),
        ToolSpec("read_json", "Read and parse a JSON file inside the workspace. Also resolves virtual legacy session paths like .working_dir/<session>/session.json.", read_json, schema={"path": ToolArgumentSchema(str, True)}, concurrency_safe=True),
        ToolSpec("write_json", "Write formatted JSON inside the workspace.", write_json, schema={"path": ToolArgumentSchema(str, True), "data": ToolArgumentSchema((dict, list), True)}),
        ToolSpec("list_files", "List direct children of a workspace path.", list_files, schema={"path": ToolArgumentSchema(str, False, ".")}, concurrency_safe=True),
        ToolSpec("glob_files", "Find workspace files with a glob pattern.", glob_files, schema={"pattern": ToolArgumentSchema(str, True)}, concurrency_safe=True),
        ToolSpec("search_text", "Search text in workspace files.", search_text, schema={"query": ToolArgumentSchema(str, True), "path": ToolArgumentSchema(str, False, "."), "max_results": ToolArgumentSchema(int, False, 100)}, concurrency_safe=True),
        ToolSpec("view_image", "Load a PNG, JPEG, WebP, or GIF from the active session and present its pixels to the multimodal model. Accepts a session-relative path or a path prefixed by the active .working_dir session.", view_image, permission_mode="read-only", schema={"path": ToolArgumentSchema(str, True)}, concurrency_safe=True),
        ToolSpec("memory_read", "Read .vimax/memory.md user preferences.", memory_read, schema={}, concurrency_safe=True),
        ToolSpec("memory_write", "Replace .vimax/memory.md with user preference notes only.", memory_write, schema={"content": ToolArgumentSchema(str, True)}),
        ToolSpec("todo_read", "Read short-term todo items from .vimax/todo.json. This is not a task or team system.", todo_read, schema={}, concurrency_safe=True),
        ToolSpec("todo_write", "Replace short-term todo items in .vimax/todo.json. Items require content and may use pending, in_progress, or completed status.", todo_write, schema={"items": ToolArgumentSchema(list, True)}),
        ToolSpec("sleep", "Wait for a bounded number of seconds.", sleep_tool, schema={"seconds": ToolArgumentSchema(int, False, 0)}, concurrency_safe=True),
        ToolSpec("run_shell", "Run a command in the workspace using the system shell. Disabled unless VIMAX_ENABLE_RUN_SHELL=1; enforces timeout and truncates output.", run_shell, schema=shell_schema),
        ToolSpec("bash", "Run a non-interactive Bash command in the active project directory, e.g. to inspect media or prepare local files. Requires VIMAX_ENABLE_BASH=1. Returns combined stdout/stderr and exit status.", bash, schema=shell_schema),
    ]
    for spec in adapter_specs or []:
        specs.append(spec)
    return ToolRegistry(specs)
