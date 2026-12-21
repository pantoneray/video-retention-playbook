#!/usr/bin/env python3
"""Environment readiness checker for video-retention-playbook."""

from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path
from typing import Any, Dict

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _media_utils import MediaToolError, configure_stdio, resolve_media_binary


def _parse_ver_tuple(ver_str: str | None) -> tuple[int, int] | None:
    if not ver_str:
        return None
    parts = []
    for tok in ver_str.split("."):
        num = "".join(ch for ch in tok if ch.isdigit())
        if num:
            parts.append(int(num))
        if len(parts) == 2:
            break
    return (parts[0], parts[1]) if len(parts) == 2 else None


def check_environment(
    ffmpeg_explicit: str | None = None,
    ffprobe_explicit: str | None = None,
) -> Dict[str, Any]:
    py_ver = sys.version_info
    py_ok = (py_ver.major, py_ver.minor) >= (3, 9)

    numpy_ver = None
    try:
        import numpy  # type: ignore

        numpy_ver = getattr(numpy, "__version__", None)
    except Exception:
        pass
    np_t = _parse_ver_tuple(numpy_ver)
    numpy_ok = bool(np_t and (1, 24) <= np_t < (3, 0))

    pillow_ver = None
    try:
        import PIL  # type: ignore

        pillow_ver = getattr(PIL, "__version__", None)
    except Exception:
        pass
    pil_t = _parse_ver_tuple(pillow_ver)
    pillow_ok = bool(pil_t and (10, 0) <= pil_t < (13, 0))

    ffmpeg_path = None
    ffmpeg_err = None
    ffprobe_path = None
    ffprobe_err = None

    try:
        ffmpeg_path = resolve_media_binary("ffmpeg", explicit=ffmpeg_explicit)
    except MediaToolError as exc:
        ffmpeg_err = str(exc)

    try:
        ffprobe_path = resolve_media_binary(
            "ffprobe", explicit=ffprobe_explicit, sibling_resolved=ffmpeg_path
        )
    except MediaToolError as exc:
        ffprobe_err = str(exc)

    if not ffmpeg_path and ffprobe_path and not ffmpeg_explicit:
        try:
            ffmpeg_path = resolve_media_binary("ffmpeg", sibling_resolved=ffprobe_path)
            ffmpeg_err = None
        except MediaToolError as exc:
            ffmpeg_err = str(exc)

    ready = bool(py_ok and numpy_ok and pillow_ok and ffmpeg_path and ffprobe_path)
    return {
        "ready": ready,
        "platform": sys.platform,
        "machine": platform.machine(),
        "python_version": f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}",
        "python_ok": py_ok,
        "numpy_version": numpy_ver,
        "numpy_ok": numpy_ok,
        "pillow_version": pillow_ver,
        "pillow_ok": pillow_ok,
        "ffmpeg": ffmpeg_path,
        "ffmpeg_error": ffmpeg_err,
        "ffprobe": ffprobe_path,
        "ffprobe_error": ffprobe_err,
    }


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Verify Python >= 3.9, numpy, Pillow, ffmpeg, and ffprobe availability."
    )
    parser.add_argument("--ffmpeg", default=None, help="Explicit path to ffmpeg executable")
    parser.add_argument("--ffprobe", default=None, help="Explicit path to ffprobe executable")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output")
    args = parser.parse_args(argv)

    info = check_environment(ffmpeg_explicit=args.ffmpeg, ffprobe_explicit=args.ffprobe)
    if args.as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"Platform : {info['platform']} ({info['machine']})")
        print(f"Python   : {info['python_version']} ({'OK' if info['python_ok'] else 'FAIL >=3.9 required'})")
        print(f"numpy    : {info['numpy_version'] or 'MISSING'}")
        print(f"Pillow   : {info['pillow_version'] or 'MISSING'}")
        print(f"ffmpeg   : {info['ffmpeg'] or info['ffmpeg_error']}")
        print(f"ffprobe  : {info['ffprobe'] or info['ffprobe_error']}")
        print(f"Ready    : {'YES' if info['ready'] else 'NO'}")

    return 0 if info["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
