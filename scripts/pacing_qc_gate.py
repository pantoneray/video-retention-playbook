#!/usr/bin/env python3
"""Deterministic 4-state pacing & audio-visual QC gate with directorial waivers."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _media_utils import (
    HOLD_LIMITS_S,
    MediaDecodeError,
    MediaInputError,
    MediaToolError,
    VALID_TIER_ARGS,
    analyze_audio_stream,
    analyze_visual_stream,
    configure_stdio,
    count_srt_overlaps,
    parse_srt,
    probe_media,
    resolve_media_pair,
    resolve_tier_info,
)

CHECK_NAMES: Tuple[str, ...] = (
    "frame0_motion",
    "opening_visual_states",
    "max_stagnant_hold",
    "audio_onset",
    "loudness",
    "outro_ratio",
    "subtitle_overlaps",
)

SEVERITY = {"PASS": 0, "N/A": 0, "WARN": 1, "FAIL": 2}


def parse_waivers(raw_waivers: Sequence[str]) -> Dict[str, str]:
    waivers: Dict[str, str] = {}
    for item in raw_waivers:
        if ":" not in item:
            raise MediaInputError(f"Invalid --waive format (expected <check>:<reason>): {item!r}")
        name, reason = item.split(":", 1)
        name = name.strip()
        reason = reason.strip()
        if name not in CHECK_NAMES:
            raise MediaInputError(
                f"Unknown check name in --waive: {name!r}. Valid checks: {', '.join(CHECK_NAMES)}"
            )
        if not reason:
            raise MediaInputError(f"Empty waiver reason for check {name!r}")
        waivers[name] = reason
    return waivers


def resolve_outro_start(
    duration_s: float,
    outro_start_arg: Optional[float],
    beats_json_path: Optional[Path],
    srt_entries: Optional[Sequence[Dict[str, Any]]],
) -> Tuple[Optional[float], Optional[str]]:
    """Priority: --outro-start > --beats-json (role=='outro') > --srt ([OUTRO])."""
    if outro_start_arg is not None:
        val = float(outro_start_arg)
        if not math.isfinite(val) or val < 0.0 or val >= duration_s:
            raise MediaInputError(
                f"Invalid --outro-start {val} for video duration {duration_s:.3f}s (must satisfy 0 <= outro_start < D)"
            )
        return val, "cli"

    if beats_json_path is not None:
        if not beats_json_path.is_file():
            raise MediaInputError(f"Beats JSON file not found: {beats_json_path}")
        try:
            data = json.loads(beats_json_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise MediaInputError(f"Invalid beats JSON: {exc}") from exc
        beats = data.get("beats") if isinstance(data, dict) else data
        if not isinstance(beats, list):
            raise MediaInputError("Beats JSON must contain a 'beats' list or be a JSON array")
        outro_starts: List[float] = []
        for b in beats:
            if isinstance(b, dict) and str(b.get("role", "")).strip().lower() == "outro":
                st = b.get("start_s")
                if st is not None:
                    val = float(st)
                    if not math.isfinite(val) or val < 0.0 or val >= duration_s:
                        raise MediaInputError(
                            f"Invalid outro beat start_s={val} for duration {duration_s:.3f}s"
                        )
                    outro_starts.append(val)
        if outro_starts:
            return min(outro_starts), "beats_json"

    if srt_entries:
        for e in sorted(srt_entries, key=lambda x: x["start_s"]):
            if str(e.get("text", "")).strip().upper().startswith("[OUTRO]"):
                val = float(e["start_s"])
                if val < 0.0 or val >= duration_s:
                    raise MediaInputError(
                        f"Invalid [OUTRO] subtitle start_s={val} for duration {duration_s:.3f}s"
                    )
                return val, "srt"

    return None, None


def evaluate_checks(
    duration_s: float,
    effective_tier: str,
    visual: Dict[str, Any],
    has_audio: bool,
    audio: Optional[Dict[str, Any]],
    allow_silent: bool,
    outro_start_s: Optional[float],
    outro_source: Optional[str],
    srt_entries: Optional[Sequence[Dict[str, Any]]],
    waivers: Dict[str, str],
) -> Dict[str, Dict[str, Any]]:
    checks: Dict[str, Dict[str, Any]] = {}

    def _add(name: str, status: str, measured: Any, detail: str) -> None:
        entry: Dict[str, Any] = {
            "status": status,
            "measured": measured,
            "detail": detail,
            "waived": False,
            "waiver_reason": None,
            "effective_status": status,
        }
        if name in waivers:
            entry["waived"] = True
            entry["waiver_reason"] = waivers[name]
            entry["effective_status"] = "WAIVED"
        checks[name] = entry

    # 1. frame0_motion (grade on raw unrounded value)
    m0_raw = visual.get("frame0_motion_raw", visual["frame0_motion"])
    m0 = visual["frame0_motion"]
    if visual["frame_count"] < 3 or m0_raw is None:
        _add("frame0_motion", "N/A", None, "Fewer than 3 decoded frames")
    elif m0_raw < 0.40:
        _add("frame0_motion", "FAIL", m0, "Static opening (< 0.40)")
    elif m0_raw < 2.50:
        _add("frame0_motion", "WARN", m0, "Weak opening motion (0.40 <= m0 < 2.50)")
    else:
        _add("frame0_motion", "PASS", m0, "Active opening motion (>= 2.50)")

    # 2. opening_visual_states
    s_open = visual["opening_visual_states"]
    if duration_s < 2.5 or visual["frame_count"] < 5:
        _add("opening_visual_states", "N/A", s_open, "Duration < 2.5s or < 5 frames")
    elif duration_s < 5.0:
        st = "PASS" if s_open >= 2 else "WARN"
        _add("opening_visual_states", st, s_open, f"Short window (2.5-5.0s): {s_open} visual state(s)")
    else:
        if effective_tier == "chapter_wave":
            st = "PASS" if s_open >= 2 else "WARN"
        else:
            if s_open >= 3:
                st = "PASS"
            elif s_open == 2:
                st = "WARN"
            else:
                st = "FAIL"
        _add("opening_visual_states", st, s_open, f"{effective_tier} 0-5s states: {s_open}")

    # 3. max_stagnant_hold (grade on raw unrounded value)
    hold_raw = visual.get("max_stagnant_hold_raw", visual["max_stagnant_hold_s"])
    hold_s = visual["max_stagnant_hold_s"]
    t_hold = HOLD_LIMITS_S[effective_tier]
    if duration_s < 2.5:
        _add("max_stagnant_hold", "N/A", hold_s, "Duration < 2.5s")
    elif hold_raw <= t_hold + 1e-9:
        _add("max_stagnant_hold", "PASS", hold_s, f"Within {effective_tier} limit (<= {t_hold}s)")
    elif hold_raw <= 1.4 * t_hold + 1e-9:
        _add("max_stagnant_hold", "WARN", hold_s, f"Moderately above {effective_tier} limit ({t_hold}s-{1.4*t_hold:.2f}s)")
    else:
        _add("max_stagnant_hold", "FAIL", hold_s, f"Exceeds 1.4x {effective_tier} limit (> {1.4*t_hold:.2f}s)")

    # 4 & 5. audio_onset & loudness
    if not has_audio:
        if allow_silent:
            _add("audio_onset", "N/A", None, "No audio stream (--allow-silent)")
            _add("loudness", "N/A", None, "No audio stream (--allow-silent)")
        else:
            _add("audio_onset", "FAIL", None, "No audio stream (use --allow-silent if intentional)")
            _add("loudness", "FAIL", None, "No audio stream (use --allow-silent if intentional)")
    else:
        assert audio is not None
        onset = audio["audio_onset_s"]
        if onset is None or onset > 0.35 + 1e-9:
            _add("audio_onset", "FAIL", onset, "Delayed or silent audio onset (> 0.35s or below -35 dBFS)")
        elif onset > 0.15 + 1e-9:
            _add("audio_onset", "WARN", onset, "Slightly delayed audio onset (0.15s < t <= 0.35s)")
        else:
            _add("audio_onset", "PASS", onset, "Immediate audio onset (<= 0.15s)")

        i_lufs = audio["integrated_lufs"]
        tp_db = audio["true_peak_dbtp"]
        if i_lufs is None or not math.isfinite(i_lufs):
            i_st = "FAIL"
        else:
            diff = abs(i_lufs - (-15.0))
            if diff <= 1.5 + 1e-9:
                i_st = "PASS"
            elif diff <= 3.0 + 1e-9:
                i_st = "WARN"
            else:
                i_st = "FAIL"

        if tp_db is None or not math.isfinite(tp_db):
            tp_st = "FAIL"
        elif tp_db <= -1.0 + 1e-9:
            tp_st = "PASS"
        elif tp_db <= -0.3 + 1e-9:
            tp_st = "WARN"
        else:
            tp_st = "FAIL"

        loud_st = i_st if SEVERITY[i_st] >= SEVERITY[tp_st] else tp_st
        _add(
            "loudness",
            loud_st,
            {"integrated_lufs": i_lufs, "true_peak_dbtp": tp_db},
            f"I={i_lufs} LUFS ({i_st}), TP={tp_db} dBTP ({tp_st})",
        )

    # 6. outro_ratio (grade on raw unrounded ratio)
    if outro_start_s is None:
        _add("outro_ratio", "N/A", None, "No outro boundary provided (--outro-start / --beats-json / [OUTRO])")
    else:
        ratio_raw = (duration_s - outro_start_s) / duration_s
        ratio = round(ratio_raw, 4)
        if ratio_raw <= 0.15 + 1e-9:
            st = "PASS"
        elif ratio_raw <= 0.20 + 1e-9:
            st = "WARN"
        else:
            st = "FAIL"
        _add("outro_ratio", st, ratio, f"Outro ratio {ratio:.4f} (source={outro_source}, start={outro_start_s:.3f}s)")

    # 7. subtitle_overlaps
    if srt_entries is None:
        _add("subtitle_overlaps", "N/A", None, "No --srt provided")
    else:
        overlaps = count_srt_overlaps(srt_entries)
        st = "PASS" if overlaps == 0 else "FAIL"
        _add("subtitle_overlaps", st, overlaps, f"{overlaps} overlapping subtitle pair(s)")

    return checks


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Run deterministic pacing and audio-visual QC checks on a rendered video."
    )
    parser.add_argument("video", help="Path to rendered video file")
    parser.add_argument("--tier", default="auto", help=f"Duration tier override ({', '.join(VALID_TIER_ARGS)})")
    parser.add_argument("--srt", default=None, help="Optional SRT file for overlap and [OUTRO] marker checks")
    parser.add_argument("--beats-json", default=None, help="Optional beats.json containing role=='outro' boundary")
    parser.add_argument("--outro-start", type=float, default=None, help="Explicit outro start time in seconds")
    parser.add_argument("--allow-silent", action="store_true", help="Mark missing audio checks as N/A instead of FAIL")
    parser.add_argument("--strict-warn", action="store_true", help="Return exit code 1 if any unwaived check is WARN")
    parser.add_argument(
        "--waive",
        action="append",
        default=[],
        help="Directorial waiver in '<check_name>:<reason>' format (repeatable)",
    )
    parser.add_argument("--json-out", default=None, help="Write JSON report to file")
    parser.add_argument("--ffmpeg", default=None, help="Explicit ffmpeg executable path")
    parser.add_argument("--ffprobe", default=None, help="Explicit ffprobe executable path")
    parser.add_argument("--timeout", type=float, default=120.0, help="Per-process watchdog timeout in seconds (default 120)")
    args = parser.parse_args(argv)

    try:
        waivers = parse_waivers(args.waive)
        ffmpeg_bin, ffprobe_bin = resolve_media_pair(args.ffmpeg, args.ffprobe)
        video_path = Path(args.video)
        probe = probe_media(ffprobe_bin, video_path, timeout_s=min(30.0, args.timeout))
        duration_s = probe["duration_s"]
        tier_info = resolve_tier_info(duration_s, tier_arg=args.tier)

        srt_entries = parse_srt(Path(args.srt)) if args.srt else None
        beats_path = Path(args.beats_json) if args.beats_json else None
        outro_start_s, outro_source = resolve_outro_start(duration_s, args.outro_start, beats_path, srt_entries)

        visual = analyze_visual_stream(ffmpeg_bin, video_path, duration_s=duration_s, timeout_s=args.timeout)
        audio = (
            analyze_audio_stream(
                ffmpeg_bin,
                video_path,
                duration_s=duration_s,
                timeout_s=args.timeout,
                chapters=visual["chapters"],
            )
            if probe["has_audio"]
            else None
        )

        checks = evaluate_checks(
            duration_s=duration_s,
            effective_tier=tier_info["effective_tier"],
            visual=visual,
            has_audio=probe["has_audio"],
            audio=audio,
            allow_silent=args.allow_silent,
            outro_start_s=outro_start_s,
            outro_source=outro_source,
            srt_entries=srt_entries,
            waivers=waivers,
        )

        eff_statuses = [c["effective_status"] for c in checks.values()]
        has_fail = "FAIL" in eff_statuses
        has_warn = "WARN" in eff_statuses
        exit_code = 1 if (has_fail or (args.strict_warn and has_warn)) else 0

        report: Dict[str, Any] = {
            "video": str(video_path),
            **tier_info,
            "opening_window_s": round(min(5.0, duration_s), 3),
            "frame_count": visual["frame_count"],
            "transition_timestamps_s": visual["transition_timestamps_s"],
            "visual_events_truncated": visual["visual_events_truncated"],
            "checks": checks,
            "overall_pass": exit_code == 0,
            "exit_code": exit_code,
        }
        if tier_info["effective_tier"] == "chapter_wave":
            report["thesis_opening_window_s"] = round(min(30.0, duration_s), 3)
            report["chapters"] = visual["chapters"]
            report["chapters_capped"] = visual["chapters_capped"]

        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        return exit_code
    except (MediaToolError, MediaInputError, MediaDecodeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
