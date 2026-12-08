"""Part 4: put the CUDA wheels' library folders on the path before CTranslate2 loads.

CTranslate2 only finds the pip-installed cuBLAS/cuDNN libraries if their `lib`
folders are on LD_LIBRARY_PATH when the process starts. So the voice service
re-execs itself once with them added, before anything imports faster-whisper.
"""

import importlib.util
import os
import sys
from collections.abc import Callable, Mapping

NVIDIA_PACKAGES = ("nvidia.cublas", "nvidia.cudnn")


def nvidia_lib_dirs() -> list[str]:
    """The `lib` folders of the installed nvidia.cublas and nvidia.cudnn packages."""
    dirs = []
    for name in NVIDIA_PACKAGES:
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:  # the parent `nvidia` package is absent
            continue
        if spec is None or not spec.submodule_search_locations:
            continue
        for package_dir in spec.submodule_search_locations:
            lib_dir = os.path.join(package_dir, "lib")
            if os.path.isdir(lib_dir):
                dirs.append(lib_dir)
    return dirs


def env_with_lib_dirs(
    env: Mapping[str, str], dirs: list[str]
) -> dict[str, str] | None:
    """A copy of `env` with any missing `dirs` prepended to LD_LIBRARY_PATH.

    Returns None when every dir is already on the path (or there are none).
    """
    current = env.get("LD_LIBRARY_PATH", "")
    present = current.split(":") if current else []
    missing = [d for d in dirs if d not in present]
    if not missing:
        return None
    new_env = dict(env)
    new_env["LD_LIBRARY_PATH"] = ":".join([*missing, *present])
    return new_env


def ensure_lib_path(
    argv: list[str],
    *,
    dirs: list[str] | None = None,
    execve: Callable[[str, list[str], Mapping[str, str]], None] = os.execve,
) -> None:
    """Re-exec this interpreter once with the CUDA library dirs on the path.

    Returns without exec'ing when the path already has them, so the
    re-exec'd process does not loop.
    """
    if dirs is None:
        dirs = nvidia_lib_dirs()
    new_env = env_with_lib_dirs(os.environ, dirs)
    if new_env is None:
        return
    execve(sys.executable, [sys.executable, *argv], new_env)
