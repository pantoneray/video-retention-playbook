# Mode A: Outlier Scanning & A/B Teardown (`拆对标`)

This guide defines how to isolate true outlier videos on a single channel and perform a timecode-grounded A/B teardown against same-channel underperformers.

## Four-Step Decision Loop

Every Mode A teardown must output all four steps in order:

1. **Timecode & Metric Observations**: Single-channel median baseline, outlier ratios, maturity status, and frame/audio/transcript timestamps from `scripts/outlier_scan.py` and `scripts/dissect_video.py`.
2. **Transferable Mechanisms vs. Confounders**: Hypotheses about why pacing or framing worked, paired explicitly with non-transferable confounders and alternative explanations (celebrity/guest effect, breaking news timing, exposure age gap, returning-subscriber momentum, external embed spike).
3. **Concrete Transfer Actions**: Specific second-by-second edits to apply to your target video.
4. **Post-Publish Re-Test Criteria**: Observable metrics (entry survival, APV, per-1k comment/share rate) to verify whether the transferred mechanism actually helped.

## Single-Channel Outlier Statistics

Run `scripts/outlier_scan.py` on a channel export (UTF-8 or UTF-8 BOM CSV, JSON array, or `yt-dlp` JSONL).

### Input Normalization & Multi-Channel Guard

- Accepted field aliases: `video_id`/`id`, `title`, `views`/`view_count`, `duration_s`/`duration` (seconds, `MM:SS`, `HH:MM:SS`, or ISO-8601 `PT...`), `published_at`/`upload_date`, `captured_at`, `channel_id`/`channel`, `url`.
- **Single-channel rule**: Never pool multiple channels into one median. If `channel_id`/`channel` contains more than one distinct channel and `--channel <id>` is not provided, the tool exits with code `2`.
- Deduplication keeps the first valid row per `video_id` (falling back to normalized `url` or row key). Rows with missing `duration` still count toward the channel median, are labeled `duration_tier="unknown"`, and are excluded from same-tier pairing.

### Exposure Maturity Rules (UTC)

- Observation timestamp priority: row-level `captured_at` takes precedence over `--as-of`. If both exist and `captured_at > as_of`, row-level `captured_at` is used with a `CAPTURED_AFTER_AS_OF` warning. Date-only `YYYY-MM-DD` observation values are treated as `23:59:59Z`; when both publish and observation dates are date-only, a difference `< 2` calendar days is treated as `< 48h`.
- `< 48h` elapsed -> `IMMATURE` (excluded from the low-performer flop pool so freshly uploaded videos are never mislabeled as flops).
- `>= 48h` elapsed -> `MATURE`.
- Missing `published_at` or missing both `captured_at` and `--as-of` -> `UNKNOWN` (excluded from the low-performer pool by default; only included for exploratory pairing when `--allow-unknown-maturity` is explicitly passed, with `"exploratory_unverified_maturity": true`).

### Statistical Status Priority & Denominator

Statuses are mutually exclusive primary states (with optional `warnings[]`):

1. `N < 3`: `INSUFFICIENT_SAMPLE` (`baseline_denominator = null`, all `outlier_ratio = null`, `top_outliers = []`, `pairs = []`).
2. `N >= 3` and all `views == 0`: `ALL_ZERO_VIEWS` (`baseline_denominator = null`, all `outlier_ratio = null`, `pairs = []`).
3. `N >= 3`, `median == 0`, `mean > 0`: `ZERO_MEDIAN_MEAN_FALLBACK` (`baseline_denominator = mean`; adds `"SMALL_SAMPLE_WARNING"` to `warnings` when `3 <= N < 8`).
4. `3 <= N < 8` and `median > 0`: `SMALL_SAMPLE_WARNING` (`baseline_denominator = median`).
5. `N >= 8` and `median > 0`: `OK` (`baseline_denominator = median`).

### Observational Same-Window A/B Pairing

- Pair only within the same non-`unknown` `duration_tier`, within `--pair-window-days` (default `14` days), between high (`outlier_ratio >= 3.0`) and mature low (`outlier_ratio <= 0.8`) videos.
- Deterministic sort order: `(ratio_gap_desc, high_views_desc, high_video_id_asc, low_video_id_asc)`.
- Every output carries `"methodology_note": "observational_same_channel_comparison_not_causal_proof"`. When no pair qualifies, output `"pairs": []` and `"pairing_note": "no_qualified_pair"`.

## Three-Track Visual, Audio & Transcript Teardown

Run `scripts/dissect_video.py <outlier.mp4> --compare <flop.mp4>` (optionally with `--srt` and `--compare-srt`) to align:

1. **0–5s Cold-Open Comparison Strip**: 6 evenly sampled frames over each video's own `min(5.0, max(0.0, D - 0.05))` window, with `effective_seek_s` timestamps and matched subtitle lines.
2. **12-Point Full-Arc Grid**: 12 frames across `max(0.0, D - 0.05)` to expose pacing plateaus, visual monotony, and climax placement.
3. **Quantitative Telemetry**: `frame0_motion`, `audio_onset_s`, visual transition timestamps, `max_stagnant_hold_s`, `silence_drops`, and (for `chapter_wave` videos `> 180s`) 60-second chapter buckets.

## Reconstructed Public Example (Tech History Explainer)

- **Observation**: On a 45-video history-of-engineering channel (median `8,400` views), Episode A (*"Why the 1969 Moon Computer Didn't Crash"*, `118s`, `74,200` views, `8.83x`) and Episode B (*"A Brief Timeline of Apollo Guidance Hardware"*, `124s`, `4,900` views, `0.58x`) were published 6 days apart. Episode A starts at `0.00s` on a moving radar display with audio onset at `0.08s` and 3 visual changes in `0–5s`; Episode B holds a static title card for `1.8s` and spends `0–14s` on chronological background.
- **Hypothesis vs. Confounders**: Hypothesis: in-medias-res stakes at `0.00s` prevented swipe-away and established an immediate open loop. Confounder: Episode A's title contained a concrete failure-avoidance hook ("Didn't Crash"), which may also have raised shelf click-through rate independent of editing.
- **Transfer Action**: Remove the `1.8s` static title card on the next video, cut directly into the highest-tension archival clip at `0.00s`, and move chronological setup after a `4.5s` cold open.
- **Re-Test Criteria**: Entry survival rises above channel 15-video mature median (`>= 75%`) without dropping APV below `75%`.

See also: [02-retention-clinic-matrix.md](02-retention-clinic-matrix.md) | [03-adaptive-pacing-architecture.md](03-adaptive-pacing-architecture.md)
