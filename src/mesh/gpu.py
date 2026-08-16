import os
import sys
from importlib.util import find_spec
from pathlib import Path


def configure_cuda_dll_search_path() -> None:
    """
    Windows doesn't consult site-packages for DLL resolution the way
    Linux uses rpath, so the CUDA/cuDNN DLLs shipped inside the
    pip packages are invisible until their
    directories are explicitly added to the process DLL search path.
    """
    if sys.platform != "win32":
        return

    spec = find_spec("nvidia")
    if spec is None or not spec.submodule_search_locations:
        return

    nvidia_root = Path(next(iter(spec.submodule_search_locations)))
    bin_dirs = list(nvidia_root.glob("*/bin"))

    # Some of the CUDA/cuDNN DLLs delay-load their own dependencies through
    # plain LoadLibrary which only consults PATH - 
    # add_dll_directory alone isn't enough for them.
    os.environ["PATH"] = (
        os.pathsep.join(str(d) for d in bin_dirs) + os.pathsep + os.environ["PATH"]
    )
    for bin_dir in bin_dirs:
        os.add_dll_directory(str(bin_dir))
