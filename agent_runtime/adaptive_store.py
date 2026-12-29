"""Small per-project ledger. Only trusted tools may change the selected cut."""
import json
import os
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .experimental import project_file, _validate_document

KINDS = {ext: kind for kind, exts in {
    "image": [".png", ".jpg", ".jpeg", ".webp"],
    "video": [".mp4", ".webm", ".mov"],
    "audio": [".mp3", ".wav", ".m4a"],
}.items() for ext in exts}
SHOT = re.compile(r"adaptive/(scene_(?:0|[1-9]\d*))/shots/(\d+)/video\.mp4")


def uid():
    return uuid.uuid4().hex[:20]


def write_json(path, data):
    with TemporaryDirectory(dir=path.parent, prefix=".save-") as tmp:
        src = Path(tmp) / "state"
        src.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf8")
        src.replace(path)


@contextmanager
def resource_lock(root, name, *, wait=0):
    """Advisory locks are released by the OS even when a worker is killed."""
    folder = root / ".adaptive"
    path = folder / name
    if path.parent != folder or folder.resolve() != folder or path.is_symlink() or (folder / "index.json").is_symlink():
        raise ValueError("Invalid project metadata directory.")
    folder.mkdir(mode=0o700, exist_ok=True)
    with path.open("a+b") as handle:
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise ValueError("Project busy. This operation is already running.") from None
                time.sleep(.025)
        yield


@contextmanager
def project(root):
    # Worker, editor and asset picker are separate processes. Never race a user lock.
    with resource_lock(root, "lock", wait=2):
        path = root / ".adaptive" / "index.json"
        state = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {
            "assets": {}, "takes": {}, "selected": {}, "locked": [], "mentions": [], "decisions": [],
        }
        yield state
        write_json(path, state)


def snapshot(root, state):
    write_json(root / ".adaptive/index.json", state)


def refresh_assets(root, state):
    """No UI listing limit. Track renames by file identity, never by display name."""
    # Active shot paths are replaceable aliases. Reference the immutable media instead.
    aliases = {f"adaptive/{key}/{name}" for key in state["selected"] for name in ("video.mp4", "preview.png")}
    originals = {}
    for i, take in enumerate(state["takes"].values(), 1):
        base = "adaptive/takes/" + take["id"] + "/"
        if take["status"] in {"review", "dismissed", "ready"}:
            originals[base + "source.mp4"] = "Camera transition" if take["method"] == "Camera" else f"Take {i} · Original"
        for key, part in take.get("segments", {}).items():
            scene, _, shot = key.split("/")
            title = f"Scene {int(scene[6:])+1} · Shot {int(shot)+1} · Take {i}"
            originals[base + part["file"]] = title
            originals[base + Path(part["file"]).with_suffix(".png").name] = title + " still"
    found = {}
    for parent, folders, files in os.walk(root):
        folders[:] = [x for x in folders if not x.startswith(".") and not (Path(parent) / x).is_symlink()]
        for name in files:
            path = Path(parent) / name
            kind = KINDS.get(path.suffix.lower())
            if not kind or name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if rel in aliases or (rel.startswith("adaptive/takes/") and rel not in originals):
                continue
            stat = path.stat()
            inode = (stat.st_dev, stat.st_ino)
            stamp = [*inode, stat.st_mtime_ns, stat.st_size]
            title = path.stem
            if name in ("source.mp4", "video.mp4", "first_frame.png", "preview.png", "portrait.png"):
                title = " / ".join(rel.split("/")[-4:-1]) + " · " + title
            thumb = path.with_name(f".{name}.thumb.jpg")
            if not thumb.exists() and kind == "video" and rel in originals:
                thumb = path.with_suffix(".png")
            preview = thumb.relative_to(root).as_posix() if thumb.is_file() and thumb.resolve() == thumb else None
            found[rel] = dict(name=originals.get(rel, title), path=rel, type=kind, inode=inode, stamp=stamp,
                              missing=False, size=stat.st_size, thumbnail=preview)

    _reconcile_assets(state["assets"], found)


def _reconcile_assets(assets, found):
    def match(previous, identity):
        if not found or not previous:
            return previous
        candidates = {}
        for entry in found.values():
            candidates.setdefault(identity(entry), []).append(entry)
        unmatched = []
        for asset in previous:
            matches = candidates.get(identity(asset))
            if not matches:
                unmatched.append(asset)
                continue
            entry = matches.pop()
            if asset.get("stamp") != entry["stamp"]:
                asset["version"] += 1
            asset.update(entry)
            del found[entry["path"]]
        return unmatched

    def match_files(previous):
        # Hard links share an inode. Prefer unchanged paths, then filenames
        # that survived a directory rename, before matching by inode alone.
        previous = match(previous, lambda a: (*a["inode"], a["path"]))
        previous = match(previous, lambda a: (*a["inode"], Path(a["path"]).name))
        return match(previous, lambda a: tuple(a["inode"]))

    # A missing hard link must not take a live asset's ID when it moves.
    live = [a for a in assets.values() if not a.get("missing")]
    missing = [a for a in assets.values() if a.get("missing")]
    unmatched = match_files(live)
    unmatched.extend(match_files(missing))

    # Only reuse IDs by path for replacements left after tracking moves.
    for asset in match(unmatched, lambda a: a["path"]):
        asset["missing"] = True
    for entry in found.values():
        key = uid()
        assets[key] = dict(entry, asset_id=key, version=1)


def public_asset(a):
    return {k: a.get(k) for k in ("asset_id", "version", "name", "path", "type", "size", "missing", "thumbnail")}


def resolve(root, state, ref):
    if any(field in ref for field in ("start", "end", "start_seconds", "end_seconds", "segment")):
        raise ValueError("Trim the requested interval into a new previs asset before referencing it.")
    asset = state["assets"].get(ref.get("asset_id"))
    if not asset or asset["missing"] or type(ref.get("version")) is not int or asset["version"] != ref["version"]:
        raise ValueError("Missing or changed project asset. Select it again with @.")
    if ref.get("type") != asset["type"]:
        raise ValueError("Asset type changed. Select the reference again.")
    file = project_file(root, asset["path"], KINDS)
    stat = file.stat()
    if [stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size] != asset["stamp"]:
        raise ValueError(f"{asset['name']} changed. Select it again with @.")
    return {**public_asset(asset), "file": file, "role": ref.get("role", "auto")}


def references(root, state, refs, allowed):
    ids, result = set(), []
    for ref in refs:
        name = ref["id"]
        if not re.fullmatch(r"[\w-]{1,64}", name) or name in ids or name.startswith("sk-"):
            raise ValueError("Give each prompt reference a unique id.")
        ids.add(name)
        asset = resolve(root, state, ref)
        if allowed is not None:
            match = next((a for a in allowed if a["asset_id"] == asset["asset_id"] and a["version"] == asset["version"]), None)
            if not match or match["role"] not in ("auto", asset["role"]):
                raise ValueError("This asset version or role was not authorized for this turn.")
        result.append(dict(asset, id=name))
    return result


def boards(root):
    paths = (root / "adaptive").glob("scene_*/storyboard.json")
    for p in sorted(paths, key=lambda p: int(p.parent.name[6:]) if p.parent.name[6:].isdigit() else -1):
        board = project_file(root, p.relative_to(root), {".json"})
        shots = json.loads(board.read_text(encoding="utf8"))
        _validate_document(board, shots)
        yield board.parent.name, shots


def shot_keys(root):
    return [f"{scene}/shots/{s['idx']}" for scene, shots in boards(root) for s in shots]


def group(root, state, scene, ids):
    if not ids or any(type(i) is not int for i in ids):
        raise ValueError("Supply shot IDs in storyboard order.")
    shots = dict(boards(root)).get(scene, [])
    order = [s["idx"] for s in shots]
    if ids[0] not in order or order[order.index(ids[0]):][:len(ids)] != ids:
        raise ValueError("Shots must be consecutive and in cut order in one scene.")
    keys = [f"{scene}/shots/{i}" for i in ids]
    if set(keys).intersection(state["locked"]):
        raise ValueError("This includes a locked shot. Split the group or ask the user to unlock it.")
    return keys


def guard_board(state, path, text):
    if path.name != "storyboard.json" or not path.exists():
        return
    def mapping(data):
        return {f"{path.parent.name}/shots/{s['idx']}": s for s in data}
    old = mapping(json.loads(path.read_text(encoding="utf8")))
    new = mapping(json.loads(text))
    if any(old.get(key) != new.get(key) for key in state["locked"] if key in old):
        raise ValueError("A locked shot cannot be removed or revised.")


def take_file(root, take_id, filename="source.mp4", *, write=False):
    return project_file(root, f"adaptive/takes/{take_id}/{filename}", {".mp4", ".png"}, write=write, scope="adaptive")


def install(root, state, take, keys):
    """Stage every output before touching the active cut. The original is immutable."""
    if set(keys).intersection(state["locked"]):
        raise ValueError("Unlock the shot before switching takes.")
    changes = []
    with TemporaryDirectory(dir=root / ".adaptive") as tmp:
        for i, key in enumerate(keys):
            clip = take_file(root, take["id"], take["segments"][key]["file"])
            for source, name in [(clip, "video.mp4"), (clip.with_suffix(".png"), "preview.png")]:
                if not source.is_file() or source.resolve() != source:
                    raise ValueError("Missing take media.")
                target = project_file(root, f"adaptive/{key}/{name}", {".mp4", ".png"}, write=True, scope="adaptive")
                stage = Path(tmp) / f"{i}-{name}"
                shutil.copyfile(source, stage)
                backup = stage.with_suffix(".old")
                if target.exists():
                    os.link(target, backup)
                changes.append((target, stage, backup))
        try:
            for target, stage, _ in changes:
                stage.replace(target)
            state["selected"].update({key: take["id"] for key in keys})
            state["stale"] = True
            snapshot(root, state)
        except BaseException:
            for target, stage, backup in changes:
                if not stage.exists():
                    if backup.exists():
                        backup.replace(target)
                    else:
                        target.unlink(missing_ok=True)
            raise
