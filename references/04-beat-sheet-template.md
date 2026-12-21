# Mode C/D: Director Beat Sheet Template & End-to-End Example

Use this template to turn a Mode C pacing plan into an executable production sheet and a machine-readable `beats.json` for `scripts/pacing_qc_gate.py`.

## Markdown Beat Sheet Template

```markdown
# Beat Sheet: <Working Title>
- Target Duration: <D>s (`<tier>`)
- Core Promise: <One-sentence viewer payoff>
- Alternative Structure Considered: <Alternative approach and why rejected>
- Planned Waivers (if any): <None | check_name: reason>

| Beat | Timecode | Role | Visual Change (Medium-Agnostic) | Audio / Music / Silence Cue | Script / Key Line | Attention Function |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 01 | 0.0–1.5s | `cold_open` | Moving action/evidence at Frame 0 | Onset `<= 0.15s`; live foley | ... | Immediate tension |
| 02 | 1.5–4.5s | `cold_open` | Framing shift / contrast cut | `Silence Drop` at `1.8s` | ... | Open loop |
| ... | ... | `body` / `rehook` / `climax` | ... | ... | ... | ... |
| N | ... | `outro` | Clean breath / visual echo | Music resolves cleanly | ... | Takeaway + comment prompt (`<= 15%`) |
```

## Machine-Readable `beats.json` Schema

`scripts/pacing_qc_gate.py --beats-json <path>` reads the earliest beat with `"role": "outro"` to compute `outro_ratio = (D - outro_start) / D`:

```json
{
  "title": "Why the 1969 Moon Computer Didn't Crash",
  "target_duration_s": 115.0,
  "tier": "breathing",
  "beats": [
    { "id": "b01", "role": "cold_open", "start_s": 0.0, "end_s": 4.5, "summary": "Alarm 1202 flashes 3 minutes before landing" },
    { "id": "b02", "role": "body", "start_s": 4.5, "end_s": 22.0, "summary": "Rewind to 1965 software constraint" },
    { "id": "b03", "role": "rehook", "start_s": 22.0, "end_s": 50.0, "summary": "Silence drop: why hardware engineers laughed at software" },
    { "id": "b04", "role": "rehook", "start_s": 50.0, "end_s": 78.0, "summary": "Priority scheduling trick explained on whiteboard" },
    { "id": "b05", "role": "climax", "start_s": 78.0, "end_s": 100.0, "summary": "Apollo 11 overload live audio + priority dump saves landing" },
    { "id": "b06", "role": "outro", "start_s": 100.0, "end_s": 115.0, "summary": "One-sentence lesson + open question to viewers" }
  ]
}
```

## End-to-End Traceable Example (Observation -> Blueprint -> QC -> Re-Test)

1. **Prior Observation (Mode A/B)**: Previous `124s` (`breathing`) tech-history short (`full_backend`, `BASELINE_FALLBACK_HEURISTIC` with 4 prior videos) recorded `X = 67%` (Low vs. `75%`), `Y = 89%` APV (High vs. `70%`), and `engagement_per_1k = 1.1` -> **Q2** with low interaction modifier. `pacing_qc_gate.py` measured `frame0_motion = 0.01` (`FAIL`), `audio_onset = 0.48s` (`FAIL`), and `outro_ratio = 0.226` (`FAIL`). Primary hypothesis: `0.0–1.8s` static title card drove cold-feed swipe-aways while the `28s` moral wrap-up closed every loop. Alternative explanation: narrower topic appeal compared with broader engineering-disaster episodes.
2. **Mode C Blueprint (`115s`, `breathing`)**:
   - **Alternative Considered**: Chronological 1961–1969 documentary timeline (rejected because the real stakes would not arrive until `70s`).
   - **Cold Open (`0.0–4.5s`)**: Frame `0.00s` opens directly on a flashing radar console + `0.08s` radio alarm; `1.8s` `Silence Drop` into close-up narrator line: *"Three minutes from the Moon, the computer overloaded—so why didn't it crash?"*
   - **Re-Hooks (`22s`, `50s`)**: Shift from archival footage to live overhead sketch; drop music bed for `1.0s` before revealing the priority-queue safeguard.
   - **Outro (`100.0–115.0s`, `13.0%`)**: One crisp takeaway (*"Resilient systems don't avoid overload—they decide what to drop first"*) + closing question (*"What's the one task your team should drop first under pressure?"*).
3. **Mode D Mechanical Gate (Initial Run -> Remediation / Waiver -> Re-Run Receipt)**:
   - **Initial run**: `python3 scripts/pacing_qc_gate.py draft_v1.mp4 --beats-json beats.json --srt captions.srt --json-out qc_v1.json` -> exit `1` (`outro_ratio = 0.130 PASS`, `subtitle_overlaps = 0 PASS`, `audio_onset = 0.08s PASS`, `frame0_motion = 1.90 WARN`, `max_stagnant_hold = 6.2s WARN`, `loudness = -18.4 LUFS FAIL`).
   - **Remediation & Directorial Decision**: Normalize audio mix to `-15.0 LUFS / -1.6 dBTP`; boost opening radar-zoom motion at `0.0–0.3s`; keep the intentional `6.2s` archival cockpit audio hold via explicit waiver `--waive "max_stagnant_hold:intentional_archival_audio_tension"`.
   - **Re-run receipt**:
     ```bash
     python3 scripts/pacing_qc_gate.py rendered_v2.mp4 --beats-json beats.json --srt captions.srt \
       --waive "max_stagnant_hold:intentional_archival_audio_tension" --json-out qc_v2.json
     ```
     Confirmed exit `0`: `frame0_motion = PASS (14.2)`, `audio_onset = PASS (0.08s)`, `opening_visual_states = PASS (4)`, `loudness = PASS (-15.1 LUFS, -1.6 dBTP)`, `outro_ratio = PASS (0.130)`, `subtitle_overlaps = PASS (0)`, and `max_stagnant_hold` retains raw `status = WARN` / `measured = 6.2` with `effective_status = WAIVED`.
4. **Post-Publish Re-Test**: Compare 48h+ mature entry survival `X` against the prior `67%` baseline (target `>= 78%`), confirm APV stays `>= 80%`, and track `engagement_per_1k` lift from the open-ended closing question.

Related: [01-outlier-and-ab-teardown.md](01-outlier-and-ab-teardown.md) | [02-retention-clinic-matrix.md](02-retention-clinic-matrix.md) | [03-adaptive-pacing-architecture.md](03-adaptive-pacing-architecture.md)
