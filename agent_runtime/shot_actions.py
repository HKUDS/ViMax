"""Single-shot artifact actions for the local web bridge."""

import asyncio
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


class ActionError(ValueError):
    pass


def contained(root, path):
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or resolved != path:
        raise ActionError("This file is outside the project or is a symbolic link.")
    return resolved


def read_doc(root, path):
    path = contained(root, path)
    if not path.is_file():
        raise ActionError("The required shot file is not available yet.")
    return json.loads(path.read_text(encoding="utf-8"))


def edit(root, shot, request):
    name = request.get("file")
    fields = {
        "shot_description.json": {"visual_desc", "audio_desc", "motion_desc", "ff_desc", "lf_desc", "variation_reason"},
        "first_frame_selector_output.json": {"text_prompt"},
        "last_frame_selector_output.json": {"text_prompt"},
    }
    if name not in fields:
        raise ActionError("This file is read-only.")
    target = shot / name
    doc = read_doc(root, target)
    changes, original = request.get("changes"), request.get("original")
    if not isinstance(changes, dict) or not changes or not isinstance(original, dict):
        raise ActionError("No editable fields supplied.")
    for key, value in changes.items():
        if key not in fields[name] or not isinstance(doc.get(key), str) or not isinstance(value, str) or not value.strip() or len(value) > 24000:
            raise ActionError("Invalid shot field.")
        if doc[key] != original.get(key):
            raise ActionError("This file changed. Reopen it before saving.")
    with TemporaryDirectory(dir=shot, prefix=".edit-") as tmp:
        out = Path(tmp) / name
        out.write_text(json.dumps({**doc, **changes}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        out.replace(target)


def frame(root, shot, stem):
    for ext in ("png", "jpg", "jpeg", "webp"):
        p = contained(root, shot / (stem + "." + ext))
        if p.is_file():
            return str(p)
    return None


async def render(root, shot, kind, ratio, workspace):
    from .vimax_adapters import _build_chat_model, _build_image_generator, _build_video_generator
    from .config import image_num_candidates
    from pipelines.script2video_pipeline import Script2VideoPipeline

    desc = read_doc(root, shot / "shot_description.json")
    target = contained(root, shot / ("first_frame.png" if kind == "image" else "video.mp4"))
    first = frame(root, shot, "first_frame")
    with TemporaryDirectory(dir=shot, prefix=".retake-") as temp:
        scratch = Path(temp)
        if kind == "video":
            if not first:
                raise ActionError("Generate the keyframe before the clip.")
            refs = [first]
            if desc.get("variation_type") in {"medium", "large"}:
                last = frame(root, shot, "last_frame")
                if not last:
                    raise ActionError("The clip requires a last frame. Finish the initial render first.")
                refs.append(last)
            prompt = "\n".join(filter(None, (desc.get("motion_desc"), desc.get("audio_desc"))))
            if not prompt.strip():
                raise ActionError("The shot has no motion or audio description.")
            output = await _build_video_generator(workspace).generate_single_video(prompt=prompt, reference_image_paths=refs, aspect_ratio=ratio)
        else:
            visual = desc.get("ff_desc") or desc.get("visual_desc")
            if not visual:
                raise ActionError("The shot has no first-frame description.")
            selector = contained(root, shot / "first_frame_selector_output.json")
            pairs = []
            text_prompt = ""
            if selector.is_file():
                doc = read_doc(root, selector)
                text_prompt = doc.get("text_prompt", "")
                for source, label in doc.get("reference_image_path_and_text_pairs", []):
                    p = contained(root, (shot.parent.parent if str(source).startswith("shots/") else workspace) / source)
                    if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or not p.is_file():
                        raise ActionError("A saved image reference is missing.")
                    pairs.append((str(p), label))
            elif first:
                pairs.append((first, "Previous keyframe; preserve the subjects and camera setup."))
            else:
                raise ActionError("Render the initial keyframe or plan its image references first.")
            notes = [desc.get("visual_desc"), text_prompt, visual]
            prompt = "\n".join([*(f"Image {i}: {label}" for i, (_, label) in enumerate(pairs)), *dict.fromkeys(filter(None, notes))])
            count = image_num_candidates(workspace)
            generator = _build_image_generator(workspace)
            paths = [p for p, _ in pairs]
            if count == 1:
                from tools.image_orientation import check_keyframe_shape, keyframe_options
                output = await generator.generate_single_image(prompt=prompt, reference_image_paths=paths, **keyframe_options(ratio))
                if output.fmt == "pil":
                    check_keyframe_shape(*output.data.size, ratio)
            else:
                pipeline = Script2VideoPipeline(_build_chat_model(workspace), generator, None, str(scratch),
                                                num_image_candidates=count, aspect_ratio=ratio)
                output = await pipeline.generate_and_select_best_image(prompt, paths, pairs, visual)
        out = scratch / target.name
        output.save(str(out))
        if not out.is_file() or not out.stat().st_size:
            raise ActionError("The provider returned an empty file. The previous take was kept.")
        out.replace(target)


async def run(workspace, request):
    session, directory = request.get("sessionId", ""), request.get("shot", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,95}", session) or not re.fullmatch(
        r"(script2video|idea2video/scene_[0-9]+|novel2video/videos/event_[0-9]+/scene_[0-9]+)/shots/[0-9]+", directory
    ):
        raise ActionError("Invalid project or shot.")
    root = contained(workspace, workspace / ".working_dir" / session)
    shot = contained(root, root / directory)
    if not shot.is_dir():
        raise ActionError("The shot files have not been generated yet.")
    operation = request.get("action")
    if operation == "edit":
        return edit(root, shot, request)
    if operation not in {"image", "video"}:
        raise ActionError("Unknown shot action.")
    from .session_index import SessionIndex
    from .framing import check_ratio
    record = SessionIndex(workspace).get(session)
    if not record:
        raise ActionError("Project not found.")
    ratio = record.get("aspect_ratio", "16:9")
    check_ratio(ratio, workspace)
    await render(root, shot, operation, ratio, workspace)


if __name__ == "__main__":
    try:
        asyncio.run(run(Path.cwd().resolve(), json.load(sys.stdin)))
    except ActionError as exc:
        print("SHOT_ACTION_ERROR " + json.dumps(str(exc)), flush=True)
        sys.exit(2)
