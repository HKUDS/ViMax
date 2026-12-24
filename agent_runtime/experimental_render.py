"""Run a project renderer without exposing the host shell, network or credentials."""

from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile


def renderer_info():
    if not shutil.which("bwrap") or not shutil.which("prlimit"):
        return "Local rendering unavailable: install bubblewrap and util-linux on Linux."
    try:
        result = subprocess.check_output(["/usr/bin/ffmpeg", "-version"], timeout=5, env={"PATH": "/usr/bin"})
        return result.decode().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        return "Local rendering unavailable: install FFmpeg in /usr/bin."


def _sandbox(root: Path, output: Path, *, writable: bool) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap or not shutil.which("prlimit"):
        raise ValueError("Local rendering requires Linux, bubblewrap and util-linux. No host fallback.")
    args = [
        "prlimit", "--as=3221225472", "--fsize=268435456", "--cpu=150", "--nofile=256",
        "--nproc=2048", "--core=0", "--", bwrap, "--unshare-all", "--die-with-parent",
        "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME", "/tmp", "--setenv", "OPENBLAS_NUM_THREADS", "1",
        "--proc", "/proc", "--dev", "/dev",
    ]
    if b"--size" in subprocess.check_output([bwrap, "--help"]):
        args.extend(["--size", str(256 << 20)])
    args.extend(["--tmpfs", "/tmp"])
    for name in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/include", "/usr/share", "/bin", "/lib",
                 "/lib64", "/etc/alternatives", "/etc/ld.so.cache", "/etc/fonts", "/etc/ssl/openssl.cnf"):
        entry = Path(name)
        if entry.is_symlink():
            args.extend(["--symlink", os.readlink(entry), name])
        elif entry.exists():
            args.extend(["--ro-bind", name, name])
    # Only a single, precreated regular file leaves the namespace. Build products are disposable.
    mount = "/out/image.png" if output.suffix == ".png" else "/out/video.mp4"
    args.extend(["--ro-bind", str(root), "/project", "--chdir", "/project"])
    if (root / ".adaptive").is_dir():
        args.extend(["--tmpfs", "/project/.adaptive", "--remount-ro", "/project/.adaptive"])
    args.extend(["--bind" if writable else "--ro-bind", str(output), mount])
    return args


def _run(args: list[str], timeout: int) -> bytes:
    # Drain neither unbounded logs nor frames into the web process.
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        try:
            result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                    timeout=timeout, env={"PATH": os.environ["PATH"]})
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Renderer timed out. Reduce resolution, duration or complexity.") from exc
        if result.returncode:
            stderr.seek(max(0, stderr.tell() - 1800))
            raise ValueError(stderr.read().decode(errors="replace") or f"Renderer exited {result.returncode}")
        stdout.seek(0)
        return stdout.read(512 * 1024)


def _program(root: Path, entry: Path) -> list[str]:
    source = "/project/" + entry.relative_to(root).as_posix()
    programs = {
        ".py": ["python3", "-I", source],
        ".sh": ["bash", "-eu", "-o", "pipefail", source],
        ".cpp": ["bash", "-ec", 'g++ -std=c++17 -O2 "$1" -o /tmp/main && exec /tmp/main', "build", source],
    }
    if entry.suffix not in programs or not entry.is_file():
        raise ValueError("Choose a saved .py, .sh or .cpp entry point.")
    return programs[entry.suffix]


def render_image(root: Path, entry: Path, target: Path) -> None:
    """Import only a decoded, static PNG, never the renderer's raw output."""
    from PIL import Image

    command = _program(root, entry) if entry.suffix != ".svg" else [
        "ffmpeg", "-v", "error", "-y", "-i", entry.relative_to(root).as_posix(),
        "-frames:v", "1", "-threads", "2", "/out/image.png",
    ]
    with TemporaryDirectory(dir=target.parent, prefix=".image-") as tmp:
        output = Path(tmp) / "image.png"
        output.touch()
        _run(_sandbox(root, output, writable=True) + command, 180)
        try:
            with Image.open(output, formats=["PNG"]) as image:
                if image.width * image.height > 16_777_216:
                    raise ValueError("Render a PNG of at most 16 megapixels.")
                clean = Path(tmp) / "still.png"
                image.convert("RGBA").save(clean)
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Write a valid PNG to /out/image.png.") from exc
        clean.replace(target)


def bash(root: Path, args: dict, target: Path | None = None) -> dict:
    """Pi's BashOperations backend. Only an explicitly requested MP4 can persist."""
    command = args["command"]
    if not isinstance(command, str) or not command.strip() or "\x00" in command or len(command.encode()) > 100_000:
        raise ValueError("Supply a Bash command of up to 100 KB. Save longer programs with write_file.")
    timeout = args.get("timeout", 180)
    if type(timeout) not in (int, float) or not 0 < timeout <= 180:
        raise ValueError("Use a timeout between 0 and 180 seconds.")
    with TemporaryDirectory(dir=target.parent if target else root, prefix=".shell-") as tmp:
        video = Path(tmp) / "video.mp4"
        video.touch()
        argv = _sandbox(root, video, writable=True) + ["bash", "--noprofile", "--norc", "-s"]
        with TemporaryFile() as log:
            try:
                process = subprocess.run(argv, input=command.encode(), stdout=log, stderr=subprocess.STDOUT,
                                         timeout=timeout, env={"PATH": os.environ["PATH"]})
            except subprocess.TimeoutExpired:
                raise ValueError("Bash command timed out.") from None
            skipped = max(0, log.tell() - 48_000)
            log.seek(skipped)
            text = ("[output truncated]\n" if skipped else "") + log.read(48_000).decode(errors="replace")
        status = process.returncode
        reply = {"exitCode": status if status >= 0 else 128 - status, "text": text}
        if status or target is None:
            if not status and video.stat().st_size:
                reply["text"] += "\nTemporary video discarded. Specify path to save a verified MP4."
            return reply
        # Validate and sample the movie in a fresh namespace before replacing a previous take.
        summary, frames = preview_video(root, video)
        # A procedural shot need not have an input still. Capture a preview from the
        # actual clip, refreshing on every retake without replacing a supplied keyframe.
        if target.name == "video.mp4" and not (target.parent / "first_frame.png").exists():
            poster = Path(tmp) / "image.png"
            poster.touch()
            _run(_sandbox(root, poster, writable=True) + [
                "ffmpeg", "-v", "error", "-y", "-i", video.relative_to(root).as_posix(),
                "-vf", "scale=1280:1280:force_original_aspect_ratio=decrease",
                "-frames:v", "1", "-threads", "2", "/out/image.png",
            ], 30)
            poster.replace(target.parent / "preview.png")
        video.replace(target)
        return {**reply, "summary": summary, "frames": frames}


def probe_video(root: Path, video: Path):
    probe = _sandbox(root, video, writable=False)
    raw = _run(probe + ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,width,height,avg_frame_rate,duration,nb_frames",
                        "-of", "json", "/out/video.mp4"], 15)
    try:
        stream = json.loads(raw)["streams"][0]
        seconds = float(stream["duration"])
        fps = float(Fraction(stream["avg_frame_rate"]))
    except (KeyError, IndexError, ValueError, ZeroDivisionError) as exc:
        raise ValueError("Expected an MP4 video stream with duration and frame rate.") from exc
    if not 0 < seconds <= 600:
        raise ValueError("Write a playable MP4 up to 10 minutes long to /out/video.mp4.")
    return stream, seconds, fps


def preview_video(root: Path, video: Path) -> tuple[str, bytes]:
    stream, seconds, fps = probe_video(root, video)
    probe = _sandbox(root, video, writable=False)
    frames = _run(probe + ["ffmpeg", "-v", "error", "-threads", "2", "-i", "/out/video.mp4",
                           "-vf", f"fps=3/{seconds},scale=288:288:force_original_aspect_ratio=decrease,tile=3x1",
                           "-frames:v", "1", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1"], 40)
    if not frames.startswith(b"\xff\xd8"):
        raise ValueError("Could not decode preview frames.")
    summary = (f"{stream['codec_name']} {stream['width']}x{stream['height']}, {fps:g} fps, "
               f"{seconds:g}s, {stream.get('nb_frames', 'unknown')} frames, {video.stat().st_size} bytes")
    return summary, frames
