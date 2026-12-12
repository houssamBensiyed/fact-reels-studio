# Fact Reels Studio

Make vertical fact videos with real clips, narration, and captions. Inspect the footage first, match each shot to what’s being said, then render a 9:16 MP4 on your machine.

**Pick clips → Review the action → Add narration → Render**

The Go CLI handles the files, checks, and rendering. You supply the script, local clips, and caption timings. Apify and Gemini are optional.

## Get started

Install Docker with Compose v2. From the project folder, run:

```sh
./studio setup
./studio doctor
./studio new first-reel --language de
```

Pick a language when you create a job: `ar` Arabic, `de` German, `en` English, `es` Spanish, or `fr` French. Your job lives in `workspace/jobs/first-reel/`. Change or add profiles in [config/channels](config/channels).

### 1. Look at the footage

Put a copy of your clip at `workspace/jobs/first-reel/footage/clip.mp4`, then pick the part you want to see:

```sh
./studio inspect-footage first-reel --input footage/clip.mp4 \
  --shot opening --start-ms 2000 --end-ms 5500
```

Open `visual-review/opening.jpg` in the job folder. The six frames show what happens in that range. Play `opening.mp4` for the movement, then write the narration around what you can see. Keep the JSON receipt for your edit plan.

Need clip ideas? [Set up Apify](docs/FOOTAGE.md) to find TikTok and YouTube links. Rendering uses local video files.

### 2. Add your voice

Try the bundled German script to test narration. For a reel, write a script that runs about 30–45 seconds. Save it in `inbox/` and pass its path to `--script`.

```sh
./studio request-voice first-reel --script examples/demo-script-de.txt
```

Copy the `request_id` from the response. Record or generate the narration, save it as a PCM WAV at `inbox/voiceover.wav`, then import it:

```sh
./studio import-voice first-reel inbox/voiceover.wav --request-id YOUR_REQUEST_ID
```

<details>
<summary>Generate the WAV with Gemini instead</summary>

Set `GEMINI_API_KEY` in your shell. Use `--confirm-free-tier` for a confirmed free-tier project or `--allow-paid` if you accept possible charges.

```sh
./studio generate-voice first-reel --provider gemini-api \
  --request-id YOUR_REQUEST_ID --confirm-free-tier
```

</details>

### 3. Render a preview

Use the imported WAV’s `duration_ms` to plan your cuts. The example below uses 36 seconds.

```sh
./studio plan-cuts --duration-ms 36000
```

Follow the [edit plan guide](docs/CONTRACTS.md) to pair shots with timed narration, add an ASS captions file, and pick a crop for each cut. You can also add music and sound effects under the voice. Save the plan in your job folder as `preview.json`.

```sh
./studio render-preview first-reel --plan preview.json --output output/first-reel.mp4
```

Open the MP4 in `output/`. Add `--full-size` to render at 1080 × 1920. Use a new output filename for each render.

## Keep working

| What you want to do | Command or guide |
| --- | --- |
| Reopen your job | `./studio status first-reel` |
| Work on several reels in one language | `./studio batch-new weekend --language en --count 5`, then `./studio batch-job weekend --index 1` |
| Change the cut length or reel duration | Edit [config/production.example.json](config/production.example.json) |
| Run the checks | `./studio dev go test ./...` |

Batch commands keep track of jobs and narration. You still build and render each edit.

## Python version

The original Arabic workflow lives in [python/](python). Run it from that folder to use its own settings and workspace. [Python quick start](python/README.md)
