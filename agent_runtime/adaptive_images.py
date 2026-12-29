"""Optional ViMax image pipelines using the current turn's authorized references."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .adaptive import check_turn, clean_text, media_references, output_path
from .adaptive_media import save_reference
from .adaptive_store import project, refresh_assets
from .experimental import _validate_document, cache_thumbnail, preview, project_file


class _TurnImages:
    def __init__(self, root, turn):
        from .vimax_adapters import _build_image_generator

        self.root, self.turn = root, turn
        generator = _build_image_generator()
        self.submit = generator.generate_single_image
        if hasattr(self.submit, "__wrapped__"):
            self.submit = self.submit.__wrapped__.__get__(generator)

    async def generate_single_image(self, **kwargs):
        clean_text(kwargs["prompt"])
        with project(self.root) as state:
            check_turn(state, self.turn)
        return await self.submit(**kwargs)


def _references(root, state, requested):
    refs = media_references(root, state, requested)
    if (len(refs) > 8 or any(r["type"] != "image" for r in refs)
            or sum(r["size"] for r in refs) > 32 << 20):
        raise ValueError("Use up to eight image references totaling at most 32 MB.")
    for ref in refs:
        clean_text(ref["role"])
    return refs


def _character(root, idx):
    from interfaces import CharacterInScene

    path = project_file(root, "adaptive/characters.json", {".json"})
    cast = json.loads(path.read_text(encoding="utf-8"))
    _validate_document(path, cast)
    for i, member in enumerate(cast):
        if member.get("idx", i) == idx:
            return CharacterInScene(
                idx=idx, identifier_in_scene=member.get("identifier_in_scene") or member["name"],
                static_features=member.get("static_features") or member.get("description") or "",
                dynamic_features=member.get("dynamic_features"), is_visible=member.get("is_visible", True))
    raise ValueError("Choose a character idx from adaptive/characters.json.")


def _fresh(root, state, path):
    target = output_path(root, state, path, {".png"})
    if target.exists():
        raise ValueError("Choose a fresh PNG path to preserve previous assets.")
    return target


def _publish(root, turn, work, path, image, *, versioned=False):
    draft = work / Path(path).name
    image.save(str(draft))
    info = preview(draft)
    with project(root) as state:
        check_turn(state, turn)
        if versioned:
            target = save_reference(draft, output_path(root, state, path, {".png"}))
        else:
            target = _fresh(root, state, path)
            draft.rename(target)
    cache_thumbnail(target)
    return info, target


async def generate_images(root, request, ratio):
    args, turn = request["args"], request["turn"]
    candidates = request["name"] == "generate_keyframe_candidates"
    with project(root) as state:
        check_turn(state, turn)
        refresh_assets(root, state)
        if candidates:
            count = args.get("count", 2)
            if type(count) is not int or not 2 <= count <= 4:
                raise ValueError("Choose between two and four candidates.")
            _fresh(root, state, args["path"])
            prompt = clean_text(args["prompt"])
            target = clean_text(args.get("target", prompt))
            refs = _references(root, state, args.get("references", []))
        else:
            views = args["views"]
            if (not isinstance(views, list) or not views or len(set(views)) != len(views)
                    or not set(views) <= {"front", "side", "back"}):
                raise ValueError("Choose distinct views: front, side, back.")
            if ("front" in views) == ("front_reference" in args):
                raise ValueError("Request a front view or provide an authorized front_reference, not both.")
            refs = _references(root, state, [args["front_reference"]] if "front_reference" in args else [])
            if refs and refs[0]["role"] not in ("identity", "appearance", "auto"):
                raise ValueError("Choose a front portrait authorized for character identity or appearance.")
            if not refs and len(views) > 1 and not state["turn"]["share"]:
                raise ValueError("Generate front alone, then tag it, or authorize sharing the new front view.")
            character = _character(root, args["idx"])
            style = clean_text(args.get("style", "Cinematic"))

    with TemporaryDirectory(dir=root / ".adaptive") as folder:
        work = Path(folder)
        try:
            generator = _TurnImages(root, turn)
            if candidates:
                from .vimax_adapters import Script2VideoPipeline, _build_chat_model, _UnavailableGenerator

                pipeline = Script2VideoPipeline(chat_model=_build_chat_model(), image_generator=generator,
                    video_generator=_UnavailableGenerator(), working_dir=folder, aspect_ratio=ratio)
                winner = await pipeline.generate_and_select_best_image(
                    prompt=prompt, target_description=target, num_candidates=count,
                    reference_image_paths=[str(r["file"]) for r in refs],
                    reference_image_path_and_text_pairs=[(str(r["file"]), r["role"]) for r in refs])
                info, _ = _publish(root, turn, work, args["path"], winner)
                return info

            from agents.character_portraits_generator import CharacterPortraitsGenerator

            portraits = CharacterPortraitsGenerator(image_generator=generator)
            prefix = f"adaptive/character_portraits/{character.idx}"
            saved = []
            front = str(refs[0]["file"]) if refs else None
            for view in ("front", "side", "back"):
                if view not in views:
                    continue
                if view == "front":
                    image = await portraits.generate_front_portrait(character, style)
                elif view == "side":
                    image = await portraits.generate_side_portrait(character, front)
                else:
                    image = await portraits.generate_back_portrait(character, front)
                info, path = _publish(root, turn, work, f"{prefix}/{view}.png", image, versioned=True)
                saved.append(str(path.relative_to(root)))
                if view == "front":
                    front = str(path)
            return {**info, "text": "Saved views: " + ", ".join(saved)}
        except Exception:
            raise ValueError("Image pipeline failed. Check model settings and list_assets for completed images "
                             "before spending more.") from None
