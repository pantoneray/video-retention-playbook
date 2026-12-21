# Mode B: Retention & Swipe-Away Clinic (`诊废片`)

Use this matrix to diagnose why a published video stalled—especially when completion rate looks healthy but total views plateaued.

## Data Reliability Gate (Mandatory First Declaration)

Before diagnosing, declare the evidence tier explicitly:

- `full_backend`: Both Entry Survival (`X`) and APV / Relative Retention (`Y`) are available from studio analytics.
- `partial_backend`: Only one axis is available. Mark the missing axis `UNVERIFIED_AXIS` and restrict diagnosis to verifiable signals.
- `public_structure_only`: No studio retention data is available. Inspect only structural/mechanical signals (`scripts/dissect_video.py` and `scripts/pacing_qc_gate.py`). **Never fabricate audience drop-off curves or claim measured swipe-away rates without backend data.**

## Two Primary Axes & Deterministic Baseline

- **Horizontal Axis `X` — Entry Survival**:
  - Short-form feeds: `Viewed vs. Swiped Away %`.
  - Long-form feeds: `30-second retention %`.
- **Vertical Axis `Y` — APV (Average Percentage Viewed)**:
  - `APV = (Average View Duration / Total Video Duration) * 100%` (distinct from the percentage of viewers who reached the final second), or platform relative retention for comparable length.
- **Deterministic High/Low Cutoff**:
  - Use the **median of the channel's most recent 15 `MATURE` (`>= 48h`) videos in the same `duration_tier`** (`>= baseline` is High; `< baseline` is Low).
  - When fewer than `5` mature same-tier videos exist, fall back to cold-start heuristic lines and tag `BASELINE_FALLBACK_HEURISTIC`:
    - `X >= 75%`
    - `Y`: `sprint >= 95%`, `compact >= 80%`, `breathing >= 70%`, `chapter_wave >= 45%`.

## Third-Dimension Engagement Modifier

When `views > 0`, compute the observational interaction density:

- With shares available: `engagement_per_1k = ((comments + shares) / views) * 1000`
- Comments only: `comments_per_1k = (comments / views) * 1000` (tag `COMMENTS_ONLY`)
- When `views == 0`: `null`

Use this strictly as a diagnostic modifier when retention is healthy but distribution stalls; do not claim deterministic causal proof of platform recommendation algorithms.

## Four-Quadrant Diagnostic Matrix

| Quadrant | 1. Primary Hypothesis | 2. Alternative Explanations / Counterexamples | 3. Minimal Surgical Edit | 4. Re-Test Metric |
| :--- | :--- | :--- | :--- | :--- |
| **Q1: High `X` + High `Y`** | Retention is healthy. If distribution stalls and `engagement_per_1k` is low (e.g., `< 2.0`), the ending likely over-explains and closes every mental loop, leaving no prompt to comment or share. | Niche topic audience ceiling; new-channel cold-start ramp; seasonal demand dip. | Keep the opening and body intact. Trim closing commentary to `<= 15%` of duration and turn the final `3–4s` into a crisp, open-ended question or stance prompt. | Increase in `engagement_per_1k` and secondary-pool impressions. |
| **Q2: Low `X` + High `Y`** | `0.0–5.0s` slow-start friction: baked-in static poster frame, silent onset (`> 0.35s`), chronological throat-clearing, or delaying the title's main suspense until mid-video. | Shelf thumbnail/title attracted an off-target audience mismatch. | Leave the strong middle and ending untouched. Re-edit `0.0–4.5s` into a moving in-medias-res cold open and decouple the static thumbnail from Frame `0.00s`. | Entry survival `X` lifts above channel baseline (or `>= 75%`) without materially hurting `Y`. |
| **Q3: High `X` + Low `Y`** | Opening hook over-promised relative to the next `15s`, or `20–55s` lacks a mid-video re-hook / sonic shift, causing mid-video monotony. | Runtime exceeds the natural information density of a single-point topic. | Verify the opening promise is paid off or escalated within `20s`. Insert a contrast reveal or `Silence Drop` `3s` before the steepest drop-off—or cut runtime down one tier. | Flatter mid-video retention slope and higher APV `Y`. |
| **Q4: Low `X` + Low `Y`** | Premise lacks a concrete situational tension or information gap, compounded by flat linear pacing. | Uploaded to a mismatched language/topic channel; severe audio/intelligibility failure. | Do not micro-polish cuts. Return to [Mode A](01-outlier-and-ab-teardown.md) to validate a stronger premise and information gap before re-scripting. | Improved `X` and `30s` retention on the re-scoped concept. |

## Reconstructed Clinic Example (Workplace Communication Short)

- **Data Reliability**: `full_backend` (`122s`, `breathing` tier, `BASELINE_FALLBACK_HEURISTIC` with 4 prior videos). `X = 68%` (Low), `Y = 96%` (High), `engagement_per_1k = 1.2` -> **Q2 (Low `X` + High `Y`)** with low interaction modifier.
- **Hypothesis vs. Alternative**: `scripts/pacing_qc_gate.py` measured `frame0_motion = 0.02` (`FAIL`), `audio_onset = 0.52s` (`FAIL`), and `outro_ratio = 0.23` (`FAIL`). Primary hypothesis: a `0.5s` static title slide drove cold-feed swipe-aways while the 28-second moral wrap-up suppressed comments. Alternative: the topic ("saying no to extra meetings") may have narrower reach on a general career channel.
- **Minimal Surgical Edit**: Keep the strong `12–94s` body completely untouched. Apply two isolated fixes matching the two measured anomalies: (1) for **Q2**, strip the static title frame and open at `0.00s` on the exact awkward Slack message exchange with `0.06s` voice onset; (2) for the **low-engagement modifier (`1.2/1k`) + `outro_ratio=0.23`**, trim only the closing wrap-up to `12s` (`<= 15%`) ending with *"Would you send that reply, or stay silent?"*.
- **Re-Test Target**: `X >= 78%`, `Y >= 85%`, `engagement_per_1k >= 3.0`, and `pacing_qc_gate.py` exits `0`.

Next step: [03-adaptive-pacing-architecture.md](03-adaptive-pacing-architecture.md)
