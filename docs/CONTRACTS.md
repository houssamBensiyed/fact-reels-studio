# Build an edit plan

Work inside `workspace/jobs/<job-id>/`. Keep the local clips, captions and JSON files in that folder. Paths inside a preview plan are relative to the job folder.

## 1. Review the clips against the narration

Run `inspect-footage` for each shot you want to use. Open the contact sheet and play the muted preview when you need to see the motion. Describe what actually happens in the shot.

Save `scene-matches.json` with `schema_version` set to `2`, the active `request_id`, the imported WAV's `voice_sha256` (the `sha256` value from import), and `reviewed_by`. Add three lists:

| List | Fields |
| --- | --- |
| `beats` | `id`, exact script `text`, and `start_ms` and `end_ms` in the spoken audio. Keep the beats in script order. |
| `shots` | `id`, `asset_id`, video `sha256`, `start_ms` and `end_ms` from the inspection receipt, an `observation`, and `visual_review` pointing to `visual-review/<shot-id>.json`. |
| `matches` | `beat_id`, `shot_id`, source `start_ms` and `end_ms`, `status` set to `"approved"`, and a `visual_reason` explaining how the shot illustrates the beat. |

Reinspect the shot if you change the source or its reviewed range. Check that the action still fits inside the vertical crop.

## 2. Lay out the cuts

Use [the timeline example](../examples/timeline-fixture.json) as a field reference. For real footage, set `fixture_only` to `false` and each asset's `kind` to `"real"`. The defaults are a 30–45 second reel and 2–4 second cuts.

- At the top level, set `schema_version: 1`, `duration_ms` from the imported WAV, and list your `assets` and `cuts`.
- For each asset, fill in `id`, `source_ref` (original TikTok or YouTube post URL), `author`, local file `sha256`, and local video `duration_ms`. Use the same `original_source_id` across copies or extracts of the same recording. Set `source_offset_ms` to the time in the original recording where the local file begins.
- For each cut, fill in `asset_id`, `shot_id`, `beat_ids`, `visual_reason`, `source_in_ms`, `source_out_ms`, `output_in_ms`, and `output_out_ms`. Set `source_audio` to `"muted"`. Include every spoken beat overlapping the cut, in order. The shot and its match must cover the cut's full source interval.

Each range includes its start time and excludes its end time. The cuts must cover the full output with no gaps or overlaps. Source and output lengths must agree for each cut. Avoid repeated source ranges.

```sh
./studio validate-timeline workspace/jobs/first-reel/timeline.json
```

For a different duration or cut policy, copy [the settings file](../config/production.example.json) within `config/` and pass `--config config/my-edit.json` before the command. Use the same config for planning, validation and rendering.

## 3. Add captions and render

Create a timed ASS captions file in the job folder. Save `preview.json` with these fields:

| Field | What to put there |
| --- | --- |
| `schema_version` | `1` |
| `request_id` | The active narration request ID |
| `timeline` | Path to the timeline JSON |
| `scene_matches` | Path to the scene review JSON |
| `captions` | Path to the timed ASS file |
| `assets` | Map of asset IDs to local video paths, such as `{"reef": "footage/reef.mp4"}` |
| `focus` | One crop point per cut, in cut order. Each point has integer `x` and `y` from 0 to 1000. Use `{"x": 500, "y": 500}` for the center. |
| `audio` | Optional list of music and sound effect cues. |

Each audio cue includes a local `path`, `start_ms` in the reel, `source_ms` in the audio file, `length_ms`, and `gain_db` between −60 and −10. Set `fade_in_ms` and `fade_out_ms` if you want fades.

```sh
./studio render-preview first-reel --plan preview.json --output output/my-reel.mp4
```

Watch the result and listen to the mix. Check the action under each line, the readability of the captions, and the music level under the narration.
