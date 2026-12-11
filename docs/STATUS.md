# Development status

This file is the source of truth for phase handoff. Update only with observed evidence, not promises.

| Phase | Status | Evidence |
|---|---|---|
| Starter | Supplied | 8/8 offline unit tests passed; separate-process CLI manual voice handoff passed with synthetic WAV; 8 Codex TOML files parsed. Codex CLI unavailable in packaging environment, so native loading/model entitlement remain unverified. No live media production. |
| 00 Bootstrap | Passed | 8/8 offline tests, 8 TOML files parsed, and one native `test_worker` smoke in the active client. Docker daemon access and standalone CLI loading remain unverified. |
| 01 Foundation | Passed | 14/14 focused tests and 22/22 full-suite tests passed. Separate CLI processes completed manual handoff with fixture audio. FFmpeg normalization, missing FFmpeg, concurrent access and restart after interrupted writes were verified. |
| 02 Media vertical slice | Passed | 10/10 focused tests and 32/32 full-suite tests passed. Real local FFmpeg rendered both synthetic profiles. FFprobe, decoded audio and visual Arabic review passed. |
| 03 Facts and sourcing | Passed | 14/14 focused and 46/46 full-suite tests passed. A live Old Faithful claim and footage candidate were verified at source level and recorded. The demo remains at the authorized footage import gate. |
| 04 Footage intelligence | Pending | |
| 05 Script and scene planning | Pending | |
| 06 Alignment and final editing | Pending | |
| 07 Integrated QA / MVP | Pending | |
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

## Handoff template (append/update after each task)
- Phase and status (passed, partial/blocked, pending):
- Commit/branch or diff summary:
- Decisions and deviations:
- Actual agents/models/efforts observed; delegation fallback if any:
- Commands executed and results:
- Real versus mocked/fixture evidence:
- Known bugs, blockers and user action needed:
- Next prompt file:
