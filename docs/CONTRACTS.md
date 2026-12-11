# Artifact and workflow contracts

All production data lives under ignored `workspace/jobs/<job_id>/`, outside Git. Every artifact is UTF-8 JSON or text unless specified. Store installed paths relative to the job root. Reject unsafe paths, symlink escapes, unsupported media and oversized downloads. Use atomic writes and a per-job lock before mutating a job in production. Version schema changes and migrate them or fail clearly. This document describes the target contract for phases 01–07 and identifies the implemented phase formats.

## State and invalidation
`state.json`: schema_version, job_id, status, active request_id, input/output hashes, completed step records, blocker, updated_at. Starter states `draft`, `awaiting_voice`, `voice_ready`. Target ordered states: draft -> researched -> footage_ready -> script_ready -> awaiting_voice -> voice_ready -> aligned -> timeline_ready -> preview_ready -> qc_passed -> exported. `blocked` should be a recorded reason on the last stable state (not a false success). `resume` selects next incomplete gate and skips unchanged completed steps. Each step declares dependencies, input digest, output digest, tool/model version (when known), status and error. New script/style invalidates voice and all downstream steps; new audio invalidates alignment and later; new footage invalidates dependent shot/timeline/render/QC; a changed claim invalidates affected script. A versioned voice request and audio bound to that request are retained for audit; stale audio cannot be silently reused. Starter permits manual demo voice requests before research; production orchestration must enforce gates.

Phase 01 writes state schema 2. It reads schema 1 as demo state and upgrades it on the next state mutation. The `steps` map records dependency names and output digests. Changing a dependency's output removes affected completion records while preserving their files for audit. A blocker records `step`, `code`, `message` and `action` alongside the last stable status. Commands serialize mutations with a per-job POSIX file lock. State is published after the referenced artifacts, so interrupted commands can safely reuse matching artifacts on retry. An interrupted empty initialization can be retried with `new`. If existing artifacts have lost their state manifest, restore it from backup.

Voice requests use schema 1 and retain starter request fingerprints. The request's `output_file` names the first recording. Replacements live at `voice/<request_id>/recordings/<sha256>/voiceover.wav`, with the active relative path, format, duration and checksum in `state.voice`. The production voice gate requires completed research, footage review and script steps. It matches supplied voice text against the newline-joined beat texts from the checksummed prepared `script.json`. The script gate will own claim and shot eligibility validation. A production import requires the matching request ID, and transcript verification is deferred to alignment.

## Artifacts (target)

| File | Minimum data |
|---|---|
| `research.json` | Chosen topic, candidate topics, query log, claims with claim-level evidence and source list |
| `footage/candidates.json` | Candidate records and rejections from discovery |
| `footage/manifest.json` | Candidate records, acquired assets, license and permission evidence, source audio dispositions, checksums and technical metadata |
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

## Phase 03 sourcing manifests

All sourcing inputs use `schema_version: 1` and `provenance: "real"` or `"fixture"`. Fixtures are eligible for standalone validation. Production imports require reviewed real evidence. IDs use 1–64 ASCII letters, digits, underscores or hyphens and start with a letter or digit. Dates use `YYYY-MM-DD`. Input JSON is limited to 2 MiB.

| Research field | Required contents |
|---|---|
| `topic_id`, `topics[]` | The selected ID and topic records with `id`, `title`, `native_name` and a `rejection_reason` for every unselected topic. |
| `queries[]` | `topic_id`, `language` tag and `text` for each query, including footage searches. The selected topic needs at least two languages and a query containing its native name. |
| `sources[]` | `id`, exact public `url`, `title`, `publisher`, `kind` (`primary`, `authoritative` or `corroboration`), `retrieved_at` and `date` when the full publication date is known. |
| `claims[]` | `id`, `text`, `status: "verified"`, `uncertainty` and `evidence[]`. Each link gives `source_id`, `relation: "supports"` and a concise supporting `passage` paraphrase. At least one source per claim is primary or authoritative. Include independent corroboration where available and resolve or omit contradicted or unsupported assertions before import. |

The production configuration bounds the number of topics, search queries and candidate clips. The built-in ceilings are 3, 12 and 10 respectively. Keep searches within the configured budget and record the complete query log. The validator bounds the supplied log, and the clip limit applies to combined discovery and import records. The CLI uses local data only. Codex or the submitting operator reviews the content of sources and grants, checks topical relevance and supplies records manually when appropriate.

| Footage field | Required contents |
|---|---|
| `candidates[]` | `id`, `title`, `provider`, `source_url`, `retrieved_at`, and `status` of `candidate` or `rejected`. A rejection requires `rejection_reason`. A private provider can use `source_record` instead of a public link. |
| `assets[]` | Acquired asset `id`, unique eligible `candidate_id`, `author`, usable `attribution`, `acquisition`, `local_file`, lowercase hex `sha256`, `rights`, and `audio`. An acquisition manifest includes the referenced candidates. |
| `rights` | `status: "cleared"`, `conflicting_evidence: false`, and explicit true values for `commercial`, `derivatives` and `publication`. Include `license`, `verified_at` and an `evidence` summary that identifies the material and terms. |
| Public license | `CC0-1.0`, `CC-BY-3.0`, `CC-BY-4.0`, `CC-BY-SA-3.0` or `CC-BY-SA-4.0`. Use the canonical Creative Commons `license_url` and a clip-specific `evidence_url` on the same source page. ShareAlike requires `accept_share_alike: true` and distribution of adaptations under applicable ShareAlike terms. Credit and identify edits as required. |
| Private permission | `license: "permission"` and a private `permission_record` identifying the written grant. Retain the underlying evidence privately. |
| `audio` | `policy` of `absent` (confirmed by FFprobe), `discard` (exclude all source audio in editing) or `same_license` (the video grant covers the audio, with specific `evidence` and `conflicting_evidence: false`). |

Provider | Acquisition value
---|---
`wikimedia_commons` or `open_collection` | `manual_authorized`
`creator_permission` | `creator_delivery`
`user_supplied` | `user_supplied`

Discovery accepts candidate metadata alone. A rejected source may be reconsidered through `discover-footage` with `resolution.evidence` and `resolution.reviewed_at`. A later rejection blocks use of the affected acquired footage until the candidate is reviewed again or the asset is replaced. Supply only an authorized local copy for acquisition. Supported video files are MP4, M4V, MOV, MKV and WebM up to 512 MiB per clip. Paths in an input manifest are relative to its directory. The importer checks the staged bytes against the expected hash, uses a bounded local FFprobe process and installs content-addressed files with technical metadata. Validate an installed manifest with `validate-footage MANIFEST --job-root JOB_DIRECTORY`.

Private, immutable manifest snapshots bind the research and footage step digests to their installed versions. The job lock covers publication, and `resume` can restore an interrupted write to the visible manifest. Discovery alone leaves the footage step incomplete. Shot review owns the later `footage_ready` gate.

## Gates
- Claims must be traceable to source IDs, especially cultural beliefs and causal claims; reject unsupported or contradicted claims. Prefer official/local sources plus independent corroboration for surprising claims where possible. Distinguish evidence from description and uncertainty.
- Shot/cut/claim IDs resolve; source time bounds and output coverage are valid, no negative, inverted or accidental out-of-range times, no unintended gap or overlap; output duration follows actual voice and explicit tail policy. Asset rights and hashes validated at timeline and export gates.
- Caption groups preserve actual spoken Arabic and token order; all cues bounded by alignment and output duration; no overlapping conflicting groups; no clipping or reversed glyphs. Low-confidence spans require review rather than manufactured timestamps.
- Inputs have explicit provenance. Source or author names, credits and license conditions remain attached to derivatives. Never call unknown or uncleared footage licensed. Tests may use marked synthetic fixtures, never a real production export.

## Target CLI
`doctor`, `new`, `status`, `request-voice`, `import-voice` exist in starter. Add or extend these without breaking basic usage: `research`, `import-footage`, `index-footage`, `prepare-script`, `align`, `timeline`, `render --preview`, `qc`, `export`, `resume` and optional `batch`. Commands accept explicit job IDs, return meaningful exit statuses, and print compact status summaries. Model-facing research and script steps can be artifact import/validation commands operated by Codex, not new API calls. Keep local operations separately callable and testable.
