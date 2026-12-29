"""Edit immutable takes inside the same networkless sandbox as Code to Video."""
import base64
import math
import os
import re
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory

from .adaptive_store import group, install, shot_keys, take_file, uid
from .experimental import _check_cut, cache_thumbnail, preview, project_file
from .experimental_render import _run, _sandbox, preview_video, probe_video


def inspect(root, path):
    summary, frames = preview_video(root, path)
    cache_thumbnail(path, frames)
    return {"text": f"{path.relative_to(root)}: {summary}. Samples in time order.",
            "image": "data:image/jpeg;base64," + base64.b64encode(frames).decode()}


def boundaries(root, path, threshold=.3):
    """Measure the decoded clip, not the planned shot durations. Never install cuts."""
    if type(threshold) not in (float, int) or not .01 <= threshold <= 1:
        raise ValueError("Use a scene change threshold from 0.01 to 1.")
    _, duration, _ = probe_video(root, path)
    data = _run(_sandbox(root, path, writable=False) + [
        "ffmpeg", "-v", "error", "-threads", "2", "-filter_threads", "2",
        "-i", "/out/video.mp4", "-an", "-vf",
        f"setpts=PTS-STARTPTS,scale=320:-2,format=rgb24,select='gt(scene,{threshold})',"
        "metadata=mode=print:key=lavfi.scene_score:file=-", "-f", "null", "-",
    ], 120)
    times = [float(t) for t in re.findall(rb"pts_time:([\d.eE+-]+)", data)]
    cuts = [t for t in times if 0 < t < duration]
    return {"duration": duration, "suggested_cuts": cuts[:256], "truncated": len(cuts) > 256}


def save_reference(draft, target):
    """Publish a complete still under a readable name without clobbering a prior version."""
    for n in count(1):
        path = target if n == 1 else target.with_stem(f"{target.stem}-{n}")
        try:
            os.link(draft, path)
        except FileExistsError:
            continue
        return path


def camera_view(root, path, seconds=None):
    """Extract a reference in isolation; a transition without a cut uses its last frame."""
    if seconds is None:
        cuts = boundaries(root, path)["suggested_cuts"]
        if cuts:
            seconds = cuts[0]
        else:
            _, duration, fps = probe_video(root, path)
            seconds = max(0, duration - 1 / fps) if fps > 0 else 0
    else:
        _, duration, _ = probe_video(root, path)
        if type(seconds) not in (float, int) or not 0 <= seconds < duration:
            raise ValueError("Choose a time in seconds inside the source clip.")
    target = project_file(root, "adaptive/previs/camera-view.png", {".png"}, scope="adaptive", write=True)
    with TemporaryDirectory(dir=target.parent, prefix=".extract-") as temp:
        frame = Path(temp) / "image.png"
        frame.touch()
        _run(_sandbox(root, frame, writable=True) + [
            "ffmpeg", "-v", "error", "-threads", "2", "-y", "-ss", f"{seconds:.6f}",
            "-i", "/project/" + path.relative_to(root).as_posix(), "-frames:v", "1",
            "-threads", "2", "/out/image.png",
        ], 60)
        result = preview(frame)
        target = save_reference(frame, target)
    cache_thumbnail(target)
    result["text"] = f"{target.relative_to(root)} from {path.relative_to(root)} at {seconds:.3f}s. No shots changed."
    return result


def encode(root, path, args):
    path.touch()
    _run(_sandbox(root, path, writable=True) + [
        "ffmpeg", "-v", "error", "-y", "-filter_threads", "2", "-filter_complex_threads", "2",
        *args, "-threads", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-movflags", "+faststart", "/out/video.mp4",
    ], 180)


def segment(root, take, index, start, end, *, whole=False):
    source = take_file(root, take["id"])
    clip = source
    if not whole:
        clip = take_file(root, take["id"], f"{index}.mp4", write=True)
        encode(root, clip, ["-i", source.relative_to(root).as_posix(), "-ss", str(start),
                            "-t", str(end - start), "-map", "0:v:0", "-map", "0:a:0?"])
    _, duration, fps = probe_video(root, clip)
    if not fps or abs(duration - (end - start)) > max(.1, 2 / fps):
        raise ValueError("The decoded interval does not match this cut. Review the source.")
    poster = clip.with_suffix(".png")
    poster.touch()
    _run(_sandbox(root, poster, writable=True) + [
        "ffmpeg", "-v", "error", "-y", "-i", clip.relative_to(root).as_posix(),
        "-vf", "scale=640:640:force_original_aspect_ratio=decrease",
        "-frames:v", "1", "-threads", "2", "/out/image.png",
    ], 30)
    return dict(file=clip.name, start=start, end=end, duration=duration)


def prepare_take(root, take):
    """Probe and segment private take files before committing to the shared cut."""
    source = take_file(root, take["id"])
    result = inspect(root, source)
    _, duration, _ = probe_video(root, source)
    take["duration"] = duration
    keys = take["keys"]
    if len(keys) == 1:
        take["segments"] = {keys[0]: segment(root, take, 0, 0, duration, whole=True)}
        take["status"] = "ready"
    else:
        take["status"] = "review"
        result["text"] += " Original saved. Awaiting visual review of shot count, order and actual cuts in Storyboard. Not selected."
    return result


def confirm(root, state, take, cuts):
    if take["status"] != "review":
        raise ValueError("Select an unconfirmed take.")
    keys = take["keys"]
    group(root, state, keys[0].split("/")[0], [int(k.split("/")[-1]) for k in keys])
    if len(cuts) != len(keys) - 1 or any(type(c) not in (float, int) or not math.isfinite(c) for c in cuts):
        raise ValueError("Mark every actual cut in seconds.")
    bounds = [0, *cuts, take["duration"]]
    if any(b <= a for a, b in zip(bounds, bounds[1:])):
        raise ValueError("Cuts must be increasing and inside the original video.")
    take["segments"] = {key: segment(root, take, i, bounds[i], bounds[i+1]) for i, key in enumerate(keys)}
    take["status"] = "ready"
    install(root, state, take, keys)


def compose(root, state):
    final = project_file(root, "adaptive/final_video.mp4", {".mp4"}, write=True, scope="adaptive")
    _check_cut(root, final, "adaptive")
    inputs, filters, labels, timeline = [], [], [], []
    cursor = 0
    for i, key in enumerate(shot_keys(root)):
        take = state["takes"].get(state["selected"].get(key))
        if not take or key not in take["segments"]:
            raise ValueError(f"Select a confirmed take for {key}.")
        part = take["segments"][key]
        clip = take_file(root, take["id"], part["file"])
        if not i:
            stream, _, _ = probe_video(root, clip)
            w, h = (int(stream[k]) // 2 * 2 for k in ("width", "height"))
        inputs += ["-threads", "2", "-i", clip.relative_to(root).as_posix()]
        seconds = part["duration"]
        filters.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                       f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,setpts=PTS-STARTPTS[v{i}]")
        audio = _run(_sandbox(root, clip, writable=False) + [
            "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index",
            "-of", "csv=p=0", "/out/video.mp4"], 15)
        track = f"[{i}:a:0]aresample=48000,apad" if audio else "anullsrc=r=48000:cl=stereo"
        filters.append(f"{track},aformat=channel_layouts=stereo,atrim=duration={seconds},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
        timeline.append(dict(key=key, take=take["id"], start=cursor, end=cursor + seconds))
        cursor += seconds
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=1[v][a]")
    with TemporaryDirectory(dir=final.parent, prefix=".compose-") as temp:
        draft = Path(temp) / "final_video.mp4"
        encode(root, draft, inputs + ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]"])
        _, actual, _ = probe_video(root, draft)
        if abs(actual - cursor) > .1 + len(labels) / 30:
            raise ValueError("Timeline duration mismatch. The previous cut was kept.")
        info = inspect(root, draft)
        info["text"] = info["text"].replace(str(draft.relative_to(root)), "adaptive/final_video.mp4")
        version = uid()
        saved = take_file(root, version, "cut.mp4", write=True)
        os.link(draft, saved)
        draft.replace(final)
        thumb = Path(temp) / ".final_video.mp4.thumb.jpg"
        if thumb.is_file():
            thumb.replace(final.with_name(".final_video.mp4.thumb.jpg"))
        state.setdefault("cuts", []).append({"id": version, "timeline": timeline})
        state["stale"] = False
        return info
