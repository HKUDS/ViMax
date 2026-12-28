import asyncio
import json
import shutil
from unittest.mock import AsyncMock

from PIL import Image
import pytest

from agent_runtime.experimental import dispatch
from agent_runtime.session_index import SessionIndex


@pytest.fixture
def project(tmp_path):
    index = SessionIndex(tmp_path)
    session = index.create(project_name="Experiment")["session_id"]

    def tool(name, **args):
        return asyncio.run(dispatch(index, dict(sessionId=session, name=name, args=args)))

    return index.working_dir(session), tool


def test_current_project_only(project):
    root, tool = project
    tool("write_file", path="experimental/script.md", content="One")
    tool("write_file", path="experimental/script.md", content="Two")
    assert tool("read_file", path="experimental/script.md")["text"] == "Two"
    for path in ["idea2video/story.txt", "experimental/../script.txt", "/tmp/scene.py",
                 "experimental/.pi/settings.json", "experimental/final_video.mp4"]:
        with pytest.raises(ValueError):
            tool("write_file", path=path, content="{}")
    (root / "experimental/link").symlink_to(root / "idea2video", target_is_directory=True)
    with pytest.raises(ValueError):
        tool("write_file", path="experimental/link/script.txt", content="bad")
    with pytest.raises(ValueError):
        tool("read_file", path="../other/user.md")
    with pytest.raises(ValueError):
        tool("vimax_render_video")


@pytest.mark.parametrize("media", [
    "scene_0/shots/0/first_frame.png", "scene_0/shots/0/video.mp4", "final_video.mp4",
    "still.JPEG", "animation.gif", "clip.webm", "clip.mov",
])
def test_project_ratio_locks_after_rendering(project, media):
    root, tool = project
    tool("write_file", path="experimental/script.md", content="A sunrise.")
    (root / "uploads").mkdir()
    (root / "uploads/ref.png").touch()
    assert tool("begin", aspectRatio="9:16")["ratio"] == "9:16"

    rendered = root / "experimental" / media
    rendered.parent.mkdir(parents=True, exist_ok=True)
    rendered.touch()
    with pytest.raises(ValueError, match="already has rendered media"):
        tool("begin", aspectRatio="16:9")
    assert tool("begin")["ratio"] == "9:16"
    assert tool("begin", aspectRatio="9:16")["ratio"] == "9:16"


@pytest.mark.parametrize("path", [".render-stopped/video.mp4", ".cover.png.thumb.jpg", "clip.mp4/script.py"])
def test_scratch_files_and_directories_do_not_lock_the_ratio(project, path):
    root, tool = project
    scratch = root / "experimental" / path
    scratch.parent.mkdir(parents=True)
    scratch.touch()
    assert tool("begin", aspectRatio="9:16")["ratio"] == "9:16"


def test_linked_media_does_not_lock_the_ratio(project):
    root, tool = project
    uploads = root / "uploads"
    uploads.mkdir()
    (uploads / "ref.png").touch()
    output = root / "experimental"
    output.mkdir()
    (output / "ref.png").symlink_to(uploads / "ref.png")
    (output / "refs").symlink_to(uploads, target_is_directory=True)
    assert tool("begin", aspectRatio="9:16")["ratio"] == "9:16"


def test_optional_planning_steps_accept_agent_revisions(project, monkeypatch):
    from agents import Screenwriter, CharacterExtractor, StoryboardArtist
    from agent_runtime import vimax_adapters

    root, tool = project
    monkeypatch.setattr(vimax_adapters, "_build_chat_model", lambda: object())
    monkeypatch.setattr(Screenwriter, "write_script_based_on_story", AsyncMock(return_value=["first draft"]))
    monkeypatch.setattr(CharacterExtractor, "extract_characters", AsyncMock(return_value=[]))
    design = AsyncMock(return_value=[{"idx": 0, "description": "Revised scene"}])
    monkeypatch.setattr(StoryboardArtist, "design_storyboard", design)
    tool("generate_script", story="A day", path="experimental/script.json")
    tool("write_file", path="experimental/script.json", content='["At night"]')
    tool("design_characters", script="At night", path="experimental/characters.json")
    tool("generate_storyboard", script="At night", characters="experimental/characters.json",
         path="experimental/scene_0/storyboard.json", requirements="One shot")
    design.assert_awaited_once_with("At night", [], "One shot")
    assert json.loads((root / "experimental/scene_0/storyboard.json").read_text())[0]["idx"] == 0


def test_image_references_and_failed_retake(project, monkeypatch):
    from agent_runtime import vimax_adapters
    from interfaces.image_output import ImageOutput

    root, tool = project
    (root / "uploads").mkdir()
    src = root / "uploads/ref.png"
    Image.new("RGB", (80, 45), "red").save(src)
    generator = AsyncMock()
    generator.generate_single_image.return_value = ImageOutput(fmt="pil", ext="png", data=Image.open(src))
    monkeypatch.setattr(vimax_adapters, "_build_image_generator", lambda: generator)
    monkeypatch.setattr(vimax_adapters, "_build_video_generator", lambda: pytest.fail("Video provider called"))
    args = dict(path="experimental/scene_0/shots/1/first_frame.png", references=["uploads/ref.png"], prompt="Revise")
    assert tool("generate_image", **args)["image"].startswith("data:image/jpeg;base64,")
    assert (root / args["path"]).with_name(".first_frame.png.thumb.jpg").is_file()
    assert generator.generate_single_image.await_args.kwargs["reference_image_paths"] == [str(src)]
    before = (root / args["path"]).read_bytes()
    generator.generate_single_image.side_effect = RuntimeError("provider failed")
    with pytest.raises(RuntimeError):
        tool("generate_image", **{**args, "references": []})
    assert (root / args["path"]).read_bytes() == before


def write_plan(tool, cast=None):
    tool("write_file", path="experimental/script.md", content="The sun rises.")
    tool("write_file", path="experimental/characters.json", content=json.dumps(cast or []))
    tool("write_file", path="experimental/scene_0/storyboard.json",
         content='[{"idx":0,"visual_desc":"The first ray of light."}]')


def test_storyboard_is_required_but_not_the_planning_tools(project):
    root, tool = project
    entry = "experimental/scene.sh"
    shot = "experimental/scene_0/shots/0/video.mp4"
    tool("write_file", path=entry, content="exit 1")
    with pytest.raises(ValueError, match="storyboard"):
        tool("bash", command=f"bash {entry}", path="experimental/final_video.mp4")
    write_plan(tool, [{"name": "Keeper"}])
    with pytest.raises(ValueError, match="character_portraits/0"):
        tool("bash", command=f"bash {entry}", path=shot)
    with pytest.raises(ValueError, match="listed shot"):
        tool("bash", command=f"bash {entry}", path="experimental/other.mp4")
    write_plan(tool)
    with pytest.raises(ValueError, match="shots/0/video.mp4"):
        tool("bash", command=f"bash {entry}", path="experimental/final_video.mp4")
    board = "experimental/scene_0/storyboard.json"
    before = (root / board).read_text()
    for broken in ['{}', '[{"idx":0,"visual_desc":" "}]', '[{"idx":0,"description":"A"},{"idx":0,"description":"B"}]']:
        with pytest.raises(ValueError):
            tool("write_file", path=board, content=broken)
    assert (root / board).read_text() == before
    tool("write_file", path=board, content='[{"idx":2,"description":"New ending"}]')
    with pytest.raises(ValueError, match="listed shot"):
        tool("bash", command=f"bash {entry}", path=shot)


def test_no_host_shell_fallback(project, monkeypatch):
    root, tool = project
    monkeypatch.setenv("PATH", "")
    write_plan(tool)
    tool("write_file", path="experimental/scene.sh", content="touch SHOULD_NOT_RUN")
    with pytest.raises(ValueError, match="bubblewrap"):
        tool("bash", command="bash experimental/scene.sh", path="experimental/scene_0/shots/0/video.mp4")
    assert not (root / "SHOULD_NOT_RUN").exists()


@pytest.mark.skipif(not shutil.which("bwrap"), reason="Needs Linux user namespaces")
def test_bash_commands_before_planning(project, monkeypatch):
    root, tool = project
    monkeypatch.setenv("VIMAX_LLM_API_KEY", "not-for-the-shell")
    command = 'test -z "$VIMAX_LLM_API_KEY" && ! touch /project/probe && pwd && printf ok >&2; exit 7'
    result = tool("bash", command=command)
    assert result["exitCode"] == 7
    assert "/project\nok" in result["text"]
    assert not (root / "probe").exists()
    with pytest.raises(ValueError, match="timeout"):
        tool("bash", command="exit 0", timeout=999)


@pytest.mark.skipif(not shutil.which("bwrap"), reason="Needs Linux user namespaces and FFmpeg")
def test_hermetic_render_and_preview(project, monkeypatch):
    root, tool = project
    write_plan(tool, [{"idx": 0, "name": "Sun"}])
    portrait = "experimental/character_portraits/0/portrait.png"
    tool("write_file", path="experimental/sun.sh",
         content="ffmpeg -v error -y -f lavfi -i color=orange:s=80x80 -frames:v 1 -threads 2 /out/image.png")
    assert tool("render_image", entry="experimental/sun.sh", path=portrait)["image"]
    tool("write_file", path="experimental/broken.sh", content="echo bad > /out/image.png")
    with pytest.raises(ValueError, match="PNG"):
        tool("render_image", entry="experimental/broken.sh", path=portrait)
    with Image.open(root / portrait) as image:
        assert image.size == (80, 80)
    monkeypatch.setenv("VIMAX_LLM_API_KEY", "not-for-the-renderer")
    source = """test -z "${VIMAX_LLM_API_KEY:-}"
test ! -e /project/../configs
! touch /project/experimental/bad
ffmpeg -loglevel error -y -f lavfi -i testsrc2=s=320x180:d=1 -threads 2 -pix_fmt yuv420p /out/video.mp4
"""
    entry, path = "experimental/scene.sh", "experimental/final_video.mp4"
    tool("write_file", path=entry, content=source)
    clip = "experimental/scene_0/shots/0/video.mp4"
    tool("bash", command=f"bash {entry}", path=clip)
    with Image.open((root / clip).with_name("preview.png")) as image:
        assert image.width > 0
    tool("write_file", path=entry, content=f"ffmpeg -y -i {clip} -c copy /out/video.mp4")
    movie = tool("bash", command=f"bash {entry}", path=path)
    assert (root / path).with_name(".final_video.mp4.thumb.jpg").is_file()
    assert "320x180" in movie["text"] and movie["image"].startswith("data:image/jpeg;base64,")
    assert movie["text"].endswith(tool("preview_render", path=path)["text"])
    assert not (root / "experimental/bad").exists()
    previous = (root / path).read_bytes()
    tool("write_file", path=entry, content="echo not-a-movie >/out/video.mp4")
    with pytest.raises(ValueError):
        tool("bash", command=f"bash {entry}", path=path)
    assert (root / path).read_bytes() == previous
