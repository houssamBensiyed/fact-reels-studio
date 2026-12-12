"""Plan cuts and caption groups from committed Arabic word timing and reviewed footage."""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path

from .alignment import published_alignment
from .captions import FPS, MAX_CUES, caption_lines, first_frame
from .edit_render import MAX_CUTS
from .footage_index import load_index
from .jobs import (JobError, atomic_bytes, digest, job_lock, json_bytes, load_json,
                   load_state, record_step, safe_child, save_state)
from .media import _fraction, crop_geometry
from .script_planning import _coverage, published_script
from .shots import published_shots
from .sourcing import ARTIFACTS, manifest_bytes, require, verify_published

VERSION = "timeline/1"
ACTION = "Review the aligned words, eligible shot ranges and framing; retry timeline."
DURATION_RANGE = (25_000, 45_000)
CAPTION_Y = (480, 360, 600)
CAPTION_HALF_HEIGHT = 76


def save_result(root: Path, state: dict, step: str, input_digest: str, payload: dict, version: str) -> dict:
    data = json_bytes(payload)
    require(len(data) <= 2 * 1024 * 1024, f"{step} artifact exceeds the JSON size limit.")
    fingerprint = digest(data)
    snapshot = safe_child(root, f".editing/{step}/{fingerprint}.json")
    if manifest_bytes(snapshot) != data:
        atomic_bytes(snapshot, data)
    updated = record_step(state, step, input_digest, fingerprint, version)
    blocker = state["blocker"]
    if blocker and blocker["step"] != step:
        blocked_step = blocker["step"]
        if blocked_step not in state["steps"] or blocked_step in updated["steps"]:
            updated = {**updated, "blocker": blocker}
    elif updated["blocker"] is not None:
        updated = {**updated, "blocker": None}
    if updated != state:
        save_state(root, updated)
    read_result(root, updated, step, version)
    return updated


def read_result(root: Path, state: dict, step: str, version: str) -> dict | None:
    record = state["steps"].get(step)
    if not record:
        return None
    require(record["tool_version"] == version, f"Rebuild the {step} artifact with the current ReelStudio version.")
    key = record["output_digest"]
    snapshot = safe_child(root, f".editing/{step}/{key}.json")
    data = manifest_bytes(snapshot)
    require(digest(data) == key, f"Committed {step} artifact checksum mismatch.")
    visible = safe_child(root, f"{step}.json")
    if manifest_bytes(visible) != data:
        atomic_bytes(visible, data)
    return load_json(snapshot)


def block(root: Path, state: dict, step: str, exc: Exception, action: str) -> None:
    current = state["blocker"]
    if current is None or current["step"] == step:
        updated = {"step": step, "code": f"{step}_review", "message": str(exc), "action": action}
        if updated != current:
            save_state(root, {**state, "blocker": updated})


def _beat_words(plan: dict, tokens: list[dict], duration: int) -> list[tuple[dict, list[dict]]]:
    beats = []
    previous_end = offset = 0
    for beat in plan["beats"]:
        text = beat["text"].split()
        words = tokens[offset:offset + len(text)]
        require(text and text == [word.get("text") for word in words],
                f"Aligned words differ from prepared beat {beat['id']}.")
        for word in words:
            start, end = word.get("start_ms"), word.get("end_ms")
            require(type(start) is int and type(end) is int and previous_end <= start < end <= duration,
                    "Aligned words overlap, are out of bounds or lack integer timestamps.")
            previous_end = end
        beats.append((beat, words))
        offset += len(words)
    require(offset == len(tokens), "Alignment includes words beyond the prepared script.")
    return beats


def _options(payload: dict, shots: dict) -> dict:
    require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1,
            "Unsupported timeline options schema.")
    review = payload.get("duration_review")
    require(review is None or isinstance(review, str) and bool(review.strip()),
            "Duration review must explain why the recording length was accepted.")
    raw = payload.get("shots", {})
    require(isinstance(raw, dict) and raw.keys() <= shots.keys(),
            "Timeline options must reference current reviewed shot IDs.")
    result = {}
    for shot_id, options in raw.items():
        require(isinstance(options, dict) and options.keys() <= {"action_box", "ambience"},
                f"Invalid framing or ambience options for {shot_id}.")
        box = options.get("action_box")
        if box is not None:
            require(isinstance(box, list) and len(box) == 4
                    and all(type(n) in (int, float) and 0 <= n <= 1 for n in box)
                    and box[0] < box[2] and box[1] < box[3],
                    f"Use normalized left, top, right, bottom for the {shot_id} action box.")
        require(type(options.get("ambience", False)) is bool, f"Invalid ambience selection for {shot_id}.")
        result[shot_id] = options
    return {"duration_review": review, "shots": result}


def _framing(video: dict, shot: dict, box: list | None) -> tuple[list[int], list[float] | None]:
    width, height = video["width"], video["height"]
    sar = _fraction(video.get("sample_aspect_ratio", "1:1").replace(":", "/")) or Fraction(1)
    rotation = next((side["rotation"] for side in video.get("side_data_list", []) if "rotation" in side), 0)
    require(rotation % 90 == 0, "Shot rotation must be a multiple of 90 degrees.")
    if rotation % 180:
        width, height, sar = height, width, 1 / sar
    crop_w, crop_h, _, _ = crop_geometry(width, height, sar)
    focal = shot.get("focal_point", [0.5, 0.5])
    if box is not None and "focal_point" not in shot:
        focal = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]
    limits = [(0, width - crop_w), (0, height - crop_h)]
    if box is not None:
        left, top, right, bottom = box
        limits = [(max(0, right * width - crop_w), min(left * width, width - crop_w)),
                  (max(0, bottom * height - crop_h), min(top * height, height - crop_h))]
    origin = []
    for point, size, span, (lo, hi) in zip(focal, (width, height), (crop_w, crop_h), limits):
        lo, hi = math.ceil(lo / 2) * 2, math.floor(hi / 2) * 2
        require(lo <= hi, f"The safe crop would clip the reviewed action in {shot['shot_id']}. "
                "Choose another reviewed angle or adjust its framing.")
        origin.append(min(hi, max(lo, round((point * size - span / 2) / 2) * 2)))
    x, y = origin
    band = None if box is None else [(box[1] * height - y) / crop_h * 960,
                                     (box[3] * height - y) / crop_h * 960]
    return [crop_w, crop_h, x, y], band


def _available_positions(cuts: list[dict], start: int, end: int) -> list[int]:
    active = [cut["action_band"] for cut in cuts if cut["start_ms"] < end and start < cut["end_ms"]]
    return [y for y in CAPTION_Y if all(band is None or y + CAPTION_HALF_HEIGHT <= band[0]
                                       or band[1] <= y - CAPTION_HALF_HEIGHT for band in active)]


def _group_words(words: list[dict], cuts: list[dict]) -> list[dict]:
    cues = []
    cursor = 0
    while cursor < len(words):
        start = words[cursor]["start_ms"]
        best = None
        old_position = None
        for end_index in range(cursor, min(len(words), cursor + 5)):
            word = words[end_index]
            end = word["end_ms"]
            if end_index > cursor and (word["start_ms"] - words[end_index - 1]["end_ms"] > 450
                                      or end - start > 2400):
                break
            positions = _available_positions(cuts, start, end)
            if not positions or (old_position is not None and old_position not in positions):
                break
            group = words[cursor:end_index + 1]
            text = " ".join(item["text"] for item in group)
            try:
                lines = caption_lines(text, min_words=1)
            except JobError:
                break
            if first_frame(start) == first_frame(end):
                continue
            # Keep the same location for the whole group and never time-shift a word.
            old_position = positions[0]
            best = {"start_ms": start, "end_ms": end, "text": "\n".join(" ".join(line) for line in lines),
                    "y": old_position,
                    "emphasis": [{"start_ms": token["start_ms"], "end_ms": token["end_ms"],
                                  "word_start": i, "word_end": i + 1} for i, token in enumerate(group)]}
        require(best is not None,
                f"No readable safe caption group for the word starting at {start} ms. Review timing and framing.")
        cues.append(best)
        cursor += len(best["emphasis"])
    return cues


def _check_cuts(cuts: list[dict], duration: int) -> None:
    position = 0
    for cut in cuts:
        start, end = cut["start_ms"], cut["end_ms"]
        source_in, source_out = cut["source_start_ms"], cut["source_end_ms"]
        require(all(type(value) is int for value in (start, end, source_in, source_out))
                and start == position and start < end <= duration and 0 <= source_in < source_out
                and source_out - source_in == end - start,
                "Cuts must cover narration in order without gaps, overlaps or changes in playback speed.")
        require((end * FPS + 999) // 1000 > (start * FPS + 999) // 1000,
                "A selected cut covers no output frame. Review the shot ranges or narration pacing.")
        position = end
    require(position == duration, "Cuts do not cover the narration tail.")


def build_timeline(root: Path, plan: dict, alignment: dict, observations: dict, footage: dict,
                   voice: dict, options: dict) -> dict:
    duration = alignment["duration_ms"]
    beats = _beat_words(plan, alignment["tokens"], duration)
    assets = {asset["id"]: asset for asset in footage["assets"]}
    shots = {shot["shot_id"]: {**shot, "asset_sha256": assets[shot["asset_id"]]["sha256"]}
             for shot in observations["shots"] if shot["reviewed"]}
    options = _options(options, shots)
    require(DURATION_RANGE[0] <= duration <= DURATION_RANGE[1] or options["duration_review"],
            f"Actual narration is {duration} ms. Re-record within 25–45 seconds or supply a duration review.")
    boundaries = [0, *(words[0]["start_ms"] for _, words in beats[1:]), duration]
    used = {}
    scenes = {}
    order = sorted(range(len(beats)), key=lambda i: (len(beats[i][0]["eligible_shot_ids"]),
                                                     -(boundaries[i + 1] - boundaries[i])))
    for i in order:
        beat = beats[i][0]
        actual = {**beat, "estimated_ms": boundaries[i + 1] - boundaries[i]}
        scenes[beat["id"]] = _coverage(actual, beat["candidates"], shots, used, boundaries[i])

    cuts = []
    used_assets = {}
    indexes = {}
    for beat, _ in beats:
        for scene in scenes[beat["id"]]:
            shot = shots[scene["shot_id"]]
            asset_id = shot["asset_id"]
            asset = assets[asset_id]
            ref = scene["evidence"][0]
            address = (asset_id, ref["index_key"])
            if address not in indexes:
                indexes[address] = load_index(safe_child(root, f"footage/index/{asset_id}"), address[1])
            index = indexes[address]
            require(scene["source_end_ms"] <= index["duration_ms"], "Cut extends beyond indexed video.")
            streams = asset["technical"]["streams"]
            video = next((stream for stream in streams if stream["index"] == index["stream_index"]
                          and stream["codec_type"] == "video"), None)
            require(video is not None, "Indexed video stream is missing from the approved footage metadata.")
            edit = options["shots"].get(shot["shot_id"], {})
            crop, action_band = _framing(video, shot, edit.get("action_box"))
            audio_stream = None
            if edit.get("ambience"):
                require(asset["audio"]["policy"] == "same_license",
                        f"Original audio is not cleared for ambience in {asset_id}.")
                audio_stream = next((stream["index"] for stream in streams if stream["codec_type"] == "audio"), None)
                require(audio_stream is not None, f"No original audio stream is available in {asset_id}.")
            cuts.append({"beat_id": beat["id"], "shot_id": shot["shot_id"], "asset_id": asset_id,
                         "start_ms": scene["estimated_start_ms"], "end_ms": scene["estimated_end_ms"],
                         "source_start_ms": scene["source_start_ms"], "source_end_ms": scene["source_end_ms"],
                         "first_pts": index["first_pts"], "time_base": index["time_base"],
                         "video_stream": index["stream_index"], "crop": crop, "action_band": action_band,
                         "audio_stream": audio_stream, "ambience_gain": 0.10 if audio_stream is not None else 0,
                         "evidence": scene["evidence"]})
            used_assets[asset_id] = asset
    require(len(cuts) <= MAX_CUTS, f"Too many cuts for one reel (limit {MAX_CUTS}). Review longer eligible shots.")
    _check_cuts(cuts, duration)
    cues = [cue for _, words in beats for cue in _group_words(words, cuts)]
    require(len(cues) <= MAX_CUES, "Too many cue groups for one reel.")
    return {"schema_version": 1, "provenance": plan["provenance"], "duration_ms": duration,
            "fps": FPS, "canvas": [1080, 1920], "voice": voice, "assets": used_assets,
            "cuts": cuts, "cues": cues, "duration_review": options["duration_review"]}


def plan_context(root: Path, state: dict) -> tuple[dict, dict, dict, dict]:
    require(state["mode"] == "production", "Timeline planning requires a production job.")
    blocker = state["blocker"]
    if blocker and blocker["step"] in ("research", "footage", "shots", "script", "request_voice", "import_voice", "align"):
        raise JobError(f"Resolve the {blocker['step']} blocker before editing. {blocker['action']}")
    verify_published(root, state)
    plan = published_script(root, state)
    alignment = published_alignment(root, state)
    observations = published_shots(root, state)
    require(all(item is not None for item in (plan, alignment, observations)),
            "Prepare a script, import reviewed shots and complete alignment before planning a timeline.")
    footage = load_json(safe_child(root, ARTIFACTS["footage"]))
    require(all(item.get("provenance") == "real" for item in (plan, observations, footage)),
            "Fixture media is ineligible for a production timeline.")
    return plan, alignment, observations, footage


def timeline_job(root: Path, options_path: Path | None = None) -> dict:
    with job_lock(root):
        state = load_state(root)
        try:
            plan, alignment, observations, footage = plan_context(root, state)
            if options_path is None:
                previous = published_timeline(root, state)
                if previous is not None and (not state["blocker"] or state["blocker"]["step"] != "timeline"):
                    return _summary(state, previous, True)
            options = load_json(options_path) if options_path else {"schema_version": 1}
            expected = {key: state["steps"][key]["output_digest"] for key in ("align", "shots", "script", "footage")}
            payload = build_timeline(root, plan, alignment, observations, footage, state["voice"], options)
            payload["evidence_digests"] = expected
        except (JobError, OSError, UnicodeError) as exc:
            block(root, state, "timeline", exc, ACTION)
            raise
        updated = save_result(root, state, "timeline", digest(json_bytes({**expected, "options": options})),
                              payload, VERSION)
        return _summary(updated, payload, updated["steps"] == state["steps"])


def _summary(state: dict, payload: dict, reused: bool) -> dict:
    return {"status": state["status"], "artifact": "timeline.json",
            "sha256": state["steps"]["timeline"]["output_digest"], "duration_ms": payload["duration_ms"],
            "cuts": len(payload["cuts"]), "cues": len(payload["cues"]), "cache_hit": reused}


def published_timeline(root: Path, state: dict) -> dict | None:
    payload = read_result(root, state, "timeline", VERSION)
    if payload is not None:
        expected = {key: state["steps"][key]["output_digest"] for key in ("align", "shots", "script", "footage")}
        require(payload["evidence_digests"] == expected and payload["voice"] == state["voice"],
                "Timeline dependencies are stale; rebuild the timeline against the active inputs.")
    return payload
