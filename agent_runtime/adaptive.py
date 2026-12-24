"""Adaptive operations for the existing Pi bridge, not an independent agent loop."""
import json
import math
import os
import re
import shutil

from . import adaptive_provider as provider
from .adaptive_media import compose, confirm, finish_take, inspect
from .adaptive_store import (SHOT, group, guard_board, install, project, public_asset,
                             references, refresh_assets, resolve, shot_keys, snapshot, take_file, uid)
from .experimental import (TEXT, _check_cut, _validate_document, cache_thumbnail, generate_image,
                           plan, preview, project_file, save_text)
from .experimental_render import render, render_image


def limits():
    result = {}
    for kind, default in (("images", 4), ("videos", 2)):
        try:
            result[kind] = max(0, int(os.getenv(f"VIMAX_ADAPTIVE_MAX_{kind.upper()}", default)))
        except ValueError:
            result[kind] = 0
    return result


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
        counts = {}
        for kind, maximum in limits().items():
            n = options.get(kind, 0)
            if type(n) is not int or not 0 <= n <= maximum:
                raise ValueError(f"Authorize 0 to {maximum} {kind} per turn.")
            counts[kind] = n
        caps = provider.capabilities()
        if counts["videos"] and not caps["verified"]:
            raise ValueError(caps["reason"])
        turn = request["turn"]
        if picks:
            state["mentions"].append({"turn": turn, "assets": picks})
        state["turn"] = {"id": turn, **counts, "picks": picks, "caps": caps,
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
            "limits": limits(), "caps": provider.capabilities(),
            "takes": [{k: v for k, v in take.items() if k in {"id", "keys", "segments", "duration", "method", "status"}}
                      for take in state["takes"].values()],
            "locked": state["locked"], "selected": state["selected"], "stale": state.get("stale", False),
            "mentions": state["mentions"]}


def check_budget(state, kind):
    if state["turn"][kind] <= 0:
        raise ValueError(f"No {kind} remaining this turn. Use existing assets or local code.")


def spend(root, state, kind):
    check_budget(state, kind)
    state["turn"][kind] -= 1
    snapshot(root, state)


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


def new_take(state, keys, method):
    take = {"id": uid(), "keys": keys, "status": "draft", "method": method}
    state["takes"][take["id"]] = take
    return take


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


async def video(root, state, name, args, ratio):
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
        check_budget(state, "videos")
        if not isinstance(args["prompt_parts"], list) or not args["prompt_parts"]:
            raise ValueError("Describe the intended action with a list of prompt parts.")
        keys = group(root, state, args["scene"], args["shot_ids"])
        if any(set(t["keys"]).intersection(keys) and t["status"] in {"submitting", "polling"}
               for t in state["takes"].values()):
            raise ValueError("Submission unresolved. Resume the existing job or verify it with the provider. Do not resubmit.")
        _check_cut(root, root / "adaptive" / keys[0] / "video.mp4", "adaptive")
        mode = "edit" if name == "edit_video" else args["mode"]
        if name != "edit_video" and mode not in ("reference", "text", "frames"):
            raise ValueError("Use edit_video for editing.")
        refs = media_references(root, state, args.get("references", []))
        parts = args["prompt_parts"]
        prompt, bindings, unique = provider.compile_prompt(refs, parts, mode)
        provider.check_inputs(caps, mode, unique, args["duration"], ratio, len(keys))
        if any(r["role"] not in caps["roles"].get(r["type"], []) for r in refs) and mode == "reference":
            raise ValueError("Unsupported reference role.")
        shots = shot_plan(args, keys)
        provider.validate_media(root, unique)
        for i, row in enumerate(shots):
            prompt += f"\nShot {i+1} ({row['seconds']}s): {row['action']}. Camera: {row['camera']}. {row['transition']}."
        request = dict(mode=mode, model=caps["model"], provider=caps["provider"], ratio=ratio,
                       duration=args["duration"], shots=shots, prompt_parts=parts, compiled=clean_text(prompt),
                       bindings=bindings, references=[{k: r[k] for k in ("id", "asset_id", "version", "role", "type")} for r in refs])
        take = new_take(state, keys, "Diffusion")
        take["request"] = request
    keys = take["keys"]
    group(root, state, keys[0].split("/")[0], [int(k.split("/")[-1]) for k in keys])

    def submitting():
        take["status"] = "submitting"
        spend(root, state, "videos")

    def submitted(job):
        if not isinstance(job, str) or not re.fullmatch(r"[\w.-]{1,200}", job):
            raise ValueError("Invalid job id.")
        take.update(status="polling", job=job)
        snapshot(root, state)

    try:
        output = await provider.generate(caps, request, unique, submitted,
                                         take.get("job") if resume else None, submitting)
    except provider.JobRejected:
        take["status"] = "failed"
        snapshot(root, state)
        raise ValueError("The provider rejected or cancelled this task. Previous versions are unchanged.") from None
    except Exception:
        if take["status"] == "polling":
            raise ValueError(f"Job awaiting verification. Use resume_video with take {take['id']}; do not submit again.") from None
        if take["status"] == "submitting":
            raise ValueError("Submission status unknown. Check the provider; do not resubmit.") from None
        raise ValueError("Video preparation failed. Check provider key, input limits and reference transport.") from None
    file = take_file(root, take["id"], write=True)
    file.write_bytes(output.data)
    return finish_take(root, state, take)


def output_path(root, state, name, extensions):
    path = project_file(root, name, extensions, scope="adaptive", write=True)
    rel = path.relative_to(root / "adaptive")
    if rel.parts[0] == "takes" or path.name == "preview.png":
        raise ValueError("Take media is managed by the editor.")
    if any(rel.is_relative_to(key) for key in state["locked"]):
        raise ValueError("Locked shot.")
    return path


async def execute(root, request, ratio):
    name, args = request["name"], request.get("args", {})
    with project(root) as state:
        if name == "adaptive_ui":
            return ui(root, state, args)
        turn = state.get("turn")
        if not turn or turn["id"] != request.get("turn"):
            raise ValueError("Expired turn.")
        refresh_assets(root, state)
        if name == "list_assets":
            assets = [public_asset(a) for a in state["assets"].values() if not a["missing"]
                      and args.get("query", "").lower() in (a["name"] + " " + a["path"]).lower()]
            start = max(0, args.get("offset", 0))
            return {"text": json.dumps({"total": len(assets), "assets": assets[start:start+60]}, ensure_ascii=False)}
        if name == "save_decision":
            state["decisions"].append(clean_text(args["note"]))
            return {"text": "Decision noted. No locks changed."}
        if name in {"generate_video", "edit_video", "resume_video"}:
            return await video(root, state, name, args, ratio)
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
        if name in {"render_image", "render_code"}:
            entry = project_file(root, args["entry"], {".py", ".sh", ".cpp", ".svg"})
            if not entry.is_relative_to(root / "adaptive"):
                raise ValueError("Run only saved adaptive programs.")
        if name in {"render_image", "generate_image"}:
            target = output_path(root, state, args["path"], {".png"})
            if target.exists():
                raise ValueError("Choose a fresh filename to preserve the previous asset.")
            if name == "generate_image":
                check_budget(state, "images")
                clean_text(args["prompt"])
                refs = media_references(root, state, args.get("references", []))
                if any(r["type"] != "image" for r in refs):
                    raise ValueError("This tool accepts only still images.")
                return await generate_image(root, {**args, "references": [r["path"] for r in refs]}, ratio, "adaptive",
                                            lambda: spend(root, state, "images"))
            render_image(root, entry, target)
            cache_thumbnail(target)
            return preview(target)
        if name in {"render_code", "import_video"}:
            target = output_path(root, state, args["path"], {".mp4"})
            if name == "render_code" and target.is_relative_to(root / "adaptive/previs"):
                if target.exists():
                    raise ValueError("Keep existing previews. Give this version a fresh name.")
                render(root, entry, target)
                return inspect(root, target)
            match = SHOT.fullmatch(args["path"])
            if not match:
                raise ValueError("Use adaptive/scene_N/shots/I/video.mp4 or adaptive/previs/name.mp4. Final assembly: compose_video.")
            _check_cut(root, target, "adaptive")
            keys = group(root, state, match[1], [int(match[2])])
            take = new_take(state, keys, "Imported" if name == "import_video" else "Hybrid" if args.get("hybrid") else "Code")
            output = take_file(root, take["id"], write=True)
            if name == "render_code":
                take["entry"] = args["entry"]
                shutil.copyfile(entry, output.parent / ("program" + entry.suffix))
                render(root, entry, output)
            else:
                asset = resolve(root, state, args["asset"])
                if asset["file"].suffix.lower() != ".mp4":
                    raise ValueError("Import an MP4, or convert with local code.")
                take["asset"] = public_asset(asset)
                shutil.copyfile(asset["file"], output)
            return finish_take(root, state, take)
    raise ValueError("Unknown adaptive operation.")
