import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from agent_runtime.shot_actions import ActionError, render, run


@pytest.fixture
def project(tmp_path):
    root = tmp_path / ".working_dir" / "film"
    shot = root / "idea2video/scene_1/shots/0"
    shot.mkdir(parents=True)
    (shot / "shot_description.json").write_text(json.dumps({"idx": 0, "visual_desc": "Sunrise", "motion_desc": "Pan", "audio_desc": "Wind"}))
    (shot / "first_frame.png").write_bytes(b"original frame")
    (shot / "video.mp4").write_bytes(b"original clip")
    return tmp_path, root, shot


def test_edit_changes_only_requested_prose_and_rejects_stale_draft(project):
    workspace, root, shot = project
    req = dict(action="edit", sessionId="film", shot=str(shot.relative_to(root)), file="shot_description.json",
               changes={"visual_desc": "Blue hour"}, original={"visual_desc": "Sunrise"})
    asyncio.run(run(workspace, req))
    doc = json.loads((shot / req["file"]).read_text())
    assert doc == dict(idx=0, visual_desc="Blue hour", motion_desc="Pan", audio_desc="Wind")
    with pytest.raises(ActionError, match="changed"):
        asyncio.run(run(workspace, req))
    with pytest.raises(ActionError, match="Invalid shot field"):
        asyncio.run(run(workspace, {**req, "changes": {"idx": "12"}}))


def test_shot_paths_stay_in_project(project):
    workspace, root, shot = project
    req = dict(action="edit", sessionId="film", shot="../x", file="shot_description.json")
    with pytest.raises(ActionError):
        asyncio.run(run(workspace, req))
    (shot / "first_frame_selector_output.json").symlink_to(workspace / "private")
    with pytest.raises(ActionError, match="symbolic link"):
        asyncio.run(run(workspace, {**req, "shot": str(shot.relative_to(root)), "file": "first_frame_selector_output.json"}))


def output(payload):
    return Mock(fmt="bytes", save=lambda path: Path(path).write_bytes(payload))


def test_regenerate_image_uses_saved_prompt_and_only_replaces_keyframe(project):
    workspace, root, shot = project
    (shot / "first_frame_selector_output.json").write_text(json.dumps({"text_prompt": "Moonlit", "reference_image_path_and_text_pairs": []}))
    generator = Mock(generate_single_image=AsyncMock(return_value=output(b"new image")))
    with patch("agent_runtime.config.image_num_candidates", return_value=1), patch("agent_runtime.vimax_adapters._build_image_generator", return_value=generator) as build_img:
        asyncio.run(render(root, shot, "image", "16:9", workspace))
    build_img.assert_called_once_with(workspace)
    assert "Moonlit" in generator.generate_single_image.await_args.kwargs["prompt"]
    assert (shot / "first_frame.png").read_bytes() == b"new image"
    assert (shot / "video.mp4").read_bytes() == b"original clip"


def test_clip_uses_current_inputs_and_retains_previous_take_on_failure(project):
    workspace, root, shot = project
    generator = Mock(generate_single_video=AsyncMock(side_effect=[output(b""), output(b"new clip")]))
    with patch("agent_runtime.vimax_adapters._build_video_generator", return_value=generator) as build_vid:
        with pytest.raises(ActionError, match="empty"):
            asyncio.run(render(root, shot, "video", "16:9", workspace))
        assert (shot / "video.mp4").read_bytes() == b"original clip"
        asyncio.run(render(root, shot, "video", "16:9", workspace))
    assert build_vid.call_args_list[0].args == (workspace,)
    assert generator.generate_single_video.await_args.kwargs == {
        "prompt": "Pan\nWind", "reference_image_paths": [str(shot / "first_frame.png")], "aspect_ratio": "16:9",
    }
    assert (shot / "first_frame.png").read_bytes() == b"original frame"
    assert (shot / "video.mp4").read_bytes() == b"new clip"


def test_retake_uses_new_candidates_and_configured_selector(project):
    from PIL import Image
    from interfaces import ImageOutput

    workspace, root, shot = project
    images = [ImageOutput("pil", "png", Image.new("RGB", (16, 9), (i, 0, 0))) for i in (1, 2)]
    generator = Mock(generate_single_image=AsyncMock(side_effect=images))
    with patch("agent_runtime.config.image_num_candidates", return_value=2), \
         patch("agent_runtime.vimax_adapters._build_image_generator", return_value=generator), \
         patch("agent_runtime.vimax_adapters._build_chat_model", return_value=object()), \
         patch("agents.best_image_selector.BestImageSelector.select", new_callable=AsyncMock, return_value=Mock(best_image_index=1, reason="Composition")) as select:
        asyncio.run(render(root, shot, "image", "16:9", workspace))
    assert generator.generate_single_image.await_count == 2
    select.assert_awaited_once()
    with Image.open(shot / "first_frame.png") as result:
        assert result.getpixel((0, 0)) == (2, 0, 0)
    assert not list(shot.glob(".retake-*"))
