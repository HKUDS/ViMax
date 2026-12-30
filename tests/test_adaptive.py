"""Offline Adaptive acceptance: real provider serialization; no external requests."""
import asyncio
import base64
from io import BytesIO
import json
import shutil
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_runtime import adaptive, adaptive_provider as provider
from agent_runtime.adaptive_store import project, refresh_assets, references
from agent_runtime.experimental_render import probe_video


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("VIMAX_VIDEO_BASE_URL", provider.ROUTER)
    monkeypatch.setenv("VIMAX_VIDEO_MODEL", "alibaba/happywan")
    monkeypatch.setenv("VIMAX_VIDEO_API_KEY", "test-only")
    monkeypatch.setenv("VIMAX_ADAPTIVE_UPLOAD_URL", "https://upload.invalid")
    monkeypatch.setenv("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", "0")
    monkeypatch.delenv("VIMAX_OPENROUTER_VIDEO_RESOLUTION", raising=False)
    calls = []

    async def submit(url, **kw):
        calls.append(kw["payload"])
        return 200, {"id": "mockjob", "polling_url": "/api/v1/videos/mockjob"}

    async def poll(url, **kw):
        assert url == provider.ROUTER + "/videos/mockjob"
        return 200, {"status": "completed"}

    async def download(url, **kw):
        raise TimeoutError()

    import tools.video_generator_openrouter_api as api
    monkeypatch.setattr(api, "_post_json", submit)
    monkeypatch.setattr(api, "_get_json", poll)
    monkeypatch.setattr(api, "_get_bytes", download)
    return calls


def call(root, name, **args):
    r = dict(name=name, args=args, turn="current")
    if name == "begin":
        return adaptive.begin(root, r)
    return asyncio.run(adaptive.execute(root, r, "16:9"))


def prepare(root):
    call(root, "begin")
    for file, content in [("script.md", "Race"), ("characters.json", "[]"),
                          ("scene_0/storyboard.json", json.dumps([{"idx": n, "visual_desc": f"Shot {n}"} for n in [3, 8, 1]]))]:
        call(root, "write_file", path="adaptive/" + file, content=content)


def test_native_novel_planning_is_optional_versioned_and_project_local(tmp_path, monkeypatch):
    from agent_runtime import vimax_adapters
    from interfaces.character import CharacterInNovel
    from interfaces.event import Event
    from interfaces.scene import Scene

    calls = []
    class Planner:
        async def plan_text_artifacts(self, *, novel_text, quiet):
            assert quiet
            calls.append(novel_text)
            return {
                "compressed_novel": "The letter",
                "events": [Event(index=0, description="Arrival", is_last=True, process_chain=["A letter arrives"])],
                "characters_in_novel": [CharacterInNovel(index=0, identifier_in_novel="Kai",
                                                         active_events={0: "Kai"}, static_features="Tall")],
                "scenes": {0: [Scene(idx=0, is_last=True, characters=[], script="The door opens.",
                                     environment={"slugline": "INT. HALL", "description": "Empty"})]},
            }

    monkeypatch.setattr(vimax_adapters, "_build_novel_pipeline", lambda folder: Planner())
    prepare(tmp_path)
    source = tmp_path / "novel.txt"
    source.write_text("A" * 65_000 + "end")
    result = call(tmp_path, "plan_novel", path="novel.txt")
    assert "Arrival" in result["text"] and len(result["text"]) < 2500
    assert call(tmp_path, "plan_novel", path="novel.txt") == result
    assert calls == [source.read_text()]
    folder, = (tmp_path / "adaptive/novels").iterdir()
    assert json.loads((folder / "event_1.json").read_text())["scenes"][0]["script"] == "The door opens."
    assert json.loads((folder / "cast.json").read_text())[0]["identifier_in_novel"] == "Kai"
    assert (tmp_path / "adaptive/script.md").read_text() == "Race"
    assert not (tmp_path / "novel2video").exists()
    call(tmp_path, "plan_novel", novel_text="Another story")
    assert len(list(folder.parent.iterdir())) == 2
    with pytest.raises(ValueError):
        call(tmp_path, "plan_novel", path="../outside.txt")
    with pytest.raises(ValueError):
        call(tmp_path, "plan_novel", path="novel.txt", novel_text="Both")
    with pytest.raises(ValueError, match="managed"):
        call(tmp_path, "write_file", path="adaptive/novels/plan.md", content="changed")


def test_native_drafts_support_idea_or_script_without_replacing_active_plan(tmp_path, monkeypatch):
    from agent_runtime import vimax_adapters as adapters
    from interfaces import CharacterInScene

    prepare(tmp_path)
    monkeypatch.setattr(adapters, "_build_chat_model", object)
    actor = CharacterInScene(idx=0, identifier_in_scene="Jo", is_visible=True, static_features="Blue hat")
    idea = adapters.Idea2VideoPipeline
    monkeypatch.setattr(idea, "develop_story", AsyncMock(return_value="A race"))
    monkeypatch.setattr(idea, "extract_characters", AsyncMock(return_value=[actor]))
    monkeypatch.setattr(idea, "write_script_based_on_story", AsyncMock(return_value=["Start", "Finish"]))
    shot = SimpleNamespace(visual_desc="Wide", model_dump=lambda: {"visual_desc": "Wide"})
    plan = AsyncMock(return_value=dict(characters=[actor], storyboard=[shot], shot_descriptions=[], camera_tree=[]))
    monkeypatch.setattr(adapters.Script2VideoPipeline, "plan_text_artifacts", plan)
    board = tmp_path / "adaptive/scene_0/storyboard.json"
    original = board.read_bytes()
    draft = call(tmp_path, "plan_narrative", idea="Racing", style="Noir")
    assert "Finish" in draft["text"] and "Wide" in draft["text"]
    assert call(tmp_path, "plan_narrative", idea="Racing", style="Noir") == draft
    assert plan.await_count == 2 and plan.await_args.kwargs["characters"] == [actor]
    folder, = (tmp_path / "adaptive/plans").iterdir()
    assert json.loads((folder / "scene_2.json").read_text())["script"] == "Finish"
    assert json.loads((folder / "cast.json").read_text())[0]["identifier_in_scene"] == "Jo"
    call(tmp_path, "plan_narrative", script="New ending")
    assert plan.await_count == 3 and plan.await_args.kwargs["characters"] is None
    assert board.read_bytes() == original and (tmp_path / "adaptive/script.md").read_text() == "Race"
    with pytest.raises(ValueError, match="either"):
        call(tmp_path, "plan_narrative", idea="One", script="Two")
    with pytest.raises(ValueError, match="managed"):
        call(tmp_path, "write_file", path="adaptive/plans/outline.md", content="override")


def test_standalone_camera_tree_uses_only_board_visuals_and_preserves_shot_ids(tmp_path, monkeypatch, model):
    from langchain_core.runnables import RunnableLambda
    from agent_runtime import vimax_adapters as adapters

    tool = "construct_camera_tree"
    calls = []
    parents = [None, dict(parent_cam_idx=1, parent_shot_idx=7, reason="Crop the sign",
                          is_parent_fully_covers_child=True)]

    async def respond(messages):
        calls.append(messages[-1].content)
        return json.dumps({"camera_parent_items": parents})

    monkeypatch.setattr(adapters, "_build_chat_model", lambda: RunnableLambda(respond))
    call(tmp_path, "begin")
    path = "adaptive/scene_0/storyboard.json"
    board = [{"idx": 7, "description": "Street", "audio_desc": "Not part of the analysis"},
             {"idx": 2, "visual_description": "Sign", "cam_idx": 0},
             {"idx": 9, "visual_desc": "Sign again", "cam_idx": 0}]
    call(tmp_path, "write_file", path=path, content=json.dumps(board))
    result = call(tmp_path, tool, scene="scene_0")
    assert call(tmp_path, tool, scene="scene_0") == result
    assert len(calls) == 1 and "Shot 7: Street" in calls[0] and "Not part" not in calls[0]
    plans = tmp_path / "adaptive/plans"
    draft, = plans.glob("*/scene_0/camera_tree.json")
    tree = json.loads(draft.read_text())
    assert [c["active_shot_idxs"] for c in tree] == [[7], [2, 9]]
    assert tree[1]["parent_shot_idx"] == 7 and "Crop the sign" in result["text"]
    assert json.loads((tmp_path / path).read_text()) == board
    assert not (tmp_path / "adaptive/scene_0/camera_tree.json").exists()
    board[0]["description"] = "A wider street"
    call(tmp_path, "write_file", path=path, content=json.dumps(board))
    parents[0] = dict(parent_cam_idx=0, parent_shot_idx=2, reason="Cycle")
    with pytest.raises(ValueError, match="Camera planning failed"):
        call(tmp_path, tool, scene="scene_0")
    assert len(list(plans.iterdir())) == 1
    parents[0] = None
    call(tmp_path, tool, scene="scene_0")
    assert len(list(plans.iterdir())) == 2 and len(calls) == 3
    assert not model and not call(tmp_path, "adaptive_ui", action="state")["takes"]


def test_camera_tree_single_angle_needs_no_provider(tmp_path, monkeypatch):
    from agent_runtime import vimax_adapters as adapters

    monkeypatch.setattr(adapters, "_build_chat_model", lambda: pytest.fail("Unexpected LLM call"))
    call(tmp_path, "begin")
    tool = "construct_camera_tree"
    with pytest.raises(ValueError, match="scene"):
        call(tmp_path, tool, scene="../scene_0")
    path = "adaptive/scene_1/storyboard.json"
    for board in ([], [{"idx": 1, "visual_desc": "Sky", "cam_idx": False}]):
        call(tmp_path, "write_file", path=path, content=json.dumps(board))
        with pytest.raises(ValueError):
            call(tmp_path, tool, scene="scene_1")
    board = [{"idx": i, "visual_desc": "Sky", "cam_idx": 5} for i in [4, 8]]
    call(tmp_path, "write_file", path=path, content=json.dumps(board))
    result = call(tmp_path, tool, scene="scene_1")
    assert '"active_shot_idxs": [4, 8]' in result["text"]


def test_native_images_exceed_old_turn_cap_and_respect_references(tmp_path, monkeypatch, model):
    from PIL import Image
    from agent_runtime import vimax_adapters as adapters
    from agents.best_image_selector import BestImageSelector
    from interfaces import ImageOutput

    submitted = []
    concurrent = []
    class Generator:
        async def generate_single_image(self, **kwargs):
            submitted.append(kwargs)
            index = len(submitted)
            await asyncio.sleep(0)
            concurrent.append(len(submitted))
            color = ("red", "blue")[index % 2]
            return ImageOutput(fmt="pil", ext="png", data=Image.new("RGB", (320, 180), color))

    monkeypatch.setattr(adapters, "_build_image_generator", Generator)
    monkeypatch.setattr(adapters, "_build_chat_model", object)
    select = AsyncMock(return_value=SimpleNamespace(best_image_index=1, reason="Match"))
    monkeypatch.setattr(BestImageSelector, "select", select)
    prepare(tmp_path)
    call(tmp_path, "write_file", path="adaptive/characters.json",
         content=json.dumps([{"name": "Jo", "description": "Blue hat"}]))
    views = "generate_character_views"
    candidates = "generate_keyframe_candidates"
    key = dict(path="adaptive/scene_0/shots/3/first_frame.png", prompt="Street", target="Morning")
    with pytest.raises(ValueError, match="sharing"):
        call(tmp_path, views, idx=0, views=["front", "side"])
    assert not submitted
    call(tmp_path, "begin", policy={"share": True})
    call(tmp_path, candidates, **key)
    assert concurrent == [2, 2]
    assert select.await_args.kwargs["target_description"] == "Morning"
    with Image.open(tmp_path / key["path"]) as image:
        assert image.getpixel((0, 0)) == (255, 0, 0)
    call(tmp_path, views, idx=0, views=["side", "front", "back"])
    assert len(submitted) == 5 and "Blue hat" in submitted[2]["prompt"]
    assert submitted[3]["reference_image_paths"] == submitted[4]["reference_image_paths"]
    assets = call(tmp_path, "adaptive_ui", action="state")["assets"]
    ref = dict(next(a for a in assets if a["path"].endswith("/front.png")), id="jo", role="identity")
    assert submitted[3]["reference_image_paths"] == [str(tmp_path / ref["path"])]
    call(tmp_path, "begin")
    with pytest.raises(ValueError, match="authorized"):
        call(tmp_path, views, idx=0, views=["back"], front_reference=ref)
    with pytest.raises(ValueError, match="authorized"):
        call(tmp_path, candidates, references=[ref], **dict(key, path="adaptive/new.png"))
    call(tmp_path, "begin", policy={"mentions": [ref]})
    call(tmp_path, views, idx=0, views=["side"], front_reference=ref)
    assert len(submitted) == 6 and not model
    assert (tmp_path / "adaptive/character_portraits/0/side-2.png").exists()


def test_native_image_failure_never_retries_or_starts_dependent_views(tmp_path, monkeypatch):
    from functools import wraps
    from agent_runtime import vimax_adapters as adapters

    calls = []
    class Offline:
        async def submit(self, **kwargs):
            calls.append(kwargs)
            raise ValueError("private error payload")

        @wraps(submit)
        async def generate_single_image(self, **kwargs):
            pytest.fail("Do not use the provider retry wrapper.")

    monkeypatch.setattr(adapters, "_build_image_generator", Offline)
    prepare(tmp_path)
    call(tmp_path, "write_file", path="adaptive/characters.json", content='[{"name":"Jo"}]')
    call(tmp_path, "begin", policy={"share": True})
    with pytest.raises(ValueError, match="Image pipeline failed") as error:
        call(tmp_path, "generate_character_views", idx=0, views=["front", "side", "back"])
    assert "private error" not in str(error.value) and len(calls) == 1


def test_parallel_submissions_exceed_old_turn_cap_and_preserve_job_ids(tmp_path, model, monkeypatch):
    prepare(tmp_path)
    started = []
    release = asyncio.Event()

    async def fake(caps, request, refs, submitted, resume, submitting):
        submitting()
        job = "task-" + request["compiled"]
        submitted(job)
        started.append(job)
        await release.wait()
        raise TimeoutError()

    monkeypatch.setattr(provider, "generate", fake)

    async def run():
        def submit(i):
            return adaptive.execute(tmp_path, {"name": "generate_video", "turn": "current",
                "args": dict(scene="scene_0", shot_ids=[i], duration=6, mode="text", prompt_parts=[str(i)])}, "16:9")
        first = asyncio.create_task(submit(3))
        await asyncio.sleep(0)
        with pytest.raises(ValueError, match="unresolved"):
            await submit(3)
        second = asyncio.create_task(submit(8))
        await asyncio.sleep(0)
        third = asyncio.create_task(submit(1))
        await asyncio.sleep(0)
        with project(tmp_path) as state:
            assert [t["job"] for t in state["takes"].values()] == started == ["task-3", "task-8", "task-1"]
        release.set()
        errors = await asyncio.gather(first, second, third, return_exceptions=True)
        assert all("resume_video" in str(e) for e in errors)

    asyncio.run(run())
    assert len(call(tmp_path, "begin")["pending"]) == 3
    assert not model


def test_preparation_locks_the_shot_and_does_not_leave_a_pending_job(tmp_path, model, monkeypatch):
    prepare(tmp_path)
    release = asyncio.Event()
    started = []

    async def uploading(*args):
        started.append(True)
        await release.wait()
        raise RuntimeError("private provider data")

    monkeypatch.setattr(provider, "generate", uploading)

    async def run():
        def submit(i):
            return adaptive.execute(tmp_path, {"name": "generate_video", "turn": "current",
                "args": dict(scene="scene_0", shot_ids=[i], duration=6, mode="text", prompt_parts=["Test"])}, "16:9")
        first = asyncio.create_task(submit(3))
        await asyncio.sleep(0)
        with pytest.raises(ValueError, match="busy"):
            await submit(3)
        release.set()
        with pytest.raises(ValueError, match="preparation failed"):
            await first

    asyncio.run(run())
    with project(tmp_path) as state:
        assert not state["takes"]
    assert len(started) == 1 and not model


def test_bash_worker_rechecks_shot_lock_before_installing(tmp_path, model, monkeypatch):
    prepare(tmp_path)
    key = "scene_0/shots/3"

    def rendering(root, args, output):
        with project(root) as state:
            state["locked"].append(key)
        return {"text": "", "exitCode": 0}

    monkeypatch.setattr(adaptive, "bash", rendering)
    monkeypatch.setattr(adaptive, "prepare_take", lambda *args: {"text": "done"})
    with pytest.raises(ValueError, match="locked"):
        call(tmp_path, "bash", path=f"adaptive/{key}/video.mp4", command="true")
    with project(tmp_path) as state:
        assert state["locked"] == [key] and not state["selected"]
    assert not model


def test_renamed_asset_remains_tagged_when_its_old_path_is_reused(tmp_path):
    draft = tmp_path / "draft.png"
    draft.write_bytes(b"original")
    tagged, = call(tmp_path, "adaptive_ui", action="state")["assets"]

    draft.rename(tmp_path / "chosen.png")
    draft.write_bytes(b"new draft")
    assets = call(tmp_path, "adaptive_ui", action="state")["assets"]
    by_path = {a["path"]: a for a in assets}
    assert by_path["draft.png"]["asset_id"] != tagged["asset_id"]
    picked, = call(tmp_path, "begin", policy={"mentions": [tagged]})["picks"]
    assert picked["path"] == "chosen.png"


def test_missing_asset_restored_under_new_name_keeps_its_tag(tmp_path):
    draft = tmp_path / "draft.png"
    draft.write_bytes(b"original")
    tagged, = call(tmp_path, "adaptive_ui", action="state")["assets"]

    hidden = draft.rename(tmp_path / ".draft.png")
    assert not call(tmp_path, "adaptive_ui", action="state")["assets"]
    with pytest.raises(ValueError, match="Missing"):
        call(tmp_path, "begin", policy={"mentions": [tagged]})

    draft.write_bytes(b"new draft")
    hidden.rename(tmp_path / "restored.png")
    picked, = call(tmp_path, "begin", policy={"mentions": [tagged]})["picks"]
    assert picked["path"] == "restored.png"


def test_swapped_asset_names_keep_both_references(tmp_path):
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    assets = call(tmp_path, "adaptive_ui", action="state")["assets"]
    tags = sorted(assets, key=lambda a: a["path"])

    swap = first.rename(tmp_path / "swap.png")
    second.rename(first)
    swap.rename(second)
    picks = call(tmp_path, "begin", policy={"mentions": tags})["picks"]
    assert [a["path"] for a in picks] == ["b.png", "a.png"]


def test_moving_a_folder_keeps_distinct_tags_for_hard_links(tmp_path):
    folder = tmp_path / "inputs"
    folder.mkdir()
    (folder / "a.png").write_bytes(b"shared")
    (folder / "b.png").hardlink_to(folder / "a.png")
    tags = call(tmp_path, "adaptive_ui", action="state")["assets"]

    folder.rename(tmp_path / "archive")
    picks = call(tmp_path, "begin", policy={"mentions": tags})["picks"]
    assert [a["path"] for a in picks] == [a["path"].replace("inputs/", "archive/") for a in tags]


def test_renamed_asset_keeps_priority_over_a_removed_hard_link(tmp_path):
    current, old = tmp_path / "current.png", tmp_path / "old.png"
    current.write_bytes(b"shared")
    old.hardlink_to(current)
    call(tmp_path, "adaptive_ui", action="state")
    old.unlink()
    tagged, = call(tmp_path, "adaptive_ui", action="state")["assets"]

    current.rename(old)
    picked, = call(tmp_path, "begin", policy={"mentions": [tagged]})["picks"]
    assert picked["path"] == "old.png"


def test_replacing_an_asset_at_the_same_path_invalidates_its_version(tmp_path):
    draft = tmp_path / "draft.png"
    draft.write_bytes(b"original")
    tagged, = call(tmp_path, "adaptive_ui", action="state")["assets"]

    replacement = tmp_path / "next.png"
    replacement.write_bytes(b"replacement")
    replacement.replace(draft)
    current, = call(tmp_path, "adaptive_ui", action="state")["assets"]
    assert current["asset_id"] == tagged["asset_id"]
    assert current["version"] == tagged["version"] + 1
    with pytest.raises(ValueError, match="changed"):
        call(tmp_path, "begin", policy={"mentions": [tagged]})


def test_bindings_and_versions(tmp_path, model, monkeypatch):
    root = tmp_path
    for name in ["track.png", "car.png", "move.mp4"]:
        (root / name).write_bytes(b"media")
    with project(root) as state:
        refresh_assets(root, state)
        by_name = {a["name"]: a for a in state["assets"].values()}
        refs = [dict(by_name[k], id=k, role=r) for k, r in [("car", "vehicle"), ("move", "motion"), ("track", "location")]]
        bound = references(root, state, refs, None)
        parts = [{"ref": k} for k in ("move", "track", "car", "car")] + [" text"]
        prompt, _, unique = provider.compile_prompt(bound, parts, "reference")
        assert prompt.startswith("@Video1@Image2@Image1@Image1 text") and len(unique) == 3
        plain, labels, _ = provider.compile_prompt(bound[::-1], parts, "reference", lambda r, n: "subject:" + r["id"])
        assert "@Image" not in plain and labels["car"] == "subject:car"
        provider.check_inputs(provider.capabilities(), "reference", bound, 6, "16:9", 3)
        monkeypatch.setattr(provider.config, "video_model", lambda: "google/veo-3.1-lite")
        with pytest.raises(ValueError, match="Unsupported"):
            provider.check_inputs(provider.capabilities(), "reference", bound, 6, "16:9", 1)
        (root / "car.png").rename(root / "new.png")
        refresh_assets(root, state)
        assert references(root, state, refs, None)[0]["path"] == "new.png"
        (root / "new.png").write_bytes(b"changed")
        refresh_assets(root, state)
        with pytest.raises(ValueError, match="changed"):
            references(root, state, refs, None)
        with pytest.raises(ValueError):
            references(root, state, [dict(refs[1], asset_id="other")], None)
    assert not model


def test_no_quota_required_and_resume_does_not_rebill(tmp_path, model):
    prepare(tmp_path)
    request = dict(mode="text", shot_ids=[3], scene="scene_0", duration=6, prompt_parts=["A race"])
    assert "limits" not in call(tmp_path, "adaptive_ui", action="state")
    with pytest.raises(ValueError, match="consecutive"):
        call(tmp_path, "generate_video", **dict(request, shot_ids=[3, 1]))
    with pytest.raises(ValueError, match="references"):
        call(tmp_path, "generate_video", **dict(request, mode="reference"))
    assert not model
    with pytest.raises(ValueError, match="resume_video"):
        call(tmp_path, "generate_video", **request)
    with pytest.raises(ValueError, match="unresolved"):
        call(tmp_path, "generate_video", **request)
    take = call(tmp_path, "adaptive_ui", action="state")["takes"][0]
    call(tmp_path, "begin")
    with pytest.raises(ValueError, match="resume_video"):
        call(tmp_path, "resume_video", take=take["id"])
    assert len(model) == 1 and "input_references" not in model[0]


def test_frames_authorization_and_terminal_failure(tmp_path, model, monkeypatch):
    from PIL import Image
    import tools.video_generator_openrouter_api as api
    prepare(tmp_path)
    for i in range(402):
        (tmp_path / f"file{i}.png").touch()
    Image.new("RGB", (320, 180), "blue").save(tmp_path / "last.png")
    assets = call(tmp_path, "adaptive_ui", action="state")["assets"]
    assert len(assets) == 403
    frame = dict(next(a for a in assets if a["name"] == "last"), role="last_frame", id="end")
    args = dict(mode="frames", references=[frame], prompt_parts=["race"], duration=6,
                scene="scene_0", shot_ids=[3])
    with pytest.raises(ValueError, match="authorized"):
        call(tmp_path, "generate_video", **args)
    assert not model
    call(tmp_path, "begin", policy={"share": True})

    async def failed(*args, **kwargs):
        return 200, {"status": "cancelled"}

    monkeypatch.setattr(api, "_get_json", failed)
    with pytest.raises(ValueError, match="cancelled"):
        call(tmp_path, "generate_video", **args)
    assert len(model) == 1 and "input_references" not in model[0]
    assert model[0]["frame_images"][0]["frame_type"] == "last_frame"
    assert call(tmp_path, "adaptive_ui", action="state")["takes"][0]["status"] == "failed"


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires the Linux code sandbox")
def test_image_codegen_local_and_import(tmp_path, model, monkeypatch):
    from PIL import Image
    import tools.image_generator_openrouter_api as api
    monkeypatch.setenv("VIMAX_IMAGE_API_KEY", "test-only")
    monkeypatch.setenv("VIMAX_IMAGE_MODEL", "openai/gpt-image-2")
    monkeypatch.setenv("VIMAX_IMAGE_BASE_URL", provider.ROUTER)
    submitted = []
    buffer = BytesIO()
    Image.new("RGB", (320, 180), "orange").save(buffer, format="PNG")

    async def image(url, **kwargs):
        submitted.append(kwargs["payload"])
        return 200, {"data": [{"b64_json": base64.b64encode(buffer.getvalue()).decode()}]}

    monkeypatch.setattr(api, "_post_json", image)
    prepare(tmp_path)
    entry = "adaptive/paint.sh"
    call(tmp_path, "write_file", path=entry, content="ffmpeg -v error -y -f lavfi -i color=red:s=320x180:d=1 -threads 2 /out/video.mp4")
    call(tmp_path, "bash", command=f"bash {entry}", path="adaptive/scene_0/shots/3/video.mp4")
    call(tmp_path, "generate_image", path="adaptive/paint.png", prompt="orange")
    call(tmp_path, "generate_image", path="adaptive/paint2.png", prompt="other")
    call(tmp_path, "write_file", path=entry, content="ffmpeg -v error -y -loop 1 -i adaptive/paint.png -t 1 -pix_fmt yuv420p -threads 2 /out/video.mp4")
    call(tmp_path, "bash", command=f"bash {entry}", path="adaptive/scene_0/shots/8/video.mp4", hybrid=True)
    state = call(tmp_path, "adaptive_ui", action="state")
    asset = next(a for a in state["assets"] if a["type"] == "video")
    call(tmp_path, "import_video", path="adaptive/scene_0/shots/1/video.mp4", asset=asset)
    call(tmp_path, "compose_video")
    state = call(tmp_path, "adaptive_ui", action="state")
    assert len(submitted) == 2 and not model
    assert [t["method"] for t in state["takes"]] == ["Code", "Hybrid", "Imported"]
    assert probe_video(tmp_path, tmp_path / "adaptive/final_video.mp4")[1] == 3


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires the Linux code sandbox")
def test_camera_reference_previs_can_resume_without_changing_shots(tmp_path, model, monkeypatch):
    from PIL import Image
    import tools.video_generator_openrouter_api as api

    call(tmp_path, "begin")
    Image.new("RGB", (320, 180), "red").save(tmp_path / "source.png")
    frame = dict(call(tmp_path, "adaptive_ui", action="state")["assets"][0], id="scene", role="first_frame")
    args = dict(first_frame=frame, first_description="Street", second_description="Overhead", duration=4)
    tool = "derive_camera_view"
    with pytest.raises(ValueError, match="authorized"):
        call(tmp_path, tool, **args)
    assert not model
    call(tmp_path, "begin", policy={"mentions": [frame]})
    with pytest.raises(ValueError, match="resume_video"):
        call(tmp_path, tool, **args)
    assert len(model) == 1 and model[0]["frame_images"][0]["frame_type"] == "first_frame"
    assert "Overhead" in model[0]["prompt"]
    pending, = call(tmp_path, "begin")["pending"]
    path = "adaptive/previs/solid.mp4"
    call(tmp_path, "bash", path=path, command="ffmpeg -v error -y -f lavfi -i color=red:s=320x180:d=4 -threads 2 /out/video.mp4")
    monkeypatch.setattr(api, "_get_bytes", AsyncMock(return_value=(200, (tmp_path / path).read_bytes())))
    result = call(tmp_path, "resume_video", take=pending["id"])
    assert "3.960s" in result["text"] and "image" in result
    state = call(tmp_path, "adaptive_ui", action="state")
    assert not state["selected"] and not state["stale"]
    assert state["takes"][0]["status"] == "ready" and len(model) == 1
    with pytest.raises(ValueError, match="resumable"):
        call(tmp_path, "resume_video", take=pending["id"])


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires the Linux code sandbox")
def test_shared_cut_and_retake(tmp_path, model, monkeypatch):
    import tools.video_generator_openrouter_api as api
    root = tmp_path
    prepare(root)
    entry = "adaptive/race.sh"
    program = ("ffmpeg -v error -y -filter_complex_threads 2 " +
               " ".join(f"-f lavfi -i color={c}:s=320x180:r=30:d={t}" for c, t in
                        [("red", 1), ("green", 2), ("blue", 3)]) +
               " -filter_complex '[0:v][1:v][2:v]concat=n=3:v=1:a=0' -threads 2 /out/video.mp4")
    call(root, "write_file", path=entry, content=program)
    path = "adaptive/previs/race.mp4"
    call(root, "bash", command=f"bash {entry}", path=path)
    assert not (root / "adaptive/final_video.mp4").exists()
    cuts = json.loads(call(root, "detect_shot_boundaries", path=path)["text"])
    assert cuts["suggested_cuts"] == [1, 3]
    from PIL import Image
    result = call(root, "derive_camera_view", path=path)
    with Image.open(root / result["text"].split()[0]) as image:
        r, g, b = image.getpixel((0, 0))[:3]
        assert g > r and g > b
    assert "3.500s" in call(root, "derive_camera_view", path=path, seconds=3.5)["text"]
    with pytest.raises(ValueError, match="inside"):
        call(root, "derive_camera_view", path=path, seconds=6)
    assert not model and not call(root, "adaptive_ui", action="state")["takes"]

    async def download(url, **kwargs):
        return 200, (root / path).read_bytes()

    original = provider._media_url

    async def media(model, ref):
        if ref["type"] == "video":
            assert ref["path"] == path
            return "https://storage.invalid/test?signature=secret"
        return await original(model, ref)

    monkeypatch.setattr(api, "_get_bytes", download)
    monkeypatch.setattr(provider, "_media_url", media)
    Image.new("RGB", (120, 120), "red").save(root / "car.png")
    assets = call(root, "adaptive_ui", action="state")["assets"]
    refs = [dict(next(a for a in assets if a["path"] == p), id=k, role=r)
            for p, k, r in [(path, "race", "previs"), ("car.png", "car", "vehicle")]]
    call(root, "begin", policy={"mentions": refs})
    args = dict(mode="reference", shot_ids=[3, 8, 1], scene="scene_0", duration=6,
                shots=[dict(seconds=2, camera="pan", action="race", transition="cut")] * 3,
                references=refs, prompt_parts=[{"ref": "car"}, " follows ", {"ref": "race"}])
    with pytest.raises(ValueError, match="authorized"):
        call(root, "generate_video", **dict(args, references=[refs[0], dict(refs[1], role="location")]))
    call(root, "generate_video", **args)
    assert len(model) == 1
    assert [r["type"] for r in model[0]["input_references"]] == ["video_url", "image_url"]
    assert "frame_images" not in model[0] and model[0]["prompt"].startswith("@Image1 follows @Video1")
    metadata = (root / ".adaptive/index.json").read_text()
    assert not any(s in metadata for s in ["signature=secret", "base64,", "test-only"])
    pending = call(root, "adaptive_ui", action="state")
    assert not pending["selected"] and pending["takes"][0]["status"] == "review"
    take = pending["takes"][0]["id"]
    with pytest.raises(ValueError):
        call(root, "adaptive_ui", action="confirm", reviewed=True, take=take, cuts=[2])
    state = call(root, "adaptive_ui", action="confirm", reviewed=True, take=take, cuts=[1, 3])
    keys = list(state["selected"])
    original = next(a for a in state["assets"] if a["path"].endswith("/1.mp4"))
    def clip(key):
        return root / "adaptive" / key / "video.mp4"
    assert [probe_video(root, clip(k))[1] for k in keys] == [1, 2, 3]
    call(root, "compose_video")
    assert probe_video(root, root / "adaptive/final_video.mp4")[1] == 6
    before = [clip(k).read_bytes() for k in keys]
    call(root, "adaptive_ui", action="lock", key=keys[0], locked=True)
    with pytest.raises(ValueError, match="ocked"):
        call(root, "bash", command=f"bash {entry}", path=f"adaptive/{keys[0]}/video.mp4")
    call(root, "bash", command=f"bash {entry}", path=f"adaptive/{keys[1]}/video.mp4")
    assert original in call(root, "adaptive_ui", action="state")["assets"]
    with pytest.raises(ValueError, match="locked"):
        call(root, "write_file", path="adaptive/scene_0/storyboard.json", content="[]")
    with pytest.raises(ValueError):
        call(root, "write_file", path=f"adaptive/takes/{take}/story.md", content="bad")
    assert clip(keys[0]).read_bytes() == before[0] and clip(keys[2]).read_bytes() == before[2]
    assert clip(keys[1]).read_bytes() != before[1]
    call(root, "adaptive_ui", action="select", key=keys[1], take=take)
    assert clip(keys[1]).read_bytes() == before[1]
    assert (root / "adaptive/takes" / take / "source.mp4").read_bytes() == (root / path).read_bytes()
