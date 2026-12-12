#!/bin/sh
# Run inside dev or with a host Go toolchain. No network or real media required.
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
go build -o "$tmp/reelstudio" ./cmd/reelstudio
bin="$tmp/reelstudio"
"$bin" --workspace "$tmp/workspace" new smoke --language ar
"$bin" --workspace "$tmp/workspace" request-voice smoke --script examples/demo-script.txt --style examples/voice-style.txt
# Synthetic silence, not actual voiceover. Use ffmpeg only in this integration test.
ffmpeg -hide_banner -loglevel error -f lavfi -i anullsrc=r=16000:cl=mono -t 1 -c:a pcm_s16le "$tmp/voice.wav"
req=$(basename "$(find "$tmp/workspace/jobs/smoke/voice" -mindepth 1 -maxdepth 1 -type d)")
"$bin" --workspace "$tmp/workspace" import-voice smoke "$tmp/voice.wav" --request-id "$req"
"$bin" --workspace "$tmp/workspace" status smoke | grep '"status": "voice_ready"'
"$bin" --workspace "$tmp/workspace" new smoke-de --language de
"$bin" --workspace "$tmp/workspace" request-voice smoke-de --script examples/demo-script-de.txt | grep '"locale": "de-DE"'
req_de=$(basename "$(find "$tmp/workspace/jobs/smoke-de/voice" -mindepth 1 -maxdepth 1 -type d)")
# Using the Arabic request ID for a German job must fail.
if "$bin" --workspace "$tmp/workspace" import-voice smoke-de "$tmp/voice.wav" --request-id "$req"; then
  echo 'Wrong-language request unexpectedly accepted' >&2
  exit 1
fi
"$bin" --workspace "$tmp/workspace" import-voice smoke-de "$tmp/voice.wav" --request-id "$req_de"
"$bin" --workspace "$tmp/workspace" status smoke-de | grep '"status": "voice_ready"'
# Batch slots inherit one language and persist across processes.
"$bin" --workspace "$tmp/workspace" batch-new german270 --language de --count 270 --topic 'Fixture topic'
"$bin" --workspace "$tmp/workspace" batch-job german270 --index 270 | grep '"locale": "de-DE"'
"$bin" --workspace "$tmp/workspace" batch-job german270 --index 270 | grep '"batch_index": 270'
"$bin" --workspace "$tmp/workspace" batch-status german270 | grep '"not_started": 269'
"$bin" --workspace "$tmp/workspace" batch-status german270 | grep '"exported": 0'
# Structural editing commands; these fixtures are metadata, not real footage.
"$bin" plan-cuts --duration-ms 36000 | grep '"cut_count": 10'
"$bin" validate-timeline examples/timeline-fixture.json | grep '"valid": true'
if "$bin" plan-cuts --duration-ms 29999; then
  echo 'Out-of-policy narration duration unexpectedly accepted' >&2
  exit 1
fi
printf '%s\n' '{"schema_version":1,"duration_ms":36000,"cuts":[]}' > "$tmp/invalid-timeline.json"
if "$bin" validate-timeline "$tmp/invalid-timeline.json"; then
  echo 'Invalid timeline unexpectedly accepted' >&2
  exit 1
fi
