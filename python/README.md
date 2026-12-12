# Python version

The Python CLI guides Arabic fact reels from research and clip review to narration, captions and local export.

Run these commands from this folder with Python 3.11 or newer:

```sh
python3 -m reelstudio doctor
python3 -m reelstudio new demo
python3 -m reelstudio request-voice demo --script examples/demo-script.txt --style examples/voice-style.txt
python3 -m reelstudio resume demo
```

For a real reel, use `python3 -m reelstudio new YOUR_JOB --production`. The `resume` command shows the next step. Use the [file format guide](docs/CONTRACTS.md) for research, footage, captions and export inputs. Rendering needs FFmpeg, FFprobe, Fontconfig and an Arabic font.

Run the tests with `python3 -m unittest discover -s tests -q`. Jobs are saved in this folder's `workspace/`. Keep Go and Python jobs in their respective workspaces.
