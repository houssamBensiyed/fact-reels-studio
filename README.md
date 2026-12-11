# Fact Reels Studio

A Codex-driven, footage-first factory for Arabic faceless fact reels. This is a **development starter**, not a finished video generator. It includes working local job persistence and a manual WAV voice handoff, project-scoped Codex agents, contracts, and a phased implementation plan. No paid LLM or TTS API key is required for the starter.

## Start here

Read [START_HERE.md](START_HERE.md). Use [AGENTS.md](AGENTS.md) in every Codex session; it automatically defines delegation and engineering rules for this repository. The user should not have to name agents or repeat the project rules.

## Local smoke test (Python 3.11+)

```sh
python -m reelstudio doctor
python -m unittest discover -s tests -v
python -m reelstudio new demo01
python -m reelstudio request-voice demo01 --script examples/demo-script.txt --style examples/voice-style.txt
python -m reelstudio status demo01
# Generate the voice in Google AI Studio, save a PCM WAV, then:
python -m reelstudio import-voice demo01 /path/to/voiceover.wav
python -m reelstudio status demo01
```

The example script is a technical test, not a publishable factual reel. `workspace/` contains ignored private job files. The active request ID and imported WAV are saved on disk; resume in a later session without keeping a model running. Starter WAV validation checks structure and duration, not whether the speaker read the right script.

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
