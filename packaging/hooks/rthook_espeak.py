"""Point espeak-ng at the bundled voice data, before anything imports it.

espeak-ng keeps its data path in a fixed `char path_home[160]` (N_PATH_HOME).
Given a longer path it silently discards it, falls back to the directory that
was compiled into the wheel on the build machine (/Users/runner/work/...),
fails to find phontab there, and then calls exit() instead of raising - so the
process dies with no Python traceback at all.

A normal install is well clear of the limit:
    /Applications/Mesh.app/Contents/Resources/_internal/espeakng_loader/espeak-ng-data
is about 85 characters. But an app run from a deep folder is not, so if the
bundled path is too long we stage a copy somewhere short and use that.

Runs as a PyInstaller runtime hook, i.e. before user code imports kokoro_onnx.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

# espeak's buffer is 160; leave room for the longest filename it appends
# underneath (the *_dict files, plus "/espeak-ng-data" in some code paths).
_MAX_PATH_LEN = 140


def _staged_copy(source: Path) -> Path | None:
    """Copy the data somewhere short. Cheap after the first run."""
    target = Path(tempfile.gettempdir()) / "mesh-espeak" / source.name
    try:
        if not (target / "phontab").is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
        return target
    except OSError:
        return None


def _configure() -> None:
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return

    bundled = Path(meipass) / "espeakng_loader" / "espeak-ng-data"
    if not (bundled / "phontab").is_file():
        return

    chosen = bundled
    if len(str(bundled)) > _MAX_PATH_LEN:
        staged = _staged_copy(bundled)
        if staged is not None:
            chosen = staged

    os.environ["ESPEAK_DATA_PATH"] = str(chosen)


_configure()
