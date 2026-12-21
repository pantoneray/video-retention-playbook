# Mode C: Adaptive Pacing Architecture (`排节奏`)

Video pacing must adapt to the real duration `D` and the creator's communicative intent. Never force a 20-second clip or a 10-minute essay into a fixed 2-minute formula.

## Four-Step Decision Loop

Every Mode C blueprint must deliver:

1. **Content Promise & Tier Rationale**: State the core viewer payoff and why the target `duration_tier` matches its information density.
2. **Structure Choice vs. Alternative & Exceptions**: Explain peak placement and audio-visual contrast, compare one alternative pacing structure, and note any intentional creative exceptions.
3. **Executable Beat Sheet**: Output both a readable Markdown beat sheet and a machine-readable `beats.json` using [04-beat-sheet-template.md](04-beat-sheet-template.md).
4. **Post-Render Verification Plan**: Define which `scripts/pacing_qc_gate.py` checks must pass and whether any deliberate artistic waivers (`--waive`) are planned up front.

## Non-Overlapping Duration Tiers

| Tier | Duration `D` | Primary Arc | Opening Window | Heuristic Stagnation Limit `T_hold` |
| :--- | :--- | :--- | :--- | :--- |
| `sprint` | `0 < D < 35.0s` | Single-peak sprint: `0–2.5s` immediate tension -> rapid evidence/payoff -> sharp exit or loop. | `min(5.0, D)` | `4.0s` |
| `compact` | `35.0s <= D < 75.0s` | Three-peak arc: `0–3.5s` cold open -> mid-video pivot (`~20–30s`) -> climax + crisp close. | `5.0s` | `5.0s` |
| `breathing` | `75.0s <= D <= 180.0s` | Multi-peak breathing curve: `0–4.5s` cold open -> re-hooks around `~20s` & `~50s` -> climax with micro-pause -> `<= 15%` punchy close + comment trigger. | `5.0s` | `5.5s` |
| `chapter_wave` | `D > 180.0s` | `0–30s` thesis cold open -> repeating `60–90s` chapter micro-cycles (mini-hook -> proof/story -> sonic breath -> open loop into next chapter). | `5.0s` (mechanical) / `30.0s` (thesis) | `9.0s` |

## Six Medium-Agnostic Pacing Principles

### 1. Decouple Shelf Thumbnail from Frame `0.00s`
- Upload static cover art strictly as the platform thumbnail asset.
- Frame `0.00s` of the video stream must begin with active visual motion and audio onset within `<= 0.15s` so cold-feed viewers never mistake the video for a static ad card.

### 2. Three-Beat Cold Open (`0.0–4.5s`)
1. **Beat 1 (`0.0–1.5s`) — In-Medias-Res Action or Paradox**: Drop straight into the most vivid consequence, contradiction, or question.
2. **Beat 2 (`1.5–3.2s`) — Contrast Reveal**: Flip expectation with a visual/framing shift or brief sonic cut (`Silence Drop`).
3. **Beat 3 (`3.2–4.5s`) — Open Loop / Rewind**: Pose the core unanswered question and launch into the story or proof.

### 3. Heuristic Visual Event Rhythm & Creative Exceptions
- In high-competition feeds, keeping static holds below `T_hold` prevents visual fatigue—achieved through framing changes, B-roll, on-screen evidence, camera movement, or perspective cuts (independent of visual medium).
- **Legitimate Creative Exceptions**: Locked-off deep interviews, slow meditative cinema, deliberate deadpan comedy pauses, and single-take performances may intentionally exceed `T_hold` or hold stillness. Record these as explicit `--waive <check>:<reason>` decisions rather than distorting the art.

### 4. Audio-First Continuity: J-Cut, Silence Drop & Vocal Layering
- **J-Cut**: Let the next scene's speech or ambient sound enter `0.2–0.5s` before the picture cut so transitions feel pulled rather than jolted.
- **Silence Drop**: Drop background music to near-silence for `0.6–1.5s` right before a key reveal or emotional pivot; contrast creates attention far better than constant loud music.
- **Vocal Layering**: Separate main narration, inner thought/aside (closer, drier, slightly lower level), and quoted/character lines (distinct tone or room ambience) instead of reading the entire script in one flat delivery. Customize music and foley per piece rather than reusing one fixed sound bed across unrelated topics.

### 5. Breath vs. Acceleration
- Fast cutting works only when contrasted with brief breathing room (`2.5–4.0s`) during reflection or setup. Alternate high-density bursts (climax, proof) with controlled slows so the viewer's nervous system resets before the next peak.

### 6. Compact Close (`<= 15%`) & Loop / Comment Prompt
- Deliver the takeaway sharply once the climax lands. Avoid repeating the moral in three different ways.
- End the final `3–4s` with a concrete choice, unresolved tension, or mirror question—and, where natural in short-form, phrase the last line so it connects cleanly back to Frame `0.00s`.

Next step: [04-beat-sheet-template.md](04-beat-sheet-template.md)
