import os
import stat
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import requests


def download_to_file(url, save_path, *, chunk_size):
    """Publish the streamed artifact only after the entire response has been written."""
    destination = Path(save_path).resolve()
    with TemporaryDirectory(dir=destination.parent) as directory:
        pending = Path(directory) / "download"
        with closing(requests.get(url, stream=True, timeout=(10, 300))) as response:
            response.raise_for_status()
            with pending.open("wb") as stream:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    stream.write(chunk)
        try:
            mode = destination.stat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(mode):
                raise OSError(f"Expected a regular file: {destination}")
            if not os.access(destination, os.W_OK):
                raise PermissionError(f"Cannot write to {destination}")
            pending.chmod(mode & 0o777)
        pending.replace(destination)
