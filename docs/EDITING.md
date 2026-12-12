# Real-footage short-cut editing policy

Applies to every language and every reel in a batch. The production profile defaults to 30-45 seconds total, preferably 30-40, with 2-4 seconds per visual cut and a preferred 3-4-second rhythm. These are creative and retention defaults, NOT copyright permissions or numerical fair-use thresholds. See RIGHTS.md. Change the configuration explicitly if a project requires a different duration or editing style; never silently relax it to get a failed export through QC.

## Creative and sourcing rules

- Start with a striking relevant action in the first two seconds. Select real observed footage that illustrates each independently researched narration beat, not generic filler. Change to a genuinely different visual shot at each cut. Prefer distinct original recordings from independent sources where available and appropriate, not mirrors or different upload URLs of the same original. Do not reconstruct another creator's video by slicing it into consecutive excerpts, replaying material, adding cosmetic crops or simply shuffling all its parts.
- Base the edit on the actual narration duration and action boundaries, usually 8-15 cuts for a 30-45-second reel. Shorter 2-3-second cuts are allowed where useful; do not force a cut through the decisive action for the sake of a fixed grid. If a useful action needs a different policy, explicitly revise the configuration or find another suitable shot. Do not stretch time, use freeze frames, black gaps, repeated ranges or invented footage just to fill duration. Preserve natural pacing and crop without distorting the source.
- Research and source discovery are broad, including YouTube and other copyrighted candidates through permitted discovery. Acquire footage lawfully; use only necessary excerpts with a documented lawful use basis and specific reviewed exceptions where applicable. Keep exact attribution and review evidence for each proposed use. Evaluate cumulative use and originality; 2-4-second cuts, narration, edits and source diversity do not establish fair use or guarantee monetization.
- Maintain continuous original narration; mute source audio by default. Retain relevant original ambience only with separate documented audio rights; mix below narration. Keep synchronized centered captions and avoid obstructing the important action. The timing rules apply to footage cuts, not captions or sentences.

## Implemented starter commands

The `editing` object in `config/production.example.json` is the default policy:

```json
{
  "min_clip_ms": 2000,
  "preferred_min_clip_ms": 3000,
  "preferred_clip_ms": 3500,
  "max_clip_ms": 4000,
  "source_join_tolerance_ms": 250,
  "prefer_multiple_sources": true
}
```

The 250ms source-join tolerance detects cosmetic splits of near-contiguous ranges in the same original recording; it is an engineering heuristic, not a legal rule. `target_duration_seconds` is `[30,45]`. The configuration is validated before planning or checking a timeline. For an alternative profile, put the JSON in the mounted `config/` directory and use the global `--config config/YOUR_PROFILE.json` flag before the command. Phase 01/06/09 must snapshot the effective policy per job/batch and hash it with timeline inputs; the starter commands are stateless and do not yet modify job state.

```sh
./studio plan-cuts --duration-ms 36000
./studio validate-timeline examples/timeline-fixture.json
# For a real prepared timeline in a later phase:
./studio validate-timeline workspace/jobs/JOB_ID/timeline.json
```

The first command balances the actual audio duration into initial integer-ms windows near 3.5 seconds without an undersized tail. A 36-second voice gives ten 3.6-second windows. It is not a shot selector or renderer. Phase 06 adjusts the windows to observed actions and aligned speech; every final cut still has to pass the configured duration range. The second command returns a structured timing/provenance validation report and a nonzero exit on failure. It does not update the job, fetch footage, validate actual media or grant rights. The bundled fixture is synthetic metadata, not actual footage, and is never eligible for export.

## Version 1 timeline editing fields

See `examples/timeline-fixture.json` for the complete synthetic example. Phase 06 extends the same structure with FPS/canvas/crop/gain/caption cues/voice hash; do not replace or silently bypass the existing checks.

- Top level: `schema_version: 1`, `duration_ms` (actual output), `fixture_only`, `assets`, `cuts` in output order.
- Each asset: `id`, `original_source_id` (stable underlying recording, shared across copies/re-encodes/extracts, not uploader URL), `source_offset_ms` (local zero's offset in the original recording), `source_ref` (source URL or documented local provenance reference), `author`, lowercase `sha256`, `duration_ms` (local asset), `rights_ref` (manifest entry), `kind` (`real` or `fixture`). Source offsets must be verified when creating derivatives; if not known, resolve provenance before planning. Only marked test timelines allow fixture assets.
- Each cut: `asset_id`, `shot_id` (observed shot), `beat_ids` (matching narration), `visual_reason` (why this exact visual illustrates the narration), `source_in_ms`, `source_out_ms`, `output_in_ms`, `output_out_ms`, `source_audio` (`muted` or `cleared_ambience`), `audio_rights_ref` for retained ambience. Intervals are half-open; source times are relative to the local asset, mapped back using `source_offset_ms`. Baseline has no speed changes.

The validator checks declared duration, contiguous complete output coverage, cut bounds, valid source intervals, required IDs/references, fixture marking, source/output duration equality, consistent original identity for identical hashes, overlapping original ranges across cuts and near-contiguous consecutive ranges of the same original (including correctly identified derivatives). It warns for a single original recording, short-but-allowed cuts or repeated shot IDs, and reports per-source aggregate use. Neither the number of recordings nor cumulative exposure is a copyright test. Re-encodes with misdeclared source IDs, non-overlapping but reconstructed excerpts and fabricated metadata cannot be ruled out by this structural check alone.

## Integration acceptance (phases 03-07 and 09)

Phase 03 verifies original recording identity, offsets, rights and provenance; Phase 04 indexes distinct observed shots. Phase 05 maps verified facts and useful visuals to beats. Phase 06 uses `PlanCutWindows` as a timing baseline and `ValidateEditingTimeline` as a mandatory structural gate; also verifies real media hashes, shot/beat resolution, actual alignment, crop/action continuity, and precise rights-review scope. Phase 02 tests an actual multi-cut fixture render, not just single-clip encoding; preview must demonstrate real switches. Phase 07 re-runs every check on the exact final inputs and inspects preview/final visuals and narration. Block or replace ineligible cuts rather than treating the structural pass as final QA. Phase 09 uses this same policy for every slot, independent of language, and counts only distinct eligible QC-passed exports. Cache successful checks by input and effective policy hashes, revalidate when either changes. No model call per cut.
