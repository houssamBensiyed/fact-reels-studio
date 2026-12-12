# Fact Reels Studio

A Codex-operated, multilingual, footage-first fact reel studio. This is a **development starter**, not a finished video generator. The core is a compiled Go CLI, with FFmpeg for media, Docker for the toolchain and persistent local caches. It implements job and batch creation with a required language/channel profile, state persistence, numbered batch slots, a manual PCM WAV voice handoff, and a configurable short-cut timing planner and structural timeline validator. No paid LLM or TTS API is required for the baseline.

Read [START_HERE.md](START_HERE.md) and [AGENTS.md](AGENTS.md). Every Codex session reuses the project-scoped agent policy and phase prompts.

## Setup once (Docker Compose v2)

Install/configure Docker and Compose on your host. Run from the repository root:

```sh
./studio setup
./studio doctor
./studio dev go test ./...
./studio dev sh scripts/smoke.sh
```

`setup` builds reusable dev and runtime images. Go, FFmpeg, FFprobe, fontconfig and Noto fonts are supplied by the images; there is no need to install them on the host. Normal runs reuse the images. When Go source changes, use `./studio rebuild` for the runtime image; use `./studio dev go test ./...` during development with live-mounted source. Only rebuild dependency layers when dependencies change. `.cache/` persists Go build/module and future ASR model caches; `workspace/`, `output/` and `inbox/` are mounted on the host. Don't delete these or prune Docker images/caches unless you intend to regenerate them. Docker pulls and dependency/model downloads require network/storage on the first build; subsequent builds reuse available caches. The Go source also supports local Go 1.23+ for basic offline tests; the container uses the pinned patched Go toolchain.

## Languages and channels

Language is mandatory, never silently Arabic or English. Built-in channel templates:

| CLI language | Channel ID | Locale | Caption direction |
|---|---|---|---|
| de | facts-de | de-DE (Standard German) | LTR |
| en | facts-en | en-US (internationally understandable English) | LTR |
| fr | facts-fr | fr-FR (standard French) | LTR |
| es | facts-es | es-419 (neutral Latin American Spanish) | LTR |
| ar | facts-ar | ar (broadly understandable conversational Arabic) | RTL |

These are configurable starter profiles, not prescribed channel names or fixed dialects. See [docs/CHANNELS.md](docs/CHANNELS.md) to add Portuguese, Italian, another locale or multiple channels per language. Job creation snapshots its profile; resuming does not change it when config changes.

```sh
./studio new german01 --language de
./studio new english01 --language en
./studio request-voice german01 --script examples/demo-script-de.txt
./studio status german01
# After generating narration in Google AI Studio, put your WAV in inbox/:
./studio import-voice german01 inbox/voiceover.wav --request-id YOUR_REQUEST_ID
./studio status german01
```

The demo scripts are technical test text, not publishable facts. Voice requests include exact script, locale, voice style and fingerprint. `--style FILE` optionally overrides profile voice style. The starter validates WAV structure and duration but does not transcribe it. Production will verify actual spoken language/text and align captions in later phases. No models should wait for manual input.

### Optional Gemini API narration

Create the voice request as above. Set `GEMINI_API_KEY` through your shell or secret manager. After checking the billing status of the project that owns the key, run:

```sh
./studio generate-voice german01 --provider gemini-api --request-id YOUR_REQUEST_ID --confirm-free-tier
```

Use `--allow-paid` if you permit charges on that project. The default model is `gemini-3.8-flash-lite-tts` and the default voice is `Kore`. Use `--model gemini-3.8-flash-tts` or `--voice NAME` to select a supported model or prebuilt voice. Script and style are sent directly to Google, and free-tier usage is subject to Google's data terms and project limits. [Gemini pricing and data terms](https://aistudio.google.com/docs/pricing#gemini-3.8-flash-lite-tts)

The command imports the checked PCM WAV into the active request. Running it again returns the existing checked WAV metadata. If Google rejects authentication, permission, billing or quota, resolve the cause before using `--retry` once. If submission times out or the result cannot be imported, use `import-voice` with the same request ID. The checkpoint is `voice/<request_id>/gemini-attempt.json` inside the job.

## Large batches: one language, one target

```sh
./studio batch-new german270 --language de --count 270 --topic "Fascinating real-world facts"
./studio batch-job german270 --index 1
./studio batch-status german270
```

The starter stores a single immutable profile and target, creates slots on demand, and reports draft/voice status. This is persistence, not the production runner. After Phase 09, Codex uses the saved batch to continue all runnable work, requests grouped voice files when needed, and counts only passing final exports. Resume by batch ID, never by restating the language or count. The default 10-script voice handoff is not a limit on the batch target. See [docs/BATCHES.md](docs/BATCHES.md).

## Short-cut editing (all languages and batches)

Default 30-45-second reels with 2-4-second real-footage cuts, preferably 3-4 seconds, and continuous original voiceover with centered captions. The timing planner is implemented in Go, with no new dependencies or model calls:

```sh
./studio plan-cuts --duration-ms 36000
./studio validate-timeline examples/timeline-fixture.json
```

The first gives ten 3.6-second initial windows; the second checks timing and declared source provenance of a marked synthetic fixture. It rejects invalid duration, gaps, overlaps, repeated ranges, cosmetic near-contiguous source splits and missing references. It does not verify real media or approve copyright uses. Configure timing in `config/production.example.json` or use `--config` before the command. Phase 06 integrates the planner and validator with actual speech, distinct observed shots and rights-reviewed inputs; actual rendering and production remain phase deliverables. Prefer diverse original sources where available, mute uncleared source audio and never treat short clips as automatic fair use. See [docs/EDITING.md](docs/EDITING.md).

## GitHub setup

Unzip, open a terminal in `fact-reels-studio/`, then:

```sh
git init -b main
git add .
git commit -m "chore: initialize multilingual fact reels studio"
# Create a new private GitHub repository, then replace YOUR_USER:
git remote add origin https://github.com/YOUR_USER/fact-reels-studio.git
git push -u origin main
```

Alternatively, with authenticated GitHub CLI, use `gh repo create fact-reels-studio --private --source=. --remote=origin --push`. Do not commit media, credentials, browser profiles, caches or local jobs. Codex runs on the host or in a supported workspace with repository access; local Docker is for execution. Codex Web might not provide Docker or access to your local media; report unavailable capabilities instead of silently changing the architecture.

## Development and production

Follow one phase at a time from [docs/ROADMAP.md](docs/ROADMAP.md). Phase 07 is the MVP; Phase 08 (browser voice) is optional. After live readiness is verified, use `prompts/production/produce-reel.txt`, `resume-reel.txt`, and later `batch-reels.txt` / `resume-batch.txt`. For example: `Language: German (de-DE). Produce one reel about an unusual tradition. Execute prompts/production/produce-reel.txt.`

Shared facts and eligible footage can be reused for multiple languages after Phase 09 adds a verified shared topic cache. Each language still needs its own original narration, recorded audio, alignment, timeline, captions, title, description, hashtags and QA. Publicly accessible footage is not automatically reusable. Discovery includes copyrighted real footage, with lawful acquisition and a documented rights basis required for actual use; potential fair-use cases need specific review, not automatic approval. See [docs/RIGHTS.md](docs/RIGHTS.md).
