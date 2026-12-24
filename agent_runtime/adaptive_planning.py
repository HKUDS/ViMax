"""Optional, versioned drafts from ViMax's text-only planners."""
import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from . import config
from .adaptive_store import project, resource_lock
from .experimental import _validate_document, project_file

MAX_BYTES = 8 << 20


def _source(root, args):
    if ("path" in args) == ("novel_text" in args):
        raise ValueError("Provide either a project .txt/.md path or novel_text.")
    if "path" in args:
        path = project_file(root, args["path"], {".txt", ".md"})
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    else:
        data = args["novel_text"].encode()
    if len(data) > MAX_BYTES:
        raise ValueError("Split the novel into files of at most 8 MiB.")
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        raise ValueError("Use UTF-8 novel text.") from None
    if not text or "\x00" in text:
        raise ValueError("Provide nonempty novel text.")
    return text


async def _novel(cache, folder, text):
    from .vimax_adapters import _build_novel_pipeline

    result = await _build_novel_pipeline(cache).plan_text_artifacts(novel_text=text, quiet=True)
    # Keep raw chunks and embeddings private. Pi can request one event at a time.
    events = result["events"]
    cast = result["characters_in_novel"]
    lines = [f"# Novel plan: {len(events)} events, {len(cast)} characters", ""]
    for number, event in enumerate(events, 1):
        scenes = result["scenes"][event.index]
        document = {"event": event.model_dump(), "scenes": [s.model_dump() for s in scenes]}
        filename = f"event_{number}.json"
        (folder / filename).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        lines.append(f"{number}. {event.description} ({len(scenes)} scenes)")
    lines.extend(["", "## Characters", ""])
    for character in cast:
        lines.append(f"- {character.identifier_in_novel}: {character.static_features}")
    (folder / "cast.json").write_text(json.dumps([c.model_dump() for c in cast], ensure_ascii=False), encoding="utf-8")
    (folder / "synopsis.txt").write_text(result["compressed_novel"], encoding="utf-8")
    (folder / "outline.md").write_text("\n".join(lines), encoding="utf-8")


async def _narrative(cache, folder, args):
    from .vimax_adapters import Idea2VideoPipeline, Script2VideoPipeline, _build_chat_model, _UnavailableGenerator

    dummy = _UnavailableGenerator()
    options = dict(chat_model=_build_chat_model(), image_generator=dummy, video_generator=dummy)
    requirements = args.get("requirements", "")
    cast = None
    if "idea" in args:
        planner = Idea2VideoPipeline(**options, working_dir=str(cache))
        story = await planner.develop_story(idea=args["idea"], user_requirement=requirements, quiet=True)
        cast = await planner.extract_characters(story=story, quiet=True)
        scenes = await planner.write_script_based_on_story(story=story, user_requirement=requirements, quiet=True)
    else:
        scenes = [args["script"]]

    def save(filename, data):
        text = json.dumps(data, default=lambda item: item.model_dump(), ensure_ascii=False, indent=2)
        (folder / filename).write_text(text, encoding="utf-8")

    lines = ["# Narrative draft"]
    for i, script in enumerate(scenes, 1):
        if not isinstance(script, str):
            script = json.dumps(script, ensure_ascii=False)
        planner = Script2VideoPipeline(**options, working_dir=str(cache / f"scene_{i}"))
        result = await planner.plan_text_artifacts(
            script=script, user_requirement=requirements, style=args.get("style", "Cinematic, coherent"),
            characters=cast, quiet=True)
        if i == 1:
            save("cast.json", result["characters"])
        save(f"scene_{i}.json", {"script": script, **result})
        lines.extend(["", f"## Scene {i}", "", script, ""])
        lines.extend(f"- {shot.visual_desc}" for shot in result["storyboard"])
    (folder / "outline.md").write_text("\n".join(lines), encoding="utf-8")


def _camera_shots(root, scene):
    from .adaptive import clean_text

    if not isinstance(scene, str) or not re.fullmatch(r"scene_(0|[1-9][0-9]*)", scene):
        raise ValueError("Choose a scene such as scene_0.")
    path = project_file(root, f"adaptive/{scene}/storyboard.json", {".json"})
    board = json.loads(path.read_text(encoding="utf-8"))
    _validate_document(path, board)
    if not board:
        raise ValueError("Write at least one shot before analyzing camera relationships.")
    explicit = [s["cam_idx"] for s in board if "cam_idx" in s]
    if any(type(idx) is not int or idx < 0 for idx in explicit):
        raise ValueError("Use non-negative integer cam_idx values or omit them.")
    # Reserve even later explicit IDs before assigning an independent camera to each missing one.
    reserved = set(explicit)
    free = (i for i in range(len(board)) if i not in reserved)
    shots = []
    for shot in board:
        values = (shot.get(k) for k in ("visual_desc", "visual_description", "description"))
        visual = next(v for v in values if isinstance(v, str) and v.strip())
        shots.append(dict(idx=shot["idx"], cam_idx=shot["cam_idx"] if "cam_idx" in shot else next(free),
                          visual_desc=clean_text(visual)))
    return shots


async def _camera_tree(_cache, folder, source):
    from agents.camera_image_generator import CameraImageGenerator
    from interfaces import ShotBriefDescription
    from pipelines.script2video_pipeline import _group_shots_into_cameras
    from .vimax_adapters import _build_chat_model, _UnavailableGenerator

    shots = [ShotBriefDescription(**shot, is_last=i == len(source) - 1, audio_desc="")
             for i, shot in enumerate(source)]
    tree = _group_shots_into_cameras(shots)
    if len(tree) > 1:
        dummy = _UnavailableGenerator()
        planner = CameraImageGenerator(chat_model=_build_chat_model(), image_generator=dummy, video_generator=dummy)
        tree = await planner.construct_camera_tree(cameras=tree, shot_descs=shots)
    (folder / "camera_tree.json").write_text(
        json.dumps([camera.model_dump() for camera in tree], ensure_ascii=False), encoding="utf-8")


async def plan_text(root, name, args, turn):
    from .adaptive import clean_text

    if name == "plan_novel":
        source = _source(root, args)
        models = [config.llm_model(), config.embedding_model(), config.reranker_model()]
        fingerprint = json.dumps(models) + "\n" + source
        kind, directory, run = "novel", "novels", _novel
        files = "synopsis.txt, event_1.json through event_N.json (each includes scenes and scripts)"
        settings = "LLM, embedding and reranker"
    elif name == "construct_camera_tree":
        scene = args.get("scene")
        source = _camera_shots(root, scene)
        kind, directory, run = "camera", "plans", _camera_tree
        fingerprint = json.dumps([kind, config.llm_model(), scene, source])
        settings = "LLM"
    else:
        if ("idea" in args) == ("script" in args):
            raise ValueError("Provide either an idea or a script.")
        source = {k: clean_text(args[k]) for k in ("idea", "script", "requirements", "style") if k in args}
        fingerprint = json.dumps([config.llm_model(), source], sort_keys=True)
        kind, directory, run = "narrative", "plans", _narrative
        files = "scene_1.json through scene_N.json (script, storyboard, shot descriptions and camera tree)"
        settings = "LLM"
    key = hashlib.sha256(fingerprint.encode()).hexdigest()[:20]
    directory = f"adaptive/{directory}/{key}"
    index = (root / directory / scene / "camera_tree.json" if kind == "camera"
             else root / directory / "outline.md")
    if index.resolve() != index:
        raise ValueError("Invalid plan directory.")
    with resource_lock(root, f"{kind}-{key}.lock"):
        if not index.exists():
            # Never switch sessions or share checkpoints across source versions.
            cache = root / ".adaptive" / f"{kind}-{key}"
            cache.mkdir(mode=0o700, exist_ok=True)
            if cache.resolve() != cache or any(p.is_symlink() for p in cache.rglob("*")):
                raise ValueError("Invalid checkpoint directory.")
            with TemporaryDirectory(dir=root / ".adaptive") as staging:
                draft = Path(staging) / "plan"
                draft.mkdir()
                try:
                    await run(cache, draft, source)
                except Exception:
                    raise ValueError(f"{kind.title()} planning failed. Check the {settings} settings. "
                                     "Retry with the same source to reuse checkpoints.") from None
                with project(root) as state:
                    if state["turn"]["id"] != turn:
                        raise ValueError("Expired turn.")
                    if kind == "camera" and _camera_shots(root, scene) != source:
                        raise ValueError("Storyboard changed during analysis. Analyze the updated scene instead.")
                    index.parent.parent.mkdir(parents=True, exist_ok=True)
                    draft.rename(index.parent)
        with index.open(encoding="utf-8") as stream:
            if kind == "camera":
                return {"text": f"Optional camera references for {scene}: {index.relative_to(root)}. "
                                "No shots changed or media generated. Read the file for the full tree.\n"
                                + stream.read(12000)}
            summary = stream.read(1800)
    return {"text": f"Reference plan in {directory}/: outline.md, cast.json, {files}. "
                    f"Active screenplay and storyboard unchanged.\n{summary}"}
