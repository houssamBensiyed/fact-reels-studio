# Artifact and workflow contracts

All production data lives under ignored `workspace/jobs/<job_id>/`, not tracked in Git. Every artifact is UTF-8 JSON or text unless specified. Store paths relative to the job root; reject unsafe paths, symlink escapes, unsupported media and oversized downloads. Use atomic writes and a per-job lock before mutating a job in production; never rely on concurrently editing shared JSON. Schema changes must be versioned and migrated or fail clearly. The starter implements only the manual voice subset; the following is the target contract for phases 01-07.

## State and invalidation
`state.json`: schema_version, job_id, status, active request_id, input/output hashes, completed step records, blocker, updated_at. Starter states `draft`, `awaiting_voice`, `voice_ready`. Target ordered states: draft -> researched -> footage_ready -> script_ready -> awaiting_voice -> voice_ready -> aligned -> timeline_ready -> preview_ready -> qc_passed -> exported. `blocked` should be a recorded reason on the last stable state (not a false success). `resume` selects next incomplete gate and skips unchanged completed steps. Each step declares dependencies, input digest, output digest, tool/model version (when known), status and error. New script/style invalidates voice and all downstream steps; new audio invalidates alignment and later; new footage invalidates dependent shot/timeline/render/QC; a changed claim invalidates affected script. A versioned voice request and audio bound to that request are retained for audit; stale audio cannot be silently reused. Starter permits manual demo voice requests before research; production orchestration must enforce gates.

Phase 01 writes state schema 2. It reads schema 1 as demo state and upgrades it on the next state mutation. The `steps` map records dependency names and output digests. Changing a dependency's output removes affected completion records while preserving their files for audit. A blocker records `step`, `code`, `message` and `action` alongside the last stable status. Commands serialize mutations with a per-job POSIX file lock. State is published after the referenced artifacts, so interrupted commands can safely reuse matching artifacts on retry. An interrupted empty initialization can be retried with `new`. If existing artifacts have lost their state manifest, restore it from backup.

Voice requests use schema 1 and retain starter request fingerprints. The request's `output_file` names the first recording. Replacements live at `voice/<request_id>/recordings/<sha256>/voiceover.wav`, with the active relative path, format, duration and checksum in `state.voice`. The production voice gate requires completed research, footage review and script steps. It matches supplied voice text against the newline-joined beat texts from the checksummed prepared `script.json`. The script gate will own claim and shot eligibility validation. A production import requires the matching request ID, and transcript verification is deferred to alignment.

## Artifacts (target)

| File | Minimum data |
|---|---|
| `research.json` | topic_id, title, search terms by language, claims[] with id/text/status/source_ids, uncertainty; sources[] with id,url,title,publisher,date if known, retrieved_at, supporting passage paraphrase |
| `footage/manifest.json` | assets[] with id, source_url, author, title, license/permission status and evidence URL or private record, reuse/derivative/commercial scope, attribution, audio clearance, acquisition method, local file, sha256, technical metadata |
| `footage/shots.json` | shot_id, asset_id, start_ms, end_ms (exclusive), observed actions, frame references, confidence/review status, crop/focal hints; no inferred action presented as observed |
| `script.json` | language, dialect, target duration, beats[] with id, exact text, claim_ids, eligible_shot_ids, role (hook/context/process/payoff) |
| `voice/<request_id>/request.json` | exact script/style, request_id, expected input, provider; `voiceover.wav` (PCM) plus hash/duration in state; starter filename is `request.json` |
| `alignment.json` | audio hash, transcript, tokens[] with text/start_ms/end_ms/confidence or review flag, mismatch spans, language, tool version |
| `timeline.json` | duration_ms, fps, canvas, source assets/hashes, cuts[] with source in/out and output in/out in integer ms, crop and gain, caption cues[] with text and active word/time, audio reference |
| `qc.json` | result, check IDs, observed metrics, severity, visual/manual review evidence, blockers, tested artifact hashes |
| `export/` | final.mp4, metadata.json (title, description, hashtags <=5), credits.json (rights and attribution), qc.json |

## Phase 02 development render

`render-media` accepts one local video, one PCM WAV and supplied caption cues. It uses the WAV duration from the selected clip start, with square-pixel 9:16 output and a narration-only audio stream. It writes an MP4 and a versioned `<output>.render.json` manifest beside it. The manifest binds the output hash to the clip, narration, rendered ASS, font, tool versions, profile and start offset. Changed inputs trigger a fresh render under the output lock. Both profiles record `publishable: false` and leave production progress at its current gate.

Caption cue schema 1 uses ordered, nonoverlapping `start_ms` and `end_ms` intervals inclusive at start and exclusive at end. Each cue contains `text` with 2–5 words and at most two lines, and may include `emphasis` intervals containing a half-open range of zero-based word indices. The renderer uses centisecond ceiling and rejects intervals that cover no output frame.

## Gates
- Claims must be traceable to source IDs, especially cultural beliefs and causal claims; reject unsupported or contradicted claims. Prefer official/local sources plus independent corroboration for surprising claims where possible. Distinguish evidence from description and uncertainty.
- Shot/cut/claim IDs resolve; source time bounds and output coverage are valid, no negative, inverted or accidental out-of-range times, no unintended gap or overlap; output duration follows actual voice and explicit tail policy. Asset rights and hashes validated at timeline and export gates.
- Caption groups preserve actual spoken Arabic and token order; all cues bounded by alignment and output duration; no overlapping conflicting groups; no clipping or reversed glyphs. Low-confidence spans require review rather than manufactured timestamps.
- Inputs have explicit provenance. Source or author names, credits and license conditions remain attached to derivatives. Never call unknown or uncleared footage licensed. Tests may use marked synthetic fixtures, never a real production export.

## Target CLI
`doctor`, `new`, `status`, `request-voice`, `import-voice` exist in starter. Add or extend these without breaking basic usage: `research`, `import-footage`, `index-footage`, `prepare-script`, `align`, `timeline`, `render --preview`, `qc`, `export`, `resume` and optional `batch`. Commands accept explicit job IDs, return meaningful exit statuses, and print compact status summaries. Model-facing research and script steps can be artifact import/validation commands operated by Codex, not new API calls. Keep local operations separately callable and testable.
