# Fact Reels Studio

A Codex-driven, footage-first factory for Arabic faceless fact reels. This is a **development starter**, not a finished video generator. It includes working local job persistence and a manual WAV voice handoff, project-scoped Codex agents, contracts, and a phased implementation plan. No paid LLM or TTS API key is required for the starter.

## Start here

Read [START_HERE.md](START_HERE.md). Use [AGENTS.md](AGENTS.md) in every Codex session; it automatically defines delegation and engineering rules for this repository. The user should not have to name agents or repeat the project rules.

## Local smoke test (Python 3.11+ on POSIX)

```sh
python -m reelstudio doctor
python -m unittest discover -s tests -v
python -m reelstudio new demo01
python -m reelstudio request-voice demo01 --script examples/demo-script.txt --style examples/voice-style.txt
python -m reelstudio resume demo01
# Generate voice in Google AI Studio, then replace REQUEST_ID with the ID printed above.
python -m reelstudio import-voice demo01 /path/to/voiceover.wav --request-id REQUEST_ID
python -m reelstudio status demo01
```

The example script is for a demo job. `new JOB --production` starts at the research gate, and production voice imports require the active request ID.

`resume` prints the next gate, any recorded blocker, and the exact manual handoff when a job awaits voice. `workspace/` contains ignored private job files. The first recording for a request uses `voiceover.wav`. Replacements preserve previous recordings, and `state.json` identifies the active one. If the process stops during a write, retry the same command.

PCM WAV imports work with Python alone. With FFmpeg on `PATH`, the importer also accepts MP3, M4A, AAC, FLAC, Ogg and Opus and converts them to mono 48 kHz, 16-bit PCM. Imports are limited to 50 MiB and must yield 0.1–180 seconds of valid PCM. `voice_ready` records a structurally valid recording with its duration and checksum. Spoken-script verification remains pending.

## Local media slice

Use FFmpeg and FFprobe with libx264, AAC, libass, HarfBuzz and FriBidi, plus Fontconfig and an installed Arabic font. `python -m reelstudio doctor` reports the encoders, active complex shaper and selected font. Font selection tries **Noto Sans Arabic**, **Noto Naskh Arabic**, then **DejaVu Sans**. Noto uses the SIL Open Font License 1.1. DejaVu uses its accompanying font license. Install one through your operating system's font packages or use your existing licensed installation.

```sh
demo_dir=$(mktemp -d)
python examples/media_fixture.py "$demo_dir"
python -m reelstudio probe-media "$demo_dir/synthetic-clip.mp4"
python -m reelstudio render-media "$demo_dir/synthetic-clip.mp4" "$demo_dir/synthetic-voice.wav" \
  "$demo_dir/cues.json" "$demo_dir/preview.mp4" --start-ms 500 --synthetic
python -m reelstudio render-media "$demo_dir/synthetic-clip.mp4" "$demo_dir/synthetic-voice.wav" \
  "$demo_dir/cues.json" "$demo_dir/final-test.mp4" --start-ms 500 --profile final-test --synthetic
```

For a local clip you have permission to use, supply its path and pass `--authorized-clip`. The render crops to 9:16, trims to the narration, and mutes source audio. The default preview is 540×960. The final-test profile is 1080×1920. Both use H.264/AAC, yuv420p and 30 fps, and both are development renders. A matching render manifest lets a repeated command reuse the verified output.

Caption JSON uses `schema_version: 1` and a `cues` array. Each cue has integer `start_ms` and `end_ms` relative to the WAV, and `text` with 2–5 words. Supply a newline for an explicit second line or let the renderer wrap a long group. Optional `emphasis` entries have their own `start_ms` and `end_ms` inside the cue and zero-based `word_start` and exclusive `word_end`. ASS timestamps round up to the next centisecond, and each cue and emphasis must cover at least one 30 fps frame. Review the preview with your own cue text to check placement and readability. The generated fixture shows the complete format.

## Research and licensed footage

Use supported search tools or reviewed evidence supplied with the job. Keep the search log and exact evidence URLs in the research manifest. Save candidate records before acquiring clips, and include rejection reasons. The JSON fields and supported rights policies are in [the artifact contracts](docs/CONTRACTS.md).

```sh
python -m reelstudio new JOB --production
python -m reelstudio validate-research /path/to/research.json
python -m reelstudio research JOB /path/to/research.json
python -m reelstudio discover-footage JOB /path/to/candidates.json
# Supply an authorized local clip and add its SHA-256 and reviewed rights to the manifest.
python -m reelstudio validate-footage /path/to/footage.json
python -m reelstudio import-footage JOB /path/to/footage.json
python -m reelstudio resume JOB
```

All five sourcing commands take an optional `--config config/production.example.json`. Use the same production configuration throughout a job. A missing or inaccessible license can be addressed with a documented grant from the rights holder or a replacement clip. The CLI checks the provenance, license fields and local bytes offline. Source and rights review remains the responsibility of the operator submitting the manifest.

## Index and review footage

Run `index-footage` with an asset ID from the installed footage manifest. The command prints detected source intervals, actual frame timecodes and the contact sheet path relative to the job directory. It requires FFmpeg with `drawtext`, FFprobe, Fontconfig and a supported local font.

```sh
python -m reelstudio index-footage JOB ASSET_ID
python -m reelstudio index-footage JOB ASSET_ID --start-ms 1500 --end-ms 3500
python -m reelstudio import-shots JOB /path/to/shot-labels.json
python -m reelstudio search-shots JOB --action "erupts" --asset-id ASSET_ID
python -m reelstudio search-shots JOB --review pending --evidence-key INDEX_KEY
```

Open the contact sheet and describe actions you can see in the frames. Use a refinement range to examine a cut or an ambiguous action more closely. Record uncertainty with the review flag and confidence. The [shot label format](docs/CONTRACTS.md#phase-04-footage-intelligence) defines how to cite frames. If you cannot inspect the sheets, have someone inspect them and supply labels before completing the shot gate.

To try the indexer on the synthetic development clip, run `python -m reelstudio index-fixture "$demo_dir/synthetic-clip.mp4"` after generating the local media slice fixture. That command marks its output as a fixture and stores it under the workspace fixture cache.

## Prepare Arabic narration and request voice

After research and shot review, write an original conversational Arabic script using the facts that the available footage can support. Link each factual sentence to verified claims and give each beat reviewed shot candidates. Use the [fixture template](examples/script-planning.fixture.json) and the [script planning contract](docs/CONTRACTS.md#phase-05-script-and-scene-planning) for the input format and scoring rubric.

```sh
python -m reelstudio prepare-script JOB /path/to/script-input.json
python -m reelstudio resume JOB
# Use the exact script and style in Google AI Studio and export a PCM WAV.
python -m reelstudio import-voice JOB /path/to/voiceover.wav --request-id REQUEST_ID
```

Inspect `script.json` for the selected scene ranges. Its estimated timing is provisional until alignment. The same job directory holds `script.txt` and `voice-style.txt`. Use the request ID printed by `prepare-script` or `resume`. If the script or style needs a revision, update the input manifest and run `prepare-script` again before generating the recording.

## Align narration and render

Use a reviewed word timing file with the imported PCM WAV. Check each word against the audio and keep timings in integer milliseconds from the start of the recording. The [Phase 06 contracts](docs/CONTRACTS.md#phase-06-alignment-and-editing) describe the timing, framing and preview review files.

```sh
python -m reelstudio align JOB --review /path/to/word-timings.json
python -m reelstudio timeline JOB
python -m reelstudio render JOB --preview
# Inspect the rendered hook, payoff, shot boundaries and word highlights, and listen to the narration.
python -m reelstudio render JOB --final-test --review /path/to/preview-review.json
```

For automatic timing, use `python -m reelstudio align JOB --groq` with `GROQ_API_KEY` set privately in that process's environment. This explicitly sends the active WAV to Groq. ReelStudio sends the recording and transcription settings, keeps the response in the private workspace, and reuses it for the same recording and request. Review flagged or missing words before proceeding. The offline reviewed timing route uses Python alone. No local model installation, GPU, or API key is required for that route. [Groq transcription documentation](https://console.groq.com/docs/speech-to-text)

Use `timeline --options /path/to/timeline-options.json` to record action boxes, opt in to explicitly licensed ambience per shot, or approve a duration outside the target. Both preview and final-test outputs go under the job's `renders/` directory. A changed script, recording, alignment or timeline requires a fresh preview review.

## Review and export

Inspect the final-test video and listen to the full narration. Check exact spoken claims against the saved evidence, confirm the footage and audio permissions, and review the title, description and hashtags for relevance. Inspect the hook, payoff, cuts, Arabic letter shapes, safe placement and active-word timing. Use the preview and final-test outputs from the same current timeline.

Prepare a schema 1 metadata JSON file with `title`, `description`, and an array of up to five `hashtags` including the leading `#`. For ShareAlike footage include the required derivative `license`, such as `CC-BY-SA-3.0`. Compute the exact file hash with `sha256sum /path/to/metadata.json`.

The separate final review JSON uses schema 1 and `provenance: "real"`. Include `reviewer`, `timeline_sha256`, `preview_sha256`, `final_sha256`, and `metadata_sha256`. The first three hashes come from the timeline, preview and final-test commands. The `checks` object has `facts`, `rights`, `visual`, `audio`, `originality` and `metadata` entries, each with `passed` and specific `notes` from the review.

```sh
python -m reelstudio qc JOB --final-receipt JOB_RELATIVE_REVIEW_RECEIPT \
  --review /path/to/final-review.json --metadata /path/to/metadata.json
python -m reelstudio export JOB --metadata /path/to/metadata.json
python -m reelstudio resume JOB
```

Use the exact `review_receipt` printed by `render --final-test`. Export verifies the current QC and reviewed inputs before publishing a local directory under `workspace/jobs/JOB/export/`. The directory contains `final.mp4`, metadata, credits, sources and QC. A repeated command verifies and reuses the bundle. Publication to a platform is a separate action.

## GitHub setup

Unzip, open a terminal in `fact-reels-studio/`, then:

```sh
git init -b main
git add .
git commit -m "chore: initialize fact reels studio"
# Create a new empty PRIVATE GitHub repository, then replace YOUR_USER below:
git remote add origin https://github.com/YOUR_USER/fact-reels-studio.git
git push -u origin main
```

Alternatively, if GitHub CLI is installed and authenticated, use `gh repo create fact-reels-studio --private --source=. --remote=origin --push` instead of the remote-add/push lines. Do not commit media, voiceovers, browser profiles or credentials. Start Codex locally from the trusted repo root for access to local media and optional browser automation. Codex Web can build the code and run compatible tests if its environment permits it; real media/browser tests may need a local run.

## Development roadmap

Execute one file from `prompts/dev/` per session, in numerical order. Phase 08 is optional and must not block manual production. See [docs/ROADMAP.md](docs/ROADMAP.md). Use [docs/STATUS.md](docs/STATUS.md) as the cross-session handoff.

## Production after implementation

Use `prompts/production/produce-reel.txt` and `resume-reel.txt` only after the production gates are met. A blocked job should persist its state and exit, not hold a Codex session open. Discovering video is not permission to reuse it. Rights-cleared media and evidence are required for publishable output.
