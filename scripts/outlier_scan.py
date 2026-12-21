#!/usr/bin/env python3
"""Single-channel outlier scanner and observational same-window A/B pairer."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _media_utils import classify_duration_tier, configure_stdio

METHODOLOGY_NOTE = "observational_same_channel_comparison_not_causal_proof"
_ISO_DUR_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    flags=re.IGNORECASE,
)


def parse_duration_seconds(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isfinite(val) and val > 0:
            return float(val)
        return None
    text = str(val).strip()
    if not text:
        return None
    try:
        num = float(text)
        return num if math.isfinite(num) and num > 0 else None
    except ValueError:
        pass
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [float(p) for p in parts]
            if len(nums) == 2:
                total = nums[0] * 60.0 + nums[1]
            elif len(nums) == 3:
                total = nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
            else:
                return None
            return total if math.isfinite(total) and total > 0 else None
        except ValueError:
            return None
    m = _ISO_DUR_RE.match(text)
    if m and any(m.group(k) is not None for k in ("days", "hours", "minutes", "seconds")):
        total = (
            float(m.group("days") or 0) * 86400.0
            + float(m.group("hours") or 0) * 3600.0
            + float(m.group("minutes") or 0) * 60.0
            + float(m.group("seconds") or 0)
        )
        return total if math.isfinite(total) and total > 0 else None
    return None


def parse_utc_timestamp(val: Any, end_of_day_if_date_only: bool = False) -> Tuple[Optional[datetime], bool]:
    """Parse date/datetime string into UTC datetime and date_only flag."""
    if val is None:
        return None, False
    text = str(val).strip()
    if not text:
        return None, False
    if re.fullmatch(r"\d{8}", text):
        dt = datetime(int(text[0:4]), int(text[4:6]), int(text[6:8]), tzinfo=timezone.utc)
        if end_of_day_if_date_only:
            dt = dt.replace(hour=23, minute=59, second=59)
        return dt, True
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        dt = datetime(int(text[0:4]), int(text[5:7]), int(text[8:10]), tzinfo=timezone.utc)
        if end_of_day_if_date_only:
            dt = dt.replace(hour=23, minute=59, second=59)
        return dt, True
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, False
    except ValueError:
        return None, False


def _pick_alias(row: Dict[str, Any], keys: Sequence[str]) -> Any:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return row[k]
    return None


def load_rows(input_path: Path) -> List[Dict[str, Any]]:
    raw = input_path.read_text(encoding="utf-8-sig")
    stripped = raw.strip()
    if not stripped:
        return []
    suffix = input_path.suffix.lower()
    if suffix == ".csv":
        reader = csv.DictReader(raw.splitlines())
        return [dict(r) for r in reader]
    if suffix == ".jsonl" or suffix == ".ndjson":
        return [json.loads(ln) for ln in stripped.splitlines() if ln.strip()]
    if stripped.startswith("["):
        data = json.loads(stripped)
        if not isinstance(data, list):
            raise ValueError("JSON root must be an array of video objects")
        return [dict(item) for item in data]
    if stripped.startswith("{"):
        lines = [ln for ln in stripped.splitlines() if ln.strip()]
        if len(lines) > 1:
            return [json.loads(ln) for ln in lines]
        obj = json.loads(stripped)
        if isinstance(obj, dict) and isinstance(obj.get("videos"), list):
            return [dict(item) for item in obj["videos"]]
        return [obj]
    reader = csv.DictReader(raw.splitlines())
    return [dict(r) for r in reader]


def _normalize_url(url: Any) -> str:
    return str(url or "").strip().rstrip("/").lower()


def _compute_maturity(
    pub_dt: Optional[datetime],
    pub_date_only: bool,
    cap_dt: Optional[datetime],
    cap_date_only: bool,
    as_of_dt: Optional[datetime],
    as_of_date_only: bool,
) -> Tuple[str, List[str]]:
    row_warnings: List[str] = []
    obs_dt = cap_dt
    obs_date_only = cap_date_only
    if cap_dt is not None and as_of_dt is not None and cap_dt > as_of_dt:
        row_warnings.append("CAPTURED_AFTER_AS_OF")
    if obs_dt is None:
        obs_dt = as_of_dt
        obs_date_only = as_of_date_only

    if pub_dt is None or obs_dt is None:
        return "UNKNOWN", row_warnings

    if pub_date_only and obs_date_only:
        day_diff = (obs_dt.date() - pub_dt.date()).days
        return ("IMMATURE" if day_diff < 2 else "MATURE"), row_warnings

    elapsed_h = (obs_dt - pub_dt).total_seconds() / 3600.0
    return ("IMMATURE" if elapsed_h < 48.0 else "MATURE"), row_warnings


def analyze_channel(
    raw_rows: Sequence[Dict[str, Any]],
    channel_filter: Optional[str] = None,
    as_of: Optional[str] = None,
    pair_window_days: float = 14.0,
    high_threshold: float = 3.0,
    low_threshold: float = 0.8,
    max_pairs: int = 10,
    allow_unknown_maturity: bool = False,
    allow_undated_pairing: bool = False,
) -> Dict[str, Any]:
    as_of_dt, as_of_date_only = parse_utc_timestamp(as_of, end_of_day_if_date_only=True) if as_of else (None, False)
    if as_of and as_of_dt is None:
        raise ValueError(f"Invalid --as-of timestamp: {as_of!r}")

    # Multi-channel guard
    channels_found = sorted(
        {
            str(_pick_alias(r, ("channel_id", "channel"))).strip()
            for r in raw_rows
            if _pick_alias(r, ("channel_id", "channel")) is not None
        }
    )
    if len(channels_found) > 1 and not channel_filter:
        raise ValueError(
            f"Multiple channels detected ({', '.join(channels_found)}). "
            "Pass --channel <id> to isolate a single channel."
        )

    filtered_rows: List[Dict[str, Any]] = []
    for r in raw_rows:
        ch = _pick_alias(r, ("channel_id", "channel"))
        ch_str = str(ch).strip() if ch is not None else ""
        if channel_filter and ch_str != channel_filter:
            continue
        filtered_rows.append(r)

    seen_keys = set()
    valid_records: List[Dict[str, Any]] = []
    invalid_rows: List[Dict[str, Any]] = []
    global_warnings: List[str] = []

    for row_idx, r in enumerate(filtered_rows):
        vid_raw = _pick_alias(r, ("video_id", "id"))
        url_raw = _pick_alias(r, ("url", "webpage_url"))
        dedupe_key = str(vid_raw).strip() if vid_raw is not None else (_normalize_url(url_raw) or f"row_{row_idx}")
        if dedupe_key in seen_keys:
            continue

        views_raw = _pick_alias(r, ("views", "view_count"))
        try:
            views_num = float(str(views_raw).replace(",", "").strip()) if views_raw is not None else float("nan")
        except ValueError:
            views_num = float("nan")
        if not math.isfinite(views_num) or views_num < 0:
            invalid_rows.append({"row_index": row_idx, "video_id": dedupe_key, "reason": "invalid_views"})
            continue
        seen_keys.add(dedupe_key)
        views_int = int(round(views_num))

        dur_s = parse_duration_seconds(_pick_alias(r, ("duration_s", "duration")))
        dur_tier = classify_duration_tier(dur_s) if dur_s is not None else "unknown"

        pub_raw = _pick_alias(r, ("published_at", "upload_date"))
        cap_raw = _pick_alias(r, ("captured_at",))
        pub_dt, pub_date_only = parse_utc_timestamp(pub_raw, end_of_day_if_date_only=False)
        cap_dt, cap_date_only = parse_utc_timestamp(cap_raw, end_of_day_if_date_only=True)
        maturity, row_warns = _compute_maturity(
            pub_dt, pub_date_only, cap_dt, cap_date_only, as_of_dt, as_of_date_only
        )
        for w in row_warns:
            if w not in global_warnings:
                global_warnings.append(w)

        valid_records.append(
            {
                "seq_index": len(valid_records),
                "video_id": dedupe_key,
                "title": str(_pick_alias(r, ("title",)) or ""),
                "views": views_int,
                "duration_s": round(dur_s, 3) if dur_s is not None else None,
                "duration_tier": dur_tier,
                "published_at": pub_dt.isoformat().replace("+00:00", "Z") if pub_dt else None,
                "published_dt": pub_dt,
                "exposure_maturity": maturity,
                "url": str(url_raw).strip() if url_raw is not None else None,
                "outlier_ratio": None,
                "warnings": row_warns,
            }
        )

    n = len(valid_records)
    views_list = [rec["views"] for rec in valid_records]
    median_views = float(statistics.median(views_list)) if n > 0 else None
    mean_views = float(sum(views_list) / n) if n > 0 else None

    baseline_denominator: Optional[float] = None
    if n < 3:
        status = "INSUFFICIENT_SAMPLE"
    elif all(v == 0 for v in views_list):
        status = "ALL_ZERO_VIEWS"
    elif median_views == 0.0 and mean_views is not None and mean_views > 0.0:
        status = "ZERO_MEDIAN_MEAN_FALLBACK"
        baseline_denominator = mean_views
        if n < 8:
            global_warnings.append("SMALL_SAMPLE_WARNING")
    elif n < 8:
        status = "SMALL_SAMPLE_WARNING"
        baseline_denominator = median_views
    else:
        status = "OK"
        baseline_denominator = median_views

    if baseline_denominator is not None and baseline_denominator > 0.0:
        for rec in valid_records:
            raw_ratio = rec["views"] / baseline_denominator
            rec["outlier_ratio_raw"] = raw_ratio
            rec["outlier_ratio"] = round(raw_ratio, 4)
    else:
        for rec in valid_records:
            rec["outlier_ratio_raw"] = None

    top_outliers: List[Dict[str, Any]] = []
    pairs: List[Dict[str, Any]] = []

    if status not in ("INSUFFICIENT_SAMPLE", "ALL_ZERO_VIEWS") and baseline_denominator is not None:
        ranked = sorted(
            valid_records,
            key=lambda x: (-(x["outlier_ratio"] or 0.0), -x["views"], x["video_id"]),
        )
        top_outliers = [
            {
                "video_id": rec["video_id"],
                "title": rec["title"],
                "views": rec["views"],
                "outlier_ratio": rec["outlier_ratio"],
                "duration_s": rec["duration_s"],
                "duration_tier": rec["duration_tier"],
                "published_at": rec["published_at"],
                "exposure_maturity": rec["exposure_maturity"],
            }
            for rec in ranked[:10]
        ]

        highs = [
            rec
            for rec in valid_records
            if rec["duration_tier"] != "unknown"
            and rec["outlier_ratio_raw"] is not None
            and rec["outlier_ratio_raw"] >= high_threshold
        ]
        allowed_low_maturities = {"MATURE"}
        if allow_unknown_maturity:
            allowed_low_maturities.add("UNKNOWN")
        lows = [
            rec
            for rec in valid_records
            if rec["duration_tier"] != "unknown"
            and rec["outlier_ratio_raw"] is not None
            and rec["outlier_ratio_raw"] <= low_threshold
            and rec["exposure_maturity"] in allowed_low_maturities
        ]

        raw_pairs: List[Dict[str, Any]] = []
        for h in highs:
            for l in lows:
                if h["video_id"] == l["video_id"]:
                    continue
                if h["duration_tier"] != l["duration_tier"]:
                    continue
                h_dt, l_dt = h["published_dt"], l["published_dt"]
                days_apart: Optional[float] = None
                if h_dt is not None and l_dt is not None:
                    raw_days = abs((h_dt - l_dt).total_seconds()) / 86400.0
                    if raw_days > pair_window_days + 1e-9:
                        continue
                    days_apart = round(raw_days, 3)
                else:
                    if not (allow_unknown_maturity and allow_undated_pairing):
                        continue
                    if abs(h["seq_index"] - l["seq_index"]) > 5:
                        continue

                ratio_gap = round(float(h["outlier_ratio"]) - float(l["outlier_ratio"]), 4)
                pair_obj: Dict[str, Any] = {
                    "duration_tier": h["duration_tier"],
                    "ratio_gap": ratio_gap,
                    "days_apart": days_apart,
                    "high": {
                        "video_id": h["video_id"],
                        "title": h["title"],
                        "views": h["views"],
                        "outlier_ratio": h["outlier_ratio"],
                        "published_at": h["published_at"],
                        "exposure_maturity": h["exposure_maturity"],
                    },
                    "low": {
                        "video_id": l["video_id"],
                        "title": l["title"],
                        "views": l["views"],
                        "outlier_ratio": l["outlier_ratio"],
                        "published_at": l["published_at"],
                        "exposure_maturity": l["exposure_maturity"],
                    },
                }
                if l["exposure_maturity"] == "UNKNOWN" or h["exposure_maturity"] == "UNKNOWN" or days_apart is None:
                    pair_obj["exploratory_unverified_maturity"] = True
                raw_pairs.append(pair_obj)

        raw_pairs.sort(
            key=lambda p: (
                -p["ratio_gap"],
                -p["high"]["views"],
                p["high"]["video_id"],
                p["low"]["video_id"],
            )
        )
        pairs = raw_pairs[:max_pairs]

    clean_records = [
        {k: v for k, v in rec.items() if k not in ("published_dt", "outlier_ratio_raw")} for rec in valid_records
    ]

    result: Dict[str, Any] = {
        "channel": channel_filter or (channels_found[0] if len(channels_found) == 1 else None),
        "sample_count": n,
        "invalid_row_count": len(invalid_rows),
        "invalid_rows": invalid_rows,
        "status": status,
        "warnings": global_warnings,
        "median_views": round(median_views, 4) if median_views is not None else None,
        "mean_views": round(mean_views, 4) if mean_views is not None else None,
        "baseline_denominator": round(baseline_denominator, 6) if baseline_denominator is not None else None,
        "methodology_note": METHODOLOGY_NOTE,
        "top_outliers": top_outliers,
        "pairs": pairs,
        "records": clean_records,
    }
    if not pairs:
        result["pairing_note"] = "no_qualified_pair"
    return result


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Compute single-channel outlier ratios and same-window observational A/B pairs."
    )
    parser.add_argument("input_file", help="Path to CSV, JSON, or yt-dlp JSONL export")
    parser.add_argument("--channel", default=None, help="Filter to a single channel_id/channel")
    parser.add_argument("--as-of", default=None, help="Observation UTC date/timestamp (YYYY-MM-DD or ISO-8601)")
    parser.add_argument("--pair-window-days", type=float, default=14.0, help="Max publish date gap for pairs (default 14)")
    parser.add_argument("--high-threshold", type=float, default=3.0, help="Min outlier ratio for high performer (default 3.0)")
    parser.add_argument("--low-threshold", type=float, default=0.8, help="Max outlier ratio for low performer (default 0.8)")
    parser.add_argument("--max-pairs", type=int, default=10, help="Maximum A/B pairs to output (default 10)")
    parser.add_argument(
        "--allow-unknown-maturity",
        action="store_true",
        help="Allow UNKNOWN maturity rows into exploratory low-performer pairing",
    )
    parser.add_argument(
        "--allow-undated-pairing",
        action="store_true",
        help="With --allow-unknown-maturity, allow undated rows to pair within sequence distance <= 5",
    )
    parser.add_argument("--json-out", default=None, help="Write JSON report to file")
    args = parser.parse_args(argv)

    input_path = Path(args.input_file)
    if not input_path.is_file():
        print(f"Input file not found: {input_path}", file=sys.stderr)
        return 2

    try:
        rows = load_rows(input_path)
        report = analyze_channel(
            rows,
            channel_filter=args.channel,
            as_of=args.as_of,
            pair_window_days=args.pair_window_days,
            high_threshold=args.high_threshold,
            low_threshold=args.low_threshold,
            max_pairs=args.max_pairs,
            allow_unknown_maturity=args.allow_unknown_maturity,
            allow_undated_pairing=args.allow_undated_pairing,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
