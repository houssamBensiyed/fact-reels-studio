# Development status

This file is the source of truth for phase handoff. Update only with observed evidence, not promises.

| Phase | Status | Evidence |
|---|---|---|
| Starter | Supplied | 8/8 offline unit tests passed; separate-process CLI manual voice handoff passed with synthetic WAV; 8 Codex TOML files parsed. Codex CLI unavailable in packaging environment, so native loading/model entitlement remain unverified. No live media production. |
| 00 Bootstrap | Passed | 8/8 offline tests, 8 TOML files parsed, and one native `test_worker` smoke in the active client. Docker daemon access and standalone CLI loading remain unverified. |
| 01 Foundation | Passed | 14/14 focused tests and 22/22 full-suite tests passed. Separate CLI processes completed manual handoff with fixture audio. FFmpeg normalization, missing FFmpeg, concurrent access and restart after interrupted writes were verified. |
| 02 Media vertical slice | Passed | 10/10 focused tests and 32/32 full-suite tests passed. Real local FFmpeg rendered both synthetic profiles. FFprobe, decoded audio and visual Arabic review passed. |
| 03 Facts and sourcing | Passed | 14/14 focused and 46/46 full-suite tests passed. A live Old Faithful claim and footage candidate were verified at source level and recorded. The demo remains at the authorized footage import gate. |
| 04 Footage intelligence | Implemented / live gate blocked | 12/12 focused and 58/58 full-suite tests passed. Base and refined synthetic sheets were inspected. The real-clip smoke requires an authorized local asset. |
| 05 Script and scene planning | Passed offline / live sample pending | 12/12 focused and 70/70 full-suite tests passed. Verified a 35-second Arabic fixture plan and manual handoff. The Old Faithful job still needs authorized, reviewed footage. |
| 06 Alignment and final editing | Implemented / live gate pending | 89/89 full-suite tests passed. Both FFmpeg profiles verified with generated fixtures. Live Arabic recognition and real-reel review remain pending. |
| 07 Integrated QA / MVP | Implemented / live gate blocked | 6/6 focused and 90/90 full-suite tests passed. The offline fixture exercised QC, local export and recovery. The Old Faithful job needs an authorized local clip. |
| 08 Browser voice (optional) | Optional / pending | Manual provider remains default |
| 09 Batch / hardening | Pending | |

## Phase 00 handoff, 2026-12-11

The bootstrap acceptance gate passed on `main`. The worktree started clean. This status update is the only change. Phase 01 can use the host Python environment for its job engine and manual voice tests.

| Check | Observed result |
|---|---|
| `python -m reelstudio doctor` | Exit 0. Python 3.14.10 detected Git, FFmpeg, FFprobe, Codex CLI, and Node. `git --version` reported 2.56.1. |
| `python -m unittest discover -s tests -v` | Exit 0, 8/8 passed. Tests cover job state, idempotent manual voice handoff, stale requests, invalid WAVs, and path safety. Audio fixtures are synthetic silence. |
| `python -m unittest discover -s tests -p test_starter.py -v` | Exit 0, 8/8 passed. This is the starter's only test module. |
| `.codex/**/*.toml` via `tomllib.load` | All 8 files parsed. All seven role names matched their filenames and had descriptions and instructions. The project keys and configured model IDs and efforts match the official references below. |
| Native agent smoke | The active client exposed all seven project roles. Started exactly one named `test_worker` using its role defaults, GPT-6 Luna / high as shown by the tool. It returned the read-only test inventory, which matched the full suite. The close request confirmed it had completed. No sequential fallback was needed in this client. |
| `codex --version` and standalone CLI config probe | CLI 0.166.0. `codex app-server --strict-config --print-startup-config` exited 1 on the user-level `notice.approval_policy` key. Ordinary `codex app-server` exited 1 with a read-only filesystem error before initialization. Standalone project loading and separate CLI account model entitlement remain unverified. If standalone CLI verification is needed, use an authorized local session with writable Codex state and review that user-level key. |
| `docker --version`, `docker compose version`, `docker version`, `docker context ls` | Docker client 29.10.1 and Compose 5.8.1. The only listed context was `default`. The daemon socket at `/var/run/docker.sock` denied access on both the initial and escalated probe. There is no tracked Dockerfile or Compose definition. A live daemon check requires an authorized context with socket access. |
| `ffmpeg -version`, `ffprobe -version`, `ffmpeg -hide_banner -h filter=ass` | FFmpeg and FFprobe n9.1. The build lists libass, FriBidi, and libx264, and the ASS filter exposes complex shaping. Actual Arabic render and audio quality are future media gates. |
| `python -m reelstudio --help` and source/roadmap inspection | The starter exposes `doctor`, `new`, `status`, `request-voice`, and `import-voice`. Multilingual search terms are planned in Phase 03. The bounded batch queue is planned in Phase 09, and multilingual batch operation has no implementation or acceptance test in this checkout. Short action-led cuts are specified in `PRODUCT.md`, with timeline planning in Phase 06. There is no planner or planner test to execute in Phase 00. |

The AGENTS, roadmap, and artifact contracts agree on Phase 00 scope and the Phase 01 handoff. Future media gates require local FFmpeg/FFprobe, Arabic font and shaping checks, actual narration supplied through the manual voice handoff, rights-cleared footage, and visual/audio review. Local speech alignment may require an optional model download. A compatible cloud workspace can run the offline starter suite. Its results alone do not establish access to local media, render review, or an authorized browser session. No real media, paid provider, credentials, or optional browser workflow was exercised.

**Official references** [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents), [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference), [Codex model IDs and availability](https://learn.chatgpt.com/docs/models?surface=cli), [model reasoning efforts](https://developers.openai.com/api/docs/models).

**Next prompt** `prompts/dev/01-foundation.txt`.

## Phase 01 handoff, 2026-12-11

Phase 01 passed on `main` in the working tree. The existing Phase 00 status entry was preserved. The implementation spans `reelstudio/jobs.py`, `reelstudio/voice.py` and `reelstudio/__main__.py`. Acceptance tests are in `tests/test_foundation.py`, and usage and state contracts are in `README.md` and `docs/CONTRACTS.md`.

State schema 2 uses a per-job POSIX lock and atomic publication of state after artifacts. It reads schema 1 jobs as demo jobs and upgrades them on mutation. Demo remains the default for starter CLI compatibility. Production mode starts at research and requires the prepared script and explicit active request ID at the voice gate. Replacing a recording preserves the previous copy and invalidates alignment and its dependents. State records the active path and hash.

| Command | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_foundation.py -v` | 14/14 passed. Coverage includes separate-process `new → request-voice → resume → import-voice → voice_ready`, repeated requests and imports, script/style and recording invalidation, stale IDs, production gating, starter CRLF compatibility, invalid/truncated audio, invalid transitions, corruption, symlink rejection, concurrent imports and requests, and recovery after injected publication failure and abrupt subprocess exit. |
| `python -m unittest discover -s tests -v` | 22/22 passed with no skips. The host FFmpeg normalized a generated MP3 tone. The test inspected PCM channels, sample rate, sample width, duration and sample peak. A mocked missing FFmpeg executable verified the persisted blocker and PCM WAV recovery. |
| `python -m reelstudio doctor` and `python -m reelstudio --help` | Both exited 0. Host Python 3.14.10 located FFmpeg and FFprobe. The CLI listed `resume` and all starter commands. |
| `git diff --check` | Exit 0. |
| `git ls-files --cached --others --exclude-standard` and `git check-ignore workspace/jobs/demo/state.json workspace/jobs/demo/voice/voiceover.wav .env .browser-profile/test synthetic.mp3` | No media or credentials in the tracked or eligible new file list. All five ignore probes matched. |

Native delegation used two repository roles with their configured defaults. The `test_worker` role (GPT-6 Luna / high) wrote the initial acceptance tests and compiled the module. The `reviewer` role (GPT-6.2 Sol / high) ran a read-only review and passed 19 tests on an earlier snapshot. It reproduced CRLF fingerprint drift and missing prepared-script binding. Both were fixed and verified in the final suite. Model and effort labels are the role configuration values. The runtime did not separately report execution metadata. The main session owned the implementation, integration tests and final verification. No delegation fallback was needed.

All recordings were generated fixtures. Production prerequisite records used by tests were synthetic. Live production sourcing, real narration, transcript verification and rendering remain future gates. Locking was tested on the local POSIX filesystem. The real FFmpeg integration test covered MP3 input. No blocker remains for Phase 01.

**Next prompt** `prompts/dev/02-media-slice.txt`.

## Phase 02 handoff, 2026-12-11

Phase 02 passed on `main` in the working tree, on top of the existing Phase 00 and Phase 01 changes. New files are `reelstudio/media.py`, `reelstudio/captions.py`, `examples/media_fixture.py` and `tests/test_media_slice.py`. This phase also updated `reelstudio/__main__.py`, `.gitignore`, `README.md`, `docs/CONTRACTS.md` and this handoff.

The `render-media` command trims one local clip to the PCM WAV, center-crops to square-pixel 9:16 and maps narration as the only audio track. The preview and final-test profiles keep separate output paths. Both are marked as development renders. A verified output manifest supports repeat use by input, profile and tool version. The cue format uses half-open millisecond intervals, rounded up to ASS centiseconds, and rejects any cue or emphasis with no rendered frame.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_media_slice.py -v` | 10/10 passed. Tests cover the crop and trim, two profiles, stream mapping, audio identity, out-of-bounds inputs, missing media tools, no-frame cues, timing, emphasis, cache reuse and preserving existing outputs. |
| `python -m unittest discover -s tests -v` | 32/32 passed, no skips. |
| `python -m reelstudio doctor` | FFmpeg and FFprobe n9.1, libx264 and AAC encoders, libass API `0x1705000`, FriBidi 1.0.16 and HarfBuzz-ng 15.2.0 complex shaping. Fontconfig selected Noto Sans Arabic Bold. Its embedded font metadata identifies the SIL Open Font License 1.1. |
| `python examples/media_fixture.py "$demo_dir"` followed by the two README `python -m reelstudio render-media` commands | Both rendered using real FFmpeg. `python -m reelstudio probe-media "$demo_dir/preview.mp4"` and `python -m reelstudio probe-media "$demo_dir/final-test.mp4"` reported 540×960 and 1080×1920 respectively, both H.264/yuv420p at 30 fps with 1:1 sample aspect ratio, AAC mono at 48 kHz, 60 video frames, and 2.000 seconds for each stream and container. |
| Decoded frames and audio from both rendered MP4s | Visually inspected frames at 0.10, 0.33, 0.63, 0.95, 1.16 and 1.43 seconds across the two profiles. The centered captions were legible and the Arabic letter joins, comma, question mark and mixed numeral held their positions while the active phrase changed color. The pre-cue and gap frames were clear, and the centered crop preserved the fixture square. Decoding one second of each audio output to 8 kHz PCM yielded a peak of 5009/32768 and clear 660 Hz narration tone with negligible 220 Hz source correlation. |
| `git diff --check`, `git ls-files --cached --others --exclude-standard`, and `git check-ignore demo.MP4 demo.MP4.render.json .demo.MP4.render.lock/.lock demo.mp4 demo.mp4.render.json .demo.mp4.render.lock/.lock` | Diff check passed. No generated assets were eligible for Git. All six output and manifest probes matched. |

Native delegation used the `media` role (configured GPT-6.2 Sol / medium) for the engine and the `reviewer` role (configured GPT-6.2 Sol / high) for independent review. The media agent verified additional synthetic inputs with 4:3 sample aspect ratio, 90° rotation metadata and a WebM container, plus successful recovery after interrupted manifest publication. Review found invisible subframe cues, bidi reordering during emphasis, output replacement during an encode, tiny-source distortion and incomplete uppercase ignore patterns. These were fixed and independently checked. The reviewer passed the final 10-test focused suite and compared 10 additional caption pairs rendered with FFmpeg. The runtime did not separately report model execution metadata. No delegation fallback was needed.

All media was generated in temporary directories. The audio was a fixture tone, and captions used supplied timings. Actual speech alignment, rights-verified production footage and production output remain future gates. The visual gate passed for the inspected Arabic fixtures. No blocker remains for Phase 02.

**Next prompt** `prompts/dev/03-facts-sourcing.txt`.

## Phase 03 handoff, 2026-12-11

Phase 03 passed on `main` in the working tree. The phase added `reelstudio/sourcing.py` and `tests/test_sourcing.py`. It updated `reelstudio/__main__.py`, `reelstudio/jobs.py`, `reelstudio/voice.py`, `.gitignore`, `README.md`, `docs/CONTRACTS.md` and this handoff.

The CLI validates and imports reviewed research and local footage, and records discovery independently of acquisition. It enforces production limits on manifest entries, checks claim links and review status, requires clip-specific rights evidence and explicit audio treatment, and validates the local hash before probing a staged video. The CLI works offline. Operators supply source judgments and the complete query log. Manifest snapshots keep the previous accepted data available after an interrupted replacement. The acquisition providers use authorized local files and require no credentials or service.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_sourcing.py -v` | 14/14 passed. Covers valid research and media fixtures, missing or contradicted evidence, invalid IDs, query and clip limits, unknown or unsuitable rights, private permission evidence, recorded rejection, checksums, audio and path constraints, fixture exclusion and interrupted publication. |
| `python -m unittest discover -s tests -v` | 46/46 passed with no skips. One sourcing test exercised real FFprobe on an FFmpeg-generated fixture. The acceptance evidence for production footage was evaluated separately from synthetic and mocked tests. Media rendering code stayed outside this phase. |
| `python -m reelstudio --help` | Exit 0. The CLI listed `research`, `discover-footage`, `import-footage`, `validate-research` and `validate-footage`. |
| `python -m reelstudio new phase03-old-faithful --production` | Created an ignored local job in the `draft` state. |
| `python -m reelstudio validate-research workspace/jobs/phase03-old-faithful/inputs/research.json --config config/production.example.json` and `python -m reelstudio research phase03-old-faithful workspace/jobs/phase03-old-faithful/inputs/research.json --config config/production.example.json` | Both exited 0. One claim, seven logged queries across English, Arabic and Spanish, and three source records. The import advanced the job to `researched`. |
| `python -m reelstudio validate-footage workspace/jobs/phase03-old-faithful/inputs/candidates.json --config config/production.example.json` and `python -m reelstudio discover-footage phase03-old-faithful workspace/jobs/phase03-old-faithful/inputs/candidates.json --config config/production.example.json` | Both exited 0. Two candidate records, one rejected with a reason and zero acquired assets. |
| `python -m reelstudio resume phase03-old-faithful` | Exit 0. The accepted research digest matched, and the next gate was `footage`. |
| `git diff --check`, `git ls-files --cached --others --exclude-standard` and `git check-ignore workspace/jobs/phase03-old-faithful/research.json workspace/jobs/phase03-old-faithful/footage/candidates.json sample.MP4 sample.M4V sample.MOV sample.MKV sample.WEBM` | Diff check passed. The file inventory showed no media or private job artifacts eligible for Git. All seven ignore probes matched. |

The live claim is that longer Old Faithful eruptions generally precede longer waits. It describes an observed tendency, with variable timing for individual eruptions. Yellowstone National Park documents the relationship used in forecasts. The 2026 observatory article gives examples with margins of error, and Azzalini and Bowman's original analysis independently describes the pattern in historical measurements. The local manifest records exact URLs, known dates, source-specific paraphrases and the access date of 2026-12-11. [National Park Service](https://www.nps.gov/yell/planyourvisit/exploreoldfaithful.htm) · [USGS Yellowstone Volcano Observatory](https://www.usgs.gov/observatories/yvo/news/beyond-bathroom-top-visitor-questions-yellowstones-thermal-areas) · [Azzalini and Bowman](https://tommasorigon.github.io/StatI/approfondimenti/Azzalini1990.pdf#page=5)

The live candidate is `Old Faithful.webm` by Dschwen. The Commons page identifies it as the uploader's own work and lists CC BY-SA 3.0 Unported. Commercial adaptation is permitted subject to attribution, disclosure of edits and ShareAlike. The page reports a Vorbis stream. The candidate record specifies discarding source audio because it was unreviewed. The pinned page revision was inaccessible through supported web tools, and the canonical file page was accessible. The alternate vertical clip was rejected because the listing could not be opened to verify the license and attribution. [Commons file page](https://commons.wikimedia.org/wiki/File:Old_Faithful.webm) · [Creative Commons deed](https://creativecommons.org/licenses/by-sa/3.0/)

The live job remains under `workspace/jobs/phase03-old-faithful/`. Live acquisition was permission-gated and was not performed. The asset hash, actual stream metadata, frame content and ShareAlike delivery compatibility remain unverified for that candidate. The next live step requires an authorized local clip and review of applicable conditions. Phase 03 acceptance requires live candidate evidence when available, with acquisition conditional on permission.

Native delegation used the repository `research` role (configured GPT-6.2 Sol / medium) to check the live evidence and the `reviewer` role (configured GPT-6.2 Sol / high) for read-only review. The research agent reported seven exact queries and one viable candidate. The reviewer ran the 32-test predecessor suite, reproduced a conflicting rejection override, generic license evidence, a publication interruption and an unrelated blocker being cleared. The main session fixed and retested those cases, owned implementation and tests, and checked the live CLI handoff. The runtime did not separately report model execution metadata. No delegation fallback was needed.

**Next prompt** `prompts/dev/04-footage-intelligence.txt`.

## Phase 04 handoff, 2026-12-11

Phase 04 implementation and fixture verification are complete on `main` in the working tree. The phase added `reelstudio/footage_index.py`, `reelstudio/shots.py` and `tests/test_footage_intelligence.py`. It updated `reelstudio/__main__.py`, `reelstudio/sourcing.py`, `README.md`, `docs/CONTRACTS.md` and this handoff.

The indexer partitions a video at detected hard cuts and creates bounded, timestamped JPEG contact sheets. Refinement selects at most 24 actual frame onsets within a clamped range up to eight seconds. Source-relative integer times retain a mapping to native presentation timestamps. Source bytes, sampling settings, FFmpeg and FFprobe version fingerprints and the font hash key the cache. Reviewed observations are imported separately and bind exact asset IDs to hashed index and sheet evidence. Search filters by action, asset, evidence index and review status. Production rejects declared fixtures at the manifest, asset and shot levels. Provenance of unmarked video depends on the reviewed sourcing records.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_footage_intelligence.py -v` | 12/12 passed. Coverage includes exact cuts, a positive native timestamp offset, both sides of range clamping, source and setting cache invalidation, corrupt sheet recovery, invalid labels and fixtures, reviewed action and evidence filtering, interrupted publication and footage replacement. |
| `python -m unittest discover -s tests -v` | 58/58 passed with no skips. Phase 04 tests ran real FFmpeg and FFprobe on synthetic media and simulated cleared production inputs only in isolated tests. |
| `ffmpeg -version`, `ffprobe -version` and `python -m reelstudio --help` | Exit 0. Both media tools reported n9.1. CLI help listed `index-footage`, `index-fixture`, `import-shots` and `search-shots`. |
| `python -m reelstudio --workspace "$proof_dir" index-fixture "$proof_dir/synthetic-cuts.mp4"` and the same command with `--start-ms 750 --end-ms 1750` | Both exited 0. The three-second fixture cut from black to white at 1,000 ms and returned to black at 2,000 ms. Visual inspection confirmed readable labels on the base sheet at 0, 500, 1,500 and 2,500 ms, and on the refined sheet at 800–1,700 ms in 100 ms steps. The refined image showed the first white frame at exactly 1,000 ms. |
| `ffprobe -v error -show_entries stream=codec_type,width,height -of compact "$proof_dir/synthetic-cuts.mp4"` | Exit 0. One 192×108 video stream. The fixture is silent and the outputs are JPEGs. |
| `python -m reelstudio resume phase03-old-faithful` | Exit 0. The recorded claim remains accepted. The next gate is `footage`, and the job has candidate metadata without an imported asset. |
| `git diff --check`, `git ls-files --cached --others --exclude-standard` and `git check-ignore workspace/jobs/phase03-old-faithful/footage/shots.json workspace/jobs/phase03-old-faithful/footage/index/asset/example/contact.jpg workspace/.cache/footage-fixtures/example/index.json` | Diff check passed. No generated assets or private job files were eligible for Git. All three ignore probes matched. |

Native delegation used the repository `media` role (configured GPT-6.2 Sol / medium) for implementation and the `reviewer` role (configured GPT-6.2 Sol / high) for independent read-only review. The media agent exercised synthetic offset MP4 and portrait variable-frame-rate WebM and visually inspected their sheets. The reviewer independently confirmed source timing on variable-rate, shifted and single-frame fixtures. Review reproduced mixed provenance and a missing-sheet bypass on resume, then verified both fixes and recovery by reindexing. The main session owned label validation, CLI and sourcing integration, regression tests and final visual review. Runtime execution metadata was unavailable separately from the role configuration. No sequential fallback was used.

The live labeling smoke remains blocked because no authorized local rights-cleared clip is available in the job. To clear it, supply and import an authorized Old Faithful clip or another reviewed asset, index it, inspect the displayed frames and import at least one reviewed real shot. The hard-cut detector proposes boundaries for review. Refinement remains limited to sources of at most 120 seconds and 12,000 frames, with a supported local label font and FFmpeg `drawtext`. No live label, production output or phase 05 work was performed.

**Next prompt after the live gate** `prompts/dev/05-script-planning.txt`.

## Phase 05 handoff, 2026-12-11

Phase 05 passed its development gates on `main` in the working tree. Phase 04's mandatory offline checks passed again. Its separate live footage check carries forward to integrated QA under the roadmap. Phase 05 added `reelstudio/script_planning.py`, `tests/test_script_planning.py` and `examples/script-planning.fixture.json`. It updated `reelstudio/__main__.py`, `reelstudio/jobs.py`, `reelstudio/voice.py`, `tests/test_foundation.py`, `prompts/production/produce-reel.txt`, `README.md`, `docs/CONTRACTS.md` and this handoff.

`prepare-script` validates sentence-to-claim links and reviewed shot candidates, allocates provisional coverage, and publishes the script and manual request together. The bounded allocation ranks footage by visual match and reviewed confidence, then reserves source ranges for beats with fewer eligible candidates. The operator still checks each sentence against its cited evidence and inspects selected ranges for the relevant action. The request fingerprint binds the exact script, style and prepared plan, including current research, footage and shot digests. A change invalidates dependent voice state. Prior recordings remain on disk.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_footage_intelligence.py -v` | 12/12 passed. Real FFmpeg and FFprobe exercised synthetic assets for the Phase 04 offline predecessor gate. |
| `python -m unittest discover -s tests -p test_script_planning.py -v` | 12/12 passed. Covers schema and claim links, sentence structure, missing, pending and irrelevant shots, insufficient coverage, overlapping source ranges, constrained-beat allocation, draft timing, stale script/style/evidence requests, import, idempotency, blocker preservation and interrupted publication. |
| `python -m unittest discover -s tests -p test_foundation.py -v` | The reviewer independently observed 14/14 pass. |
| `python -m unittest discover -s tests -v` | Final run passed 70/70, with no skips. |
| `python -m json.tool examples/script-planning.fixture.json`, `python -m reelstudio --help`, and `python -m reelstudio prepare-script --help` | Exited 0. The CLI lists and accepts the new command. |
| `python -m reelstudio resume phase03-old-faithful` | Exit 0. The verified research remains accepted and the next gate is `footage`. The job has candidate metadata and requires an authorized local clip before indexing, shot review and live script planning. |
| `git diff --check`, `git ls-files --others --exclude-standard`, and `git check-ignore workspace/jobs/example/script.json workspace/jobs/example/script.txt workspace/jobs/example/voice-style.txt workspace/jobs/example/.script-planning/example.json workspace/jobs/example/voice/example/request.json` | Diff check passed. The only new eligible files were source code, tests and the labeled JSON fixture. All five job-artifact probes matched. |

Native delegation used the project `editor` role (configured GPT-6.1 Terra / medium) for the original Arabic fixture and production instructions, and `reviewer` (configured GPT-6.2 Sol / high) for read-only review. Review found a size mismatch at the voice gate, a corrupt schema error, candidate allocation that could consume a later beat's only shot, and unrelated blocker clearing. These were fixed and covered by the focused suite. The main session owned implementation, integration and final verification. Separate runtime execution metadata was unavailable. No delegation fallback was needed.

The 35-second sample is explicitly fictional. The tests simulated reviewed observations and exercised the manual request and import with synthetic WAV data. No Google AI Studio generation or real production footage inspection was performed. The live sample remains pending until an authorized clip can be imported and visually reviewed. Phase 06 will use actual voice timing when a recording is available.

**Next prompt** `prompts/dev/06-alignment-editing.txt`.

## Phase 06 handoff, 2026-12-11

Phase 06 was implemented on `main` in the working tree. The 70-test predecessor suite passed before implementation. As directed during this phase, local AI inference was removed from the design. A temporary installation and model download were cleaned up, and no local model inference ran. Reviewed timing imports work offline. Automatic recognition is opt-in through Groq with a user-supplied key. No Groq request was sent.

The implementation added `reelstudio/alignment.py`, `reelstudio/timeline.py`, `reelstudio/editing.py` and `reelstudio/edit_render.py`, plus `tests/test_alignment.py` and `tests/test_editing.py`. It updated the CLI, ASS caption engine, README, product specification and artifact contracts. The job binds word timing to the request and recording, stores raw transcription and diagnostics, and invalidates the timeline and previews when alignment changes. The timeline fills actual narration time using eligible reviewed shot ranges, preserves source clocks and action framing, and supports explicitly licensed ambience. Final-test encodes require a hash-bound preview review and produce a development output. Preview and final-test caches reuse verified media.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -p test_alignment.py -v` | 14/14 passed. Known Arabic tokens, spelling and punctuation, missing words, material mismatches, invalid/overlapping bounds, segment-quality flags, stale recording binding, recoverable state publication and cached evidence. Groq request, authentication and limit handling used mocks. |
| `python -m unittest discover -s tests -p test_editing.py -v` | 5/5 passed. Arabic order and active-word intervals, two lines, safe positioning, crop protection, gap/overlap rejection, native offset cuts, ambience routing, and a CLI run through both profiles with a final review receipt, stale review rejection and cache hits. Synthetic rights records and media were confined to isolated tests. |
| `python -m unittest discover -s tests -v` | Final run passed 89/89 in 42.583 seconds, with no skips. |
| `python -m unittest discover -s tests -p test_media_slice.py -v` | The media agent observed 10/10 pass for the preceding single-clip render interface. |
| `python -m reelstudio doctor` | FFmpeg and FFprobe n9.1, libx264 and AAC, libass complex shaping with HarfBuzz and FriBidi, and Noto Sans Arabic Bold. |
| `PYTHONPATH=. python /tmp/phase06-edit.FHALsg/check-final.py /tmp/phase06-edit.FHALsg` and FFprobe and decoded media checks | The media agent rendered both synthetic profiles and observed a final cache hit. The final MP4 had 1080×1920 H.264/yuv420p, SAR 1:1, 62 frames at 30 fps and mono 48 kHz AAC. Video was 2.067 s and audio was 2.034 s. Decoded peak was −18.8 dBFS. Frame review showed shaped two-line Arabic, stable punctuation and numeral order, changing emphasis and shifted caption positions across the red-to-blue cut. Decoded 660 Hz fixture narration stayed present on both cuts. The 220 Hz fixture ambience appeared only on the cut enabled for the mix. |
| `python -m reelstudio align --help`, `python -m reelstudio timeline --help`, `python -m reelstudio render --help` and `python -m reelstudio resume phase03-old-faithful` | Exit 0. The live job is still at the authorized footage gate. The session had no Groq key or active live narration. |
| `git diff --check` and `git check-ignore workspace/jobs/demo/alignment.json workspace/jobs/demo/renders/synthetic/final-test.mp4 workspace/jobs/demo/preview.json` | Diff check passed and all three job artifact probes matched. |

Native delegation used the repository `backend` role (configured GPT-6.2 Sol / medium) for Arabic matching, provider implementation and tests, and the `media` role (configured GPT-6.2 Sol / medium) for FFmpeg, captions and synthetic media checks. The main session implemented timeline selection, state and CLI integration, preview approvals, acceptance tests, documentation and final verification. Model and effort are configured role values. Runtime execution metadata was unavailable separately. No sequential fallback was needed.

Live acceptance is pending. The render tests used generated footage and tones, and they establish neither spoken Arabic recognition quality nor real-footage visual or listening approval. The next real job needs an authorized clip and a matching Arabic WAV. Align it with reviewed word timings or explicitly enable Groq with the key in the process environment. The planner may reject short or insufficient reviewed ranges and caption/action collisions that require a revised shot or crop. Voice and ambience use fixed gain, with automatic encoded peak and duration checks. Actual intelligibility and action coverage require preview review.

**Next prompt** `prompts/dev/07-integrated-qa.txt`.

## Phase 07 handoff, 2026-12-12

Phase 07 implementation and offline QA passed on `main` in the working tree. The real-reel acceptance gate remains blocked. The phase added `reelstudio/delivery.py` and updated `reelstudio/__main__.py`, `reelstudio/alignment.py`, `reelstudio/editing.py`, `reelstudio/script_planning.py`, `reelstudio/sourcing.py`, `reelstudio/voice.py`, `tests/test_editing.py`, `README.md`, `docs/CONTRACTS.md` and this status.

Resume checks current artifacts and gives explicit handoffs. QC binds the preview, final encode and exact metadata file to a recorded review of facts, rights, video, audio, originality and metadata. It checks used-asset hashes and grants, speech alignment, final stream properties and the decoded peak recorded by the renderer. Export stages a checksum-addressed local directory with the reel, metadata, credits, claim sources and QC. A retry verifies and adopts a completed bundle left behind by an interrupted state commit. Revised or rejected current approval requires renewed QC. Previous bundles remain available on disk for audit. Export has no platform publication step.

| Command or check | Observed result |
|---|---|
| `python -m unittest discover -s tests -v` | Before changes, 89/89 passed in 56.313 seconds. After changes, 90/90 passed in 53.381 seconds, with no skips. |
| `python -m unittest discover -s tests -p test_editing.py -v` | 6/6 passed in 21.654 seconds. The generated fixture used the CLI from discovery through voice handoff, alignment, both renders, QC and local export. Negative gates covered stale requests and reviews, declared fixtures, failed approvals, receipt traversal, changed metadata, ShareAlike terms and damaged bundles. An injected state-commit failure verified adoption of the previously staged bundle. |
| `python -m reelstudio doctor`, `python -m reelstudio qc --help` and `python -m reelstudio export --help` | Exit 0. FFmpeg and FFprobe n9.1, libx264, AAC, libass complex shaping and Noto Sans Arabic Bold were available. |
| Retained temporary fixture from `test_integrated_cli_renders_and_exports_only_through_checked_gates`, inspected with FFprobe, FFmpeg frame extraction and PCM decoding | 540×960 preview and 1080×1920 final, both H.264/yuv420p at 30 fps with 97 frames and mono 48 kHz AAC. Video duration was 3.233333 seconds and audio duration 3.230000 seconds. Visual inspection of frames 0, 8, 12, 31, 54 and 79 showed joined Arabic, correct reading order, safe positions and changing word highlights. Decoded tones measured 659.8 Hz with a −19.65 dBFS sample peak on both profiles. The fixture contains artificial timing, simulated grants and a generated tone. Speech intelligibility and actual-footage review remain live gates. |
| `python -m reelstudio resume phase03-old-faithful` | Exit 0. The job remains `researched` with a persisted `authorized_asset_required` blocker at `footage`. Verified research and candidate metadata were reused. No voice request exists because shot review and script preparation require the footage. |
| `git diff --check` and `git check-ignore workspace/jobs/phase03-old-faithful/state.json workspace/jobs/fixture/export/example/final.mp4 workspace/jobs/fixture/export/example/metadata.json` | Diff check passed and all three job artifact paths are ignored. |

Native delegation used one read-only repository `reviewer` role with its configured GPT-6.2 Sol / high settings. The runtime exposed the role and did not separately report execution metadata. Review reproduced blocker loss on sourcing retries and after failed QC, obsolete approvals surviving rejected preview review, export metadata changing after review, and acceptance of declared fixture timing. It also found insufficient receipt field validation. The main session fixed each case and the reviewer rechecked the fixes, including the QC failure that had followed a later export blocker. The reviewer ran the final 6-test focused suite and observed 6/6 pass. No delegation fallback was needed.

The saved Commons candidate is listed at 134 seconds, exceeding the 120-second indexing limit. Supply an authorized excerpt within that limit or another rights-cleared Old Faithful clip, with its provenance and any ShareAlike terms accepted. The real recording, semantic and visual review, and finished production reel remain unverified. Human attestations determine the authenticity of media and evidence. Hashes detect changes to reviewed artifacts and cannot independently determine whether an operator's description is truthful.

**Next prompt** `prompts/production/produce-reel.txt` for the live Phase 07 run once footage is available. After the exact manual voice handoff and WAV import, use `prompts/production/resume-reel.txt`. Phase 08 is optional. Phase 07 needs its real-reel gate before proceeding to `prompts/dev/09-batch-hardening.txt`.

## Handoff template (append/update after each task)
- Phase and status (passed, partial/blocked, pending):
- Commit/branch or diff summary:
- Decisions and deviations:
- Actual agents/models/efforts observed; delegation fallback if any:
- Commands executed and results:
- Real versus mocked/fixture evidence:
- Known bugs, blockers and user action needed:
- Next prompt file:
