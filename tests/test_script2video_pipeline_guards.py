import json
import tempfile
import unittest
from pathlib import Path

from langchain_core.language_models.fake_chat_models import FakeListChatModel

from interfaces import Camera, CharacterInScene, ImageOutput, ShotBriefDescription, ShotDescription
from pipelines.script2video_pipeline import Script2VideoPipeline, _group_shots_into_cameras


class FlakyCameraImageGenerator:
    def __init__(self):
        self.calls = 0

    async def construct_camera_tree(self, cameras, shot_descs):
        self.calls += 1
        if self.calls == 1:
            return ["not-a-camera"]
        return cameras


class Script2VideoPipelineGuardTests(unittest.IsolatedAsyncioTestCase):
    def _shots(self, *camera_ids):
        return [
            ShotDescription(
                idx=i, cam_idx=cam, is_last=i == len(camera_ids) - 1, visual_desc="beach", audio_desc="waves",
                variation_type="small", variation_reason="still", ff_desc="wide", lf_desc="wide", motion_desc="zoom",
            )
            for i, cam in enumerate(camera_ids)
        ]

    async def test_camera_cannot_wait_for_its_own_first_frame(self):
        response = {"camera_parent_items": [None, {"parent_cam_idx": 2, "parent_shot_idx": 1, "reason": "zoom"}]}
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(FakeListChatModel(responses=[json.dumps(response)]), None, None, tmp)
            with self.assertRaisesRegex(ValueError, "parent shot 1"):
                await pipeline.construct_camera_tree(self._shots(2, 5))
            self.assertFalse((Path(tmp) / "camera_tree.json").exists())

    async def test_invalid_cached_frame_dependencies_are_rejected(self):
        root = {"idx": 2, "active_shot_idxs": [0]}
        child = {"idx": 5, "active_shot_idxs": [1, 2], "parent_cam_idx": 2, "parent_shot_idx": 2}
        cases = [
            ([root, child], "parent shot 2"),  # Later shots on the same camera need its first frame.
            ([{**root, "active_shot_idxs": [0, 2]}, child], "Duplicate shot 2"),
            ([root, {**child, "idx": 2}], "Duplicate camera 2"),
            ([{**root, "parent_shot_idx": 0}, {**child, "parent_shot_idx": 0}], "parent shot 0"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(object(), None, None, tmp)
            for tree, error in cases:
                with self.subTest(tree=tree):
                    (Path(tmp) / "camera_tree.json").write_text(json.dumps(tree), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, error):
                        await pipeline.construct_camera_tree(self._shots(2, 5, 5))

    async def test_cached_camera_tree_must_match_current_shots(self):
        shots = self._shots(2, 5, 5)
        root = {"idx": 2, "active_shot_idxs": [0]}
        child = {"idx": 5, "active_shot_idxs": [1, 2], "parent_cam_idx": 2, "parent_shot_idx": 0}
        cases = {
            "missing camera": [root],
            "missing shot": [root, {**child, "active_shot_idxs": [1]}],
            "extra shot": [root, {**child, "active_shot_idxs": [1, 2, 3]}],
            "wrong camera": [{**root, "active_shot_idxs": [0, 2]}, {**child, "active_shot_idxs": [1]}],
            "empty camera": [root, child, {"idx": 8, "active_shot_idxs": []}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(object(), None, None, tmp)
            path = Path(tmp) / "camera_tree.json"
            for case, tree in cases.items():
                with self.subTest(case=case):
                    path.write_text(json.dumps(tree), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "current shots"):
                        await pipeline.construct_camera_tree(shots)

            path.write_text(json.dumps([child, root]), encoding="utf-8")
            resumed = await pipeline.construct_camera_tree(shots)
            self.assertEqual({cam.idx: cam.active_shot_idxs for cam in resumed}, {2: [0], 5: [1, 2]})

    async def test_later_shot_on_parent_camera_works_before_and_after_resume(self):
        response = {"camera_parent_items": [None, {"parent_cam_idx": 7, "parent_shot_idx": 2, "reason": "zoom"}]}
        shots = self._shots(7, 5, 7)
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(FakeListChatModel(responses=[json.dumps(response)]), None, None, tmp)
            tree = await pipeline.construct_camera_tree(shots)
            self.assertEqual(tree[1].parent_shot_idx, 2)
            resumed = Script2VideoPipeline(object(), None, None, tmp)
            self.assertEqual(await resumed.construct_camera_tree(shots), tree)

    def test_group_shots_into_cameras_does_not_use_camera_idx_as_list_index(self):
        shots = [
            ShotDescription(idx=0, is_last=False, cam_idx=2, visual_desc="a", variation_type="small", variation_reason="same", ff_desc="a", ff_vis_char_idxs=[], lf_desc="a", lf_vis_char_idxs=[], motion_desc="a", audio_desc="none"),
            ShotDescription(idx=1, is_last=True, cam_idx=5, visual_desc="b", variation_type="small", variation_reason="same", ff_desc="b", ff_vis_char_idxs=[], lf_desc="b", lf_vis_char_idxs=[], motion_desc="b", audio_desc="none"),
            ShotDescription(idx=2, is_last=True, cam_idx=2, visual_desc="c", variation_type="small", variation_reason="same", ff_desc="c", ff_vis_char_idxs=[], lf_desc="c", lf_vis_char_idxs=[], motion_desc="c", audio_desc="none"),
        ]
        cameras = _group_shots_into_cameras(shots)
        self.assertEqual([camera.idx for camera in cameras], [2, 5])
        self.assertEqual(cameras[0].active_shot_idxs, [0, 2])
        self.assertEqual(cameras[1].active_shot_idxs, [1])

    async def test_plan_text_artifacts_retries_bad_camera_tree_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(chat_model=object(), image_generator=object(), video_generator=object(), working_dir=tmp)
            pipeline.camera_image_generator = FlakyCameraImageGenerator()

            async def design_storyboard(script, characters, user_requirement, quiet=False):
                return [{"idx": 0, "is_last": True, "cam_idx": 3, "visual_desc": "wide shot", "audio_desc": "waves"}]

            async def decompose_visual_descriptions(shot_brief_descriptions, characters, quiet=False):
                return [{"idx": 0, "is_last": True, "cam_idx": 3, "visual_desc": "wide shot", "variation_type": "small", "variation_reason": "simple", "ff_desc": "start", "ff_vis_char_idxs": [], "lf_desc": "end", "lf_vis_char_idxs": [], "motion_desc": "walk", "audio_desc": "waves"}]

            pipeline.design_storyboard = design_storyboard
            pipeline.decompose_visual_descriptions = decompose_visual_descriptions
            events = []
            result = await pipeline.plan_text_artifacts(
                "script",
                "req",
                "style",
                characters=[{"idx": 0, "identifier_in_scene": "Man", "is_visible": True, "static_features": "adult", "dynamic_features": "coat"}],
                progress=lambda stage, message, metadata=None: events.append(stage),
                quiet=True,
            )

            self.assertEqual(pipeline.camera_image_generator.calls, 2)
            self.assertIn("construct_camera_tree_retry", events)
            self.assertEqual(result["camera_tree"][0].idx, 3)
            self.assertTrue((Path(tmp) / "camera_tree.json").exists())

    async def test_character_portraits_sanitize_names_skip_invisible_and_fallback_views(self):
        import asyncio
        from PIL import Image

        class FakePortraitsGenerator:
            def __init__(self):
                self.generated = []

            async def generate_front_portrait(self, character, style):
                self.generated.append(("front", character.identifier_in_scene))
                return ImageOutput(fmt="pil", ext="png", data=Image.new("RGB", (16, 16), "blue"))

            async def generate_side_portrait(self, character, front_path):
                self.generated.append(("side", character.identifier_in_scene))
                raise RuntimeError("IMAGE_OTHER")

            async def generate_back_portrait(self, character, front_path):
                self.generated.append(("back", character.identifier_in_scene))
                raise RuntimeError("IMAGE_OTHER")

        with tempfile.TemporaryDirectory() as outer:
            working_dir = Path(outer) / "scene"
            working_dir.mkdir()
            pipeline = Script2VideoPipeline(chat_model=object(), image_generator=object(), video_generator=object(), working_dir=str(working_dir))
            fake_gen = FakePortraitsGenerator()
            pipeline.character_portraits_generator = fake_gen
            characters = [
                CharacterInScene(idx=0, identifier_in_scene="../../Alice/Bob", is_visible=True, static_features="hero", dynamic_features="coat"),
                CharacterInScene(idx=1, identifier_in_scene="Offscreen Narrator", is_visible=False, static_features="", dynamic_features=None),
            ]
            for c in characters:
                pipeline.character_portrait_events[c.idx] = asyncio.Event()

            registry = await pipeline.generate_character_portraits(characters, None, "Cinematic")
            self.assertIn("../../Alice/Bob", registry)
            self.assertNotIn("Offscreen Narrator", registry)
            self.assertTrue(pipeline.character_portrait_events[0].is_set())
            self.assertTrue(pipeline.character_portrait_events[1].is_set())
            self.assertEqual([name for _, name in fake_gen.generated], ["../../Alice/Bob"] * 3)

            for view in ("front", "side", "back"):
                saved = Path(registry["../../Alice/Bob"][view]["path"]).resolve()
                self.assertTrue(saved.is_relative_to((working_dir / "character_portraits").resolve()))
                self.assertTrue(saved.is_file())

    async def test_frame_generation_skips_missing_or_invisible_character_portraits(self):
        import asyncio
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Script2VideoPipeline(chat_model=object(), image_generator=object(), video_generator=object(), working_dir=tmp)
            shot_dir = Path(tmp) / "shots" / "0"
            shot_dir.mkdir(parents=True)
            pipeline.frame_events[0] = {"first_frame": asyncio.Event(), "last_frame": asyncio.Event()}
            captured_pairs = []

            class FakeSelector:
                async def select_reference_images_and_generate_prompt(self, available_image_path_and_text_pairs, frame_description):
                    captured_pairs.extend(available_image_path_and_text_pairs)
                    return {"reference_image_path_and_text_pairs": [], "text_prompt": frame_description}

            async def fake_best_image(**kwargs):
                return ImageOutput(fmt="pil", ext="png", data=Image.new("RGB", (16, 9), "green"))

            pipeline.reference_image_selector = FakeSelector()
            pipeline.generate_and_select_best_image = fake_best_image

            characters = [
                CharacterInScene(idx=2, identifier_in_scene="Alice", is_visible=True, static_features="hero", dynamic_features="coat"),
                CharacterInScene(idx=5, identifier_in_scene="Narrator", is_visible=False, static_features="", dynamic_features=None),
            ]
            shot = ShotDescription(
                idx=0, cam_idx=0, is_last=True, visual_desc="scene", audio_desc="voice",
                variation_type="small", variation_reason="still", ff_desc="wide", ff_vis_char_idxs=[2, 5, 99],
                lf_desc="wide", lf_vis_char_idxs=[], motion_desc="hold",
            )
            camera = Camera(idx=0, active_shot_idxs=[0])
            registry = {"Alice": {"front": {"path": str(Path(tmp) / "alice.png"), "description": "Alice front"}}}
            await pipeline.generate_frames_for_single_camera(camera, [shot], characters, registry, [])
            self.assertTrue(pipeline.frame_events[0]["first_frame"].is_set())
            self.assertEqual(captured_pairs, [(str(Path(tmp) / "alice.png"), "Alice front")])


if __name__ == "__main__":
    unittest.main()
