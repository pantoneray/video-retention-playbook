---
name: video-retention-playbook
description: >-
  Cross-medium video reverse-engineering, retention diagnosis, and adaptive pacing
  methodology Skill. Use when dissecting outlier/viral reference videos against
  same-channel flops, diagnosing high-retention/low-view or swipe-away drop-offs,
  restructuring scripts of any duration into cold-open and multi-peak beat sheets,
  or running local pacing and audio-visual QC gates on rendered videos.
---

# Video Retention Playbook

Medium-agnostic methodology for reverse-engineering what holds viewer attention,
diagnosing why a video stalled, and restructuring pacing across any duration
(talking-head, live-action, documentary, video essay, or narrative short).
Visual art-style or animation-tool choices are intentionally out of scope.

## Core Rule: Evidence Before Opinion

Never guess why a video worked or failed from a transcript alone. Separate
**observed timecode/metric facts**, **causal hypotheses & confounders**,
**minimal pacing edits**, and **re-test criteria** in every mode below.

## Adaptive Duration Tiers (Non-Overlapping)

Classify by actual video duration `D` (`D <= 0` is invalid):

| Tier | Duration `D` | Attention Architecture |
| :--- | :--- | :--- |
| `sprint` | `0 < D < 35s` | Single-peak sprint: immediate 0–2.5s tension/pain-point, dense proof, sharp exit/loop. |
| `compact` | `35s <= D < 75s` | Three-peak arc: cold open -> one mid-video cognitive/sonic pivot -> climax + tight close. |
| `breathing` | `75s <= D <= 180s` | Multi-peak breathing curve: 0–4.5s cold open, ~20s & ~50s re-hooks (`Silence Drop`), fast-cut climax pause, `<=15%` punchy close + open-loop question. |
| `chapter_wave` | `D > 180s` | 0–30s thesis cold open + repeating 60s–90s chapter micro-cycles (sub-hook -> proof -> breath -> next open loop). |

## Four Modes & Progressive References

Load only the reference needed for the active task:

1. **Mode A — Dissect Reference (`拆对标`)**: Read [01-outlier-and-ab-teardown.md](references/01-outlier-and-ab-teardown.md).
   - Run `scripts/outlier_scan.py` on single-channel data to isolate median outliers and same-window, same-tier high/low pairs (observational, not causal proof).
   - Run `scripts/dissect_video.py` to inspect `0–5s` cold open, 12-point arc, cut cadence, onset, and silence drops.
   - Deliver: timecode facts -> transferable mechanism vs. confounders -> concrete edits for target video -> post-edit re-test metrics.
2. **Mode B — Diagnose Stalled Video (`诊废片`)**: Read [02-retention-clinic-matrix.md](references/02-retention-clinic-matrix.md).
   - Declare data reliability (`full_backend` / `partial_backend` / `public_structure_only`); never fabricate audience drop-off without backend metrics.
   - Map Entry Survival x APV (+ per-1k comment/share modifier) -> primary hypothesis & alternative explanation -> minimal surgical fix -> re-test threshold.
3. **Mode C — Architect Pacing (`排节奏`)**: Read [03-adaptive-pacing-architecture.md](references/03-adaptive-pacing-architecture.md) and [04-beat-sheet-template.md](references/04-beat-sheet-template.md).
   - Decouple shelf thumbnail from Frame `0.00s` (never bake static posters into video stream).
   - Deliver: content promise & tier rationale -> chosen structure vs. alternative & creative exceptions -> executable Markdown + `beats.json` -> post-render QC criteria.
4. **Mode D — Run Pacing QC Gate (`过闸门`)**: Run `scripts/pacing_qc_gate.py`.
   - Treat `PASS / WARN / FAIL / N/A` as objective signals, not artistic absolutes.
   - Intentional stillness, talking-head direct address, or deliberate silence may be accepted via `--waive <check>:<reason>`, preserving raw measurements and original mechanical grades.
   - Deliver: mechanical report -> directorial waivers or remediation edits -> re-run receipt.

## Quick Local Check

Verify environment with `scripts/check_env.py` (macOS/Linux: `./check-env`, Windows: `.\check-env.ps1`). Offline self-test: `tests/test_smoke.py`.
