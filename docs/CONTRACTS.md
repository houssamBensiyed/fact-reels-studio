# Artifact and workflow contracts

All production data lives under ignored `workspace/jobs/<job_id>/`, outside Git. Every artifact is UTF-8 JSON or text unless specified. Store installed paths relative to the job root. Reject unsafe paths, symlink escapes, unsupported media and oversized downloads. Use atomic writes and a per-job lock before mutating a job in production. Version schema changes and migrate them or fail clearly. This document describes the target contract for phases 01–07 and identifies the implemented phase formats.

## State and invalidation
`state.json`: schema_version, job_id, status, active request_id, input/output hashes, completed step records, blocker, updated_at. Starter states `draft`, `awaiting_voice`, `voice_ready`. Target ordered states: draft -> researched -> footage_ready -> script_ready -> awaiting_voice -> voice_ready -> aligned -> timeline_ready -> preview_ready -> qc_passed -> exported. `blocked` should be a recorded reason on the last stable state (not a false success). `resume` selects next incomplete gate and skips unchanged completed steps. Each step declares dependencies, input digest, output digest, tool/model version (when known), status and error. New script/style invalidates voice and all downstream steps; new audio invalidates alignment and later; new footage invalidates dependent shot/timeline/render/QC; a changed claim invalidates affected script. A versioned voice request and audio bound to that request are retained for audit; stale audio cannot be silently reused. Starter permits manual demo voice requests before research; production orchestration must enforce gates.

Phase 01 writes state schema 2. It reads schema 1 as demo state and upgrades it on the next state mutation. The `steps` map records dependency names and output digests. Changing a dependency's output removes affected completion records while preserving their files for audit. A blocker records `step`, `code`, `message` and `action` alongside the last stable status. Commands serialize mutations with a per-job POSIX file lock. State is published after the referenced artifacts, so interrupted commands can safely reuse matching artifacts on retry. An interrupted empty initialization can be retried with `new`. If existing artifacts have lost their state manifest, restore it from backup.

Demo voice requests retain the starter fingerprint and schema 1. Phase 05 production requests use schema 2 and include the prepared script digest. The request's `output_file` names the first recording. Replacements live at `voice/<request_id>/recordings/<sha256>/voiceover.wav`, with the active relative path, format, duration and checksum in `state.voice`. A production import requires the matching request ID. Alignment owns transcript verification.

## Artifacts (target)

| File | Minimum data |
|---|---|
| `research.json` | Chosen topic, candidate topics, query log, claims with claim-level evidence and source list |
| `footage/candidates.json` | Candidate records and rejections from discovery |
| `footage/manifest.json` | Candidate records, acquired assets, license and permission evidence, source audio dispositions, checksums and technical metadata |
| `footage/shots.json` | shot_id, asset_id, start_ms, end_ms (exclusive), observed actions, frame references, confidence/review status, crop/focal hints; no inferred action presented as observed |
| `script.json` | language, dialect, target duration, beats[] with id, exact text, claim_ids, eligible_shot_ids, role (hook/context/process/payoff) |
| `script.txt`, `voice-style.txt` | Exact spoken Arabic and manual recording style from the committed script |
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

## Phase 04 footage intelligence

`index-footage JOB ASSET_ID` reads the first playable video stream from an installed, rights-cleared asset. Deterministic hard-cut candidates partition the video into half-open intervals. Source time zero is the first presented video frame. The index records its original presentation timestamp (`first_pts`), the stream `time_base`, and each sampled frame's original `pts`. The displayed `timestamp_ms` is the frame's offset from `first_pts` rounded down to milliseconds. The video end is rounded up. Use these source-relative milliseconds for shot labels.

Each sheet samples up to 24 frames at their actual presentation times. A refinement requires both bounds, clamps them to the video and samples a range of at most eight seconds at a higher density. It never adds an automatic cut or action to the base index. The indexer supports sources up to 120 seconds, 12,000 frames and 4,096 pixels per side, within the existing imported clip byte limit. Automatic cuts are provisional. A shot label may use a reviewer-selected segment backed by actual frames. Inspect the sheets or seek manual review for actions that require interpretation.

The per-asset cache lives at `footage/index/<asset_id>/<index_key>/` and contains `index.json` and `contact.jpg`. The key binds source hash, sampling settings, tool versions and the label font. The index verifies the JPEG checksum before reuse. Fixture indexes are stored separately under the workspace fixture cache. A production label must resolve against an eligible asset in the current imported manifest and its per-asset cache.

Shot label manifests use `schema_version: 1`, `provenance: "real"` and a `shots` array. Each label contains the following fields.

| Field | Contents |
|---|---|
| `shot_id`, `asset_id` | A unique shot ID and exact installed asset ID. |
| `start_ms`, `end_ms` | Integer source-relative bounds, inclusive at start and exclusive at end, within the video stream. |
| `observed_action` | A concise description of visible action based on inspected frames. |
| `confidence`, `reviewed` | Confidence from 0 to 1 and a Boolean review flag. Reviewed shots require confidence of at least 0.8. At least one reviewed shot is required to complete the gate. |
| `evidence[]` | One or more references with `index_key` and the exact sampled `timestamp_ms` inside the shot. The importer adds the job-relative contact sheet path and index and sheet hashes. |
| `focal_point`, `crop_hint` | Optional normalized `[x, y]` coordinates measured from the upper left of the displayed frame and an optional text framing note. |

`import-shots` publishes `footage/shots.json` and records a completion bound to the active footage digest. Replacing footage invalidates that completion. `search-shots` verifies current asset bytes and frame references. It defaults to reviewed observations and supports filtering by action substring, asset ID, evidence index and review flag. Pending observations can be included explicitly for refinement.

## Phase 05 script and scene planning

`prepare-script JOB MANIFEST` requires a production job with verified research and reviewed shots. It rechecks the active source and shot evidence and accepts a script input with `schema_version: 1`, `provenance: "real"`, `language: "ar"`, `dialect`, `voice_style`, `target_duration_ms` (25000–45000) and four beats in hook, context, process and payoff order. The [fictional fixture template](../examples/script-planning.fixture.json) shows the input shape. Fixture data is rejected at production import.

| Beat input | Contents |
|---|---|
| `id`, `role`, `estimated_ms` | A unique ID, the beat's role and an integer estimate of at least 1000 ms. Estimates sum to the target. The validator caps estimated pace at five whitespace-separated words per second as a plausibility check. |
| `sentences[]` | Up to eight entries with one printable Arabic sentence in `text`, a `kind` of `factual` or `framing` and `claim_ids[]`. Factual sentences require at least one verified claim ID and framing requires an empty list. The operator checks that each referenced passage supports the exact spoken wording and that framing carries no factual premise. Attribute beliefs and preserve uncertainty in the wording. |
| `candidates[]` | Up to six entries with a current reviewed `shot_id`, a one-line match `rationale` and a `visual_match` score. Use 3 for the action or detail discussed, 2 for directly relevant supporting footage and 1 for generic context. Only scores 2 and 3 contribute coverage. Assess the actual indexed frames and refine the label where needed. |

Candidates are ranked by score, then reviewed-shot confidence and shot ID. Beats with fewer eligible candidates reserve source ranges first, with script order breaking ties. The planner fills each beat from those ranked candidates at source speed, counting each range once per underlying asset checksum and preserving at least one reviewed frame reference per selected range. Add or revise reviewed candidate ranges if allocation leaves any estimated milliseconds uncovered. Inspect each proposed range to confirm it preserves the relevant action.

`script.json` contains the prepared beats with their sentence and claim mapping, ranked candidate and eligible-shot lists, selected `scenes`, and the active research, footage and shot digests. Each scene includes `shot_id`, `asset_id`, `source_start_ms`, `source_end_ms`, `estimated_start_ms`, `estimated_end_ms` and frame evidence. All ranges are half-open. Narration estimates cover the draft from 0 to `target_duration_ms` and are labeled `timing_status: "provisional"` until actual voice alignment. This artifact supplies rough scene intent for the following phase.

The manual request uses the exact `script.txt` and `voice-style.txt` contents. Preparation commits the plan and request together, and `resume` can restore the visible script files from the committed snapshot. Revised research, reviewed shots or prepared script invalidate the dependent voice state. Revised styles go through `prepare-script`. The request fingerprint binds the exact wording, style and prepared plan digest, and old requests and recordings remain available for audit.

## Phase 06 alignment and editing

`align JOB --review MANIFEST` imports word timing reviewed against the active WAV. The schema 1 manifest includes `request_id`, `voice_sha256`, `reviewer`, `notes`, and `words`. Each word contains the actual spoken `text`, `start_ms` inclusive and `end_ms` exclusive. Copy the request ID and WAV hash from the current job state. Keep words in order and attach punctuation to adjacent words. An optional `asr_input_digest` binds the corrections to a saved Groq attempt from the same audio and request. Material script changes require preparing and recording the revised script.

`align JOB --groq` explicitly uploads the active WAV (up to 25 MB) to the Groq transcription endpoint with Arabic word and segment timing requested. Pass the API key through the private `GROQ_API_KEY` environment variable. The request sends the recording and transcription settings. The response, timestamps, matching diagnostics and settings are cached privately by input binding. Groq supplies segment quality metrics and word times. Each word's confidence is null when the provider supplies no word confidence. Missing or low segment metrics, invalid timing and unmatched words block acceptance and preserve evidence for review. Without options, `align JOB` reopens the current accepted result. [Groq speech-to-text API](https://console.groq.com/docs/speech-to-text)

`timeline JOB` requires a committed production script, current reviewed shots, and accepted word timing. It measures whole milliseconds from the WAV, uses the next beat's first word as each beat transition, and covers the leading and trailing pauses with those beats' reviewed shots. The planner allocates non-repeated ranges at source speed from candidates scored 2 or 3. Cuts carry the first video frame's native PTS and time base, range evidence, stream indices, crop, and any source-audio treatment. If coverage or framing fails, revise the relevant reviewed ranges or edit options. Caption groups preserve word order and timing, use up to five words and two lines, and choose center placement or a nearby safe position. A word interval shorter than one output frame can appear in the group without a visible individual highlight.

`timeline JOB --options MANIFEST` saves schema 1 edit options with these optional fields.

| Field | Contents |
|---|---|
| `duration_review` | Review note required for actual narration outside 25–45 seconds. |
| `shots` | Object keyed by reviewed shot ID. Each entry can contain an `action_box` and an `ambience` Boolean. |
| `action_box` | Normalized `[left, top, right, bottom]` bounds in the displayed source before cropping. Enclose the action across the cut. The crop preserves the box and the caption position avoids its vertical band. If absent, check the chosen crop and caption position in the preview. |
| `ambience` | True only for reviewed source audio with `same_license` clearance. The mixer attenuates and fades this bed under the voice. Source audio is otherwise muted. |

`render JOB --preview` emits a 540×960 preview and a hash-bound `preview.json` receipt. `render JOB --final-test --review MANIFEST` requires a schema 1 file with `timeline_sha256`, `preview_sha256`, `reviewer`, `visual_passed: true`, `audio_passed: true`, `visual_notes` and `audio_notes`. Use the hashes printed by the preview command. Review actual action, crop, RTL and highlight timing at representative frames, including cut boundaries, and listen to the audio. A successful final-test render is a 1080×1920 development output with a receipt that binds its hash to the accepted preview review. Both profiles check H.264/yuv420p, frame count at 30 fps, mono AAC, duration and decoded audio peak. Encodes are cached by timeline, tools, font and profile. Replacements to upstream inputs invalidate dependent state.

## Phase 07 production QC and export

`resume JOB` verifies current artifacts, repairs recoverable aliases and reports the next command or manual handoff. At the voice gate it returns the exact persisted script, style and request ID. At the QC gate the operator uses the current preview and final-test receipt. A changed or explicitly rejected current preview approval supersedes earlier downstream QC and export state. An older export bundle stays on disk for audit.

`qc JOB --final-receipt RELATIVE_RECEIPT --review MANIFEST --metadata METADATA` accepts the current final-test approval, verified stream and peak evidence, claim and footage records, and a schema 1 final review. Use `provenance: "real"`, `reviewer`, the exact `timeline_sha256`, `preview_sha256`, `final_sha256`, and `metadata_sha256` from the reviewed artifacts. The `checks` object requires a `passed: true` and nonempty `notes` for each of `facts`, `rights`, `visual`, `audio`, `originality` and `metadata`. Notes should describe checks on the actual final video, matching spoken Arabic, rights and credits, and topic relevance of the proposed title, description and hashtags. The hashes bind the attestations to artifacts. Evidence authenticity and semantic review depend on the reviewing operator.

`export JOB --metadata METADATA` requires QC for the exact metadata file bytes, current cleared assets and no unresolved blockers. Schema 1 metadata includes a nonempty `title` and `description` and up to five distinct `hashtags` beginning with `#`. If used footage requires ShareAlike, include the applicable derivative `license`. Differing ShareAlike license IDs in one export require revising footage selection. The resulting `export/<bundle_hash>/` contains `final.mp4`, `metadata.json`, `credits.json`, `sources.json` and `qc.json`. The export receipt records each checksum. The bundle is staged and renamed before state commits, so a retry can verify and adopt an unchanged completed bundle. A damaged bundle must be restored or moved aside before retry. Export writes locally.

## Gates
- Claims must be traceable to source IDs, especially cultural beliefs and causal claims; reject unsupported or contradicted claims. Prefer official/local sources plus independent corroboration for surprising claims where possible. Distinguish evidence from description and uncertainty.
- Shot/cut/claim IDs resolve; source time bounds and output coverage are valid, no negative, inverted or accidental out-of-range times, no unintended gap or overlap; output duration follows actual voice and explicit tail policy. Asset rights and hashes validated at timeline and export gates.
- Caption groups preserve actual spoken Arabic and token order; all cues bounded by alignment and output duration; no overlapping conflicting groups; no clipping or reversed glyphs. Low-confidence spans require review rather than manufactured timestamps.
- Inputs have explicit provenance. Source or author names, credits and license conditions remain attached to derivatives. Never call unknown or uncleared footage licensed. Tests may use marked synthetic fixtures, never a real production export.

## Target CLI
`doctor`, `new`, `status`, `request-voice`, `import-voice` exist in starter. Add or extend these without breaking basic usage: `research`, `import-footage`, `index-footage`, `prepare-script`, `align`, `timeline`, `render --preview`, `qc`, `export`, `resume` and optional `batch`. Commands accept explicit job IDs, return meaningful exit statuses, and print compact status summaries. Model-facing research and script steps can be artifact import/validation commands operated by Codex, not new API calls. Keep local operations separately callable and testable.
