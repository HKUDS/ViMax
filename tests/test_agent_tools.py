import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from agent_runtime.models import ToolCall, TurnControl
from agent_runtime.session_index import SessionIndex
from agent_runtime.tool_executor import ToolExecutor
from agent_runtime.tools import build_builtin_registry


class ToolRegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_validation_default_write_json_and_logging(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            index.create()
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            record = await executor.execute(ToolCall(name="write_json", arguments={"path": "data/a.json", "data": {"x": 1}}), TurnControl())
            self.assertTrue(record.result.ok)
            self.assertEqual(json.loads((Path(tmp) / "data" / "a.json").read_text())["x"], 1)
            self.assertTrue((Path(tmp) / ".vimax" / "logs" / "tool_calls.jsonl").exists())

    async def test_unknown_and_missing_argument_return_tool_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            missing = await executor.execute(ToolCall(name="read_file", arguments={}), TurnControl())
            self.assertFalse(missing.result.ok)
            unknown = await executor.execute(ToolCall(name="does_not_exist", arguments={}), TurnControl())
            self.assertFalse(unknown.result.ok)


    async def test_run_shell_is_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            record = await executor.execute(ToolCall(name="run_shell", arguments={"command": "pwd"}), TurnControl())
            self.assertFalse(record.result.ok)
            self.assertEqual(record.result.metadata["error_type"], "disabled")


    async def test_bash_has_separate_opt_in_and_requires_a_selected_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = build_builtin_registry(tmp, SessionIndex(tmp))
            self.assertIn("bash", [t["function"]["name"] for t in registry.list_function_tools()])
            with patch.dict(os.environ, {"VIMAX_ENABLE_BASH": "", "VIMAX_ENABLE_RUN_SHELL": "1"}):
                self.assertEqual((await registry.execute("bash", {"command": "pwd"})).metadata["error_type"], "disabled")
            with patch.dict(os.environ, {"VIMAX_ENABLE_BASH": "1", "VIMAX_ENABLE_RUN_SHELL": ""}):
                self.assertEqual((await registry.execute("run_shell", {"command": "pwd"})).metadata["error_type"], "disabled")
                self.assertIn((await registry.execute("bash", {"command": "pwd"})).metadata["error_type"], {"no_session", "unavailable"})
                self.assertEqual((await registry.execute("bash", {"command": "printenv"})).metadata["error_type"], "command_rejected")

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash", path=os.defpath), "requires Bash")
    async def test_bash_uses_project_directory_real_bash_and_clean_environment(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"VIMAX_ENABLE_BASH": "1", "VIMAX_TEST_SECRET": "not-for-shell"}):
            index = SessionIndex(tmp)
            index.create(session_id="local-film")
            registry = build_builtin_registry(tmp, index)
            result = await registry.execute("bash", {"command": 'shots=(intro ending); [[ -n "$BASH_VERSION" && -z "$VIMAX_TEST_SECRET" ]] && printf "%s" "${shots[1]}" > notes.txt'})
            self.assertTrue(result.ok, result.content)
            self.assertEqual((index.working_dir("local-film") / "notes.txt").read_text(), "ending")
            failed = await registry.execute("bash", {"command": "printf '%02000d' 0 >&2; exit 7", "output_limit": 1000})
            self.assertFalse(failed.ok)
            self.assertEqual(failed.metadata, {"returncode": 7, "truncated": True})
            self.assertEqual(failed.content, "0" * 1000 + "\n...[truncated]")

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash", path=os.defpath), "requires Bash")
    async def test_bash_respects_timeout_and_turn_stop(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"VIMAX_ENABLE_BASH": "1"}):
            index = SessionIndex(tmp)
            index.create(session_id="local-film")
            registry = build_builtin_registry(tmp, index)
            timed = await asyncio.wait_for(registry.execute("bash", {"command": "sleep 15 & wait", "timeout_seconds": 1}), 4)
            self.assertEqual(timed.metadata["error_type"], "timeout")
            control = TurnControl()
            task = asyncio.create_task(ToolExecutor(registry, index).execute(
                ToolCall("bash", {"command": "printf ready > ready; sleep 15 & wait"}), control))
            async with asyncio.timeout(3):
                while not (index.working_dir("local-film") / "ready").exists():
                    await asyncio.sleep(.02)
            control.cancel("user stop")
            stopped = await asyncio.wait_for(task, 3)
            self.assertTrue(stopped.result.metadata["cancelled"])

    async def test_todo_read_returns_empty_items_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            record = await executor.execute(ToolCall(name="todo_read", arguments={}), TurnControl())
            self.assertTrue(record.result.ok)
            self.assertEqual(json.loads(record.result.content)["items"], [])

    async def test_todo_write_then_read_persists_items_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            index.create()
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            items = [{"content": "实现 TUI", "status": "in_progress"}, {"content": "补测试"}]
            written = await executor.execute(ToolCall(name="todo_write", arguments={"items": items}), TurnControl())
            self.assertTrue(written.result.ok)
            todo_path = Path(tmp) / ".vimax" / "todo.json"
            self.assertTrue(todo_path.exists())
            payload = json.loads(todo_path.read_text())
            self.assertEqual(payload["items"][0]["content"], "实现 TUI")
            self.assertEqual(payload["items"][1]["status"], "pending")

            read = await executor.execute(ToolCall(name="todo_read", arguments={}), TurnControl())
            self.assertTrue(read.result.ok)
            self.assertEqual(json.loads(read.result.content)["items"], payload["items"])
            logs = (Path(tmp) / ".vimax" / "logs" / "tool_calls.jsonl").read_text()
            self.assertIn('"tool": "todo_write"', logs)

    async def test_todo_write_rejects_invalid_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            not_list = await executor.execute(ToolCall(name="todo_write", arguments={"items": {"content": "x"}}), TurnControl())
            self.assertFalse(not_list.result.ok)
            missing_content = await executor.execute(ToolCall(name="todo_write", arguments={"items": [{"status": "pending"}]}), TurnControl())
            self.assertFalse(missing_content.result.ok)
            bad_status = await executor.execute(ToolCall(name="todo_write", arguments={"items": [{"content": "x", "status": "blocked"}]}), TurnControl())
            self.assertFalse(bad_status.result.ok)

    async def test_read_json_supports_virtual_session_json_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(session_id="20260630-125442-vimax", idea="surfing")
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            result = await executor.execute(
                ToolCall(name="read_json", arguments={"path": f"{record['working_dir']}/session.json"}),
                TurnControl(),
            )
            self.assertTrue(result.result.ok)
            payload = json.loads(result.result.content)
            self.assertEqual(payload["session"]["session_id"], "20260630-125442-vimax")
            self.assertEqual(payload["source"], ".vimax/sessions.json")
            self.assertTrue(result.result.metadata["virtual_path"])

    async def test_read_file_supports_virtual_session_log_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(session_id="20260630-125442-vimax", idea="surfing")
            index.append_turn_record(record["session_id"], {"turn_id": "turn-1", "status": "completed", "final_assistant_text": "done"})
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            result = await executor.execute(
                ToolCall(name="read_file", arguments={"path": ".vimax/logs/20260630-125442-vimax.log"}),
                TurnControl(),
            )
            self.assertTrue(result.result.ok)
            payload = json.loads(result.result.content)
            self.assertEqual(payload["session_id"], "20260630-125442-vimax")
            self.assertEqual(payload["source"], ".vimax/logs/*.jsonl")
            self.assertEqual(payload["records"][0]["turn_id"], "turn-1")
            self.assertTrue(result.result.metadata["virtual_path"])

    async def test_view_image_returns_transient_multimodal_content_without_logging_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(session_id="visual-session")
            image_path = index.working_dir(record["session_id"]) / "idea2video" / "reference.png"
            exif = Image.Exif()
            exif[271] = "Camera Corp"
            exif[272] = "Model One"
            exif[37386] = 50.0
            Image.new("RGB", (2400, 1200), (20, 40, 60)).save(image_path, exif=exif)
            registry = build_builtin_registry(tmp, index)
            executor = ToolExecutor(registry, index)
            result = await executor.execute(
                ToolCall(name="view_image", arguments={"path": "idea2video/reference.png"}),
                TurnControl(),
            )

            self.assertTrue(result.result.ok)
            self.assertEqual(result.result.metadata["original_width"], 2400)
            self.assertLessEqual(result.result.metadata["display_width"], 1568)
            self.assertEqual(result.result.metadata["camera_metadata"]["focal_length_mm"], 50.0)
            data_url = result.result.model_content[0]["image_url"]["url"]
            self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))
            self.assertNotIn("model_content", result.result.as_dict())
            self.assertNotIn("data:image", (index.logs_dir / "tool_calls.jsonl").read_text(encoding="utf-8"))

    async def test_view_image_accepts_active_workspace_prefixed_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(session_id="visual-session")
            image_path = index.working_dir(record["session_id"]) / "script2video" / "frame.jpg"
            Image.new("RGB", (800, 450), "blue").save(image_path)
            registry = build_builtin_registry(tmp, index)
            result = await registry.execute("view_image", {"path": f"{record['working_dir']}/script2video/frame.jpg"})
            self.assertTrue(result.ok)
            self.assertEqual(result.metadata["path"], "script2video/frame.jpg")

    async def test_view_image_rejects_paths_outside_active_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            active = index.create(session_id="active-session")
            other = index.create(session_id="other-session")
            other_image = index.working_dir(other["session_id"]) / "idea2video" / "other.png"
            Image.new("RGB", (16, 9), "red").save(other_image)
            index.set_active(active["session_id"])
            registry = build_builtin_registry(tmp, index)
            escaped = await registry.execute("view_image", {"path": "../../outside.png"})
            cross_session = await registry.execute("view_image", {"path": f"{other['working_dir']}/idea2video/other.png"})
            self.assertFalse(escaped.ok)
            self.assertFalse(cross_session.ok)
            self.assertEqual(escaped.metadata["error_type"], "invalid_input")
            self.assertEqual(cross_session.metadata["error_type"], "invalid_input")

    def test_concurrency_partition_groups_read_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = build_builtin_registry(tmp, SessionIndex(tmp))
            batches = registry.partition_calls([ToolCall("read_file", {"path": "x"}), ToolCall("glob_files", {"pattern": "*"}), ToolCall("write_json", {"path": "x", "data": {}})])
            self.assertEqual(len(batches), 2)
            self.assertEqual(len(batches[0]), 2)

    @unittest.skipUnless(os.name == "posix", "requires POSIX symlinks")
    async def test_glob_files_and_search_text_block_workspace_escapes_and_symlinks(self):
        with tempfile.TemporaryDirectory() as outer:
            ws = Path(outer) / "workspace"
            outside = Path(outer) / "outside"
            ws.mkdir()
            outside.mkdir()
            secret = outside / "secret.txt"
            secret.write_text("TOP_SECRET_MARKER", encoding="utf-8")
            (ws / "local.txt").write_text("LOCAL_MARKER", encoding="utf-8")
            (ws / "leak.txt").symlink_to(secret)
            (ws / "dir_link").symlink_to(outside, target_is_directory=True)
            (ws / "dangling.json").symlink_to(outside / "pwned.json")

            registry = build_builtin_registry(ws, SessionIndex(ws))

            # glob_files must reject absolute and parent-traversal patterns without leaking host paths.
            for bad in ("/etc/*", "../outside/*", "sub/../../outside/*", "C:/outside/*", r"..\outside\*"):
                res = await registry.execute("glob_files", {"pattern": bad})
                self.assertFalse(res.ok)
                self.assertNotIn("secret.txt", res.content)
            # In-workspace globbing must skip symlinks cleanly instead of crashing.
            ok_glob = await registry.execute("glob_files", {"pattern": "**/*.txt"})
            self.assertTrue(ok_glob.ok, ok_glob.content)
            self.assertIn("local.txt", ok_glob.content)
            self.assertNotIn("leak.txt", ok_glob.content)
            self.assertNotIn("secret.txt", ok_glob.content)

            # search_text must never read through file or directory symlinks.
            res_secret = await registry.execute("search_text", {"query": "TOP_SECRET_MARKER"})
            self.assertTrue(res_secret.ok)
            self.assertEqual(res_secret.content, "No matches")
            res_local = await registry.execute("search_text", {"query": "LOCAL_MARKER"})
            self.assertTrue(res_local.ok)
            self.assertIn("local.txt:1: LOCAL_MARKER", res_local.content)

            # write_json must refuse dangling symlinks pointing outside the workspace.
            res_write = await registry.execute("write_json", {"path": "dangling.json", "data": {"pwn": True}})
            self.assertFalse(res_write.ok)
            self.assertFalse((outside / "pwned.json").exists())

            # list_files on a regular file returns a clean error.
            res_list = await registry.execute("list_files", {"path": "local.txt"})
            self.assertFalse(res_list.ok)
            self.assertIn("not a directory", res_list.content)

    @unittest.skipUnless(os.name == "posix", "requires POSIX symlinks")
    async def test_glob_matches_root_and_nested_paths_without_following_links(self):
        with tempfile.TemporaryDirectory(prefix="workspace[1]") as tmp:
            root = Path(tmp)
            (root / "shots").mkdir()
            (root / "story.txt").touch()
            (root / "shots/01.txt").touch()
            (root / "alias").symlink_to(root / "shots", target_is_directory=True)
            registry = build_builtin_registry(root, SessionIndex(root))
            files = await registry.execute("glob_files", {"pattern": "**/*.txt"})
            self.assertCountEqual(files.content.splitlines(), ["story.txt", "shots/01.txt"])
            linked = await registry.execute("glob_files", {"pattern": "alias/*.txt"})
            self.assertEqual(linked.content, "No matches")
            direct = await registry.execute("glob_files", {"pattern": "shots/0?.txt"})
            self.assertEqual(direct.content, "shots/01.txt")

    async def test_search_stops_traversal_after_first_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            registry = build_builtin_registry(root, SessionIndex(root))
            (root / "scene.txt").write_text("sunset\nsunset", encoding="utf-8")

            def walk(*args, **kwargs):
                yield root, [], ["scene.txt"]
                self.fail("walked past the search limit")

            with patch.object(Path, "walk", walk):
                result = await registry.execute("search_text", {"query": "sunset", "max_results": 1})
            self.assertTrue(result.ok, result.content)
            self.assertEqual(result.content, "scene.txt:1: sunset")

    @unittest.skipUnless(os.name == "posix", "requires POSIX shell process groups")
    async def test_run_shell_isolates_env_and_reaps_background_children_on_timeout_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ,
            {"VIMAX_ENABLE_RUN_SHELL": "1", "VIMAX_LLM_API_KEY": "sk-secret-do-not-leak"},
        ):
            index = SessionIndex(tmp)
            registry = build_builtin_registry(tmp, index)
            clean = await registry.execute("run_shell", {"command": '[ -z "$VIMAX_LLM_API_KEY" ] && printf ok'})
            self.assertTrue(clean.ok, clean.content)
            self.assertEqual(clean.content, "ok")

            long_output = await registry.execute("run_shell", {"command": "printf '%20000s' x", "output_limit": 1000})
            self.assertTrue(long_output.ok)
            self.assertTrue(long_output.metadata["truncated"])
            self.assertEqual(long_output.content, " " * 1000 + "\n...[truncated]")

            timed = await asyncio.wait_for(
                registry.execute("run_shell", {"command": "sleep 15 & wait", "timeout_seconds": 1}),
                4,
            )
            self.assertFalse(timed.ok)
            self.assertEqual(timed.metadata["error_type"], "timeout")

            control = TurnControl()
            task = asyncio.create_task(
                ToolExecutor(registry, index).execute(
                    ToolCall("run_shell", {"command": "printf ready > ready; sleep 15 & wait"}),
                    control,
                )
            )
            async with asyncio.timeout(3):
                while not (Path(tmp) / "ready").exists():
                    await asyncio.sleep(0.02)
            control.cancel("user stop")
            stopped = await asyncio.wait_for(task, 3)
            self.assertTrue(stopped.result.metadata["cancelled"])
