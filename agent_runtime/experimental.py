"""Project-scoped Pi tools. Only Adaptive may dispatch to a video provider."""

import asyncio
import base64
from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from . import config
from .session_index import SessionIndex

TEXT = {".txt", ".md", ".json", ".py", ".cpp", ".h", ".sh", ".glsl", ".svg"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp"}


def project_file(root, name, suffixes, *, write=False, scope="experimental"):
    rel = Path(name)
    if (rel.is_absolute() or rel.suffix.lower() not in suffixes or len(rel.parts) > 12
            or any(p.startswith(".") for p in rel.parts)
            or (write and rel.parts[0] != scope)):
        raise ValueError(f"Use a project-relative filename. Save only under {scope}/.")
    path = root / rel
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Links are not project files.")
    if write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not path.is_file():
        raise ValueError(f"Missing project file: {rel}")
    return path


def _has_text(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_document(path, data):
    if path.name == "storyboard.json":
        if not re.fullmatch(r"scene_(0|[1-9]\d*)", path.parent.name) or path.parent.parent.name not in {"experimental", "adaptive"}:
            raise ValueError("Save a storyboard under the mode directory at scene_0/storyboard.json, then scene_1, etc.")
        if not isinstance(data, list):
            raise ValueError('Use an array of shots, e.g. [{"idx":0,"visual_desc":"Wide shot of the harbor"}].')
        seen = set()
        for shot in data:
            idx = shot.get("idx") if isinstance(shot, dict) else None
            if type(idx) is not int or idx < 0 or idx in seen:
                raise ValueError("Each shot needs a unique non-negative integer idx within its scene.")
            if not any(_has_text(shot.get(k)) for k in ("visual_desc", "visual_description", "description")):
                raise ValueError(f"Shot {idx} needs a nonempty visual_desc.")
            seen.add(idx)
    if path.name == "characters.json":
        if not isinstance(data, list):
            raise ValueError("Save the cast as an array, or [] for no characters.")
        seen = set()
        for i, member in enumerate(data):
            if not isinstance(member, dict) or not any(_has_text(member.get(k)) for k in ("identifier_in_scene", "name")):
                raise ValueError("Each character needs a name or identifier_in_scene.")
            idx = member.get("idx", i)
            if type(idx) is not int or idx < 0 or idx in seen or type(member.get("is_visible", True)) is not bool:
                raise ValueError("Use unique non-negative character indices and boolean is_visible.")
            seen.add(idx)
    if path.name == "script.json" and (not isinstance(data, list) or not data or not all(map(_has_text, data))):
        raise ValueError("Save the screenplay as an array of nonempty scene strings.")


def _check_cut(root, target, scope="experimental"):
    """Enforce the viewer's artifact contract, independently of how the agent made each asset."""
    folder = root / scope
    clips = []
    for board in sorted(folder.glob("scene_*/storyboard.json")):
        path = project_file(root, board.relative_to(root), {".json"})
        shots = json.loads(path.read_text(encoding="utf-8"))
        _validate_document(path, shots)
        clips.extend(board.parent / "shots" / str(shot["idx"]) / "video.mp4" for shot in shots)
    if not clips:
        raise ValueError(f"Write the shots in {scope}/scene_0/storyboard.json before rendering.")
    final = target == folder / "final_video.mp4"
    if not final and target not in clips:
        raise ValueError(f"Render a listed shot to {scope}/scene_N/shots/I/video.mp4 or assemble {scope}/final_video.mp4.")
    script = next((folder / f"script.{ext}" for ext in ("json", "md", "txt") if (folder / f"script.{ext}").is_file()), None)
    if not script:
        raise ValueError(f"Save the current screenplay to {scope}/script.json or script.md.")
    text = project_file(root, script.relative_to(root), TEXT).read_text(encoding="utf-8")
    if script.suffix == ".json":
        _validate_document(script, json.loads(text))
    elif not text.strip():
        raise ValueError("The screenplay is empty.")
    cast = project_file(root, f"{scope}/characters.json", {".json"})
    members = json.loads(cast.read_text(encoding="utf-8"))
    _validate_document(cast, members)
    for i, member in enumerate(members):
        if member.get("is_visible", True):
            portraits = folder / "character_portraits" / str(member.get("idx", i))
            if not any(p.is_file() and p.resolve() == p and p.stat().st_size
                       for p in portraits.glob("*.png")):
                raise ValueError(f"Create a character reference at {portraits.relative_to(root)}/portrait.png using render_image or generate_image.")
    if final:
        for clip in clips:
            asset = project_file(root, clip.relative_to(root), {".mp4"})
            if not asset.stat().st_size:
                raise ValueError(f"Render {clip.relative_to(root)} before the final cut.")


def save_text(path, text):
    if len(text.encode()) > 512_000:
        raise ValueError("Split this file into smaller parts.")
    if path.suffix == ".json":
        _validate_document(path, json.loads(text))
    with TemporaryDirectory(dir=path.parent, prefix=".write-") as temp:
        draft = Path(temp) / path.name
        draft.write_text(text, encoding="utf-8")
        draft.replace(path)
    return {"text": f"Saved {path.name}\n{text[:12000]}"}


def preview(path):
    from .image_tools import _encode_for_model, _load_image

    image, size = _load_image(path)
    with image:
        data, _ = _encode_for_model(image, max_dimension=768, max_bytes=400_000)
    return {"text": f"{path.name} ({size[0]} x {size[1]})", "image": data}


def cache_thumbnail(path, frames=None):
    """Keep full-size experiment assets off the wire until the user opens them."""
    from PIL import Image

    try:
        with Image.open(BytesIO(frames) if frames else path) as source:
            if frames:  # The sandbox returns three samples side by side.
                source = source.crop((0, 0, source.width // 3, source.height))
            source.thumbnail((448, 448))
            with TemporaryDirectory(dir=path.parent, prefix=".thumb-") as folder:
                small = Path(folder) / "thumb.jpg"
                source.convert("RGB").save(small, quality=78)
                small.replace(path.with_name(f".{path.name}.thumb.jpg"))
    except OSError:
        pass  # A cache failure must not invalidate a successful render.


async def plan(name, args, root, scope="experimental", before_save=None):
    from agents import CharacterExtractor, Screenwriter, StoryboardArtist
    from interfaces import CharacterInScene
    from .vimax_adapters import _build_chat_model

    target = project_file(root, args["path"], {".json"}, write=True, scope=scope)
    model = _build_chat_model()
    instructions = args.get("requirements", "")
    if name == "generate_script":
        data = await Screenwriter(model).write_script_based_on_story(args["story"], instructions)
    elif name == "design_characters":
        data = await CharacterExtractor(model).extract_characters(args["script"])
    else:
        cast = []
        if args.get("characters"):
            src = project_file(root, args["characters"], {".json"})
            cast = [CharacterInScene.model_validate(c) for c in json.loads(src.read_text())]
        data = await StoryboardArtist(model).design_storyboard(args["script"], cast, instructions)
    text = json.dumps(data, default=lambda item: item.model_dump(), ensure_ascii=False, indent=2)
    if before_save:
        before_save(target, text)
    return save_text(target, text)


async def generate_image(root, args, ratio, scope="experimental"):
    from .vimax_adapters import _build_image_generator

    target = project_file(root, args["path"], {".png"}, write=True, scope=scope)
    references = [project_file(root, name, IMAGES) for name in args.get("references", [])]
    if len(references) > 8 or sum(p.stat().st_size for p in references) > 32 << 20:
        raise ValueError("Use up to eight reference images totaling at most 32 MB.")
    generator = _build_image_generator()
    generate = generator.generate_single_image
    if scope == "adaptive" and hasattr(generate, "__wrapped__"):
        generate = generate.__wrapped__.__get__(generator)
    result = await generate(prompt=args["prompt"],
        reference_image_paths=[str(p) for p in references], aspect_ratio=ratio,
        enforce_landscape=ratio == "16:9", allow_portrait=ratio != "16:9")
    with TemporaryDirectory(dir=target.parent, prefix=".image-") as temp:
        draft = Path(temp) / target.name
        result.save(str(draft))
        info = preview(draft)
        draft.replace(target)
    cache_thumbnail(target)
    return info


async def dispatch(index, request):
    name, args = request["name"], request.get("args", {})
    sid = request.get("sessionId")
    if name == "open":
        record = index.set_active(sid) if sid else index.create(project_name=args.get("projectName", ""),
                                                                creation_mode=request.get("mode", "experimental"))
        return {"sessionId": record["session_id"]}
    record = index.get(sid)
    if not record:
        raise ValueError("Project no longer exists.")
    root = index.working_dir(sid)
    if root != index.working_root / sid:
        raise ValueError("Invalid project root.")
    if name == "begin":
        from .experimental_render import renderer_info

        if args.get("aspectRatio"):
            index.set_aspect_ratio(sid, args["aspectRatio"])
        extra = {}
        if request.get("mode") == "adaptive":
            from .adaptive import begin
            extra["adaptive"] = begin(root, request)
        return {**extra, "model": config.llm_model(), "baseUrl": config.llm_base_url(), "renderer": renderer_info(),
                "apiKey": config.llm_api_key(), "ratio": index.get(sid).get("aspect_ratio", "16:9")}
    if name == "finish":
        index.append_turn_record(sid, {**args, "created_at": datetime.now().isoformat(timespec="seconds")})
        return {}
    if request.get("mode") == "adaptive" and name not in {"read_file", "view_image"}:
        from .adaptive import execute
        result = await execute(root, request, record.get("aspect_ratio", "16:9"))
        if name == "compose_video" or (name == "adaptive_ui" and args.get("action") == "compose"):
            index.update_stage(sid, "rendered", "Adaptive Mode")
        return result
    if name == "read_file":
        path = project_file(root, args["path"], TEXT)
        with path.open(encoding="utf-8") as stream:
            if request.get("mode") == "adaptive":
                offset = args.get("offset", 0)
                if type(offset) is not int or not 0 <= offset <= 32_000_000:
                    raise ValueError("Invalid character offset.")
                while offset > 0:
                    part = stream.read(min(offset, 32_000))
                    if not part:
                        break
                    offset -= len(part)
            return {"text": stream.read(32_000)}
    if name == "write_file":
        path = project_file(root, args["path"], TEXT, write=True)
        return save_text(path, args["content"])
    if name == "view_image":
        return preview(project_file(root, args["path"], IMAGES))
    if name == "generate_image":
        return await generate_image(root, args, record.get("aspect_ratio", "16:9"))
    if name in {"generate_script", "design_characters", "generate_storyboard"}:
        return await plan(name, args, root)
    if name in {"render_image", "bash", "preview_render"}:
        from .experimental_render import bash, preview_video, render_image

        if name == "render_image":
            entry = project_file(root, args["entry"], {".py", ".cpp", ".sh", ".svg"})
            if not entry.is_relative_to(root / "experimental"):
                raise ValueError("Only experimental source files can be executed.")
            target = project_file(root, args["path"], {".png"}, write=True)
            render_image(root, entry, target)
            cache_thumbnail(target)
            return preview(target)
        log = ""
        if name == "bash":
            if "path" not in args:
                return bash(root, args)
            target = project_file(root, args["path"], {".mp4"}, write=True)
            _check_cut(root, target)
            result = bash(root, args, target)
            if result["exitCode"]:
                return result
            log, summary, frames = result["text"], result["summary"], result["frames"]
            cache_thumbnail(target, frames)
            poster = target.with_name("preview.png")
            if target.name == "video.mp4" and poster.is_file() and poster.resolve() == poster:
                cache_thumbnail(poster)
            if target == root / "experimental/final_video.mp4" and record["stage"] == "created":
                index.update_stage(sid, "rendered", "Code to Video")
        else:
            summary, frames = preview_video(root, project_file(root, args["path"], {".mp4"}))
        return {"text": log + f"Verified {args['path']}: {summary}. Three samples in time order.",
                "image": "data:image/jpeg;base64," + base64.b64encode(frames).decode()}
    raise ValueError("Unknown experimental operation.")


if __name__ == "__main__":
    request = json.load(sys.stdin)
    try:
        with redirect_stdout(sys.stderr):
            response = asyncio.run(dispatch(SessionIndex(Path.cwd()), request))
    except Exception as exc:
        # Never forward provider payloads, API keys or stack traces to the agent.
        if request["name"] in {"generate_image", "generate_script", "design_characters", "generate_storyboard"}:
            response = {"error": f"{request['name']} failed ({type(exc).__name__}). Check model settings and inputs."}
        else:
            response = {"error": str(exc)[:2000] if isinstance(exc, ValueError) else type(exc).__name__}
    print(json.dumps(response))
