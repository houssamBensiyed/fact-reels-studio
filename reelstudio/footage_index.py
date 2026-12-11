"""Bounded local shot detection and timestamped visual evidence."""
from __future__ import annotations

from bisect import bisect_left
from fractions import Fraction
import math
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from .jobs import (JobError, atomic_bytes, atomic_json, digest, ensure_directory,
                   is_digest, job_lock, json_bytes, load_json, safe_child)
from .media import (MAX_CLIP_BYTES, _command, _demuxer, _file_digest, _find_font,
                    _fraction, _input_options, _regular_file, _tool, probe_media)

VERSION = "footage-index/1"
MAX_DURATION_MS = 120_000
MAX_REFINEMENT_MS = 8_000
MAX_DECODED_FRAMES = 12_000
MAX_SAMPLES = 24
MAX_SHEET_BYTES = 4 * 1024 * 1024
SCENE_THRESHOLD = "0.32"
BASE_SAMPLE_MS = 1_500
PTS_PATTERN = re.compile(r"\bpts:\s*(-?\d+)\b")


def _integer(value: object) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,16}", value):
        return int(value)
    return None


def _trim(duration_ms: int, start_ms: int | None, end_ms: int | None) -> tuple[int, int]:
    if start_ms is None and end_ms is None:
        return 0, duration_ms
    if type(start_ms) is not int or type(end_ms) is not int or start_ms >= end_ms:
        raise JobError("Refinement requires an ordered start and end in integer milliseconds.")
    start_ms, end_ms = max(0, start_ms), min(duration_ms, end_ms)
    if start_ms >= end_ms:
        raise JobError("Refinement range does not overlap the video.")
    if end_ms - start_ms > MAX_REFINEMENT_MS:
        raise JobError(f"Select a refinement range of at most {MAX_REFINEMENT_MS} ms.")
    return start_ms, end_ms


def _fingerprint(source_hash: str, settings: dict) -> str:
    return digest(json_bytes({"source_sha256": source_hash, "settings": settings}))


def _validate_frames(payload: dict, span: tuple[int, int], time_base: Fraction) -> None:
    frames = payload.get("frames")
    if not isinstance(frames, list) or not 1 <= len(frames) <= MAX_SAMPLES:
        raise JobError("Invalid contact sheet frame count.")
    previous = -1
    for frame in frames:
        if not isinstance(frame, dict):
            raise JobError("Invalid contact sheet frame.")
        pts, stamp = frame.get("pts"), frame.get("timestamp_ms")
        if (type(pts) is not int or abs(pts) >= 2 ** 53 or type(stamp) is not int
                or not span[0] <= stamp < span[1] or stamp <= previous
                or stamp != math.floor((pts - payload["first_pts"]) * time_base * 1000)):
            raise JobError("Invalid contact sheet frame timestamp.")
        previous = stamp


def _validate_partition(shots: object, duration_ms: int, base: bool) -> None:
    if not isinstance(shots, list) or len(shots) > MAX_DECODED_FRAMES or bool(shots) != base:
        raise JobError("Invalid cached shot list.")
    previous = 0
    for shot in shots:
        if (not isinstance(shot, dict) or type(shot.get("start_ms")) is not int
                or type(shot.get("end_ms")) is not int or shot["start_ms"] != previous
                or not previous < shot["end_ms"] <= duration_ms):
            raise JobError("Invalid cached shot boundaries.")
        previous = shot["end_ms"]
    if base and previous != duration_ms:
        raise JobError("Cached shots do not cover the video.")


def load_index(cache_root: Path, key: str) -> dict:
    """Load an index and verify its cache identity, timestamps, and JPEG checksum."""
    if not is_digest(key):
        raise JobError("Invalid footage index key.")
    directory = safe_child(cache_root, key)
    payload = load_json(safe_child(directory, "index.json"))
    settings = payload.get("settings")
    source_hash = payload.get("source_sha256")
    duration_ms = payload.get("duration_ms")
    time_base = _fraction(payload.get("time_base"))
    if (type(payload.get("schema_version")) is not int or payload["schema_version"] != 1
            or payload.get("key") != key or not is_digest(source_hash)
            or not isinstance(settings, dict) or settings.get("version") != VERSION
            or _fingerprint(source_hash, settings) != key
            or type(duration_ms) is not int or not 0 < duration_ms <= MAX_DURATION_MS
            or time_base is None or time_base <= 0
            or type(payload.get("stream_index")) is not int or payload["stream_index"] < 0
            or type(payload.get("first_pts")) is not int or abs(payload["first_pts"]) >= 2 ** 53):
        raise JobError("Invalid footage index identity or time base.")
    requested = settings.get("requested_range")
    if not isinstance(requested, list) or len(requested) != 2:
        raise JobError("Invalid footage index settings.")
    span = _trim(duration_ms, *requested)
    base = requested == [None, None]
    if (payload.get("mode") != ("base" if base else "refinement")
            or payload.get("range") != {"start_ms": span[0], "end_ms": span[1]}):
        raise JobError("Invalid footage index range.")
    _validate_partition(payload.get("shots"), duration_ms, base)
    _validate_frames(payload, span, time_base)
    sheet = _regular_file(safe_child(directory, "contact.jpg"), MAX_SHEET_BYTES)
    if payload.get("sheet_sha256") != _file_digest(sheet, MAX_SHEET_BYTES):
        raise JobError("Contact sheet checksum mismatch.")
    return payload


def _decode_times(source: Path, demuxer: str, video: dict, ffprobe: str) -> tuple[Fraction, list[int], int]:
    output, _ = _command(
        [ffprobe, "-hide_banner", "-v", "error", "-max_alloc", "134217728",
         "-threads", "2", *_input_options(demuxer), "-select_streams", str(video["index"]),
         "-show_entries", "stream=time_base,start_pts,duration_ts:frame=best_effort_timestamp,duration,pkt_duration",
         "-of", "compact=p=1:nk=0", "-i", str(source)], timeout=40)
    pts_records = []
    last_duration = None
    stream = {}
    for line in output.splitlines():
        section, *fields = line.split("|")
        values = dict(field.split("=", 1) for field in fields if "=" in field)
        if section == "stream":
            stream = values
        if section == "frame":
            pts = _integer(values.get("best_effort_timestamp"))
            if (pts is None or abs(pts) >= 2 ** 53 or (pts_records and pts <= pts_records[-1])):
                raise JobError("Video has missing or non-increasing presentation timestamps.")
            pts_records.append(pts)
            last_duration = _integer(values.get("duration")) or _integer(values.get("pkt_duration"))
            if len(pts_records) > MAX_DECODED_FRAMES:
                raise JobError(f"Video exceeds the {MAX_DECODED_FRAMES}-frame indexing limit.")
    time_base = _fraction(stream.get("time_base"))
    if not pts_records or time_base is None or time_base <= 0:
        raise JobError("Cannot determine the video presentation time base.")
    if last_duration is not None and last_duration > 0:
        end_pts = pts_records[-1] + last_duration
    else:
        stream_start = _integer(stream.get("start_pts"))
        stream_duration = _integer(stream.get("duration_ts"))
        if stream_start is None or stream_duration is None:
            raise JobError("Cannot determine the end time of the final displayed frame.")
        end_pts = stream_start + stream_duration
    duration_ms = math.ceil((end_pts - pts_records[0]) * time_base * 1000)
    if end_pts <= pts_records[-1] or not 0 < duration_ms <= MAX_DURATION_MS:
        raise JobError(f"Video must have a known, positive duration of at most {MAX_DURATION_MS} ms.")
    return time_base, pts_records, duration_ms


def _ffmpeg_input(source: Path, demuxer: str, stream: int, ffmpeg: str) -> list[str]:
    return [ffmpeg, "-nostdin", "-hide_banner", "-xerror", "-max_alloc", "268435456",
            "-filter_threads", "1", "-threads", "2", "-copyts", *_input_options(demuxer),
            "-i", str(source), "-map", f"0:{stream}", "-an", "-sn", "-dn"]


def _shot_partition(command: list[str], by_pts: dict[int, int], duration_ms: int) -> list[dict]:
    output, _ = _command(
        [*command, "-v", "error", "-vf",
         f"scale=160:90,select='gte(scene,{SCENE_THRESHOLD})',metadata=mode=print:key=lavfi.scene_score:file=-",
         "-fps_mode", "passthrough", "-f", "null", "-"], timeout=50)
    cut_pts = {int(pts) for pts in PTS_PATTERN.findall(output)}
    if not cut_pts.issubset(by_pts):
        raise JobError("Scene timestamps do not match the probed video time base.")
    boundaries = [0, *sorted({by_pts[pts] for pts in cut_pts if 0 < by_pts[pts] < duration_ms}), duration_ms]
    return [{"start_ms": start, "end_ms": end} for start, end in zip(boundaries, boundaries[1:])]


def _even_samples(samples: list[int], limit: int) -> list[int]:
    if len(samples) <= limit:
        return samples
    return [samples[index * (len(samples) - 1) // (limit - 1)] for index in range(limit)]


def _sample_frames(by_pts: dict[int, int], start: int, end: int, shots: list[dict]) -> list[dict]:
    by_ms = {}
    for pts, moment in by_pts.items():
        if start <= moment < end:
            by_ms.setdefault(moment, pts)
    if not by_ms:
        raise JobError("No frame starts inside the selected range. Widen the refinement range.")
    moments = sorted(by_ms)
    if not shots:
        return [{"pts": by_ms[moment], "timestamp_ms": moment} for moment in _even_samples(moments, MAX_SAMPLES)]
    chosen = {moments[0]}
    # Prefer a frame from every shot before spending the remaining budget on even coverage.
    for shot in shots:
        index = bisect_left(moments, (shot["start_ms"] + shot["end_ms"]) // 2)
        index = min(index, bisect_left(moments, shot["end_ms"]) - 1)
        if index >= 0 and moments[index] >= shot["start_ms"]:
            chosen.add(moments[index])
    if len(chosen) >= MAX_SAMPLES:
        chosen = set(_even_samples(sorted(chosen), MAX_SAMPLES))
    else:
        count = min(MAX_SAMPLES, math.ceil((end - start) / BASE_SAMPLE_MS))
        for index in range(count):
            target = start + index * (end - start) // count
            chosen.add(moments[min(bisect_left(moments, target), len(moments) - 1)])
            if len(chosen) >= MAX_SAMPLES:
                break
    return [{"pts": by_ms[moment], "timestamp_ms": moment} for moment in sorted(chosen)]


def _timecode(milliseconds: int) -> str:
    seconds, ms = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}\\:{minutes:02d}\\:{seconds:02d}.{ms:03d}"


def _render_sheet(command: list[str], frames: list[dict], directory: Path, font: Path) -> bytes:
    copyfile(font, directory / "label.ttf")
    selector = "+".join(f"eq(pts,{frame['pts']})" for frame in frames)
    filters = [f"select='{selector}'", "showinfo=checksum=0", "setpts=N",
               "scale=w='if(gte(dar,16/9),320,max(2,trunc(180*dar/2)*2))':"
               "h='if(gte(dar,16/9),max(2,trunc(320/dar/2)*2),180)'",
               "setsar=1", "pad=320:210:(ow-iw)/2:(180-ih)/2:color=black"]
    for index, frame in enumerate(frames):
        filters.append(
            f"drawtext=fontfile=label.ttf:text='{_timecode(frame['timestamp_ms'])}':"
            f"fontsize=20:fontcolor=white:x=(w-tw)/2:y=185:enable='eq(n,{index})'")
    columns = min(4, len(frames))
    filters.append(f"tile={columns}x{math.ceil(len(frames) / columns)}:padding=4:margin=4")
    _, log = _command([*command, "-v", "info", "-vf", ",".join(filters), "-frames:v", "1",
                       "-fps_mode", "passthrough", "-q:v", "2", "-threads:v", "1",
                       "-f", "image2", "-update", "1", "contact.jpg"], timeout=50, cwd=directory)
    actual_pts = [int(pts) for line in log.splitlines() if "Parsed_showinfo_" in line
                  for pts in PTS_PATTERN.findall(line)]
    if actual_pts != [frame["pts"] for frame in frames]:
        raise JobError("Rendered frames do not match the requested source timestamps.")
    return _regular_file(directory / "contact.jpg", MAX_SHEET_BYTES).read_bytes()


def _build(source: Path, source_hash: str, settings: dict, tools: dict,
           font: Path, directory: Path, key: str) -> dict:
    demuxer = _demuxer(source)
    metadata = probe_media(source)
    video = next((stream for stream in metadata["streams"]
                  if stream["codec_type"] == "video" and not stream.get("disposition", {}).get("attached_pic")), None)
    if (video is None or type(video.get("index")) is not int
            or any(type(video.get(side)) is not int or not 2 <= video[side] <= 4096 for side in ("width", "height"))):
        raise JobError("Expected a timed video stream with supported dimensions (2–4096 px).")
    duration = _fraction(video.get("duration")) or _fraction(metadata["format"].get("duration"))
    if duration is None or not 0 < duration <= Fraction(MAX_DURATION_MS, 1000):
        raise JobError(f"Select a clip with a known duration of at most {MAX_DURATION_MS} ms.")
    time_base, pts_records, duration_ms = _decode_times(source, demuxer, video, tools["ffprobe"])
    base = settings["requested_range"] == [None, None]
    start_ms, end_ms = _trim(duration_ms, *settings["requested_range"])
    by_pts = {pts: math.floor((pts - pts_records[0]) * time_base * 1000) for pts in pts_records}
    command = _ffmpeg_input(source, demuxer, video["index"], tools["ffmpeg"])
    shots = _shot_partition(command, by_pts, duration_ms) if base else []
    frames = _sample_frames(by_pts, start_ms, end_ms, shots)
    with TemporaryDirectory(prefix="sheet-", dir=directory) as temp:
        sheet = _render_sheet(command, frames, Path(temp), font)
    if _file_digest(source, MAX_CLIP_BYTES) != source_hash:
        raise JobError("Source bytes changed during indexing; retry with a stable local copy.")
    payload = {"schema_version": 1, "key": key, "source_sha256": source_hash, "settings": settings,
               "mode": "base" if base else "refinement", "duration_ms": duration_ms,
               "range": {"start_ms": start_ms, "end_ms": end_ms}, "stream_index": video["index"],
               "time_base": str(time_base), "first_pts": pts_records[0],
               "shots": shots, "frames": frames, "sheet_sha256": digest(sheet)}
    atomic_bytes(safe_child(directory, "contact.jpg"), sheet)
    atomic_json(safe_child(directory, "index.json"), payload)
    return payload


def build_index(source: Path, cache_root: Path, *, start_ms: int | None = None,
                end_ms: int | None = None) -> dict:
    """Index one video or refine a short range without inferring any observed action."""
    base = start_ms is None and end_ms is None
    if not base and (type(start_ms) is not int or type(end_ms) is not int or start_ms >= end_ms):
        raise JobError("Refinement requires an ordered start and end in integer milliseconds.")
    source = _regular_file(source, MAX_CLIP_BYTES)
    demuxer = _demuxer(source)
    if demuxer == "wav":
        raise JobError("Footage indexing requires a supported video file.")
    tools = {name: _tool(name) for name in ("ffmpeg", "ffprobe")}
    versions = {}
    for name, executable in tools.items():
        output, _ = _command([executable, "-version"], timeout=5)
        if not output:
            raise JobError(f"Cannot determine {name} version.")
        versions[name] = digest(output.encode("utf-8"))
    font = _find_font()
    if font is None:
        raise JobError("Install a supported Noto or DejaVu font for contact sheet timecodes.")
    font_path = Path(font["file"])
    settings = {"version": VERSION, "tools": versions, "font_sha256": _file_digest(font_path, MAX_SHEET_BYTES),
                "demuxer": demuxer, "requested_range": [start_ms, end_ms], "scene_threshold": SCENE_THRESHOLD,
                "frame_budget": MAX_SAMPLES, "base_sample_ms": BASE_SAMPLE_MS,
                "max_refinement_ms": MAX_REFINEMENT_MS}
    source_hash = _file_digest(source, MAX_CLIP_BYTES)
    key = _fingerprint(source_hash, settings)
    directory = safe_child(cache_root, key)
    ensure_directory(directory)
    with job_lock(directory):
        try:
            return load_index(cache_root, key)
        except JobError:
            return _build(source, source_hash, settings, tools, font_path, directory, key)
