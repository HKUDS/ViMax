import logging
import os
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
import requests
from PIL import Image
from utils.retry import download_retry


@download_retry
def download_video(url, save_path):
    try:
        logging.info(f"Downloading video from {url} to {save_path}")

        response = requests.get(url, stream=True, timeout=(10, 300))
        response.raise_for_status()  # 检查请求是否成功
    
        with open(save_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)

        logging.info(f"Video downloaded successfully to {save_path}")
    
    except Exception as e:
        logging.error(f"Error downloading video: {e}")
        raise e


def video_edge_frame(path, *, last=False):
    """Read the first or last decoded frame, including for variable-frame-rate clips."""
    with closing(imageio_ffmpeg.read_frames(str(path), pix_fmt="rgb24")) as frames:
        meta = next(frames)
        frame = next(frames, None)
        if frame is None:
            raise ValueError(f"No video frames in {path}")
        if last:
            for frame in frames:
                pass
        return Image.frombytes("RGB", meta["size"], frame)


def concatenate_video_files(video_paths, output_path, codec="libx264", preset="medium"):
    paths = [Path(p).resolve() for p in video_paths]
    if not paths:
        raise ValueError("At least one video clip is required")
    metadata = []
    for path in paths:
        with closing(imageio_ffmpeg.read_frames(str(path))) as frames:
            metadata.append(next(frames))
    width, height = (2 * ((max(m["size"][axis] for m in metadata) + 1) // 2) for axis in (0, 1))
    fps = max(m["fps"] for m in metadata)
    with_audio = any(m.get("audio_codec") for m in metadata)
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y"]
    dest = Path(output_path)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp)
        entries = []
        # Normalize one shot at a time. Short or absent audio must not shift the next shot.
        vf = (f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
        for i, (path, meta) in enumerate(zip(paths, metadata)):
            inputs = ["-i", str(path)]
            audio = ["-an"]
            if with_audio:
                track = "0:a:0"
                if not meta.get("audio_codec"):
                    inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
                    track = "1:a:0"
                audio = ["-map", track, "-af", "apad", "-shortest", "-ar", "48000", "-ac", "2", "-c:a", "aac"]
            name = f"shot-{i}.mp4"
            subprocess.run([*ffmpeg, *inputs, "-map", "0:v:0", *audio, "-filter_threads", "1",
                            "-vf", vf, "-c:v", codec, "-preset", preset, "-pix_fmt", "yuv420p",
                            str(root / name)], check=True)
            entries.append(f"file '{name}'\n")
        manifest = root / "shots.ffconcat"
        manifest.write_text("".join(entries), encoding="ascii")
        rendered = root / "final.mp4"
        subprocess.run([*ffmpeg, "-f", "concat", "-safe", "1", "-i", str(manifest),
                        "-c", "copy", "-movflags", "+faststart", str(rendered)], check=True)
        os.replace(rendered, dest)
    return output_path
