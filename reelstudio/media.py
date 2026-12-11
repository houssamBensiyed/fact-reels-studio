"""Local, single-clip FFmpeg render for the Phase 02 media gate."""
from __future__ import annotations

from contextlib import contextmanager
from fractions import Fraction
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import wave

from .captions import FPS, load_cues, make_ass
from .jobs import JobError, atomic_json, digest, ensure_directory, is_digest, job_lock, load_json, safe_child, sync_directory
from .voice import MAX_WAV_BYTES, inspect_wav, read_file

PROFILES = {"preview": (540, 960), "final-test": (1080, 1920)}
DEMUXERS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".mkv": "matroska", ".webm": "matroska", ".wav": "wav"}
MAX_CLIP_BYTES = 512 * 1024 * 1024
MAX_OUTPUT_BYTES = 256 * 1024 * 1024
MAX_CLIP_SECONDS = 300
PROBE_TIMEOUT = 15
RENDER_TIMEOUT = 180
MAX_LOG_BYTES = 2 * 1024 * 1024
FONT_CHOICES = (
    ("Noto Sans Arabic", "SIL Open Font License 1.1"),
    ("Noto Naskh Arabic", "SIL Open Font License 1.1"),
    ("DejaVu Sans", "DejaVu Fonts license"),
)
PROBE_FIELDS = (
    "format=format_name,start_time,duration:stream=index,codec_type,codec_name,width,height,pix_fmt,"
    "sample_aspect_ratio,r_frame_rate,avg_frame_rate,start_time,duration,sample_rate,channels,nb_frames:"
    "stream_disposition=attached_pic:stream_side_data=rotation:stream_tags=DURATION"
)


def _command(args: list[str], *, timeout: int, cwd: Path | None = None) -> tuple[str, str]:
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            result = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout,
                                    stderr=stderr, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise JobError(f"{Path(args[0]).name} timed out after {timeout} seconds.") from exc
        except OSError as exc:
            raise JobError(f"Cannot run {Path(args[0]).name}: {exc}") from exc
        stdout.seek(0)
        stderr.seek(0)
        out = stdout.read(MAX_LOG_BYTES + 1)
        err = stderr.read(MAX_LOG_BYTES + 1)
    if len(out) > MAX_LOG_BYTES or len(err) > MAX_LOG_BYTES:
        raise JobError(f"{Path(args[0]).name} produced excessive diagnostic output.")
    detail = err.decode("utf-8", errors="replace")
    if result.returncode:
        raise JobError(f"{Path(args[0]).name} failed: {detail.strip()[-1200:] or result.returncode}")
    return out.decode("utf-8", errors="replace"), detail


def _tool(name: str) -> str:
    executable = shutil.which(name)
    if not executable:
        raise JobError(f"Install {name} and make it available on PATH.")
    return str(Path(executable).absolute())


def _find_font() -> dict | None:
    fc_match = _tool("fc-match")
    for family, license_name in FONT_CHOICES:
        info, _ = _command([fc_match, "-f", "%{family[0]}\n%{file}\n%{lang}\n", f"{family}:style=Bold:lang=ar"],
                           timeout=5)
        lines = info.splitlines()
        if len(lines) == 3 and lines[0] == family and "ar" in lines[2].split("|") and Path(lines[1]).is_file():
            return {"family": family, "file": lines[1], "license": license_name}
    return None


def media_capabilities() -> dict:
    """Report the configured encoders and a runtime libass complex-shaper check."""
    capabilities = {"ffmpeg": None, "ffprobe": None, "libass": False, "complex_shaping": False,
                    "harfbuzz": False, "fribidi": False, "libx264": False, "aac": False,
                    "font": None, "issues": []}
    issues = capabilities["issues"]
    for name in ("ffmpeg", "ffprobe"):
        try:
            out, _ = _command([_tool(name), "-version"], timeout=5)
            capabilities[name] = out.splitlines()[0]
        except (JobError, IndexError) as exc:
            issues.append(str(exc))
    if capabilities["ffmpeg"]:
        ffmpeg = _tool("ffmpeg")
        try:
            encoders, _ = _command([ffmpeg, "-hide_banner", "-encoders"], timeout=5)
            for codec, flag in (("libx264", "V"), ("aac", "A")):
                capabilities[codec] = re.search(rf"^\s*{flag}\S{{5}}\s+{codec}\s", encoders, re.MULTILINE) is not None
                if not capabilities[codec]:
                    issues.append(f"Install an FFmpeg build with the {codec} encoder.")
            with tempfile.TemporaryDirectory(prefix="reelstudio-shaper-") as directory:
                scratch = Path(directory)
                (scratch / "cues.ass").write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 540\nPlayResY: 960\n",
                                                 encoding="utf-8")
                _, log = _command([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info",
                                   "-f", "lavfi", "-i", "color=s=16x16:r=1:d=1",
                                   "-vf", "ass=filename=cues.ass:shaping=complex",
                                   "-frames:v", "1", "-f", "null", "-"], timeout=10, cwd=scratch)
            capabilities["libass"] = "libass API version" in log
            capabilities["harfbuzz"] = re.search(r"Shaper: .*HarfBuzz.*\(COMPLEX\)", log, re.IGNORECASE) is not None
            capabilities["fribidi"] = re.search(r"Shaper: .*FriBidi", log, re.IGNORECASE) is not None
            capabilities["complex_shaping"] = all(capabilities[name] for name in ("libass", "harfbuzz", "fribidi"))
            capabilities["shaper"] = next((line.split("Shaper: ", 1)[1] for line in log.splitlines()
                                           if "Shaper: " in line), None)
            capabilities["libass_version"] = next((line.split("libass API version: ", 1)[1]
                                                   for line in log.splitlines() if "libass API version: " in line), None)
            if not capabilities["complex_shaping"]:
                issues.append("Install FFmpeg with libass, HarfBuzz and FriBidi for complex Arabic shaping.")
        except JobError as exc:
            issues.append(f"Arabic shaping check failed. Install FFmpeg with libass, HarfBuzz and FriBidi. {exc}")
    try:
        capabilities["font"] = _find_font()
        if not capabilities["font"]:
            issues.append("Install an Arabic-capable Noto Sans Arabic, Noto Naskh Arabic or DejaVu Sans font.")
    except JobError as exc:
        issues.append(str(exc))
    return capabilities


def _regular_file(path: Path, max_bytes: int) -> Path:
    if path.is_symlink() or not path.is_file():
        raise JobError(f"Expected a local regular file: {path}")
    path = path.resolve(strict=True)
    if not 0 < path.stat().st_size <= max_bytes:
        raise JobError(f"Expected file size between 1 and {max_bytes} bytes: {path}")
    return path


def _demuxer(path: Path) -> str:
    demuxer = DEMUXERS.get(path.suffix.lower())
    if demuxer is None:
        raise JobError(f"Unsupported local media format: {path.suffix or '(no extension)'}")
    return demuxer


def _input_options(demuxer: str) -> list[str]:
    options = ["-protocol_whitelist", "file", "-f", demuxer]
    if demuxer == "mov":
        options.extend(["-enable_drefs", "0"])
    return options


def probe_media(path: Path) -> dict:
    """Return bounded ffprobe JSON for an explicitly supported local container."""
    path = _regular_file(path, MAX_CLIP_BYTES)
    out, _ = _command([_tool("ffprobe"), "-hide_banner", "-v", "error", "-max_alloc", "134217728",
                       *_input_options(_demuxer(path)), "-show_entries", PROBE_FIELDS,
                       "-of", "json", "-i", str(path)], timeout=PROBE_TIMEOUT)
    try:
        data = json.loads(out)
    except (ValueError, RecursionError) as exc:
        raise JobError("ffprobe returned invalid media metadata.") from exc
    _metadata_shape(data)
    return data


def _metadata_shape(data: object) -> None:
    if (not isinstance(data, dict) or not isinstance(data.get("streams"), list)
            or not isinstance(data.get("format"), dict)
            or any(not isinstance(stream, dict) or not isinstance(stream.get("codec_type"), str)
                   for stream in data["streams"])):
        raise JobError("Invalid media metadata; expected stream and container records.")


def crop_geometry(width: int, height: int, sar: Fraction = Fraction(1)) -> tuple[int, int, int, int]:
    """Compute a central crop in source pixels using the displayed aspect ratio."""
    if width < 16 or height < 16 or not Fraction(1, 8) <= sar <= 8:
        raise JobError("Unsupported source dimensions or sample aspect ratio.")
    target_ratio = Fraction(9, 16)
    crop_width = min(width, int(height * target_ratio / sar)) // 2 * 2
    crop_height = min(height, int(width * sar / target_ratio)) // 2 * 2
    if (min(crop_width, crop_height) < 8
            or abs(crop_width * sar / crop_height / target_ratio - 1) > Fraction(1, 100)):
        raise JobError("Source crop is too small for an aspect-safe 9:16 render.")
    return crop_width, crop_height, (width - crop_width) // 4 * 2, (height - crop_height) // 4 * 2


def _fraction(value: object) -> Fraction | None:
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None


def _clip_selection(metadata: dict, start: Fraction, duration: Fraction) -> tuple[int, Fraction, tuple[int, int, int, int]]:
    video = next((stream for stream in metadata["streams"]
                  if stream["codec_type"] == "video" and not stream.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise JobError("Clip must contain a timed video stream.")
    container = metadata["format"]
    container_duration = _fraction(container.get("duration"))
    if container_duration is None or not 0 < container_duration <= MAX_CLIP_SECONDS:
        raise JobError(f"Clip duration must be known and no longer than {MAX_CLIP_SECONDS} seconds.")
    stream_duration = _fraction(video.get("duration"))
    container_start = _fraction(container.get("start_time")) or Fraction()
    stream_start = _fraction(video.get("start_time"))
    offset = max(Fraction(), stream_start - container_start) if stream_start is not None else Fraction()
    if stream_duration is None:
        tag = video.get("tags", {}).get("DURATION", "")
        if re.fullmatch(r"\d{2}:\d{2}:\d{2}(?:\.\d+)?", tag):
            hours, minutes, seconds = tag.split(":")
            stream_duration = int(hours) * 3600 + int(minutes) * 60 + Fraction(seconds) - offset
    available = min(container_duration - offset, stream_duration) if stream_duration is not None else container_duration - offset
    # ffprobe reports decimal stream durations to six places. Allow its last digit of rounding.
    if start + duration > available + Fraction(1, 1_000_000):
        raise JobError("Trim is outside the video stream; select an earlier start or a longer clip.")
    width, height = video.get("width", 0), video.get("height", 0)
    if not 16 <= width <= 4096 or not 16 <= height <= 4096:
        raise JobError("Source dimensions must be between 16 and 4096 pixels per side.")
    sar = _fraction(video.get("sample_aspect_ratio", "1:1").replace(":", "/")) or Fraction(1)
    rotation = next((entry["rotation"] for entry in video.get("side_data_list", []) if "rotation" in entry), 0)
    if rotation % 90:
        raise JobError("Clip rotation must be a multiple of 90 degrees.")
    if rotation % 180:
        width, height, sar = height, width, 1 / sar
    return video["index"], start + offset, crop_geometry(width, height, sar)


def _render_command(clip: Path, stream_index: int, seek: Fraction, duration: Fraction,
                    crop: tuple[int, int, int, int], size: tuple[int, int]) -> list[str]:
    width, height = size
    crop_filter = ":".join(str(part) for part in crop)
    filters = (f"fps=fps={FPS}:start_time=0,crop={crop_filter}:exact=1,"
               f"scale={width}:{height}:flags=lanczos,setsar=1,"
               "ass=filename=cues.ass:fontsdir=fonts:shaping=complex")
    return [_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
            "-max_alloc", "268435456", "-filter_threads", "2",
            "-threads", "2", *_input_options(_demuxer(clip)), "-ss", f"{float(seek):.6f}", "-i", str(clip),
            "-threads", "1", *_input_options("wav"), "-i", "narration.wav",
            "-map", f"0:{stream_index}", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
            "-vf", filters, "-t", f"{float(duration):.6f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads:v", "2", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart",
            "-fs", str(MAX_OUTPUT_BYTES), "-f", "mp4", "render.mp4"]


def _verified_render(data: dict, size: tuple[int, int], duration: Fraction) -> dict:
    _metadata_shape(data)
    streams = data["streams"]
    if len(streams) != 2 or [item["codec_type"] for item in streams] != ["video", "audio"]:
        raise JobError("The render must contain exactly one video stream and one narration audio stream.")
    video, audio = streams
    width, height = size
    if ((video.get("width"), video.get("height")) != size or video.get("codec_name") != "h264"
            or video.get("pix_fmt") != "yuv420p" or video.get("sample_aspect_ratio") != "1:1"
            or _fraction(video.get("avg_frame_rate")) != FPS or audio.get("codec_name") != "aac"):
        raise JobError("Rendered streams do not match the required H.264/AAC 9:16 profile.")
    durations = [_fraction(stream.get("duration")) for stream in streams]
    total = _fraction(data["format"].get("duration"))
    if any(value is None or abs(value - duration) > Fraction(1, 25) for value in [*durations, total]):
        raise JobError("Rendered audio or video is truncated or differs from narration by over 40 ms.")
    return {"width": width, "height": height, "duration_ms": round(total * 1000),
            "video_duration_ms": round(durations[0] * 1000), "audio_duration_ms": round(durations[1] * 1000),
            "metadata": data}


def _file_digest(path: Path, limit: int) -> str:
    hasher = hashlib.sha256()
    read_bytes = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            read_bytes += len(chunk)
            if read_bytes > limit:
                raise JobError(f"File exceeds the size limit: {path}")
            hasher.update(chunk)
    return hasher.hexdigest()


def _owned_output(output: Path, manifest: Path, pending: Path) -> dict | None:
    if not output.exists():
        if manifest.exists():
            _cache_manifest(manifest)
        return None
    if not stat.S_ISREG(output.stat().st_mode):
        raise JobError(f"Expected a regular output file: {output}")
    output_hash = _file_digest(output, MAX_OUTPUT_BYTES)
    for candidate in (manifest, pending):
        if candidate.exists():
            cache = _cache_manifest(candidate)
            if cache["output_sha256"] == output_hash:
                if candidate == pending:
                    atomic_json(manifest, cache)
                return cache
    raise JobError(f"Output already exists without a matching ReelStudio render manifest: {output}; choose a new output path.")


def _cache_manifest(path: Path) -> dict:
    cache = load_json(path)
    if (type(cache.get("schema_version")) is not int or cache["schema_version"] != 1
            or not is_digest(cache.get("fingerprint")) or not is_digest(cache.get("output_sha256"))):
        raise JobError(f"Invalid render manifest: {path}; choose a new output path.")
    return cache


def render_media(clip: Path, narration: Path, cues: Path, output: Path, *, start_ms: int = 0,
                 profile: str = "preview", synthetic: bool = False) -> dict:
    """Render one bounded local clip against a WAV and user-supplied cues."""
    if type(start_ms) is not int or not 0 <= start_ms <= MAX_CLIP_SECONDS * 1000:
        raise JobError("Clip start must be a nonnegative integer number of milliseconds within the clip limit.")
    if profile not in PROFILES:
        raise JobError("Render profile must be preview or final-test.")
    if output.suffix.lower() != ".mp4" or output.is_symlink():
        raise JobError("Choose a local, non-symlink .mp4 output path.")
    clip = _regular_file(clip, MAX_CLIP_BYTES)
    narration = _regular_file(narration, MAX_WAV_BYTES)
    cues = _regular_file(cues, MAX_LOG_BYTES)
    ensure_directory(output.parent)
    output = output.parent.resolve(strict=True) / output.name
    manifest = safe_child(output.parent, f"{output.name}.render.json")
    if output in (clip, narration, cues) or manifest in (clip, narration, cues):
        raise JobError("Render output and manifest paths must differ from all input paths.")
    with job_lock_dir(output) as lock_dir:
        output = safe_child(output.parent, output.name)
        manifest = safe_child(output.parent, manifest.name)
        pending = safe_child(lock_dir, "pending.json")
        previous = _owned_output(output, manifest, pending)
        return _render_locked(clip, narration, cues, output, manifest, pending, previous,
                              start_ms=start_ms, profile=profile, synthetic=synthetic)


@contextmanager
def job_lock_dir(output: Path):
    lock_dir = safe_child(output.parent, f".{output.name}.render.lock")
    ensure_directory(lock_dir)
    with job_lock(lock_dir):
        yield lock_dir


def _render_locked(clip: Path, narration: Path, cues: Path, output: Path, manifest: Path, pending: Path,
                   previous: dict | None, *, start_ms: int, profile: str, synthetic: bool) -> dict:
    capabilities = media_capabilities()
    if capabilities["issues"]:
        raise JobError(" ".join(capabilities["issues"]))
    font = capabilities["font"]
    wav = read_file(narration, MAX_WAV_BYTES)
    info = inspect_wav(wav)
    with wave.open(io.BytesIO(wav), "rb") as audio:
        duration = Fraction(audio.getnframes(), info["sample_rate"])
    ass = make_ass(load_cues(cues, int(duration * 1000)), font["family"]).encode("utf-8")
    clip_hash = _file_digest(clip, MAX_CLIP_BYTES)
    font_path = Path(font["file"])
    font_data = read_file(font_path, 16 * 1024 * 1024)
    fingerprint = digest(json.dumps({"engine_version": 1, "clip": clip_hash, "demuxer": _demuxer(clip),
                                     "wav": digest(wav), "ass": digest(ass), "font": digest(font_data),
                                     "capabilities": {field: capabilities.get(field) for field in
                                                      ("ffmpeg", "ffprobe", "libass_version", "shaper")},
                                     "profile": profile, "start_ms": start_ms, "synthetic": synthetic},
                                    sort_keys=True).encode("utf-8"))
    size = PROFILES[profile]
    identity = {"schema_version": 1, "fingerprint": fingerprint, "profile": profile, "synthetic": synthetic,
                "publishable": False, "source_audio_muted": True, "font": font}
    if previous and previous["fingerprint"] == fingerprint:
        metrics = _verified_render(previous.get("metadata"), size, duration)
        return {**identity, "output_sha256": previous["output_sha256"], **metrics,
                "output": str(output), "cache_hit": True}
    stream, seek, crop = _clip_selection(probe_media(clip), Fraction(start_ms, 1000), duration)
    with tempfile.TemporaryDirectory(prefix="render-", dir=pending.parent) as directory:
        scratch = Path(directory)
        (scratch / "narration.wav").write_bytes(wav)
        (scratch / "cues.ass").write_bytes(ass)
        (scratch / "fonts").mkdir()
        (scratch / "fonts" / f"Arabic{font_path.suffix}").write_bytes(font_data)
        _command(_render_command(clip, stream, seek, duration, crop, size), timeout=RENDER_TIMEOUT, cwd=scratch)
        staged = _regular_file(scratch / "render.mp4", MAX_OUTPUT_BYTES)
        metrics = _verified_render(probe_media(staged), size, duration)
        if _file_digest(clip, MAX_CLIP_BYTES) != clip_hash:
            raise JobError("Source clip changed during render; retry with a stable local file.")
        cache = {**identity, "output_sha256": _file_digest(staged, MAX_OUTPUT_BYTES), **metrics}
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        atomic_json(pending, cache)
        if previous is None:
            try:
                os.link(staged, output)
            except FileExistsError as exc:
                raise JobError(f"Output appeared during rendering: {output}; choose a new output path.") from exc
        else:
            if (output.is_symlink() or not output.is_file()
                    or _file_digest(output, MAX_OUTPUT_BYTES) != previous["output_sha256"]):
                raise JobError(f"Output changed during rendering: {output}; choose a new output path.")
            os.replace(staged, output)
        sync_directory(output.parent)
        atomic_json(manifest, cache)
        pending.unlink()
    return {**cache, "output": str(output), "cache_hit": False}
