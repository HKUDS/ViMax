"""Offline Adaptive acceptance: real provider serialization; no external requests."""
import asyncio
import base64
from io import BytesIO
import json
import shutil

import pytest

from agent_runtime import adaptive, adaptive_provider as provider
from agent_runtime.adaptive_store import project, refresh_assets, references
from agent_runtime.experimental_render import probe_video


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(provider.config, "video_base_url", lambda: provider.ROUTER)
    monkeypatch.setattr(provider.config, "video_model", lambda: "alibaba/happywan")
    monkeypatch.setattr(provider.config, "video_api_key", lambda: "test-only")
    monkeypatch.setenv("VIMAX_ADAPTIVE_UPLOAD_URL", "https://upload.invalid")
    monkeypatch.setenv("VIMAX_VIDEO_POLL_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("VIMAX_ADAPTIVE_MAX_VIDEOS", "2")
    monkeypatch.setenv("VIMAX_ADAPTIVE_MAX_IMAGES", "1")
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


def test_budget_and_resume(tmp_path, model):
    prepare(tmp_path)
    request = dict(mode="text", shot_ids=[3], scene="scene_0", duration=6, prompt_parts=["A race"])
    with pytest.raises(ValueError, match="remaining"):
        call(tmp_path, "generate_video", **request)
    with pytest.raises(ValueError, match="remaining"):
        call(tmp_path, "generate_image", path="adaptive/demo.png", prompt="Demo")
    call(tmp_path, "begin", policy={"videos": 1})
    with pytest.raises(ValueError, match="consecutive"):
        call(tmp_path, "generate_video", **dict(request, shot_ids=[3, 1]))
    with pytest.raises(ValueError, match="references"):
        call(tmp_path, "generate_video", **dict(request, mode="reference"))
    assert not model
    with pytest.raises(ValueError, match="resume_video"):
        call(tmp_path, "generate_video", **request)
    with pytest.raises(ValueError, match="remaining"):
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
    call(tmp_path, "begin", policy={"videos": 1})
    with pytest.raises(ValueError, match="authorized"):
        call(tmp_path, "generate_video", **args)
    assert not model
    call(tmp_path, "begin", policy={"share": True, "videos": 1})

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
    from agent_runtime import vimax_adapters as adapters
    monkeypatch.setattr(adapters, "image_api_key", lambda: "test-only")
    monkeypatch.setattr(adapters, "image_model", lambda: "openai/gpt-image-2")
    monkeypatch.setattr(adapters, "image_base_url", lambda: provider.ROUTER)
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
    call(tmp_path, "render_code", entry=entry, path="adaptive/scene_0/shots/3/video.mp4")
    call(tmp_path, "begin", policy={"images": 1})
    call(tmp_path, "generate_image", path="adaptive/paint.png", prompt="orange")
    with pytest.raises(ValueError, match="remaining"):
        call(tmp_path, "generate_image", path="adaptive/paint2.png", prompt="other")
    call(tmp_path, "write_file", path=entry, content="ffmpeg -v error -y -loop 1 -i adaptive/paint.png -t 1 -pix_fmt yuv420p -threads 2 /out/video.mp4")
    call(tmp_path, "render_code", entry=entry, path="adaptive/scene_0/shots/8/video.mp4", hybrid=True)
    state = call(tmp_path, "adaptive_ui", action="state")
    asset = next(a for a in state["assets"] if a["type"] == "video")
    call(tmp_path, "import_video", path="adaptive/scene_0/shots/1/video.mp4", asset=asset)
    call(tmp_path, "compose_video")
    state = call(tmp_path, "adaptive_ui", action="state")
    assert len(submitted) == 1 and not model
    assert [t["method"] for t in state["takes"]] == ["Code", "Hybrid", "Imported"]
    assert probe_video(tmp_path, tmp_path / "adaptive/final_video.mp4")[1] == 3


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
    call(root, "render_code", entry=entry, path=path)
    assert not (root / "adaptive/final_video.mp4").exists()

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
    from PIL import Image
    Image.new("RGB", (120, 120), "red").save(root / "car.png")
    assets = call(root, "adaptive_ui", action="state")["assets"]
    refs = [dict(next(a for a in assets if a["path"] == p), id=k, role=r)
            for p, k, r in [(path, "race", "previs"), ("car.png", "car", "vehicle")]]
    call(root, "begin", policy={"videos": 1, "mentions": refs})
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
        call(root, "render_code", entry=entry, path=f"adaptive/{keys[0]}/video.mp4")
    call(root, "render_code", entry=entry, path=f"adaptive/{keys[1]}/video.mp4")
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
