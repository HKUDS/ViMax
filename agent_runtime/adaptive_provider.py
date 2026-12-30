"""Model-specific video capabilities and transport. No provider syntax in project plans."""

import base64
import mimetypes
import os
import re
from collections import Counter
from urllib.parse import urlsplit

from . import config

ROUTER = "https://openrouter.ai/api/v1"
LXMONE = "https://lxmone.xyz/v1"
WIDE = ["16:9", "9:16"]
FIVE = WIDE + ["1:1", "4:3", "3:4"]
SIX = WIDE + ["1:1", "4:3", "3:4", "21:9"]
IMAGE_ROLES = ["identity", "location", "prop", "vehicle", "style", "wardrobe", "appearance"]
MOVIE_ROLES = ["motion", "camera", "timing", "previs"]
AUDIO_ROLES = ["voice", "rhythm", "sound"]
FORMATS = {"image": [".png", ".jpg", ".jpeg", ".webp"], "video": [".mp4"], "audio": [".mp3", ".wav"]}
LIMITS = {"image": 10, "video": 32, "audio": 10}


class JobRejected(Exception):
    pass


def _lxmone_capabilities(model):
    has_uploader = os.getenv("VIMAX_ADAPTIVE_UPLOAD_URL", "").startswith("https://")
    info = dict(
        verified=True,
        provider="lxmone",
        model=model,
        frames=["first_frame", "last_frame"],
        modes=["text"],
        mix_frames=False,
        groups=False,
        edit=False,
        ratios=SIX,
        roles={},
        max_counts={},
        formats=FORMATS,
        max_mb=LIMITS,
        total_mb=64,
        total=0,
    )
    if model == "seedance-2.6-flash":
        info.update(
            durations=list(range(4, 31)),
            modes=["text", "frames", "reference"],
            roles={"image": IMAGE_ROLES},
            max_counts={"image": 10},
            total=10,
        )
        if has_uploader:
            info["roles"].update(video=MOVIE_ROLES, audio=AUDIO_ROLES)
            info["max_counts"].update(video=5, audio=5)
            info["total"] = 20
        else:
            info["transport"] = "Video/audio require a configured HTTPS uploader. Use local compositing instead."
    elif model == "wan3.0-video":
        info.update(
            durations=list(range(4, 31)),
            ratios=FIVE,
            modes=["text", "frames", "reference"],
            roles={"image": IMAGE_ROLES},
            max_counts={"image": 10},
            total=10,
        )
        if has_uploader:
            info["roles"].update(video=MOVIE_ROLES, audio=AUDIO_ROLES)
            info["max_counts"].update(video=5, audio=5)
            info["total"] = 20
        else:
            info["transport"] = "Video/audio require a configured HTTPS uploader. Use local compositing instead."
    elif model == "seedance-2.6":
        info.update(durations=list(range(4, 31)), frames=[])
        if has_uploader:
            info.update(
                modes=["text", "reference"],
                roles={"image": IMAGE_ROLES, "video": MOVIE_ROLES, "audio": AUDIO_ROLES},
                max_counts={"image": 30, "video": 10, "audio": 10},
                total=50,
            )
        else:
            info["transport"] = "References on seedance-2.6 require a configured HTTPS uploader."
    elif model == "kling-4.5-preview":
        info.update(durations=list(range(10, 46)))
        if has_uploader:
            info.update(modes=["text", "frames"], total=2)
        else:
            info["transport"] = "Reference images on kling-4.5-preview require a configured HTTPS uploader."
    elif model == "pixverse-v7":
        info.update(durations=list(range(4, 61)), frames=["first_frame"])
        if has_uploader:
            info.update(
                modes=["text", "frames", "reference"],
                roles={"image": IMAGE_ROLES, "video": MOVIE_ROLES, "audio": AUDIO_ROLES},
                max_counts={"image": 30, "video": 5, "audio": 5},
                total=40,
            )
        else:
            info["transport"] = "References on pixverse-v7 require a configured HTTPS uploader."
    elif model == "happywan":
        info.update(durations=list(range(4, 46)), groups=True, shot_control="natural language; verify cuts")
        if has_uploader:
            info.update(
                modes=["text", "frames", "reference"],
                roles={"image": IMAGE_ROLES, "video": MOVIE_ROLES, "audio": AUDIO_ROLES},
                max_counts={"image": 50, "video": 10, "audio": 10},
                total=70,
            )
        else:
            info["transport"] = "References on happywan require a configured HTTPS uploader."
    else:
        return {"verified": False, "reason": "Unverified model. Use code or select a supported video model."}
    return info


def capabilities():
    """Conservative intersection of endpoint features and supported local transports."""
    model = config.video_model()
    base = config.video_base_url().rstrip("/")
    if base == LXMONE:
        return _lxmone_capabilities(model)
    if base != ROUTER:
        return {"verified": False, "reason": "Unverified video endpoint. Use local rendering or configure a supported model."}
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", model):
        return {"verified": False, "reason": "Unverified video model."}
    info = dict(verified=True, provider="openrouter", model=model, frames=["first_frame", "last_frame"],
                modes=["text", "frames"], mix_frames=False, groups=False, edit=False, ratios=SIX,
                roles={}, max_counts={}, formats=FORMATS, max_mb=LIMITS, total_mb=64, total=2)
    if model == "alibaba/happywan":
        info.update(durations=list(range(2, 46)), groups=True, shot_control="natural language; verify cuts",
                    modes=["text", "frames", "reference"], roles={"image": IMAGE_ROLES},
                    max_counts={"image": 50}, total=70, last_only=True)
        if os.getenv("VIMAX_ADAPTIVE_UPLOAD_URL", "").startswith("https://"):
            info["roles"].update(video=MOVIE_ROLES, audio=AUDIO_ROLES)
            info["max_counts"].update(video=10, audio=10)
            info["edit"] = True
        else:
            info["transport"] = "Video/audio require a configured HTTPS uploader. Use local compositing instead."
    elif model == "google/gemini-omni-1.2-flash":
        info.update(durations=list(range(3, 16)), ratios=WIDE, edit=True)
    elif model == "google/veo-3.1-lite":
        info.update(durations=[4, 6, 8], ratios=WIDE)
    elif model == "minimax/hailuo-3-max":
        info.update(durations=list(range(5, 16)))
    else:
        return {"verified": False, "reason": "Unverified model. Use code or select a supported video model."}
    return info


def check_inputs(caps, mode, refs, duration, ratio, shot_count):
    if not caps["verified"] or not (mode in caps["modes"] or (mode == "edit" and caps["edit"])):
        raise ValueError("Unsupported video input. Use code, or choose a model supporting these references.")
    if type(duration) is not int or duration not in caps["durations"] or ratio not in caps["ratios"]:
        raise ValueError("Duration or aspect ratio unsupported. Check the available video capabilities.")
    if shot_count > 1 and not caps["groups"]:
        raise ValueError("This model needs one request per shot.")
    if (mode == "text") != (not refs):
        raise ValueError("Text takes no references. All other modes need references.")
    if mode == "frames":
        positions = [r["role"] for r in refs]
        if (len(set(positions)) != len(refs) or any(r["type"] != "image" or r["role"] not in caps["frames"] for r in refs)
                or ("first_frame" not in positions and not caps.get("last_only"))):
            raise ValueError("Specify supported first/last frames only. Do not mix them with references.")
    if mode == "edit" and (len(refs) != 1 or refs[0]["type"] != "video" or refs[0]["role"] != "source"):
        raise ValueError("Editing requires exactly one source video.")
    if mode == "reference":
        counts = Counter(r["type"] for r in refs)
        if counts["audio"] and not (counts["image"] or counts["video"]):
            raise ValueError("Audio guidance needs an image or video reference.")
        for r in refs:
            if r["role"] not in caps["roles"].get(r["type"], []):
                raise ValueError(f"Unsupported {r['type']} role. {caps.get('transport', 'Change the model or use code.')}")
        if any(n > caps["max_counts"][k] for k, n in counts.items()) or sum(counts.values()) > caps["total"]:
            raise ValueError("Too many reference assets. Reduce the selection.")
    for r in refs:
        kind, path = r["type"], r["file"]
        if path.suffix.lower() not in FORMATS[kind] or not 0 < path.stat().st_size <= LIMITS[kind] << 20:
            raise ValueError(f"Unsupported {kind} format or size. Use {FORMATS[kind]} up to {LIMITS[kind]} MB.")
    if sum(r["file"].stat().st_size for r in refs) > caps["total_mb"] << 20:
        raise ValueError("Reduce the total reference size.")


def validate_media(root, refs):
    """Check all files before uploading even the first one."""
    from PIL import Image
    from .experimental_render import _run, _sandbox, probe_video

    for ref in refs:
        path = ref["file"]
        if ref["type"] == "image":
            try:
                with Image.open(path, formats=["JPEG", "PNG", "WEBP"]) as image:
                    if Image.MIME[image.format] != mimetypes.guess_type(path.name)[0]:
                        raise ValueError("The image format does not match the filename.")
                    image.verify()
            except (OSError, Image.DecompressionBombError, SyntaxError):
                raise ValueError("Invalid or oversized reference image.") from None
        elif ref["type"] == "video":
            probe_video(root, path)
        else:
            data = _run(_sandbox(root, path, writable=False) + [
                "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index",
                "-of", "csv=p=0", "/out/video.mp4"], 15)
            if not data.strip():
                raise ValueError("Invalid audio reference.")


async def _upload_media_url(ref):
    path = ref["file"]
    mime = mimetypes.guess_type(path.name)[0]
    # Only the operator can configure this transport. Never pass the model key to storage.
    import aiohttp
    endpoint = os.environ["VIMAX_ADAPTIVE_UPLOAD_URL"]
    headers = {"Content-Type": mime}
    if token := os.getenv("VIMAX_ADAPTIVE_UPLOAD_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90), trust_env=False) as client:
        async with client.post(endpoint, data=path.read_bytes(), headers=headers, allow_redirects=False) as res:
            res.raise_for_status()
            url = (await res.json())["url"]
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise RuntimeError("Invalid storage response")
    return url


async def _media_url(model, ref):
    path = ref["file"]
    mime = mimetypes.guess_type(path.name)[0]
    if ref["type"] == "image" or model == "google/gemini-omni-1.2-flash":
        return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()
    return await _upload_media_url(ref)


def compile_prompt(refs, parts, mode, label=None):
    """Compile only explicit tokens. Preserve literal text and deduplicate version bindings."""
    slots, bindings, unique, counts = {}, {}, [], Counter()
    for r in refs:
        key = (r["asset_id"], r["version"])
        if key not in slots:
            counts[r["type"]] += 1
            slots[key] = label(r, counts[r["type"]]) if label else (
                f"@{r['type'].title()}{counts[r['type']]}" if mode == "reference" else r["role"].replace("_", " "))
            unique.append(r)
        elif mode != "reference":
            raise ValueError("Ambiguous frame or source. Use distinct assets.")
        bindings[r["id"]] = slots[key]
    prompt = []
    for part in parts:
        if isinstance(part, str):
            prompt.append(part)
        elif isinstance(part, dict) and set(part) == {"ref"} and part["ref"] in bindings:
            prompt.append(bindings[part["ref"]])
        else:
            raise ValueError("Unknown prompt reference. Use a reference id from this request.")
    if mode == "reference":
        prompt.append("\n" + "; ".join(f"{bindings[r['id']]}: {r['role']}" for r in refs))
    return "".join(prompt), bindings, unique


async def generate(caps, request, refs, on_submit, resume_id=None, before_submit=None):
    key = config.video_api_key()
    if not key:
        raise ValueError("Configure the video key in Settings.")
    model = caps["model"]
    if caps.get("provider") == "lxmone":
        from tools.video_generator_lxmone_api import (
            LxmoneVideoJobFailed,
            VideoGeneratorLxmoneAPI,
            _build_video_payload,
        )

        client = VideoGeneratorLxmoneAPI(api_key=key, model=model, base_url=LXMONE)
        if resume_id:
            try:
                return await client.poll_video(resume_id)
            except LxmoneVideoJobFailed:
                raise JobRejected from None
        payload = _build_video_payload(
            model=model,
            prompt=request["compiled"],
            reference_image_paths=[],
            aspect_ratio=request["ratio"],
            duration=request["duration"],
            resolution=None,
        )
        request["options"] = {"resolution": payload["resolution"]}
        url_only_images = model in {"seedance-2.6", "kling-4.5-preview", "pixverse-v7", "happywan"}
        for ref in refs:
            if ref["type"] == "image" and not url_only_images:
                media_url = await _media_url(model, ref)
            else:
                media_url = await _upload_media_url(ref)
            if ref["type"] == "image":
                payload.setdefault("reference_images", []).append(media_url)
            elif ref["type"] == "video":
                payload.setdefault("reference_videos", []).append(media_url)
            elif ref["type"] == "audio":
                payload.setdefault("reference_audios", []).append(media_url)
        if before_submit:
            before_submit()
        try:
            return await client.submit_video(payload, on_submit=on_submit)
        except LxmoneVideoJobFailed:
            raise JobRejected from None

    from tools.video_generator_openrouter_api import VideoGeneratorOpenRouterAPI, VideoJobFailed, _video_options

    client = VideoGeneratorOpenRouterAPI(api_key=key, model=model, base_url=ROUTER)
    if resume_id:
        try:
            return await client.poll_video(resume_id)
        except VideoJobFailed:
            raise JobRejected from None
    payload = {"model": model, "prompt": request["compiled"], "aspect_ratio": request["ratio"],
               **_video_options(model, request["ratio"])}
    payload["duration"] = request["duration"]
    request["options"] = {k: payload[k] for k in ("generate_audio", "resolution") if k in payload}
    if request["mode"] == "edit":
        payload["task"] = "edit"
    for ref in refs:
        kind = ref["type"] + "_url"
        item = {"type": kind, kind: {"url": await _media_url(model, ref)}}
        if request["mode"] == "frames":
            item["frame_type"] = ref["role"]
            payload.setdefault("frame_images", []).append(item)
        else:
            payload.setdefault("input_references", []).append(item)
    if before_submit:
        before_submit()
    try:
        return await client.submit_video(payload, on_submit=on_submit)
    except VideoJobFailed:
        raise JobRejected from None
