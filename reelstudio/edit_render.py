"""Render a validated job timeline in one local FFmpeg encoding pass."""
from __future__ import annotations

from fractions import Fraction
import io
from math import lcm
import os
from pathlib import Path
import re
import tempfile
import wave

from .captions import FPS, make_ass, parse_cues
from .jobs import JobError, atomic_json, digest, ensure_directory, json_bytes, safe_child, sync_directory
from .media import (
    MAX_CLIP_BYTES, MAX_OUTPUT_BYTES, PROFILES, RENDER_TIMEOUT,
    _command, _demuxer, _file_digest, _input_options, _owned_output,
    _regular_file, _tool, _verified_render, job_lock_dir, media_capabilities, probe_media,
)
from .voice import MAX_WAV_BYTES, inspect_wav, read_file

SAMPLE_RATE = 48000
MAX_AMBIENCE_GAIN = 0.12
MAX_CUTS = 40
ENGINE_VERSION = 1


def _frame(ms: int) -> int:
    return (ms * FPS + 999) // 1000


def _seconds(value: Fraction) -> str:
    return f"{float(value):.9f}"


def _cut_filters(cut: dict, index: int, size: tuple[int, int], mixed: bool) -> list[str]:
    start, end = cut["start_ms"], cut["end_ms"]
    first, last = _frame(start), _frame(end)
    width, height = size
    # The source frame's native first PTS is time zero in the shot catalog.
    # Sample its video at the globally clocked output frames inside this cut.
    time_base = Fraction(cut["time_base"])
    source_start = Fraction(cut["first_pts"]) * time_base + Fraction(cut["source_start_ms"], 1000)
    phase = Fraction(first, FPS) - Fraction(start, 1000)
    sample_start = source_start + phase
    # Use a common tick grid for the source stream, integer milliseconds and CFR
    # clock. This avoids moving a native frame across a cut by rounding the trim.
    ticks = lcm(time_base.denominator, 3000)
    source_origin = int(sample_start * ticks)
    if ticks > 2 ** 31 - 1 or abs(source_origin) > 2 ** 53:
        raise JobError("Source frame clock cannot represent the timeline trim exactly.")
    crop = ":".join(str(value) for value in cut["crop"])
    filters = [
        f"[{index}:{cut['video_stream']}]settb=1/{ticks},setpts=PTS-({source_origin}),"
        f"fps={FPS}:start_time=0:round=up:eof_action=pass,trim=end_frame={last-first},"
        f"crop={crop}:exact=1,scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p[v{index}]"
    ]
    if not mixed:
        return filters
    length = (end - start) * SAMPLE_RATE // 1000
    gain = cut["ambience_gain"]
    if gain:
        # Preserve the video-relative source clock even when audio begins later.
        audio_start = _seconds(source_start)
        source_end = source_start + Fraction(end - start, 1000)
        fade = min(SAMPLE_RATE // 100, length // 2)
        filters.append(
            f"[{index}:{cut['audio_stream']}]atrim=start={audio_start}:end={_seconds(source_end)},"
            f"asetpts=PTS-({audio_start})/TB,aresample={SAMPLE_RATE}:async=1:first_pts=0,"
            f"aformat=channel_layouts=mono,volume={gain:.8f},"
            f"apad=whole_len={length},atrim=end_sample={length},"
            f"afade=t=in:ns={fade},afade=t=out:ss={length-fade}:ns={fade}[a{index}]"
        )
    else:
        filters.append(f"anullsrc=r={SAMPLE_RATE}:cl=mono,atrim=end_sample={length}[a{index}]")
    return filters


def _render_command(cuts: list[dict], paths: dict[str, Path], size: tuple[int, int]) -> list[str]:
    command = [_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
               "-max_alloc", "268435456", "-filter_complex_threads", "2", "-copyts"]
    filters = []
    mixed = any(cut["ambience_gain"] for cut in cuts)
    for index, cut in enumerate(cuts):
        path = paths[cut["asset_id"]]
        command.extend(["-threads", "1", *_input_options(_demuxer(path)), "-i", str(path)])
        filters.extend(_cut_filters(cut, index, size, mixed))
    command.extend(["-threads", "1", *_input_options("wav"), "-i", "narration.wav"])
    video = "".join(f"[v{index}]" for index in range(len(cuts)))
    filters.extend([
        f"{video}concat=n={len(cuts)}:v=1:a=0[edits]",
        f"[edits]settb=1/{FPS},setpts=N,ass=filename=cues.ass:fontsdir=fonts:shaping=complex[video]",
        f"[{len(cuts)}:a:0]aresample={SAMPLE_RATE},aformat=channel_layouts=mono,volume=0.8[voice]",
    ])
    audio_map = "[voice]"
    if mixed:
        audio = "".join(f"[a{index}]" for index in range(len(cuts)))
        filters.extend([
            f"{audio}concat=n={len(cuts)}:v=0:a=1[ambience]",
            "[voice][ambience]amix=inputs=2:duration=first:normalize=0:dropout_transition=0[audio]",
        ])
        audio_map = "[audio]"
    return [*command, "-filter_complex", ";".join(filters),
            "-map", "[video]", "-map", audio_map, "-map_metadata", "-1", "-map_chapters", "-1",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads:v", "2",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", str(SAMPLE_RATE),
            "-movflags", "+faststart", "-fs", str(MAX_OUTPUT_BYTES), "-f", "mp4", "render.mp4"]


def _verify_output(metadata: dict, size: tuple[int, int], duration: Fraction, expected_frames: int) -> dict:
    metrics = _verified_render(metadata, size, duration)
    video, audio = metadata["streams"]
    if str(video.get("nb_frames")) != str(expected_frames):
        raise JobError("Rendered video has missing or extra frames.")
    if audio.get("channels") != 1 or str(audio.get("sample_rate")) != str(SAMPLE_RATE):
        raise JobError("Rendered audio must be mono at 48 kHz.")
    return metrics


def _audio_peak(scratch: Path) -> float:
    _, log = _command(
        [_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror",
         *_input_options("mov"), "-i", "render.mp4", "-map", "0:a:0",
         "-af", "astats=metadata=0:reset=0", "-f", "null", "-"],
        timeout=30, cwd=scratch,
    )
    peaks = re.findall(r"Peak level dB:\s*(-?(?:\d+(?:\.\d+)?|inf))", log)
    if not peaks or float(peaks[-1]) >= 0 or peaks[-1] == "-inf":
        raise JobError("Render audio is silent or clips after decoding AAC.")
    return float(peaks[-1])


def _sources(root: Path, timeline: dict) -> dict[str, Path]:
    cuts = timeline["cuts"]
    if not 1 <= len(cuts) <= MAX_CUTS:
        raise JobError(f"Render requires 1–{MAX_CUTS} cuts.")
    cursor = 0
    sources = {}
    for cut in cuts:
        start, end = cut["start_ms"], cut["end_ms"]
        if start != cursor or end <= start or _frame(end) <= _frame(start):
            raise JobError("Cuts must be contiguous and each must cover an output frame.")
        if cut["source_end_ms"] - cut["source_start_ms"] != end - start or cut["source_start_ms"] < 0:
            raise JobError("Cut must play its source range at original speed.")
        cursor = end
        asset_id = cut["asset_id"]
        asset = timeline["assets"][asset_id]
        gain = cut["ambience_gain"]
        if not 0 <= gain <= MAX_AMBIENCE_GAIN or (
            gain and (type(cut["audio_stream"]) is not int
                      or asset.get("audio", {}).get("policy") != "same_license")
        ):
            raise JobError("Ambience requires a reviewed source audio license, stream and a safe gain.")
        if asset_id not in sources:
            path = _regular_file(safe_child(root, asset["local_file"]), MAX_CLIP_BYTES)
            if _file_digest(path, MAX_CLIP_BYTES) != asset["sha256"]:
                raise JobError("Timeline source asset changed. Restore the reviewed file or revise the timeline.")
            sources[asset_id] = path
    if cursor != timeline["duration_ms"]:
        raise JobError("Cuts do not cover the timeline duration.")
    return sources


def render_timeline(root: Path, timeline: dict, output: Path, *, profile: str) -> dict:
    """Render into an owned output path and cache by timeline, tools, profile and font."""
    if profile not in PROFILES or output.suffix.lower() != ".mp4":
        raise JobError("Choose a preview or final-test MP4.")
    ensure_directory(output.parent)
    output = safe_child(output.parent.resolve(strict=True), output.name)
    manifest = safe_child(output.parent, f"{output.name}.render.json")
    with job_lock_dir(output) as lock_dir:
        output = safe_child(output.parent, output.name)
        manifest = safe_child(output.parent, manifest.name)
        pending = safe_child(lock_dir, "pending.json")
        return _render_locked(root, timeline, output, manifest, pending, profile)


def _render_locked(root: Path, timeline: dict, output: Path, manifest: Path, pending: Path, profile: str) -> dict:
    paths = _sources(root, timeline)
    voice_path = safe_child(root, timeline["voice"]["path"])
    if {output, manifest}.intersection([voice_path, *paths.values()]):
        raise JobError("Output and manifest must differ from the source media paths.")
    wav = read_file(voice_path, MAX_WAV_BYTES)
    if digest(wav) != timeline["voice"]["sha256"]:
        raise JobError("Timeline narration changed. Restore the bound recording or realign.")
    info = inspect_wav(wav)
    with wave.open(io.BytesIO(wav), "rb") as audio:
        duration = Fraction(audio.getnframes(), info["sample_rate"])
    if int(duration * 1000) != timeline["duration_ms"]:
        raise JobError("Timeline duration must be the recorded voice duration in whole milliseconds.")

    capabilities = media_capabilities()
    if capabilities["issues"]:
        raise JobError(" ".join(capabilities["issues"]))
    font = capabilities["font"]
    font_path = Path(font["file"])
    font_data = read_file(font_path, 16 * 1024 * 1024)
    ass = make_ass(parse_cues(timeline["cues"], timeline["duration_ms"]), font["family"]).encode("utf-8")
    fingerprint = digest(json_bytes({
        "engine_version": ENGINE_VERSION, "timeline": digest(json_bytes(timeline)), "profile": profile,
        "font": digest(font_data), "ass": digest(ass), "tools": {name: capabilities.get(name) for name in
        ("ffmpeg", "ffprobe", "libass_version", "shaper")},
    }))
    size = PROFILES[profile]
    expected_frames = _frame(timeline["duration_ms"])
    identity = {
        "schema_version": 1, "fingerprint": fingerprint, "profile": profile, "font": font,
        "publishable": False, "source_audio_muted": not any(cut["ambience_gain"] for cut in timeline["cuts"]),
    }
    previous = _owned_output(output, manifest, pending)
    if previous and previous["fingerprint"] == fingerprint:
        _verify_output(previous.get("metadata"), size, duration, expected_frames)
        return {**previous, "output": str(output), "cache_hit": True}

    with tempfile.TemporaryDirectory(prefix="render-", dir=pending.parent) as directory:
        scratch = Path(directory)
        (scratch / "narration.wav").write_bytes(wav)
        (scratch / "cues.ass").write_bytes(ass)
        (scratch / "fonts").mkdir()
        (scratch / "fonts" / f"Arabic{font_path.suffix}").write_bytes(font_data)
        _command(_render_command(timeline["cuts"], paths, size), timeout=RENDER_TIMEOUT, cwd=scratch)
        staged = _regular_file(scratch / "render.mp4", MAX_OUTPUT_BYTES)
        metrics = _verify_output(probe_media(staged), size, duration, expected_frames)
        metrics["audio_peak_dbfs"] = _audio_peak(scratch)
        _sources(root, timeline)
        if _file_digest(voice_path, MAX_WAV_BYTES) != timeline["voice"]["sha256"]:
            raise JobError("Narration changed during render.")
        cache = {**identity, **metrics, "output_sha256": _file_digest(staged, MAX_OUTPUT_BYTES)}
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        atomic_json(pending, cache)
        if previous:
            if (output.is_symlink() or not output.is_file()
                    or _file_digest(output, MAX_OUTPUT_BYTES) != previous["output_sha256"]):
                raise JobError("Output changed during render. Choose a new output path.")
            os.replace(staged, output)
        else:
            try:
                os.link(staged, output)
            except FileExistsError as exc:
                raise JobError("Output appeared during render. Choose a new output path.") from exc
        sync_directory(output.parent)
        atomic_json(manifest, cache)
        pending.unlink()
    return {**cache, "output": str(output), "cache_hit": False}
