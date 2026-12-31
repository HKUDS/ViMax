import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from interfaces import Camera, CharacterInScene, ShotBriefDescription, ShotDescription
from agent_runtime.session_index import SessionIndex
from agent_runtime.vimax_adapters import ViMaxAdapters
from agent_runtime.tools import ToolRuntimeContext
from pipelines.idea2video_pipeline import Idea2VideoPipeline
from pipelines.script2video_pipeline import Script2VideoPipeline


class FakeIdeaPipeline:
    def __init__(self, chat_model, image_generator, video_generator, working_dir, num_image_candidates=2, aspect_ratio="16:9"):
        self.num_image_candidates = num_image_candidates
        self.working_dir = Path(working_dir)
        self.working_dir.mkdir(parents=True, exist_ok=True)

    async def develop_story(self, idea, user_requirement, quiet=False):
        path = self.working_dir / "story.txt"
        path.write_text("story", encoding="utf-8")
        return "story"

    async def extract_characters(self, story, quiet=False):
        chars = [CharacterInScene(idx=0, identifier_in_scene="Cat", is_visible=True, static_features="black cat", dynamic_features="helmet")]
        (self.working_dir / "characters.json").write_text(json.dumps([c.model_dump() for c in chars]), encoding="utf-8")
        return chars

    async def write_script_based_on_story(self, story, user_requirement, quiet=False):
        script = [{"scene": "cat jumps"}]
        (self.working_dir / "script.json").write_text(json.dumps(script), encoding="utf-8")
        return script




class HangingIdeaPipeline(FakeIdeaPipeline):
    async def develop_story(self, idea, user_requirement, quiet=False):
        await asyncio.sleep(10)
        return "story"



class FakeRevisionModel:
    async def ainvoke(self, prompt):
        return SimpleNamespace(content='[{"idx": 0, "description": "more oppressive"}]')


class FailRenderIdeaPipeline(FakeIdeaPipeline):
    async def __call__(self, idea, user_requirement, style, quiet=False, progress=None):
        raise RuntimeError("render failed")


class FailRender403IdeaPipeline(FakeIdeaPipeline):
    async def __call__(self, idea, user_requirement, style, quiet=False, progress=None):
        raise RuntimeError("OpenRouter video create failed with HTTP 403: {'error': {'message': 'Key limit exceeded (total limit). Manage it using token sk-short', 'code': 403}}")


class NoisyRenderIdeaPipeline(FakeIdeaPipeline):
    async def __call__(self, idea, user_requirement, style, quiet=False, progress=None):
        print("NOISE_FROM_RENDER_PIPELINE")
        final = self.working_dir / "final_video.mp4"
        final.write_text("video", encoding="utf-8")
        return str(final)


class FakeScriptPipeline:
    def __init__(self, chat_model, image_generator, video_generator, working_dir, num_image_candidates=2, aspect_ratio="16:9"):
        self.num_image_candidates = num_image_candidates
        self.working_dir = Path(working_dir)
        self.working_dir.mkdir(parents=True, exist_ok=True)

    async def plan_text_artifacts(self, script, user_requirement, style, characters=None, progress=None, quiet=False):
        if progress:
            progress("design_storyboard", "Designing storyboard", {})
            progress("decompose_shots", "Decomposing shot visual descriptions", {"shot_count": 1})
            progress("construct_camera_tree", "Constructing camera tree", {"shot_count": 1})
        (self.working_dir / "storyboard.json").write_text("[]", encoding="utf-8")
        (self.working_dir / "camera_tree.json").write_text("[]", encoding="utf-8")
        shot_dir = self.working_dir / "shots" / "0"
        shot_dir.mkdir(parents=True, exist_ok=True)
        (shot_dir / "shot_description.json").write_text("{}", encoding="utf-8")
        if characters:
            (self.working_dir / "characters.json").write_text(json.dumps([c.model_dump() for c in characters]), encoding="utf-8")
        return {}




class FailingScriptPipeline(FakeScriptPipeline):
    async def plan_text_artifacts(self, script, user_requirement, style, characters=None, progress=None, quiet=False):
        if progress:
            progress("design_storyboard", "Designing storyboard", {})
        raise RuntimeError("storyboard failed")


class FakeInitChatModel:
    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return object()


class Script2VideoPlanningProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_plan_text_artifacts_emits_progress_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(chat_model=object(), image_generator=object(), video_generator=object(), working_dir=tmp)
            chars = [CharacterInScene(idx=0, identifier_in_scene="Cat", is_visible=True, static_features="black cat", dynamic_features="helmet")]
            storyboard = [ShotBriefDescription(idx=0, is_last=True, cam_idx=0, visual_desc="cat jumps", audio_desc="wind")]
            shot = ShotDescription(idx=0, is_last=True, cam_idx=0, visual_desc="cat jumps", variation_type="small", variation_reason="simple motion", ff_desc="cat starts", ff_vis_char_idxs=[0], lf_desc="cat lands", lf_vis_char_idxs=[0], motion_desc="cat jumps", audio_desc="wind")
            camera = [Camera(idx=0, active_shot_idxs=[0])]

            async def design_storyboard(script, characters, user_requirement, quiet=False):
                return storyboard

            async def decompose_visual_descriptions(shot_brief_descriptions, characters, quiet=False):
                return [shot]

            async def construct_camera_tree(shot_descriptions, quiet=False):
                return camera

            pipeline.design_storyboard = design_storyboard
            pipeline.decompose_visual_descriptions = decompose_visual_descriptions
            pipeline.construct_camera_tree = construct_camera_tree
            events = []
            await pipeline.plan_text_artifacts("script", "req", "style", characters=chars, progress=lambda stage, message, metadata=None: events.append(stage))
            self.assertEqual(events, ["extract_characters", "design_storyboard", "decompose_shots", "construct_camera_tree"])


    async def test_idea_pipeline_quiet_suppresses_text_planning_prints(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Idea2VideoPipeline(chat_model=object(), image_generator=object(), video_generator=object(), working_dir=tmp)

            async def develop_story(idea, user_requirement):
                return "story"

            pipeline.screenwriter = SimpleNamespace(develop_story=develop_story)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                result = await pipeline.develop_story("idea", "req", quiet=True)
            self.assertEqual(result, "story")
            self.assertEqual(stdout.getvalue(), "")


class ViMaxAdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_build_chat_model_uses_bounded_init_chat_model_kwargs(self):
        fake = FakeInitChatModel()
        with patch.dict("os.environ", {
            "VIMAX_LLM_API_KEY": "test-key",
            "VIMAX_LLM_MODEL": "test-model",
            "VIMAX_LLM_BASE_URL": "https://example.invalid/v1",
            "VIMAX_LLM_REQUEST_TIMEOUT_SECONDS": "12",
            "VIMAX_NARRATIVE_MAX_TOKENS": "1234",
        }), patch("agent_runtime.vimax_adapters.init_chat_model", fake):
            from agent_runtime.vimax_adapters import _build_chat_model

            _build_chat_model()

        self.assertEqual(fake.calls[0]["model"], "test-model")
        self.assertEqual(fake.calls[0]["base_url"], "https://example.invalid/v1")
        self.assertEqual(fake.calls[0]["timeout"], 12.0)
        self.assertEqual(fake.calls[0]["max_retries"], 0)
        self.assertEqual(fake.calls[0]["max_completion_tokens"], 1234)


    async def test_narrative_planning_uses_text_only_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat", "user_requirement": "short", "style": "anime"})
            self.assertTrue(result.ok)
            payload = json.loads(result.content)
            self.assertTrue(payload["ready_for_render"])
            root = Path(tmp) / payload["working_dir"]
            self.assertTrue((root / "idea2video" / "scene_0" / "storyboard.json").exists())
            self.assertTrue((root / "idea2video" / "scene_0" / "camera_tree.json").exists())
            self.assertTrue((root / "idea2video" / "scene_0" / "shots" / "0" / "shot_description.json").exists())
            self.assertFalse((root / "script2video" / "storyboard.json").exists())
            self.assertFalse((root / "script2video" / "final_video.mp4").exists())


    async def test_script_mode_persists_source_script_for_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            script = "A red ball rolls across a white table."
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"script": script, "user_requirement": "one shot"})
            self.assertTrue(result.ok)
            payload = json.loads(result.content)
            root = Path(tmp) / payload["working_dir"]
            self.assertEqual((root / "script2video" / "script.txt").read_text(encoding="utf-8"), script)
            self.assertEqual(index.artifact_checklist(payload["session_id"])["script2video/script.txt"], True)
            from agent_runtime.vimax_adapters import _load_script_text
            self.assertEqual(_load_script_text(root), script)


    async def test_narrative_planning_forwards_pipeline_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            events = []
            runtime = ToolRuntimeContext("vimax_narrative_planning", "vimax_narrative_planning", turn_id="turn-test", progress_callback=events.append)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat"}, runtime)
            self.assertTrue(result.ok)
            stages = [event["progress"]["stage"] for event in events if event.get("type") == "tool_progress"]
            self.assertIn("initializing_llm", stages)
            self.assertIn("develop_story", stages)
            self.assertIn("design_storyboard", stages)
            self.assertIn("decompose_shots", stages)
            self.assertIn("construct_camera_tree", stages)


    async def test_plan_scene_failure_marks_session_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FailingScriptPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat"})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "recoverable_planning_step_failed")
            self.assertTrue(result.metadata["retryable"])
            session = index.active()
            self.assertEqual(session["stage"], "error")
            self.assertIn("storyboard failed", session["summary"])


    async def test_narrative_planning_timeout_marks_session_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch.dict("os.environ", {"VIMAX_NARRATIVE_STEP_TIMEOUT_SECONDS": "0.01"}), \
                 patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", HangingIdeaPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat"})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "recoverable_planning_step_failed")
            session = index.active()
            self.assertIsNotNone(session)
            self.assertEqual(session["stage"], "error")
            self.assertIn("timed out", session["summary"])



    async def test_continue_interrupted_script_planning_without_resubmitting_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline):
                with patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FailingScriptPipeline):
                    first = await adapter.vimax_narrative_planning({"script": "A red ball rolls.", "style": "noir"})
                self.assertFalse(first.ok)
                with patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                    resumed = await adapter.vimax_narrative_planning({})

            self.assertTrue(resumed.ok, resumed.content)
            self.assertEqual(resumed.metadata["session_id"], first.metadata["session_id"])
            self.assertIn("script2video/storyboard.json", resumed.metadata["generated"])
            self.assertFalse((index.working_dir() / "idea2video" / "story.txt").exists())

    async def test_resume_script_after_model_setup_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", side_effect=RuntimeError("not configured")):
                first = await adapter.vimax_narrative_planning({"script": "A red ball rolls."})
            self.assertFalse(first.ok)
            session_id = first.metadata["session_id"]
            index.create(idea="Another project")
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                resumed = await adapter.vimax_narrative_planning({"session_id": session_id})

            self.assertTrue(resumed.ok, resumed.content)
            self.assertEqual(resumed.metadata["session_id"], session_id)
            self.assertIn("script2video/storyboard.json", resumed.metadata["generated"])
            script_path = index.working_dir(session_id) / "script2video" / "script.txt"
            self.assertEqual(script_path.read_text(encoding="utf-8"), "A red ball rolls.")

    async def test_resume_legacy_session_uses_revised_script_and_saved_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            index.create(idea="Original script", user_requirement="one shot", style="noir")
            script_path = index.working_dir() / "script2video" / "script.txt"
            script_path.write_bytes(b"Revised script.\r\n")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch.object(Script2VideoPipeline, "plan_text_artifacts") as plan:
                resumed = await adapter.vimax_narrative_planning({})
            self.assertTrue(resumed.ok, resumed.content)
            self.assertEqual(plan.await_args.kwargs["script"], "Revised script.\n")
            self.assertEqual(plan.await_args.kwargs["user_requirement"], "one shot")
            self.assertEqual(plan.await_args.kwargs["style"], "noir")
            self.assertEqual(script_path.read_bytes(), b"Revised script.\r\n")

    async def test_resume_does_not_plan_from_an_empty_script_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            index.create(idea="Original script")
            script_path = index.working_dir() / "script2video" / "script.txt"
            script_path.write_text("  ", encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", side_effect=RuntimeError("unexpected model")) as build:
                resumed = await adapter.vimax_narrative_planning({})
            self.assertFalse(resumed.ok)
            build.assert_not_called()
            self.assertEqual(script_path.read_text(encoding="utf-8"), "  ")

    async def test_narrative_continuation_does_not_expand_a_novel_as_an_idea(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter = ViMaxAdapters(Path(tmp), SessionIndex(tmp))
            with patch("agent_runtime.vimax_adapters._build_novel_pipeline", side_effect=RuntimeError("not configured")):
                first = await adapter.vimax_novel_planning({"novel_text": "Chapter one."})
            self.assertFalse(first.ok)
            with patch("agent_runtime.vimax_adapters._build_chat_model", side_effect=RuntimeError("unexpected idea")) as build:
                resumed = await adapter.vimax_narrative_planning({})
            self.assertFalse(resumed.ok)
            self.assertIn("vimax_novel_planning", resumed.content)
            build.assert_not_called()

    async def test_active_session_without_new_input_continues_existing_idea(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="moon cat", user_requirement="short", style="anime")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()),                  patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline),                  patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({})
            self.assertTrue(result.ok)
            payload = json.loads(result.content)
            self.assertEqual(payload["session_id"], record["session_id"])
            self.assertEqual(index.active()["session_id"], record["session_id"])


    async def test_active_session_continuation_preserves_existing_style(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="moon cat", user_requirement="short", style="anime")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()),                  patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline),                  patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"session_id": record["session_id"]})
            self.assertTrue(result.ok)
            self.assertEqual(index.get(record["session_id"])["style"], "anime")

    async def test_new_idea_creates_new_session_instead_of_reusing_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                first = await adapter.vimax_narrative_planning({"idea": "moon cat"})
                second = await adapter.vimax_narrative_planning({"idea": "ocean robot"})
            self.assertNotEqual(json.loads(first.content)["session_id"], json.loads(second.content)["session_id"])

    async def test_new_idea_does_not_reuse_a_session_with_an_incomplete_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            session = index.create()
            script = index.working_dir() / "idea2video" / "script.json"
            script.write_text('["Unfinished",', encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat"})
            self.assertTrue(result.ok)
            self.assertNotEqual(result.metadata["session_id"], session["session_id"])
            self.assertEqual(script.read_text(encoding="utf-8"), '["Unfinished",')

    async def test_new_idea_initializes_named_empty_active_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            empty = index.create(project_name="00")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"idea": "moon cat"})
            self.assertTrue(result.ok)
            payload = json.loads(result.content)
            self.assertEqual(payload["session_id"], empty["session_id"])
            self.assertEqual(index.active()["project_name"], "00")
            self.assertEqual(index.active()["idea"], "moon cat")
            self.assertEqual(len(index.load()["sessions"]), 1)


    async def test_explicit_session_with_different_idea_creates_new_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            old = index.create(idea="old cat")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", FakeScriptPipeline):
                result = await adapter.vimax_narrative_planning({"session_id": old["session_id"], "idea": "new robot"})
            self.assertTrue(result.ok)
            payload = json.loads(result.content)
            self.assertNotEqual(payload["session_id"], old["session_id"])
            self.assertEqual(index.get(payload["session_id"])["idea"], "new robot")

    async def test_revision_mode_rewrites_existing_artifact_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            target = Path(tmp) / record["working_dir"] / "idea2video" / "scene_0" / "storyboard.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('[{"idx": 0, "description": "calm"}]', encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=FakeRevisionModel()):
                result = await adapter.vimax_narrative_planning({"revision_target": "idea2video/scene_0/storyboard.json", "revision_instruction": "make it oppressive"})
            self.assertTrue(result.ok)
            self.assertIn("more oppressive", target.read_text(encoding="utf-8"))
            self.assertTrue((Path(tmp) / ".vimax" / "logs" / "revisions.jsonl").exists())
            self.assertTrue(index.get(record["session_id"])["stale"]["final_video"])


    async def test_revision_missing_instruction_marks_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            target = Path(tmp) / record["working_dir"] / "idea2video" / "scene_0" / "storyboard.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('[]', encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            result = await adapter.vimax_narrative_planning({"revision_target": "idea2video/scene_0/storyboard.json"})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "missing_revision_instruction")
            self.assertEqual(index.get(record["session_id"])["stage"], "error")


    async def test_revision_missing_target_marks_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            adapter = ViMaxAdapters(Path(tmp), index)
            result = await adapter.vimax_narrative_planning({"revision_target": "idea2video/scene_0/missing.json", "revision_instruction": "change it"})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "dependency_missing")
            self.assertEqual(index.get(record["session_id"])["stage"], "error")

    async def test_render_setup_failure_marks_session_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            root = Path(tmp) / record["working_dir"] / "idea2video"
            (root / "scene_0" / "shots" / "0").mkdir(parents=True, exist_ok=True)
            (root / "story.txt").write_text("story", encoding="utf-8")
            (root / "characters.json").write_text("[]", encoding="utf-8")
            (root / "script.json").write_text('["Scene one"]', encoding="utf-8")
            (root / "scene_0" / "storyboard.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "camera_tree.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "shots" / "0" / "shot_description.json").write_text("{}", encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", side_effect=RuntimeError("missing key")):
                result = await adapter.vimax_render_video({})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "render_failed")
            self.assertIn("missing key", result.content)
            self.assertEqual(index.get(record["session_id"])["stage"], "error")

    async def test_render_failure_marks_session_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            root = Path(tmp) / record["working_dir"] / "idea2video"
            (root / "scene_0" / "shots" / "0").mkdir(parents=True, exist_ok=True)
            (root / "story.txt").write_text("story", encoding="utf-8")
            (root / "characters.json").write_text("[]", encoding="utf-8")
            (root / "script.json").write_text('["Scene one"]', encoding="utf-8")
            (root / "scene_0" / "storyboard.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "camera_tree.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "shots" / "0" / "shot_description.json").write_text("{}", encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters._build_image_generator", return_value=object()), \
                 patch("agent_runtime.vimax_adapters._build_video_generator", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FailRenderIdeaPipeline):
                result = await adapter.vimax_render_video({})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "render_failed")
            self.assertIn("render failed", result.content)
            self.assertEqual(index.get(record["session_id"])["stage"], "error")
            status_path = Path(tmp) / record["working_dir"] / "render_status.json"
            events_path = Path(tmp) / record["working_dir"] / "render_events.jsonl"
            self.assertTrue(status_path.exists())
            self.assertTrue(events_path.exists())
            status = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "error")
            self.assertEqual(status["error_type"], "render_failed")

    async def test_render_403_key_limit_is_non_retryable_and_sanitized(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x")
            root = Path(tmp) / record["working_dir"] / "idea2video"
            (root / "scene_0" / "shots" / "0").mkdir(parents=True, exist_ok=True)
            (root / "story.txt").write_text("story", encoding="utf-8")
            (root / "characters.json").write_text("[]", encoding="utf-8")
            (root / "script.json").write_text('["Scene one"]', encoding="utf-8")
            (root / "scene_0" / "storyboard.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "camera_tree.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "shots" / "0" / "shot_description.json").write_text("{}", encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters._build_image_generator", return_value=object()), \
                 patch("agent_runtime.vimax_adapters._build_video_generator", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FailRender403IdeaPipeline):
                result = await adapter.vimax_render_video({})
            self.assertFalse(result.ok)
            self.assertFalse(result.metadata["retryable"])
            self.assertIn("<redacted>", result.metadata["error"])
            self.assertNotIn("sk-short", result.metadata["error"])
            status = json.loads((Path(tmp) / record["working_dir"] / "render_status.json").read_text(encoding="utf-8"))
            self.assertFalse(status["retryable"])
            self.assertNotIn("sk-short", status["error"])


    async def test_render_pipeline_stdout_is_suppressed(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="x", style="anime")
            root = Path(tmp) / record["working_dir"] / "idea2video"
            (root / "scene_0" / "shots" / "0").mkdir(parents=True, exist_ok=True)
            (root / "story.txt").write_text("story", encoding="utf-8")
            (root / "characters.json").write_text("[]", encoding="utf-8")
            (root / "script.json").write_text('["Scene one"]', encoding="utf-8")
            (root / "scene_0" / "storyboard.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "camera_tree.json").write_text("[]", encoding="utf-8")
            (root / "scene_0" / "shots" / "0" / "shot_description.json").write_text("{}", encoding="utf-8")
            adapter = ViMaxAdapters(Path(tmp), index)
            stdout = io.StringIO()
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()),                  patch("agent_runtime.vimax_adapters._build_image_generator", return_value=object()),                  patch("agent_runtime.vimax_adapters._build_video_generator", return_value=object()),                  patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", NoisyRenderIdeaPipeline),                  contextlib.redirect_stdout(stdout):
                result = await adapter.vimax_render_video({})
            self.assertTrue(result.ok)
            self.assertNotIn("NOISE_FROM_RENDER_PIPELINE", stdout.getvalue())

    async def test_idea_render_requires_every_scripted_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            record = index.create(idea="A cat jumps and lands")
            root = Path(tmp) / record["working_dir"] / "idea2video"
            (root / "story.txt").write_text("A cat jumps and lands", encoding="utf-8")
            (root / "characters.json").write_text("[]", encoding="utf-8")
            (root / "script.json").write_text('["Jump", "Land"]', encoding="utf-8")
            for scene in ("scene_0", "scene_2"):
                pipeline = FakeScriptPipeline(None, None, None, root / scene)
                await pipeline.plan_text_artifacts(scene, "", "")

            adapter = ViMaxAdapters(Path(tmp), index)
            with patch("agent_runtime.vimax_adapters._build_chat_model") as chat, \
                 patch("agent_runtime.vimax_adapters._build_image_generator"), \
                 patch("agent_runtime.vimax_adapters._build_video_generator"), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", NoisyRenderIdeaPipeline):
                result = await adapter.vimax_render_video({})
                self.assertFalse(result.ok)
                self.assertEqual(result.metadata["error_type"], "dependency_missing")
                self.assertIn("idea mode: idea2video/scene_*/storyboard.json", result.metadata["missing"])
                chat.assert_not_called()

                (root / "scene_2").rename(root / "scene_1")
                for name in ("storyboard.json", "camera_tree.json", "shots/0/shot_description.json"):
                    with self.subTest(incomplete=name):
                        artifact = root / "scene_1" / name
                        original = artifact.read_bytes()
                        artifact.unlink()
                        artifact.mkdir()
                        result = await adapter.vimax_render_video({})
                        self.assertFalse(result.ok)
                        self.assertEqual(result.metadata["error_type"], "dependency_missing")
                        chat.assert_not_called()
                        artifact.rmdir()
                        artifact.write_bytes(original)

                for invalid in ('["Jump",', '[]', '{}'):
                    with self.subTest(script=invalid):
                        (root / "script.json").write_text(invalid, encoding="utf-8")
                        result = await adapter.vimax_render_video({})
                        self.assertFalse(result.ok)
                        self.assertIn("idea mode: idea2video/script.json", result.metadata["missing"])
                        chat.assert_not_called()

                (root / "script.json").write_text('["Jump", "Land"]', encoding="utf-8")
                (root / "scene_2").mkdir()  # A leftover scene outside the script must not block rendering.
                result = await adapter.vimax_render_video({})
                self.assertTrue(result.ok)

    async def test_render_dependency_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            index.create(idea="x")
            adapter = ViMaxAdapters(Path(tmp), index)
            result = await adapter.vimax_render_video({})
            self.assertFalse(result.ok)
            self.assertEqual(result.metadata["error_type"], "dependency_missing")

    def test_builders_read_explicit_workspace_config_independent_of_cwd(self):
        from agent_runtime.config import load_agent_config
        from agent_runtime.vimax_adapters import (
            _build_embedding_model,
            _build_image_generator,
            _build_reranker,
            _build_video_generator,
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            (ws / "configs").mkdir(parents=True)
            (ws / "configs" / "agent.local.yaml").write_text(
                "\n".join([
                    "llm:",
                    "  api_key: ws-llm-key",
                    "  base_url: https://openrouter.ai/api/v1",
                    "image:",
                    "  api_key: ws-img-key",
                    "  model: google/gemini-3.1-flash-image-preview",
                    "  base_url: https://openrouter.ai/api/v1",
                    "video:",
                    "  api_key: ws-vid-key",
                    "  model: veo-3.1-fast",
                    "  base_url: https://generativelanguage.googleapis.com",
                    "embedding:",
                    "  api_key: ws-emb-key",
                    "  model: text-embedding-3-large",
                    "  base_url: https://emb.example.invalid/v1",
                    "  model_provider: openai",
                    "reranker:",
                    "  api_key: ws-rerank-key",
                    "  model: BAAI/bge-reranker-custom",
                    "  base_url: https://rerank.example.invalid/v1",
                ]),
                encoding="utf-8",
            )
            load_agent_config.cache_clear()
            try:
                with patch.dict("os.environ", {}, clear=True), \
                     patch("agent_runtime.vimax_adapters.ImageGeneratorOpenRouterAPI") as img_cls, \
                     patch("agent_runtime.vimax_adapters.VideoGeneratorVeoGoogleAPI") as vid_cls, \
                     patch("agent_runtime.vimax_adapters.OpenAIEmbeddings") as emb_cls, \
                     patch("agent_runtime.vimax_adapters.RerankerBgeSiliconapi") as rerank_cls:
                    _build_image_generator(ws)
                    _build_video_generator(ws)
                    _build_embedding_model(ws)
                    _build_reranker(ws)

                img_cls.assert_called_once_with(
                    api_key="ws-img-key",
                    model="google/gemini-3.1-flash-image-preview",
                    base_url="https://openrouter.ai/api/v1",
                )
                vid_cls.assert_called_once_with(
                    api_key="ws-vid-key",
                    t2v_model="veo-3.1-fast",
                    ff2v_model="veo-3.1-fast",
                    flf2v_model="veo-3.1-fast",
                )
                emb_cls.assert_called_once_with(
                    model="text-embedding-3-large",
                    api_key="ws-emb-key",
                    base_url="https://emb.example.invalid/v1",
                )
                rerank_cls.assert_called_once_with(
                    api_key="ws-rerank-key",
                    base_url="https://rerank.example.invalid/v1",
                    model="BAAI/bge-reranker-custom",
                )
            finally:
                load_agent_config.cache_clear()

    def test_sanitize_error_text_redacts_all_secret_patterns_and_preserves_benign_text(self):
        from utils.text import sanitize_error_text

        raw = (
            "Failed with sk-first_key and sk-second-key; "
            "keys workspaces/default/keys/id-1 and workspaces/default/keys/id_2; "
            "headers {'Authorization': 'Bearer tok_secret_9876', 'x-goog-api-key': 'AIzaSy0123456789abcdef12', 'x-api-key': 'my-x-key'}; "
            "url https://generativelanguage.googleapis.com/v1beta/models/veo:predict?key=AIzaSy0123456789abcdef99&token=tok999&alt=json; "
            "proxy https://alice:supersecret@proxy.internal:3128/v1; "
            "standalone AIzaSy99887766554433221100; "
            "benign: disk-space task-123 Bearer authentication required https://example.com:8080/v1"
        )
        sanitized = sanitize_error_text(raw)
        for secret in (
            "sk-first_key",
            "sk-second-key",
            "id-1",
            "id_2",
            "tok_secret_9876",
            "AIzaSy0123456789abcdef12",
            "my-x-key",
            "AIzaSy0123456789abcdef99",
            "tok999",
            "supersecret",
            "AIzaSy99887766554433221100",
        ):
            self.assertNotIn(secret, sanitized)
        for benign in (
            "disk-space",
            "task-123",
            "Bearer authentication required",
            "https://example.com:8080/v1",
            "&alt=json",
        ):
            self.assertIn(benign, sanitized)
        self.assertEqual(sanitize_error_text(sanitized), sanitized)

    async def test_planning_and_revision_errors_redact_credentials_before_persisting(self):
        secret_msg = "HTTP 401 Authorization: Bearer sk-secret-123 https://api.example.invalid/v1?key=AIzaSy0123456789abcdef12"

        class SecretFailRevisionModel:
            async def ainvoke(self, prompt):
                raise RuntimeError(secret_msg)

        class SecretFailScriptPipeline(FakeScriptPipeline):
            async def plan_text_artifacts(self, script, user_requirement, style, characters=None, progress=None, quiet=False):
                raise RuntimeError(secret_msg)

        with tempfile.TemporaryDirectory() as tmp:
            index = SessionIndex(tmp)
            adapter = ViMaxAdapters(Path(tmp), index)

            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
                 patch("agent_runtime.vimax_adapters.Idea2VideoPipeline", FakeIdeaPipeline), \
                 patch("agent_runtime.vimax_adapters.Script2VideoPipeline", SecretFailScriptPipeline):
                plan_res = await adapter.vimax_narrative_planning({"idea": "moon cat"})
            self.assertFalse(plan_res.ok)
            self.assertNotIn("sk-secret-123", plan_res.content)
            self.assertNotIn("AIzaSy0123456789abcdef12", plan_res.content)
            self.assertNotIn("sk-secret-123", index.active()["summary"])

            session = index.active()
            target = Path(tmp) / session["working_dir"] / "idea2video" / "story.txt"
            target.write_text("story", encoding="utf-8")
            with patch("agent_runtime.vimax_adapters._build_chat_model", return_value=SecretFailRevisionModel()):
                rev_res = await adapter.vimax_narrative_planning({
                    "session_id": session["session_id"],
                    "revision_target": "idea2video/story.txt",
                    "revision_instruction": "tighten pacing",
                })
            self.assertFalse(rev_res.ok)
            self.assertEqual(rev_res.metadata["error_type"], "revision_failed")
            self.assertNotIn("sk-secret-123", rev_res.content)
            self.assertNotIn("AIzaSy0123456789abcdef12", index.get(session["session_id"])["summary"])

            with patch("agent_runtime.vimax_adapters._build_novel_pipeline", side_effect=RuntimeError(secret_msg)):
                novel_res = await adapter.vimax_novel_planning({"novel_text": "Chapter 1."})
            self.assertFalse(novel_res.ok)
            self.assertNotIn("sk-secret-123", novel_res.content)
            self.assertNotIn("AIzaSy0123456789abcdef12", index.active()["summary"])
            sessions_raw = index.sessions_path.read_text(encoding="utf-8")
            self.assertNotIn("sk-secret-123", sessions_raw)
            self.assertNotIn("AIzaSy0123456789abcdef12", sessions_raw)
