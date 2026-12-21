#!/usr/bin/env python3
"""Shared cross-platform media utilities for video-retention-playbook.

Strict constraints:
- Python >= 3.9, stdlib + numpy + Pillow only (zero OpenCV).
- Zero POSIX-only APIs and zero shell invocation.
- Explicit UTF-8 / UTF-8-SIG text I/O everywhere.
- Bounded-memory streaming decoders (< 3.0 MB visual buffer) with watchdog timer.
"""

from __future__ import annotations

import collections
import glob
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional, Sequence, Tuple

EXPECTED_REPO_FILES: Tuple[str, ...] = (
    ".gitattributes",
    ".gitignore",
    "LICENSE",
    "PRIVACY.md",
    "README.md",
    "GETTING_STARTED.md",
    "SKILL.md",
    "requirements.txt",
    "install.sh",
    "install.ps1",
    "install.bat",
    "check-env",
    "check-env.ps1",
    ".github/workflows/ci.yml",
    "references/01-outlier-and-ab-teardown.md",
    "references/02-retention-clinic-matrix.md",
    "references/03-adaptive-pacing-architecture.md",
    "references/04-beat-sheet-template.md",
    "scripts/_media_utils.py",
    "scripts/check_env.py",
    "scripts/install_skill.py",
    "scripts/outlier_scan.py",
    "scripts/dissect_video.py",
    "scripts/pacing_qc_gate.py",
    "tests/test_smoke.py",
)

REPO_ONLY_FILES: Tuple[str, ...] = (
    ".gitattributes",
    ".gitignore",
    ".github/workflows/ci.yml",
)

INSTALL_SKILL_FILES: Tuple[str, ...] = tuple(
    p for p in EXPECTED_REPO_FILES if p not in REPO_ONLY_FILES
)

VALID_TIERS: Tuple[str, ...] = ("sprint", "compact", "breathing", "chapter_wave")
VALID_TIER_ARGS: Tuple[str, ...] = ("auto",) + VALID_TIERS

HOLD_LIMITS_S: Dict[str, float] = {
    "sprint": 4.0,
    "compact": 5.0,
    "breathing": 5.5,
    "chapter_wave": 9.0,
}

STREAM_W = 180
STREAM_H = 320
STREAM_FRAME_BYTES = STREAM_W * STREAM_H * 3  # 172,800 bytes
STDERR_RING_LIMIT = 64 * 1024  # 64 KB
MAX_VISUAL_EVENTS = 500
MAX_SILENCE_EVENTS = 500
MAX_CHAPTERS = 240


class MediaToolError(RuntimeError):
    """Raised when ffmpeg/ffprobe is missing or unusable."""


class MediaInputError(ValueError):
    """Raised when input arguments, video container, or SRT are invalid."""


class MediaDecodeError(RuntimeError):
    """Raised on ffmpeg/ffprobe non-zero exit, timeout, partial frame, or zero-frame error."""


def configure_stdio() -> None:
    """Force UTF-8 stdout/stderr with replacement errors on all platforms."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _exe_name(kind: str) -> str:
    return f"{kind}.exe" if sys.platform == "win32" else kind


def _install_hint(kind: str) -> str:
    if sys.platform == "win32":
        return f"Install FFmpeg on Windows: winget install Gyan.FFmpeg (or pass --{kind} <path>)"
    if sys.platform == "darwin":
        return f"Install FFmpeg on macOS: brew install ffmpeg (or pass --{kind} <path>)"
    return f"Install FFmpeg on Linux: sudo apt install ffmpeg (or pass --{kind} <path>)"


def _verify_binary(candidate: str, timeout_s: float = 10.0) -> bool:
    try:
        res = subprocess.run(
            [candidate, "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_s,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _platform_candidates(kind: str) -> List[str]:
    exe = _exe_name(kind)
    candidates: List[str] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        user_profile = os.environ.get("USERPROFILE", "")
        if local_app:
            candidates.append(str(Path(local_app) / "Microsoft" / "WinGet" / "Links" / exe))
            winget_glob = str(
                Path(local_app) / "Microsoft" / "WinGet" / "Packages" / "*FFmpeg*" / "*" / "bin" / exe
            )
            candidates.extend(sorted(glob.glob(winget_glob)))
        if user_profile:
            candidates.append(str(Path(user_profile) / "scoop" / "shims" / exe))
        candidates.append(str(Path("C:/ProgramData/chocolatey/bin") / exe))
        candidates.append(str(Path("C:/ffmpeg/bin") / exe))
    elif sys.platform == "darwin":
        candidates.extend([f"/opt/homebrew/bin/{exe}", f"/usr/local/bin/{exe}"])
    else:
        candidates.extend([f"/usr/bin/{exe}", f"/usr/local/bin/{exe}"])
    return candidates


def resolve_media_binary(
    kind: str,
    explicit: Optional[str] = None,
    sibling_resolved: Optional[str] = None,
) -> str:
    """Symmetrically resolve ffmpeg or ffprobe across Windows, macOS, and Linux."""
    if kind not in ("ffmpeg", "ffprobe"):
        raise ValueError(f"Unsupported binary kind: {kind}")

    # 1. Explicit CLI argument (strict: if explicitly supplied and invalid, fail immediately)
    if explicit:
        cand = str(Path(explicit).expanduser())
        if _verify_binary(cand):
            return str(Path(cand).resolve()) if Path(cand).exists() else cand
        raise MediaToolError(f"Explicit --{kind} binary is not executable: {explicit}. {_install_hint(kind)}")

    checked: List[str] = []
    seen = set()

    def _try(path_str: Optional[str]) -> Optional[str]:
        if not path_str:
            return None
        norm = str(Path(path_str).expanduser())
        if norm in seen:
            return None
        seen.add(norm)
        checked.append(norm)
        if _verify_binary(norm):
            return str(Path(norm).resolve()) if Path(norm).exists() else norm
        return None

    # 2. Environment variable
    env_key = "FFMPEG_BIN" if kind == "ffmpeg" else "FFPROBE_BIN"
    found = _try(os.environ.get(env_key))
    if found:
        return found

    # 3. Sibling directory of the other resolved binary
    if sibling_resolved:
        sib_dir = Path(sibling_resolved).resolve().parent
        for name in (_exe_name(kind), kind):
            cand_path = sib_dir / name
            if cand_path.exists():
                found = _try(str(cand_path))
                if found:
                    return found

    # 4. PATH lookup via shutil.which
    found = _try(shutil.which(kind))
    if found:
        return found

    # 5. Platform-branched default install directories
    for cand in _platform_candidates(kind):
        if Path(cand).exists():
            found = _try(cand)
            if found:
                return found

    raise MediaToolError(
        f"Unable to locate working {kind} binary (checked {len(checked)} candidates). {_install_hint(kind)}"
    )


def resolve_media_pair(
    ffmpeg_explicit: Optional[str] = None,
    ffprobe_explicit: Optional[str] = None,
) -> Tuple[str, str]:
    """Resolve both ffmpeg and ffprobe symmetrically with bidirectional sibling fallback."""
    if ffmpeg_explicit and not ffprobe_explicit:
        ffmpeg_bin = resolve_media_binary("ffmpeg", explicit=ffmpeg_explicit)
        ffprobe_bin = resolve_media_binary("ffprobe", sibling_resolved=ffmpeg_bin)
        return ffmpeg_bin, ffprobe_bin
    if ffprobe_explicit and not ffmpeg_explicit:
        ffprobe_bin = resolve_media_binary("ffprobe", explicit=ffprobe_explicit)
        ffmpeg_bin = resolve_media_binary("ffmpeg", sibling_resolved=ffprobe_bin)
        return ffmpeg_bin, ffprobe_bin

    try:
        ffmpeg_bin = resolve_media_binary("ffmpeg", explicit=ffmpeg_explicit)
        ffprobe_bin = resolve_media_binary("ffprobe", explicit=ffprobe_explicit, sibling_resolved=ffmpeg_bin)
        return ffmpeg_bin, ffprobe_bin
    except MediaToolError:
        if ffmpeg_explicit:
            raise
        ffprobe_bin = resolve_media_binary("ffprobe", explicit=ffprobe_explicit)
        ffmpeg_bin = resolve_media_binary("ffmpeg", sibling_resolved=ffprobe_bin)
        return ffmpeg_bin, ffprobe_bin


def classify_duration_tier(duration_s: float) -> str:
    """Classify positive finite duration into four non-overlapping tiers."""
    if not isinstance(duration_s, (int, float)) or not math.isfinite(duration_s) or duration_s <= 0.0:
        raise MediaInputError(f"Invalid video duration: {duration_s!r} (must be finite and > 0)")
    if duration_s < 35.0:
        return "sprint"
    if duration_s < 75.0:
        return "compact"
    if duration_s <= 180.0:
        return "breathing"
    return "chapter_wave"


def resolve_tier_info(duration_s: float, tier_arg: str = "auto") -> Dict[str, Any]:
    """Return actual_duration_s, auto_tier, effective_tier, and tier_overridden."""
    if tier_arg not in VALID_TIER_ARGS:
        raise MediaInputError(f"Invalid --tier value: {tier_arg!r}. Allowed: {', '.join(VALID_TIER_ARGS)}")
    auto_tier = classify_duration_tier(duration_s)
    effective_tier = auto_tier if tier_arg == "auto" else tier_arg
    return {
        "actual_duration_s": round(float(duration_s), 3),
        "auto_tier": auto_tier,
        "effective_tier": effective_tier,
        "tier_overridden": effective_tier != auto_tier,
    }


def _drain_stderr_bounded(pipe: Any, sink: bytearray, limit: int = STDERR_RING_LIMIT) -> None:
    try:
        while True:
            chunk = pipe.read(4096)
            if not chunk:
                break
            sink.extend(chunk)
            if len(sink) > limit:
                del sink[: len(sink) - limit]
    except Exception:
        pass


def _resume_win_process_threads(pid: int) -> bool:
    """Resume suspended main thread(s) of a CREATE_SUSPENDED Windows process."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    TH32CS_SNAPTHREAD = 0x00000004
    THREAD_SUSPEND_RESUME = 0x0002
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class _THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]

    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Thread32First.restype = wintypes.BOOL
    kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.Thread32Next.restype = wintypes.BOOL
    kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return False
    resumed = 0
    try:
        te = _THREADENTRY32()
        te.dwSize = ctypes.sizeof(_THREADENTRY32)
        ok = kernel32.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.th32OwnerProcessID == pid:
                hth = kernel32.OpenThread(THREAD_SUSPEND_RESUME, False, te.th32ThreadID)
                if hth:
                    try:
                        rc = kernel32.ResumeThread(hth)
                        if rc != 0xFFFFFFFF:
                            resumed += 1
                    finally:
                        kernel32.CloseHandle(hth)
            ok = kernel32.Thread32Next(snap, ctypes.byref(te))
    finally:
        kernel32.CloseHandle(snap)
    return resumed > 0


def _assign_win_job(proc: subprocess.Popen[bytes]) -> int:
    """Attach a Win32 Job Object (KILL_ON_JOB_CLOSE) to a suspended proc; raises MediaDecodeError on failure."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            (n, ctypes.c_uint64)
            for n in (
                "ReadOperationCount",
                "WriteOperationCount",
                "OtherOperationCount",
                "ReadTransferCount",
                "WriteTransferCount",
                "OtherTransferCount",
            )
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise MediaDecodeError("Failed to create Windows Job Object for subprocess isolation")
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok_set = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    ok_asgn = kernel32.AssignProcessToJobObject(job, int(proc._handle)) if ok_set else 0
    if not ok_asgn:
        kernel32.CloseHandle(job)
        raise MediaDecodeError("Failed to configure/assign Windows Job Object to suspended subprocess")
    return int(job)


def _close_win_job(proc: subprocess.Popen[bytes], terminate: bool = False) -> None:
    if sys.platform != "win32":
        return
    job = getattr(proc, "_win_job", None)
    if not job:
        return
    setattr(proc, "_win_job", None)
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        if terminate:
            kernel32.TerminateJobObject.restype = wintypes.BOOL
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateJobObject(wintypes.HANDLE(job), 1)
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle(wintypes.HANDLE(job))
    except Exception:
        pass


def _popen_isolated(cmd: Sequence[str]) -> subprocess.Popen[bytes]:
    """Spawn subprocess in an isolated process group (POSIX) or CREATE_SUSPENDED + Win32 Job Object (Windows)."""
    kwargs: Dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if sys.platform == "win32":
        CREATE_SUSPENDED = 0x00000004
        kwargs["creationflags"] = CREATE_SUSPENDED
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(list(cmd), **kwargs)
    if sys.platform == "win32":
        try:
            job = _assign_win_job(proc)
            setattr(proc, "_win_job", job)
            if not _resume_win_process_threads(proc.pid):
                raise MediaDecodeError(f"Failed to resume suspended Windows subprocess pid={proc.pid}")
        except Exception as exc:
            _close_win_job(proc, terminate=True)
            try:
                proc.kill()
            except OSError:
                pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            proc.wait()
            if isinstance(exc, MediaDecodeError):
                raise
            raise MediaDecodeError(f"Windows process isolation setup failed: {exc}") from exc
    return proc


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Unconditionally terminate proc and all descendants (even if wrapper already exited)."""
    if sys.platform == "win32":
        _close_win_job(proc, terminate=True)
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5.0,
                check=False,
            )
        except Exception:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_process_with_watchdog(
    cmd: Sequence[str],
    timeout_s: float,
    max_stdout_bytes: int = 16 * 1024 * 1024,
) -> Tuple[int, bytes, bytes, bool]:
    """Run subprocess with process-tree watchdog timer, bounded stderr, and bounded stdout."""
    proc = _popen_isolated(cmd)
    timed_out = threading.Event()
    overflowed = threading.Event()
    stderr_buf = bytearray()

    def _kill() -> None:
        timed_out.set()
        _terminate_process_tree(proc)

    timer = threading.Timer(timeout_s, _kill)
    timer.daemon = True
    timer.start()

    t_err = threading.Thread(target=_drain_stderr_bounded, args=(proc.stderr, stderr_buf), daemon=True)
    t_err.start()

    stdout_chunks: List[bytes] = []
    stdout_total = 0
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(32768)
            if not chunk:
                break
            stdout_total += len(chunk)
            if stdout_total > max_stdout_bytes:
                overflowed.set()
                _terminate_process_tree(proc)
                break
            stdout_chunks.append(chunk)
        proc.wait()
    finally:
        timer.cancel()
        _close_win_job(proc, terminate=timed_out.is_set() or overflowed.is_set())
        if proc.stdout is not None:
            proc.stdout.close()
        t_err.join(timeout=2.0)
        if proc.stderr is not None:
            proc.stderr.close()

    if overflowed.is_set():
        raise MediaDecodeError(f"Subprocess stdout exceeded {max_stdout_bytes} bytes limit")
    return proc.returncode, b"".join(stdout_chunks), bytes(stderr_buf), timed_out.is_set()


def probe_media(ffprobe_bin: str, video_path: Path, timeout_s: float = 30.0) -> Dict[str, Any]:
    """Probe media container metadata via ffprobe."""
    if not video_path.exists() or not video_path.is_file():
        raise MediaInputError(f"Video file does not exist: {video_path}")

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    rc, stdout_b, stderr_b, timed_out = run_process_with_watchdog(cmd, timeout_s=timeout_s)
    if timed_out:
        raise MediaDecodeError(f"ffprobe timed out after {timeout_s}s on {video_path}")
    if rc != 0:
        err = stderr_b.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"ffprobe failed (exit {rc}): {err}")

    try:
        data = json.loads(stdout_b.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise MediaDecodeError(f"ffprobe returned invalid JSON: {exc}") from exc

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]

    if not v_streams:
        raise MediaInputError(f"Input contains no video stream: {video_path}")

    v0 = v_streams[0]
    dur_candidates = [fmt.get("duration"), v0.get("duration")]
    duration_s = float("nan")
    for cand in dur_candidates:
        if cand is not None:
            try:
                val = float(cand)
                if math.isfinite(val) and val > 0.0:
                    duration_s = val
                    break
            except (TypeError, ValueError):
                pass
    if not math.isfinite(duration_s) or duration_s <= 0.0:
        raise MediaInputError(f"Unable to determine positive finite duration for {video_path}")

    fps = 0.0
    rate_str = v0.get("avg_frame_rate") or v0.get("r_frame_rate") or "0/1"
    if isinstance(rate_str, str) and "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0:
                fps = num / den
        except ValueError:
            pass

    a0 = a_streams[0] if a_streams else {}
    return {
        "duration_s": duration_s,
        "has_video": True,
        "has_audio": bool(a_streams),
        "width": int(v0.get("width") or 0),
        "height": int(v0.get("height") or 0),
        "fps": round(fps, 3),
        "audio_sample_rate": int(a0.get("sample_rate") or 0) if a0 else 0,
        "audio_channels": int(a0.get("channels") or 0) if a0 else 0,
    }


_SRT_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):([0-5]\d):([0-5]\d)[,.](\d{3})\s*-->\s*(\d{1,2}):([0-5]\d):([0-5]\d)[,.](\d{3})\s*$"
)


def _hms_ms_to_s(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + int(ms) / 1000.0


def parse_srt(srt_path: Path) -> List[Dict[str, Any]]:
    """Parse SRT file with UTF-8-SIG support and strict validation."""
    if not srt_path.exists() or not srt_path.is_file():
        raise MediaInputError(f"SRT file not found: {srt_path}")
    raw = srt_path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        raise MediaInputError(f"SRT file is empty: {srt_path}")

    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    entries: List[Dict[str, Any]] = []
    for idx, block in enumerate(blocks, start=1):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        time_line_idx = 0
        if lines[0].isdigit() and len(lines) >= 2:
            time_line_idx = 1
        m = _SRT_TIME_RE.match(lines[time_line_idx])
        if not m:
            raise MediaInputError(f"Invalid SRT timing block #{idx} in {srt_path}: {lines[time_line_idx]!r}")
        start_s = _hms_ms_to_s(m.group(1), m.group(2), m.group(3), m.group(4))
        end_s = _hms_ms_to_s(m.group(5), m.group(6), m.group(7), m.group(8))
        if end_s < start_s:
            raise MediaInputError(f"Invalid SRT block #{idx} (end < start) in {srt_path}")
        text = " ".join(lines[time_line_idx + 1 :]).strip()
        entries.append({"index": len(entries) + 1, "start_s": round(start_s, 3), "end_s": round(end_s, 3), "text": text})
    return entries


def count_srt_overlaps(entries: Sequence[Dict[str, Any]]) -> int:
    """Count overlapping subtitle cue pairs."""
    ordered = sorted(entries, key=lambda e: (e["start_s"], e["end_s"]))
    overlaps = 0
    for i in range(len(ordered)):
        end_i = ordered[i]["end_s"]
        for j in range(i + 1, len(ordered)):
            if ordered[j]["start_s"] < end_i - 1e-6:
                overlaps += 1
            else:
                break
    return overlaps


def match_subtitle_at(entries: Sequence[Dict[str, Any]], t_s: float) -> str:
    """Return joined subtitle text active at effective timestamp t_s (start_s <= t_s <= end_s)."""
    hits = [e["text"] for e in entries if e["start_s"] - 1e-6 <= t_s <= e["end_s"] + 1e-6 and e["text"]]
    return " / ".join(hits)


def chapter_bucket_index(chapters: Sequence[Dict[str, Any]], t_s: float) -> int:
    """Map timestamp t_s to half-open chapter bucket [start_s, end_s) (last bucket closed)."""
    if not chapters:
        return 0
    idx = int(t_s // 60.0)
    if idx < 0:
        idx = 0
    if idx >= len(chapters):
        idx = len(chapters) - 1
    while idx > 0 and t_s < chapters[idx]["start_s"] - 1e-9:
        idx -= 1
    while idx < len(chapters) - 1 and t_s >= chapters[idx]["end_s"] - 1e-9:
        idx += 1
    return idx


def build_chapter_buckets(duration_s: float, max_chapters: int = MAX_CHAPTERS) -> Tuple[List[Dict[str, Any]], bool]:
    """O(max_chapters) bounded partition into 60s chapter buckets (<15s tail merged; capped at max_chapters)."""
    if duration_s <= 60.0:
        bounds = [(0.0, duration_s)]
        capped = False
    else:
        raw_count = int(math.ceil((duration_s - 1e-9) / 60.0))
        tail_dur = duration_s - (raw_count - 1) * 60.0
        merged_count = raw_count - 1 if (raw_count >= 2 and tail_dur < 15.0 - 1e-9) else raw_count
        if merged_count > max_chapters:
            capped = True
            bounds = [(i * 60.0, (i + 1) * 60.0) for i in range(max_chapters - 1)]
            bounds.append(((max_chapters - 1) * 60.0, duration_s))
        else:
            capped = False
            bounds = [(i * 60.0, (i + 1) * 60.0) for i in range(merged_count - 1)]
            bounds.append(((merged_count - 1) * 60.0, duration_s))

    chapters: List[Dict[str, Any]] = []
    for idx, (s0, s1) in enumerate(bounds, start=1):
        dur = max(0.0, s1 - s0)
        chapters.append(
            {
                "chapter_index": idx,
                "start_s": round(s0, 3),
                "end_s": round(s1, 3),
                "duration_s": round(dur, 3),
                "visual_event_count": 0,
                "cuts_per_min": 0.0,
                "max_stagnant_hold_s": 0.0,
                "silence_drop_count": 0,
            }
        )
    return chapters, capped


class VisualStreamAggregator:
    """Bounded-memory online aggregator for visual transition events and chapter buckets."""

    def __init__(
        self,
        duration_s: float,
        max_events: int = MAX_VISUAL_EVENTS,
        max_chapters: int = MAX_CHAPTERS,
    ) -> None:
        self.duration_s = float(duration_s)
        self.max_events = int(max_events)
        self.max_chapters = int(max_chapters)
        self.opening_window_s = min(5.0, self.duration_s)
        self.chapters, self.chapters_capped = build_chapter_buckets(self.duration_s, max_chapters=self.max_chapters)

        self.transition_timestamps_s: List[float] = []
        self.total_visual_events = 0
        self.opening_event_count = 0
        self.visual_events_truncated = False
        self.last_event_t = 0.0
        self.max_stagnant_hold_s = 0.0

    def _bucket_index_for(self, t_s: float) -> int:
        return chapter_bucket_index(self.chapters, t_s)

    def record_event(self, t_s: float) -> None:
        """Record an accepted visual transition event at timestamp t_s."""
        t_val = round(float(t_s), 3)
        gap = max(0.0, t_val - self.last_event_t)
        if gap > self.max_stagnant_hold_s:
            self.max_stagnant_hold_s = gap
        mid_b = self._bucket_index_for((self.last_event_t + t_val) / 2.0)
        if gap > self.chapters[mid_b]["max_stagnant_hold_s"]:
            self.chapters[mid_b]["max_stagnant_hold_s"] = round(gap, 3)

        ev_b = self._bucket_index_for(t_val)
        self.chapters[ev_b]["visual_event_count"] += 1

        self.total_visual_events += 1
        if t_val <= self.opening_window_s + 1e-9:
            self.opening_event_count += 1
        if len(self.transition_timestamps_s) < self.max_events:
            self.transition_timestamps_s.append(t_val)
        else:
            self.visual_events_truncated = True
        self.last_event_t = t_val

    def record_silence_drop(self, start_s: float) -> None:
        ev_b = self._bucket_index_for(start_s)
        self.chapters[ev_b]["silence_drop_count"] += 1

    def finalize(self) -> Dict[str, Any]:
        """Close the final stagnation interval [last_event_t, duration_s] and compute chapter rates."""
        tail_gap = max(0.0, self.duration_s - self.last_event_t)
        if tail_gap > self.max_stagnant_hold_s:
            self.max_stagnant_hold_s = tail_gap
        mid_b = self._bucket_index_for((self.last_event_t + self.duration_s) / 2.0)
        if tail_gap > self.chapters[mid_b]["max_stagnant_hold_s"]:
            self.chapters[mid_b]["max_stagnant_hold_s"] = round(tail_gap, 3)

        for ch in self.chapters:
            dur = ch["duration_s"]
            ch["cuts_per_min"] = round((ch["visual_event_count"] / dur) * 60.0, 2) if dur > 0 else 0.0
            ch["max_stagnant_hold_s"] = round(float(ch["max_stagnant_hold_s"]), 3)

        return {
            "transition_timestamps_s": self.transition_timestamps_s,
            "total_visual_events": self.total_visual_events,
            "opening_event_count": self.opening_event_count,
            "opening_visual_states": 1 + self.opening_event_count,
            "visual_events_truncated": self.visual_events_truncated,
            "max_stagnant_hold_raw": self.max_stagnant_hold_s,
            "max_stagnant_hold_s": round(self.max_stagnant_hold_s, 3),
            "chapters": self.chapters,
            "chapters_capped": self.chapters_capped,
        }


def _mean_abs_diff_inplace(
    a: Any,
    b: Any,
    buf_a: Any,
    buf_b: Any,
) -> float:
    import numpy as np

    np.copyto(buf_a, a)
    np.copyto(buf_b, b)
    np.subtract(buf_a, buf_b, out=buf_a)
    np.abs(buf_a, out=buf_a)
    return float(buf_a.mean())


def analyze_frame_arrays(
    frames_iter: Iterator[Any],
    duration_s: float,
    frame_shape: Tuple[int, ...] = (STREAM_H, STREAM_W, 3),
) -> Dict[str, Any]:
    """Run the deterministic maxlen=6 ring-buffer visual event algorithm on uint8 frames."""
    import numpy as np

    ring: Deque[Any] = collections.deque(maxlen=6)
    buf_a = np.empty(frame_shape, dtype=np.float32)
    buf_b = np.empty(frame_shape, dtype=np.float32)

    agg = VisualStreamAggregator(duration_s=duration_s)
    last_accepted_t = 0.0
    m0_limit_idx = max(2, math.floor(min(0.25, duration_s) * 10.0))
    m0_diffs: List[float] = []

    frame_count = 0
    for idx, frame in enumerate(frames_iter):
        frame_count += 1
        ring.append(frame)
        if idx == 0:
            continue

        prev_frame = ring[-2]
        lookback_frame = ring[0]  # F_{max(0, idx - 5)}
        d_i = _mean_abs_diff_inplace(frame, prev_frame, buf_a, buf_b)
        c_i = _mean_abs_diff_inplace(frame, lookback_frame, buf_a, buf_b)

        if idx <= m0_limit_idx:
            m0_diffs.append(d_i)

        t_i = round(idx * 0.1, 3)
        if (d_i >= 14.0 or c_i >= 22.0) and (t_i - last_accepted_t >= 0.45 - 1e-9):
            last_accepted_t = t_i
            agg.record_event(t_i)

    result = agg.finalize()
    result["frame_count"] = frame_count
    if frame_count < 3 or not m0_diffs:
        result["frame0_motion_raw"] = None
        result["frame0_motion"] = None
    else:
        raw_m0 = sum(m0_diffs) / len(m0_diffs)
        result["frame0_motion_raw"] = raw_m0
        result["frame0_motion"] = round(raw_m0, 3)
    return result


def _read_exact(stream: Any, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = stream.read(size - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def analyze_visual_stream(
    ffmpeg_bin: str,
    video_path: Path,
    duration_s: float,
    timeout_s: float = 120.0,
) -> Dict[str, Any]:
    """Stream 10fps 180x320 letterboxed RGB24 frames from ffmpeg with bounded memory and watchdog."""
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"fps=10,scale={STREAM_W}:{STREAM_H}:force_original_aspect_ratio=decrease,"
        f"pad={STREAM_W}:{STREAM_H}:(ow-iw)/2:(oh-ih)/2:color=black",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    import numpy as np

    proc = _popen_isolated(cmd)
    timed_out = threading.Event()
    stderr_buf = bytearray()

    def _kill() -> None:
        timed_out.set()
        _terminate_process_tree(proc)

    timer = threading.Timer(timeout_s, _kill)
    timer.daemon = True
    timer.start()

    t_err = threading.Thread(target=_drain_stderr_bounded, args=(proc.stderr, stderr_buf), daemon=True)
    t_err.start()

    partial_error = False

    def _frame_gen() -> Iterator[Any]:
        nonlocal partial_error
        assert proc.stdout is not None
        while True:
            raw = _read_exact(proc.stdout, STREAM_FRAME_BYTES)
            if not raw:
                break
            if len(raw) < STREAM_FRAME_BYTES:
                partial_error = True
                _terminate_process_tree(proc)
                break
            yield np.frombuffer(raw, dtype=np.uint8).reshape((STREAM_H, STREAM_W, 3))

    try:
        stats = analyze_frame_arrays(_frame_gen(), duration_s=duration_s)
        proc.wait()
    finally:
        timer.cancel()
        _close_win_job(proc, terminate=timed_out.is_set() or partial_error)
        if proc.stdout is not None:
            proc.stdout.close()
        t_err.join(timeout=2.0)
        if proc.stderr is not None:
            proc.stderr.close()

    if timed_out.is_set():
        raise MediaDecodeError(f"ffmpeg visual stream timed out after {timeout_s}s on {video_path}")
    if partial_error:
        raise MediaDecodeError(f"ffmpeg visual stream returned a truncated partial frame on {video_path}")
    if proc.returncode != 0:
        err = stderr_buf.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"ffmpeg visual stream failed (exit {proc.returncode}): {err}")
    if stats["frame_count"] == 0:
        raise MediaDecodeError(f"ffmpeg visual stream decoded 0 frames on {video_path}")
    return stats


def analyze_audio_stream(
    ffmpeg_bin: str,
    video_path: Path,
    duration_s: float,
    timeout_s: float = 120.0,
    chapters: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stream mono 16kHz float32 PCM for onset & silence drops, plus ebur128 loudness."""
    import numpy as np

    sr = 16000
    win_samples = 160  # 10 ms
    win_bytes = win_samples * 4
    onset_thresh_lin = 10.0 ** (-35.0 / 20.0)
    silence_thresh_lin = 10.0 ** (-42.0 / 20.0)

    cmd_pcm = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "-",
    ]
    proc = _popen_isolated(cmd_pcm)
    timed_out = threading.Event()
    stderr_buf = bytearray()

    def _kill() -> None:
        timed_out.set()
        _terminate_process_tree(proc)

    timer = threading.Timer(timeout_s, _kill)
    timer.daemon = True
    timer.start()
    t_err = threading.Thread(target=_drain_stderr_bounded, args=(proc.stderr, stderr_buf), daemon=True)
    t_err.start()

    onset_s: Optional[float] = None
    silence_drops: List[Dict[str, float]] = []
    silence_truncated = False
    in_silence = False
    silence_start_s = 0.0
    win_idx = 0
    leftover = b""

    def _record_silence(s_start: float, s_end: float) -> None:
        nonlocal silence_truncated
        dur = round(s_end - s_start, 3)
        if dur >= 0.50:
            if chapters is not None and chapters:
                b_idx = chapter_bucket_index(chapters, s_start)
                chapters[b_idx]["silence_drop_count"] += 1
            if len(silence_drops) < MAX_SILENCE_EVENTS:
                silence_drops.append({"start_s": s_start, "end_s": s_end, "duration_s": dur})
            else:
                silence_truncated = True

    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(32768)
            if not chunk:
                break
            data = leftover + chunk
            usable = (len(data) // win_bytes) * win_bytes
            leftover = data[usable:]
            if usable == 0:
                continue
            arr = np.frombuffer(data[:usable], dtype=np.float32).reshape((-1, win_samples))
            rms_vals = np.sqrt(np.mean(arr * arr, axis=1))
            for rms in rms_vals:
                t_win = round(win_idx * 0.01, 3)
                if onset_s is None and float(rms) >= onset_thresh_lin:
                    onset_s = t_win
                if onset_s is not None:
                    if float(rms) < silence_thresh_lin:
                        if not in_silence:
                            in_silence = True
                            silence_start_s = t_win
                    else:
                        if in_silence:
                            _record_silence(silence_start_s, t_win)
                            in_silence = False
                win_idx += 1
        if in_silence:
            _record_silence(silence_start_s, round(win_idx * 0.01, 3))
        proc.wait()
    finally:
        timer.cancel()
        _close_win_job(proc, terminate=timed_out.is_set())
        if proc.stdout is not None:
            proc.stdout.close()
        t_err.join(timeout=2.0)
        if proc.stderr is not None:
            proc.stderr.close()

    if timed_out.is_set():
        raise MediaDecodeError(f"ffmpeg audio PCM stream timed out after {timeout_s}s on {video_path}")
    if proc.returncode != 0:
        err = stderr_buf.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"ffmpeg audio PCM stream failed (exit {proc.returncode}): {err}")

    # 2. ebur128 integrated loudness & true peak
    cmd_ebur = [
        ffmpeg_bin,
        "-v",
        "info",
        "-i",
        str(video_path),
        "-vn",
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    rc, _, err_b, t_out = run_process_with_watchdog(cmd_ebur, timeout_s=timeout_s)
    if t_out:
        raise MediaDecodeError(f"ffmpeg ebur128 timed out after {timeout_s}s on {video_path}")
    if rc != 0:
        err = err_b.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"ffmpeg ebur128 failed (exit {rc}): {err}")

    ebur_txt = err_b.decode("utf-8", errors="replace")
    integrated_lufs: Optional[float] = None
    true_peak_dbtp: Optional[float] = None

    summary_idx = ebur_txt.rfind("Summary:")
    search_txt = ebur_txt[summary_idx:] if summary_idx != -1 else ebur_txt
    m_i = re.search(r"I:\s*([+-]?(?:\d+(?:\.\d+)?|inf))\s*LUFS", search_txt, flags=re.IGNORECASE)
    if m_i:
        try:
            val = float(m_i.group(1))
            if math.isfinite(val):
                integrated_lufs = round(val, 2)
        except ValueError:
            pass
    m_tp = re.search(r"Peak:\s*([+-]?(?:\d+(?:\.\d+)?|inf))\s*dBFS", search_txt, flags=re.IGNORECASE)
    if m_tp:
        try:
            val = float(m_tp.group(1))
            if math.isfinite(val):
                true_peak_dbtp = round(val, 2)
        except ValueError:
            pass

    return {
        "audio_onset_s": onset_s,
        "integrated_lufs": integrated_lufs,
        "true_peak_dbtp": true_peak_dbtp,
        "silence_drops": silence_drops,
        "silence_events_truncated": silence_truncated,
    }


def _grab_one_frame_raw(
    ffmpeg_bin: str,
    video_path: Path,
    seek_s: float,
    width: int,
    height: int,
    timeout_s: float,
) -> Tuple[Optional[Any], int, bytes, bool]:
    from PIL import Image

    expected_bytes = width * height * 3
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-ss",
        f"{seek_s:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    rc, out_b, err_b, timed_out = run_process_with_watchdog(
        cmd, timeout_s=timeout_s, max_stdout_bytes=expected_bytes + 4096
    )
    if timed_out:
        return None, rc, err_b, True
    if rc != 0:
        return None, rc, err_b, False
    if len(out_b) == 0:
        return None, 0, err_b, False
    if len(out_b) != expected_bytes:
        raise MediaDecodeError(
            f"Partial frame extracted at {seek_s:.3f}s ({len(out_b)}/{expected_bytes} bytes)"
        )
    img = Image.frombytes("RGB", (width, height), out_b)
    return img, 0, err_b, False


def extract_single_frame(
    ffmpeg_bin: str,
    video_path: Path,
    requested_t_s: float,
    width: int = 270,
    height: int = 480,
    timeout_s: float = 30.0,
) -> Tuple[Any, float, bool]:
    """Extract a single 270x480 letterboxed frame with single -0.1s tail fallback when requested_t_s > 0."""
    req_t = round(max(0.0, float(requested_t_s)), 3)
    img, rc, err_b, timed_out = _grab_one_frame_raw(ffmpeg_bin, video_path, req_t, width, height, timeout_s)
    if timed_out:
        raise MediaDecodeError(f"Single-frame extraction timed out at {req_t:.3f}s")
    if rc != 0:
        err = err_b.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"Single-frame extraction failed (exit {rc}) at {req_t:.3f}s: {err}")
    if img is not None:
        return img, req_t, False

    # rc == 0 and 0 frames returned:
    if req_t <= 0.0:
        raise MediaDecodeError(f"Single-frame extraction returned 0 frames at 0.000s (no fallback possible)")

    fallback_t = round(max(0.0, req_t - 0.1), 3)
    img2, rc2, err_b2, timed_out2 = _grab_one_frame_raw(
        ffmpeg_bin, video_path, fallback_t, width, height, timeout_s
    )
    if timed_out2:
        raise MediaDecodeError(f"Fallback single-frame extraction timed out at {fallback_t:.3f}s")
    if rc2 != 0:
        err2 = err_b2.decode("utf-8", errors="replace").strip()
        raise MediaDecodeError(f"Fallback single-frame extraction failed (exit {rc2}) at {fallback_t:.3f}s: {err2}")
    if img2 is None:
        raise MediaDecodeError(
            f"Single-frame extraction returned 0 frames at {req_t:.3f}s and fallback {fallback_t:.3f}s"
        )
    return img2, fallback_t, True
