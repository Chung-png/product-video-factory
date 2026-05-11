"""Locate the ``ffmpeg`` / ``ffprobe`` executables once and surface a clear
error if they are missing.

Without this module, a missing binary surfaces deep inside the pipeline as a
cryptic ``[WinError 2] The system cannot find the file specified`` (Windows)
or ``FileNotFoundError: 'ffmpeg'`` (POSIX). Users hit that mid-job — after
TTS or rendering has already started — which makes it look like a logic bug.

Resolution order for each binary:
1. Explicit env override: ``FFMPEG_PATH`` / ``FFPROBE_PATH``.
2. ``shutil.which`` against ``$PATH``.
3. A short list of well-known install locations (Windows
   ``C:\\ProgramData\\chocolatey\\bin``, winget shim, common Homebrew prefixes).

On the very first call we cache the resolved paths. If anything is missing
we raise :class:`MissingBinaryError` whose message tells the user exactly
how to install the binary on their OS.
"""
from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path


class MissingBinaryError(RuntimeError):
    """Raised when ffmpeg / ffprobe can't be located."""


_WINDOWS_HINTS = [
    r"C:\Program Files\ffmpeg\bin",
    r"C:\ffmpeg\bin",
    r"C:\ProgramData\chocolatey\bin",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"),
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"),
]

_POSIX_HINTS = [
    "/usr/local/bin",
    "/usr/bin",
    "/opt/homebrew/bin",
    "/home/linuxbrew/.linuxbrew/bin",
]


def _candidate_dirs() -> list[Path]:
    hints = _WINDOWS_HINTS if platform.system() == "Windows" else _POSIX_HINTS
    return [Path(p) for p in hints if p and Path(p).exists()]


def _install_hint(name: str) -> str:
    if platform.system() == "Windows":
        return (
            f"Không tìm thấy {name}. Cài đặt:\n"
            f"  winget install -e --id Gyan.FFmpeg\n"
            f"Sau khi cài XONG, ĐÓNG PowerShell và mở lại để PATH refresh, "
            f"rồi chạy lại uvicorn.\n"
            f"(Hoặc tải zip tại https://www.gyan.dev/ffmpeg/builds/ và "
            f"thêm thư mục bin vào PATH; hoặc đặt biến môi trường "
            f"{name.upper()}_PATH trỏ thẳng tới {name}.exe.)"
        )
    if platform.system() == "Darwin":
        return (
            f"Không tìm thấy {name}. Cài đặt:\n"
            f"  brew install ffmpeg\n"
            f"(Hoặc đặt biến môi trường {name.upper()}_PATH trỏ tới binary.)"
        )
    return (
        f"Không tìm thấy {name}. Cài đặt:\n"
        f"  sudo apt install ffmpeg   # Debian/Ubuntu\n"
        f"  sudo dnf install ffmpeg   # Fedora\n"
        f"(Hoặc đặt biến môi trường {name.upper()}_PATH.)"
    )


def _resolve(name: str) -> str:
    env_key = f"{name.upper()}_PATH"
    override = os.environ.get(env_key, "").strip()
    if override:
        if Path(override).is_file():
            return override
        raise MissingBinaryError(
            f"{env_key}={override!r} nhưng không phải file thực thi. "
            f"Sửa lại biến môi trường, hoặc bỏ {env_key} để tự dò trong PATH."
        )

    found = shutil.which(name)
    if found:
        return found

    # Last resort: scan known install locations.
    exe = f"{name}.exe" if platform.system() == "Windows" else name
    for d in _candidate_dirs():
        cand = d / exe
        if cand.is_file():
            return str(cand)

    raise MissingBinaryError(_install_hint(name))


_cache: dict[str, str] = {}


def ffmpeg() -> str:
    """Return absolute path to the ``ffmpeg`` executable."""
    if "ffmpeg" not in _cache:
        _cache["ffmpeg"] = _resolve("ffmpeg")
    return _cache["ffmpeg"]


def ffprobe() -> str:
    """Return absolute path to the ``ffprobe`` executable."""
    if "ffprobe" not in _cache:
        _cache["ffprobe"] = _resolve("ffprobe")
    return _cache["ffprobe"]


def check_all() -> dict[str, str | None]:
    """Probe both binaries without raising. Returns ``{name: path_or_none}``.

    Used by the ``/api/health`` endpoint so the frontend can warn early.
    """
    out: dict[str, str | None] = {}
    for name in ("ffmpeg", "ffprobe"):
        try:
            out[name] = _resolve(name)
        except MissingBinaryError:
            out[name] = None
    return out
