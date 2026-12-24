"""Adaptive operations for the existing Pi bridge, not an independent agent loop."""
import hashlib
import json
import math
import re
import shutil
from contextlib import ExitStack

from . import adaptive_provider as provider
from .adaptive_media import boundaries, camera_view, compose, confirm, inspect, prepare_take
from .adaptive_store import (SHOT, group, guard_board, install, project, public_asset,
                             references, refresh_assets, resolve, resource_lock, shot_keys, take_file, uid)
from .experimental import (TEXT, _check_cut, _validate_document, cache_thumbnail, generate_image,
                           plan, preview, project_file, save_text)
from .experimental_render import bash, render_image


def begin(root, request):
    options = request["args"].get("policy") or {}
    with project(root) as state:
        refresh_assets(root, state)
        picks = []
        for ref in options.get("mentions", []):
            asset = resolve(root, state, ref)
            if any(p["asset_id"] == asset["asset_id"] for p in picks):
                raise ValueError("Choose one role per tagged asset.")
            picks.append({**public_asset(asset), "role": asset["role"]})
        caps = provider.capabilities()
        turn = request["turn"]
        if picks:
            state["mentions"].append({"turn": turn, "assets": picks})
        state["turn"] = {"id": turn, "picks": picks, "caps": caps,
                         "share": options.get("share") is True}
        return {**state["turn"], "locked": state["locked"], "selected": state["selected"],
                "decisions": state["decisions"][-16:], "prior_mentions": state["mentions"][-4:],
                "pending": [{"id": t["id"], "status": t["status"], "keys": t["keys"]}
                            for t in state["takes"].values() if t["status"] in ("polling", "submitting", "review")]}


def ui(root, state, args):
    action = args["action"]
    key = args.get("key")
    if action in ("lock", "select"):
        if key not in shot_keys(root):
            raise ValueError("Shot no longer exists.")
        if action == "lock":
            if args["locked"] is True and key not in state["locked"]:
                state["locked"].append(key)
            elif args["locked"] is False and key in state["locked"]:
                state["locked"].remove(key)
        else:
            take = state["takes"].get(args["take"])
            if not take or key not in take.get("segments", {}):
                raise ValueError("This version is unavailable for that shot.")
            install(root, state, take, [key])
    elif action == "confirm":
        take = state["takes"].get(args["take"])
        if not take or args.get("reviewed") is not True:
            raise ValueError("Review the original shot order and mark cuts first.")
        confirm(root, state, take, args["cuts"])
    elif action == "dismiss":
        take = state["takes"].get(args.get("take"))
        if not take or take["status"] not in ("submitting", "polling", "review"):
            raise ValueError("No pending take.")
        take["status"] = "dismissed"
    elif action == "compose":
        compose(root, state)
    elif action != "state":
        raise ValueError("Unknown editor action.")
    refresh_assets(root, state)
    return {"assets": [public_asset(a) for a in state["assets"].values() if not a["missing"]],
            "caps": provider.capabilities(),
            "takes": [{k: v for k, v in take.items() if k in {"id", "keys", "segments", "duration", "method", "status"}}
                      for take in state["takes"].values()],
            "locked": state["locked"], "selected": state["selected"], "stale": state.get("stale", False),
            "mentions": state["mentions"]}


def media_references(root, state, refs):
    turn = state["turn"]
    result = references(root, state, refs, None if turn["share"] else turn["picks"])
    for r in result:
        pick = next((p for p in turn["picks"] if p["asset_id"] == r["asset_id"]), None)
        if pick and (pick["version"] != r["version"] or pick["role"] not in ("auto", r["role"])):
            raise ValueError("Respect the user's authorized asset version and role.")
    return result


def clean_text(value):
    if not isinstance(value, str) or not value.strip() or re.search(
            r"(?i)(?:https?|file)://|data:[\w/+.-]+;base64|(?:/(?:home|users|root|project|tmp|private)/|\.working_dir/)|\bsk-[\w-]{12,}", value):
        raise ValueError("Use creative instructions only, not links, credentials, inline media or private paths.")
    return value


def new_take(keys, method):
    return {"id": uid(), "keys": keys, "status": "draft", "method": method}


def shot_plan(args, keys):
    plan = args.get("shots", [])
    if (plan or len(keys) > 1) and len(plan) != len(keys):
        raise ValueError("Provide action, camera, transition and planned seconds for each shot in order.")
    seconds = 0
    result = []
    for key, row in zip(keys, plan):
        duration = row["seconds"]
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("Invalid planned duration.")
        seconds += duration
        result.append(dict(key=key, seconds=duration, planned_end=seconds,
                           **{k: clean_text(row[k]) for k in ("action", "camera", "transition")}))
    if result and abs(seconds - args["duration"]) > .01:
        raise ValueError("Planned shot durations must add up to the requested duration.")
    return result


def prepare_video(root, state, name, args, ratio):
    turn = state["turn"]
    caps = provider.capabilities()
    if caps != turn["caps"] or not caps["verified"]:
        raise ValueError("Video settings changed or are unverified. Recheck capabilities before submitting.")
    resume = name == "resume_video"
    if resume:
        take = state["takes"].get(args["take"])
        if not take or take["status"] != "polling" or take["request"]["model"] != caps["model"]:
            raise ValueError("No resumable job for this model.")
        request = take["request"]
        unique = []
    else:
        camera = name == "derive_camera_view"
        if camera:
            from agents.camera_image_generator import transition_prompt

            if "seconds" in args or args.get("first_frame", {}).get("role") != "first_frame":
                raise ValueError("Provide an authorized first_frame to generate a transition, or an existing MP4 path.")
            prompt = transition_prompt(clean_text(args["first_description"]), clean_text(args["second_description"]))
            args = dict(mode="frames", duration=args["duration"], references=[args["first_frame"]], prompt_parts=[prompt])
            keys = []
        else:
            keys = group(root, state, args["scene"], args["shot_ids"])
            _check_cut(root, root / "adaptive" / keys[0] / "video.mp4", "adaptive")
        if not isinstance(args["prompt_parts"], list) or not args["prompt_parts"]:
            raise ValueError("Describe the intended action with a list of prompt parts.")
        if any((set(t["keys"]).intersection(keys) or (camera and t["method"] == "Camera"))
               and t["status"] in {"submitting", "polling"}
               for t in state["takes"].values()):
            raise ValueError("Submission unresolved. Resume the existing job or verify it with the provider. Do not resubmit.")
        mode = "edit" if name == "edit_video" else args["mode"]
        if name != "edit_video" and mode not in ("reference", "text", "frames"):
            raise ValueError("Use edit_video for editing.")
        refs = media_references(root, state, args.get("references", []))
        parts = args["prompt_parts"]
        prompt, bindings, unique = provider.compile_prompt(refs, parts, mode)
        provider.check_inputs(caps, mode, unique, args["duration"], ratio, len(keys) or 1)
        if any(r["role"] not in caps["roles"].get(r["type"], []) for r in refs) and mode == "reference":
            raise ValueError("Unsupported reference role.")
        shots = shot_plan(args, keys)
        provider.validate_media(root, unique)
        for i, row in enumerate(shots):
            prompt += f"\nShot {i+1} ({row['seconds']}s): {row['action']}. Camera: {row['camera']}. {row['transition']}."
        request = dict(mode=mode, model=caps["model"], provider=caps["provider"], ratio=ratio,
                       duration=args["duration"], shots=shots, prompt_parts=parts, compiled=clean_text(prompt),
                       bindings=bindings, references=[{k: r[k] for k in ("id", "asset_id", "version", "role", "type")} for r in refs])
        take = new_take(keys, "Camera" if camera else "Diffusion")
        take["request"] = request
    check_group(root, state, take)
    return take, caps, unique


def check_turn(state, turn):
    if not turn or state.get("turn", {}).get("id") != turn:
        raise ValueError("Expired turn.")


def check_group(root, state, take):
    if take["method"] == "Camera":
        return
    keys = take["keys"]
    group(root, state, keys[0].split("/")[0], [int(k.split("/")[-1]) for k in keys])


async def video(root, turn, take, caps, unique):
    # Reload the ledger at every boundary: other shots can finish while we poll.
    def submitting():
        with project(root) as state:
            check_turn(state, turn)
            check_group(root, state, take)
            take["status"] = "submitting"
            state["takes"][take["id"]] = take

    def submitted(job):
        if not isinstance(job, str) or not re.fullmatch(r"[\w.-]{1,200}", job):
            raise ValueError("Invalid job id.")
        with project(root) as state:
            saved = state["takes"][take["id"]]
            if saved["status"] != "submitting":
                raise ValueError("Submission no longer active.")
            take.update(status="polling", job=job)
            saved.update(status="polling", job=job)

    try:
        output = await provider.generate(caps, take["request"], unique, submitted, take.get("job"), submitting)
    except provider.JobRejected:
        with project(root) as state:
            saved = state["takes"].get(take["id"])
            if saved and saved["status"] in ("polling", "submitting"):
                saved["status"] = "failed"
        raise ValueError("The provider rejected or cancelled this task. Previous versions are unchanged.") from None
    except Exception:
        if take["status"] == "polling":
            raise ValueError(f"Job awaiting verification. Use resume_video with take {take['id']}; do not submit again.") from None
        if take["status"] == "submitting":
            raise ValueError("Submission status unknown. Check the provider; do not resubmit.") from None
        raise ValueError("Video preparation failed. Check provider key, input limits and reference transport.") from None
    take_file(root, take["id"], write=True).write_bytes(output.data)


def output_path(root, state, name, extensions):
    path = project_file(root, name, extensions, scope="adaptive", write=True)
    rel = path.relative_to(root / "adaptive")
    if rel.parts[0] in {"takes", "novels", "plans"} or path.name == "preview.png":
        raise ValueError("Take media and reference plans are managed by the editor.")
    if any(rel.is_relative_to(key) for key in state["locked"]):
        raise ValueError("Locked shot.")
    return path


def image_entry(root, args):
    entry = project_file(root, args["entry"], {".py", ".sh", ".cpp", ".svg"})
    if not entry.is_relative_to(root / "adaptive"):
        raise ValueError("Run only saved adaptive programs.")
    return entry


async def render_shot(root, request, ratio):
    name, args, turn = request["name"], request["args"], request.get("turn")
    remote = name in {"generate_video", "edit_video", "resume_video", "derive_camera_view"}
    with ExitStack() as locks:
        with project(root) as state:
            check_turn(state, turn)
            if remote:
                refresh_assets(root, state)
                take, caps, refs = prepare_video(root, state, name, args, ratio)
            else:
                target = output_path(root, state, args["path"], {".mp4"})
                match = SHOT.fullmatch(args["path"])
                if not match:
                    raise ValueError("Use adaptive/scene_N/shots/I/video.mp4 or adaptive/previs/name.mp4. Final assembly: compose_video.")
                _check_cut(root, target, "adaptive")
                keys = group(root, state, match[1], [int(match[2])])
                if name == "import_video":
                    refresh_assets(root, state)
                    asset = resolve(root, state, args["asset"])
                    if asset["file"].suffix.lower() != ".mp4":
                        raise ValueError("Import an MP4, or convert with local code.")
                    take = new_take(keys, "Imported")
                    take["asset"] = public_asset(asset)
                else:
                    take = new_take(keys, "Hybrid" if args.get("hybrid") else "Code")
            # A multi-shot take owns every shot until the provider and verification finish.
            for key in take["keys"] or ["camera"]:
                locks.enter_context(resource_lock(root, key.replace("/", "-") + ".lock"))
            previous = {key: state["selected"].get(key) for key in take["keys"]}

        log = ""
        if remote:
            await video(root, turn, take, caps, refs)
            if take["method"] == "Camera":
                # Retain the transition even if local analysis fails. Retrying
                # extraction by path must not submit another paid video.
                with project(root) as state:
                    saved = state["takes"][take["id"]]
                    if saved["status"] != "polling":
                        raise ValueError("This preview is no longer active.")
                    saved["status"] = "ready"
                    check_turn(state, turn)
                source = take_file(root, take["id"])
                try:
                    return camera_view(root, source)
                except Exception:
                    raise ValueError(f"Transition saved to {source.relative_to(root)}. Retry locally with path "
                                     "and seconds; do not submit again.") from None
        elif name == "import_video":
            shutil.copyfile(asset["file"], take_file(root, take["id"], write=True))
        else:
            output = take_file(root, take["id"], write=True)
            shell = bash(root, args, output)
            if shell["exitCode"]:
                return shell
            log = shell["text"]
            (output.parent / "program.sh").write_text(args["command"], encoding="utf-8")
        result = prepare_take(root, take)
        result["text"] = log + result["text"]

        with project(root) as state:
            check_turn(state, turn)
            check_group(root, state, take)
            if remote and state["takes"][take["id"]]["status"] != "polling":
                raise ValueError("This take is no longer active.")
            if any(state["selected"].get(k) != v for k, v in previous.items()):
                raise ValueError("Shot selection changed during rendering. The current cut was kept.")
            state["takes"][take["id"]] = take
            if take["status"] == "ready":
                install(root, state, take, take["keys"])
        return result


async def execute(root, request, ratio):
    name, args = request["name"], request.get("args", {})
    if name in {"plan_novel", "plan_narrative", "construct_camera_tree"}:
        from .adaptive_planning import plan_text
        with project(root) as state:
            check_turn(state, request.get("turn"))
        return await plan_text(root, name, args, request["turn"])
    if name in {"generate_character_views", "generate_keyframe_candidates"}:
        from .adaptive_images import generate_images
        return await generate_images(root, request, ratio)
    if name == "detect_shot_boundaries" or (name == "derive_camera_view" and "path" in args):
        with project(root) as state:
            check_turn(state, request.get("turn"))
            source = project_file(root, args["path"], {".mp4"})
        if name == "detect_shot_boundaries":
            return {"text": json.dumps(boundaries(root, source, args.get("threshold", .3)))}
        if "first_frame" in args:
            raise ValueError("Use either an existing clip path or a first_frame, not both.")
        return camera_view(root, source, args.get("seconds"))
    if name == "bash" and ("path" not in args or args["path"].startswith("adaptive/previs/")):
        with project(root) as state:
            check_turn(state, request.get("turn"))
            target = output_path(root, state, args["path"], {".mp4"}) if "path" in args else None
        if target is None:
            return bash(root, args)
        key = hashlib.sha256(str(target).encode()).hexdigest()[:20]
        with resource_lock(root, "previs-" + key + ".lock"):
            if target.exists():
                raise ValueError("Keep existing previews. Give this version a fresh name.")
            shell = bash(root, args, target)
            if shell["exitCode"]:
                return shell
            result = inspect(root, target)
            result["text"] = shell["text"] + result["text"]
            return result
    if name in {"bash", "import_video", "generate_video", "edit_video", "resume_video", "derive_camera_view"}:
        return await render_shot(root, request, ratio)
    with project(root) as state:
        if name == "adaptive_ui":
            return ui(root, state, args)
        check_turn(state, request.get("turn"))
        refresh_assets(root, state)
        if name == "list_assets":
            assets = [public_asset(a) for a in state["assets"].values() if not a["missing"]
                      and args.get("query", "").lower() in (a["name"] + " " + a["path"]).lower()]
            start = max(0, args.get("offset", 0))
            return {"text": json.dumps({"total": len(assets), "assets": assets[start:start+60]}, ensure_ascii=False)}
        if name == "save_decision":
            state["decisions"].append(clean_text(args["note"]))
            return {"text": "Decision noted. No locks changed."}
        if name == "compose_video":
            return compose(root, state)
        if name in {"preview_render", "inspect_video"}:
            return inspect(root, project_file(root, args["path"], {".mp4"}))
        if name in {"write_file", "generate_script", "design_characters", "generate_storyboard"}:
            target = output_path(root, state, args["path"], TEXT)

            def guard(path, text):
                if path.name == "storyboard.json":
                    _validate_document(path, json.loads(text))
                    guard_board(state, path, text)
                    if state["selected"] and (not path.exists() or path.read_text() != text):
                        state["stale"] = True

            if name == "write_file":
                guard(target, args["content"])
                return save_text(target, args["content"])
            return await plan(name, args, root, "adaptive", guard)
        if name in {"render_image", "generate_image"}:
            target = output_path(root, state, args["path"], {".png"})
            if target.exists():
                raise ValueError("Choose a fresh filename to preserve the previous asset.")
            if name == "generate_image":
                clean_text(args["prompt"])
                refs = media_references(root, state, args.get("references", []))
                if any(r["type"] != "image" for r in refs):
                    raise ValueError("This tool accepts only still images.")
                return await generate_image(root, {**args, "references": [r["path"] for r in refs]}, ratio, "adaptive")
            render_image(root, image_entry(root, args), target)
            cache_thumbnail(target)
            return preview(target)
    raise ValueError("Unknown adaptive operation.")
