#!/usr/bin/env python3
"""Timecode-aligned video dissector (0-5s cold open strip, 12-point arc, telemetry)."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _media_utils import (
    MediaDecodeError,
    MediaInputError,
    MediaToolError,
    VALID_TIER_ARGS,
    analyze_audio_stream,
    analyze_visual_stream,
    configure_stdio,
    extract_single_frame,
    match_subtitle_at,
    parse_srt,
    probe_media,
    resolve_media_pair,
    resolve_tier_info,
)

CELL_W = 270
CELL_H = 480
COLS = 6
CANVAS_W = CELL_W * COLS  # 1620
HEADER_H = 60
SUBHEADER_H = 46
SUBTITLE_BAR_H = 44


def compute_cold_open_timestamps(duration_s: float) -> List[float]:
    t_max = max(0.0, float(duration_s) - 0.05)
    w_eff = min(5.0, t_max)
    if w_eff <= 0.0:
        return [0.0] * 6
    t_start = min(0.05, w_eff)
    return [round(t_start + (w_eff - t_start) * k / 5.0, 3) for k in range(6)]


def compute_full_arc_timestamps(duration_s: float) -> List[float]:
    u_eff = max(0.0, float(duration_s) - 0.05)
    if u_eff <= 0.0:
        return [0.0] * 12
    t_start = min(0.05, u_eff)
    return [round(t_start + (u_eff - t_start) * k / 11.0, 3) for k in range(12)]


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _truncate_text(text: str, max_chars: int = 30) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 1] + "..."


def _draw_tile(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    img: Image.Image,
    col: int,
    y_top: int,
    effective_seek_s: float,
    fallback_used: bool,
    subtitle_text: str,
    show_subtitle_bar: bool,
    font_badge: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
) -> None:
    x0 = col * CELL_W
    canvas.paste(img, (x0, y_top))
    badge = f"{effective_seek_s:.2f}s" + ("*" if fallback_used else "")
    draw.rectangle([x0 + 6, y_top + 6, x0 + 92, y_top + 30], fill=(15, 18, 24))
    draw.text((x0 + 12, y_top + 10), badge, fill=(245, 245, 245), font=font_badge)
    if show_subtitle_bar:
        bar_y0 = y_top + CELL_H
        draw.rectangle([x0, bar_y0, x0 + CELL_W - 1, bar_y0 + SUBTITLE_BAR_H - 1], fill=(24, 27, 34))
        draw.rectangle([x0, bar_y0, x0 + CELL_W - 1, bar_y0 + SUBTITLE_BAR_H - 1], outline=(50, 55, 68))
        if subtitle_text:
            draw.text((x0 + 8, bar_y0 + 12), _truncate_text(subtitle_text, 28), fill=(235, 235, 235), font=font_sub)


def _sample_tiles_into_canvas(
    ffmpeg_bin: str,
    video_path: Path,
    requested_times: Sequence[float],
    srt_entries: Sequence[Dict[str, Any]],
    timeout_s: float,
    canvas: Optional[Image.Image],
    draw: Optional[ImageDraw.ImageDraw],
    y_top: int,
    show_subtitle_bar: bool,
    font_badge: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
    rows: int = 1,
) -> List[Dict[str, Any]]:
    """Stream each extracted tile directly onto canvas and immediately close it (bounded < 8 MB)."""
    meta: List[Dict[str, Any]] = []
    row_h = CELL_H + (SUBTITLE_BAR_H if show_subtitle_bar else 0)
    for idx, req_t in enumerate(requested_times):
        img, eff_t, fb_used = extract_single_frame(
            ffmpeg_bin, video_path, req_t, width=CELL_W, height=CELL_H, timeout_s=timeout_s
        )
        sub_txt = match_subtitle_at(srt_entries, eff_t) if srt_entries else ""
        try:
            if canvas is not None and draw is not None:
                r_idx = idx // COLS if rows > 1 else 0
                col = idx % COLS
                _draw_tile(
                    canvas,
                    draw,
                    img,
                    col,
                    y_top + r_idx * row_h,
                    eff_t,
                    fb_used,
                    sub_txt,
                    show_subtitle_bar,
                    font_badge,
                    font_sub,
                )
        finally:
            img.close()
        meta.append(
            {
                "requested_timestamp_s": round(float(req_t), 3),
                "effective_seek_s": round(float(eff_t), 3),
                "fallback_used": bool(fb_used),
                "subtitle_text": sub_txt,
            }
        )
    return meta


def _analyze_streams_one(
    ffmpeg_bin: str,
    ffprobe_bin: str,
    video_path: Path,
    srt_path: Optional[Path],
    tier_arg: str,
    timeout_s: float,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], bool]:
    probe = probe_media(ffprobe_bin, video_path, timeout_s=min(30.0, timeout_s))
    duration_s = probe["duration_s"]
    tier_info = resolve_tier_info(duration_s, tier_arg=tier_arg)
    srt_entries = parse_srt(srt_path) if srt_path else []
    has_srt = srt_path is not None

    visual = analyze_visual_stream(ffmpeg_bin, video_path, duration_s=duration_s, timeout_s=timeout_s)
    chapters = visual["chapters"]
    if probe["has_audio"]:
        audio = analyze_audio_stream(
            ffmpeg_bin, video_path, duration_s=duration_s, timeout_s=timeout_s, chapters=chapters
        )
    else:
        audio = {
            "audio_onset_s": None,
            "integrated_lufs": None,
            "true_peak_dbtp": None,
            "silence_drops": [],
            "silence_events_truncated": False,
        }

    entry: Dict[str, Any] = {
        "video": str(video_path),
        "probe": probe,
        **tier_info,
        "opening_window_s": round(min(5.0, duration_s), 3),
        "frame_count": visual["frame_count"],
        "frame0_motion": visual["frame0_motion"],
        "opening_visual_states": visual["opening_visual_states"],
        "transition_timestamps_s": visual["transition_timestamps_s"],
        "total_visual_events": visual["total_visual_events"],
        "visual_events_truncated": visual["visual_events_truncated"],
        "max_stagnant_hold_s": visual["max_stagnant_hold_s"],
        "audio_onset_s": audio["audio_onset_s"],
        "integrated_lufs": audio["integrated_lufs"],
        "true_peak_dbtp": audio["true_peak_dbtp"],
        "silence_drops": audio["silence_drops"],
        "silence_events_truncated": audio["silence_events_truncated"],
        "cold_open_tiles": [],
        "full_arc_tiles": [],
    }
    if tier_info["effective_tier"] == "chapter_wave":
        entry["thesis_opening_window_s"] = round(min(30.0, duration_s), 3)
        entry["chapters"] = chapters
        entry["chapters_capped"] = visual["chapters_capped"]

    return entry, srt_entries, has_srt


def _render_stage_cold_open(
    ffmpeg_bin: str,
    primary_path: Path,
    p_data: Dict[str, Any],
    p_srt_entries: Sequence[Dict[str, Any]],
    p_has_srt: bool,
    cmp_path: Optional[Path],
    c_data: Optional[Dict[str, Any]],
    c_srt_entries: Sequence[Dict[str, Any]],
    c_has_srt: bool,
    cold_tmp: Path,
    tile_timeout: float,
    font_hdr: ImageFont.ImageFont,
    font_subhdr: ImageFont.ImageFont,
    font_badge: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
) -> List[int]:
    """Isolated Stage 1 helper so cold_canvas and its ImageDraw are fully garbage-collected before Stage 2."""
    cold_h = HEADER_H + SUBHEADER_H + CELL_H + (SUBTITLE_BAR_H if p_has_srt else 0)
    if c_data is not None:
        cold_h += SUBHEADER_H + CELL_H + (SUBTITLE_BAR_H if c_has_srt else 0)
    cold_canvas = Image.new("RGB", (CANVAS_W, cold_h), (14, 16, 22))
    draw = ImageDraw.Draw(cold_canvas)
    try:
        draw.rectangle([0, 0, CANVAS_W, HEADER_H], fill=(22, 26, 36))
        draw.text(
            (18, 17),
            "Cold-Open 0-5s Comparison" if c_data is not None else "Cold-Open 0-5s Dissection",
            fill=(248, 248, 248),
            font=font_hdr,
        )
        y_cur = HEADER_H
        draw.rectangle([0, y_cur, CANVAS_W, y_cur + SUBHEADER_H], fill=(30, 35, 48))
        draw.text(
            (18, y_cur + 13),
            f"A: {primary_path.name} ({p_data['actual_duration_s']}s | {p_data['effective_tier']})",
            fill=(225, 232, 245),
            font=font_subhdr,
        )
        y_cur += SUBHEADER_H
        p_data["cold_open_tiles"] = _sample_tiles_into_canvas(
            ffmpeg_bin,
            primary_path,
            compute_cold_open_timestamps(p_data["probe"]["duration_s"]),
            p_srt_entries,
            tile_timeout,
            cold_canvas,
            draw,
            y_cur,
            p_has_srt,
            font_badge,
            font_sub,
        )
        y_cur += CELL_H + (SUBTITLE_BAR_H if p_has_srt else 0)

        if c_data is not None and cmp_path is not None:
            draw.rectangle([0, y_cur, CANVAS_W, y_cur + SUBHEADER_H], fill=(30, 35, 48))
            draw.text(
                (18, y_cur + 13),
                f"B: {cmp_path.name} ({c_data['actual_duration_s']}s | {c_data['effective_tier']})",
                fill=(225, 232, 245),
                font=font_subhdr,
            )
            y_cur += SUBHEADER_H
            c_data["cold_open_tiles"] = _sample_tiles_into_canvas(
                ffmpeg_bin,
                cmp_path,
                compute_cold_open_timestamps(c_data["probe"]["duration_s"]),
                c_srt_entries,
                tile_timeout,
                cold_canvas,
                draw,
                y_cur,
                c_has_srt,
                font_badge,
                font_sub,
            )
        cold_size = [cold_canvas.width, cold_canvas.height]
        cold_canvas.save(cold_tmp, format="JPEG", quality=92)
        return cold_size
    finally:
        del draw
        cold_canvas.close()


def _render_stage_full_arc(
    ffmpeg_bin: str,
    primary_path: Path,
    p_data: Dict[str, Any],
    p_srt_entries: Sequence[Dict[str, Any]],
    p_has_srt: bool,
    arc_tmp: Path,
    tile_timeout: float,
    font_hdr: ImageFont.ImageFont,
    font_subhdr: ImageFont.ImageFont,
    font_badge: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
) -> List[int]:
    """Isolated Stage 2 helper for 12-point full-arc canvas."""
    arc_row_h = CELL_H + (SUBTITLE_BAR_H if p_has_srt else 0)
    arc_h = HEADER_H + SUBHEADER_H + 2 * arc_row_h
    arc_canvas = Image.new("RGB", (CANVAS_W, arc_h), (14, 16, 22))
    draw2 = ImageDraw.Draw(arc_canvas)
    try:
        draw2.rectangle([0, 0, CANVAS_W, HEADER_H], fill=(22, 26, 36))
        draw2.text((18, 17), "Full-Arc 12-Point Dissection", fill=(248, 248, 248), font=font_hdr)
        draw2.rectangle([0, HEADER_H, CANVAS_W, HEADER_H + SUBHEADER_H], fill=(30, 35, 48))
        draw2.text(
            (18, HEADER_H + 13),
            f"{primary_path.name} ({p_data['actual_duration_s']}s | {p_data['effective_tier']})",
            fill=(225, 232, 245),
            font=font_subhdr,
        )
        p_data["full_arc_tiles"] = _sample_tiles_into_canvas(
            ffmpeg_bin,
            primary_path,
            compute_full_arc_timestamps(p_data["probe"]["duration_s"]),
            p_srt_entries,
            tile_timeout,
            arc_canvas,
            draw2,
            HEADER_H + SUBHEADER_H,
            p_has_srt,
            font_badge,
            font_sub,
            rows=2,
        )
        arc_size = [arc_canvas.width, arc_canvas.height]
        arc_canvas.save(arc_tmp, format="JPEG", quality=92)
        return arc_size
    finally:
        del draw2
        arc_canvas.close()


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Dissect a video (or two videos side-by-side) into 0-5s cold open strip, 12-point arc, and telemetry JSON."
    )
    parser.add_argument("video", help="Primary video file path")
    parser.add_argument("--compare", default=None, help="Optional second video path for side-by-side 0-5s comparison")
    parser.add_argument("--srt", default=None, help="Optional SRT subtitle file for primary video")
    parser.add_argument("--compare-srt", default=None, help="Optional SRT subtitle file for comparison video")
    parser.add_argument("--tier", default="auto", help=f"Duration tier override ({', '.join(VALID_TIER_ARGS)})")
    parser.add_argument("--out-dir", required=True, help="Directory to write contact sheets and dissection.json")
    parser.add_argument("--ffmpeg", default=None, help="Explicit ffmpeg executable path")
    parser.add_argument("--ffprobe", default=None, help="Explicit ffprobe executable path")
    parser.add_argument("--timeout", type=float, default=120.0, help="Per-process watchdog timeout in seconds (default 120)")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    temp_files: List[Path] = []
    token = secrets.token_hex(4)

    def _cleanup_temps() -> None:
        for tp in temp_files:
            try:
                if tp.exists():
                    tp.unlink()
            except OSError:
                pass

    try:
        ffmpeg_bin, ffprobe_bin = resolve_media_pair(args.ffmpeg, args.ffprobe)
        primary_path = Path(args.video)
        primary_srt = Path(args.srt) if args.srt else None

        p_data, p_srt_entries, p_has_srt = _analyze_streams_one(
            ffmpeg_bin, ffprobe_bin, primary_path, primary_srt, args.tier, args.timeout
        )

        c_data: Optional[Dict[str, Any]] = None
        c_srt_entries: List[Dict[str, Any]] = []
        c_has_srt = False
        cmp_path: Optional[Path] = None
        if args.compare:
            cmp_path = Path(args.compare)
            cmp_srt = Path(args.compare_srt) if args.compare_srt else None
            c_data, c_srt_entries, c_has_srt = _analyze_streams_one(
                ffmpeg_bin, ffprobe_bin, cmp_path, cmp_srt, args.tier, args.timeout
            )

        font_hdr = _load_font(22)
        font_subhdr = _load_font(16)
        font_badge = _load_font(14)
        font_sub = _load_font(14)
        tile_timeout = min(30.0, args.timeout)

        cold_final = out_dir / ("compare_cold_open.jpg" if args.compare else "cold_open_strip.jpg")
        arc_final = out_dir / "full_arc_grid.jpg"
        json_final = out_dir / "dissection.json"
        cold_tmp = out_dir / f".tmp_{token}_cold.jpg"
        arc_tmp = out_dir / f".tmp_{token}_arc.jpg"
        json_tmp = out_dir / f".tmp_{token}_dissection.json"
        temp_files.extend([cold_tmp, arc_tmp, json_tmp])

        # Stage 1: Render & save cold-open canvas (single canvas + single tile in RAM)
        cold_size = _render_stage_cold_open(
            ffmpeg_bin,
            primary_path,
            p_data,
            p_srt_entries,
            p_has_srt,
            cmp_path,
            c_data,
            c_srt_entries,
            c_has_srt,
            cold_tmp,
            tile_timeout,
            font_hdr,
            font_subhdr,
            font_badge,
            font_sub,
        )

        # Stage 2: Render & save primary 12-point full-arc canvas (Stage 1 canvas & draw fully released)
        arc_size = _render_stage_full_arc(
            ffmpeg_bin,
            primary_path,
            p_data,
            p_srt_entries,
            p_has_srt,
            arc_tmp,
            tile_timeout,
            font_hdr,
            font_subhdr,
            font_badge,
            font_sub,
        )

        # Stage 3: Sample compare video's 12-point metadata without retaining any image canvas
        if c_data is not None and cmp_path is not None:
            c_data["full_arc_tiles"] = _sample_tiles_into_canvas(
                ffmpeg_bin,
                cmp_path,
                compute_full_arc_timestamps(c_data["probe"]["duration_s"]),
                c_srt_entries,
                tile_timeout,
                None,
                None,
                0,
                False,
                font_badge,
                font_sub,
                rows=2,
            )

        report: Dict[str, Any] = {
            "mode": "compare" if args.compare else "single",
            "primary": p_data,
            "outputs": {
                "cold_open_image": str(cold_final),
                "cold_open_size": cold_size,
                "full_arc_image": str(arc_final),
                "full_arc_size": arc_size,
            },
        }
        if c_data is not None:
            report["compare"] = c_data

        json_tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        os.replace(cold_tmp, cold_final)
        os.replace(arc_tmp, arc_final)
        os.replace(json_tmp, json_final)
        temp_files.clear()

        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (MediaToolError, MediaInputError, MediaDecodeError, ValueError, OSError) as exc:
        _cleanup_temps()
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
