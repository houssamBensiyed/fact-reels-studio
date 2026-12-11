"""Generate a synthetic media-slice fixture in a caller-supplied temporary directory."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import wave


def generate(directory: Path) -> tuple[Path, Path, Path]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("Install FFmpeg with libx264 and AAC to generate the fixture.")
    directory.mkdir(parents=True, exist_ok=True)
    clip, narration, cues = [directory / name for name in ("synthetic-clip.mp4", "synthetic-voice.wav", "cues.json")]
    if any(path.exists() or path.is_symlink() for path in (clip, narration, cues)):
        raise FileExistsError("Use an empty fixture directory.")
    # Side colors should disappear after cropping. The center square exposes distortion.
    # The yellow flash marks the half-second that the demo command trims away.
    video = ("color=0x19304b:s=640x360:r=30:d=3,"
             "drawbox=x=0:y=0:w=160:h=ih:c=red:t=fill,"
             "drawbox=x=480:y=0:w=160:h=ih:c=green:t=fill,"
             "drawbox=x=300:y=35:w=40:h=40:c=cyan:t=fill,"
             "drawbox=x=0:y=0:w=iw:h=ih:c=yellow:t=fill:enable='lt(t,0.5)'")
    subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
                    "-f", "lavfi", "-i", video, "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=48000:duration=3", "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)],
                   check=True, timeout=20)
    with wave.open(str(narration), "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        output.writeframes(b"".join(struct.pack("<h", round(5000 * math.sin(2 * math.pi * 660 * i / 48000)))
                                    for i in range(2 * 48000)))
    payload = {"schema_version": 1, "cues": [
        {"start_ms": 200, "end_ms": 1100, "text": "ظهرت 3 ألوان،\nوين الوسط؟",
         "emphasis": [{"start_ms": 500, "end_ms": 850, "word_start": 1, "word_end": 3}]},
        {"start_ms": 1250, "end_ms": 1900, "text": "المربع وسط الشاشة!"},
    ]}
    cues.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return clip, narration, cues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
