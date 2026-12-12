"""Validate a reviewed Arabic script and prepare its provisional scene plan."""
from __future__ import annotations

from pathlib import Path
import re
import unicodedata

from .jobs import (JobError, atomic_bytes, digest, job_lock, json_bytes, load_json,
                   load_state, record_step, safe_child, save_state)
from .shots import ARTIFACT as SHOTS_ARTIFACT, VERSION as SHOTS_VERSION
from .sourcing import (ARTIFACTS, DEFAULT_LIMITS, VERSION as SOURCING_VERSION,
                       identifier, index, manifest_bytes, require, rows, string,
                       validate_research, verify_published)
from .voice import MAX_TEXT_BYTES, stage_voice_request

VERSION = "script-planning/1"
ROLES = ("hook", "context", "process", "payoff")
SENTENCE_END = re.compile(r"[.!?؟…]+$")
ACTION = "Review the verified claims and current contact sheets, then retry prepare-script."


def _line(value: object, field: str) -> str:
    text = string(value, field).strip()
    require(text.isprintable(), f"Use one printable line for {field}.")
    return text


def _sentences(beat: dict, claims: dict, seen: set) -> list[dict]:
    checked = []
    for sentence in rows(beat.get("sentences"), "spoken sentences", 8):
        require(isinstance(sentence, dict), "Invalid sentence entry.")
        text = _line(sentence.get("text"), "spoken sentence")
        body = SENTENCE_END.sub("", text)
        require(not re.search(r"[.!?؟…]", body) and
                any(unicodedata.category(char).startswith("L") and
                    unicodedata.name(char, "").startswith("ARABIC ") for char in body),
                "Each spoken entry must contain one Arabic sentence.")
        normalized = " ".join(body.split())
        require(normalized not in seen, "Repeated spoken sentence.")
        seen.add(normalized)
        kind = sentence.get("kind")
        require(kind in ("factual", "framing"), "Use factual or framing for each sentence.")
        links = [identifier(link, "claim") for link in rows(
            sentence.get("claim_ids"), "claim IDs", 8, empty=(kind == "framing"))]
        require(kind != "framing" or not links, "Label a sentence with factual claims as factual.")
        require(len(set(links)) == len(links), "Duplicate sentence claim ID.")
        for link in links:
            require(link in claims, f"Unknown or unsupported claim ID: {link}.")
        checked.append({"text": text, "kind": kind, "claim_ids": links})
    return checked


def _candidates(beat: dict, shots: dict) -> list[dict]:
    checked = []
    seen = set()
    for candidate in rows(beat.get("candidates"), "candidate shots", 6):
        require(isinstance(candidate, dict), "Invalid shot candidate.")
        shot_id = identifier(candidate.get("shot_id"), "shot")
        require(shot_id in shots, f"Unknown or unreviewed shot ID: {shot_id}.")
        require(shot_id not in seen, f"Duplicate candidate shot: {shot_id}.")
        seen.add(shot_id)
        match = candidate.get("visual_match")
        require(type(match) is int and 1 <= match <= 3, f"Invalid visual match for {shot_id}.")
        checked.append({"shot_id": shot_id, "visual_match": match,
                        "rationale": _line(candidate.get("rationale"), "visual match rationale")})
    return sorted(checked, key=lambda entry: (-entry["visual_match"],
                  -shots[entry["shot_id"]]["confidence"], entry["shot_id"]))


def _available(start: int, end: int, used: list[tuple[int, int]]):
    for used_start, used_end in sorted(used):
        if used_end <= start:
            continue
        if used_start >= end:
            break
        if start < used_start:
            yield start, used_start
        start = max(start, used_end)
    if start < end:
        yield start, end


def _coverage(beat: dict, candidates: list[dict], shots: dict, used: dict, offset: int) -> list[dict]:
    remaining = beat["estimated_ms"]
    scenes = []
    for candidate in candidates:
        if candidate["visual_match"] == 1:
            break
        shot = shots[candidate["shot_id"]]
        asset = shot["asset_id"]
        ranges = used.setdefault(shot.get("asset_sha256", asset), [])
        for start, end in _available(shot["start_ms"], shot["end_ms"], ranges):
            evidence = [ref for ref in shot["evidence"] if start <= ref["timestamp_ms"] < end]
            if not evidence:
                continue
            length = min(remaining, end - start)
            # Anchor a shortened scene to a reviewed frame, including near the end of a shot.
            first_frame = min(ref["timestamp_ms"] for ref in evidence)
            source_start = max(start, first_frame - length + 1)
            source_end = source_start + length
            scenes.append({"shot_id": shot["shot_id"], "asset_id": asset,
                           "source_start_ms": source_start, "source_end_ms": source_end,
                           "estimated_start_ms": offset, "estimated_end_ms": offset + length,
                           "evidence": [ref for ref in evidence if source_start <= ref["timestamp_ms"] < source_end]})
            ranges.append((source_start, source_end))
            offset += length
            remaining -= length
            if remaining == 0:
                return scenes
    raise JobError(f"Too little relevant footage for {beat['id']}: {remaining} ms uncovered. "
                   "Supply more reviewed footage or revise the script and its estimates.")


def build_plan(payload: dict, research: dict, observations: dict) -> dict:
    """Build a deterministic plan from verified dependency manifests or marked fixtures."""
    require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1,
            "Unsupported script schema version.")
    provenance = payload.get("provenance")
    require(provenance in ("real", "fixture") and research.get("provenance") == provenance
            and observations.get("provenance") == provenance, "Script and evidence provenance must agree.")
    require(payload.get("language") == "ar", "Script language must be ar.")
    dialect = _line(payload.get("dialect"), "dialect")
    style = _line(payload.get("voice_style"), "voice style")
    duration = payload.get("target_duration_ms")
    require(type(duration) is int and 25_000 <= duration <= 45_000, "Script target must be 25–45 seconds.")
    claims = {key: row for key, row in index(research.get("claims"), "claim", 100).items()
              if row.get("status") == "verified" and row.get("evidence")}
    shots = {shot["shot_id"]: shot for shot in observations["shots"] if shot["reviewed"]}
    beats = list(index(payload.get("beats"), "beat", len(ROLES)).values())
    require(tuple(beat.get("role") for beat in beats) == ROLES, "Use hook, context, process and payoff in order.")
    seen = set()
    checked = []
    offset = 0
    for beat in beats:
        estimate = beat.get("estimated_ms")
        require(type(estimate) is int and 1000 <= estimate <= duration, "Invalid estimated beat duration.")
        sentences = _sentences(beat, claims, seen)
        links = list(dict.fromkeys(link for sentence in sentences for link in sentence["claim_ids"]))
        candidates = _candidates(beat, shots)
        text = " ".join(sentence["text"] for sentence in sentences)
        require(len(text.split()) * 1000 <= estimate * 5,
                f"Implausibly short narration estimate for {beat['id']}.")
        checked.append({"id": beat["id"], "role": beat["role"], "sentences": sentences,
                        "text": text, "claim_ids": links,
                        "eligible_shot_ids": [row["shot_id"] for row in candidates if row["visual_match"] >= 2],
                        "candidates": candidates, "estimated_ms": estimate, "estimated_start_ms": offset})
        offset += estimate
    require(offset == duration, "Estimated beat durations must sum to the target duration.")
    require(any(beat["claim_ids"] for beat in checked), "The script must include a verified factual sentence.")
    # Reserve footage for beats with fewer options before assigning flexible beats.
    used = {}
    for beat in sorted(checked, key=lambda item: len(item["eligible_shot_ids"])):
        beat["scenes"] = _coverage(beat, beat["candidates"], shots, used, beat["estimated_start_ms"])
    plan = {"schema_version": 1, "provenance": provenance, "language": "ar", "dialect": dialect,
            "voice_style": style, "target_duration_ms": duration, "timing_status": "provisional",
            "beats": checked}
    require(len(spoken_text(plan).encode("utf-8")) <= MAX_TEXT_BYTES, "Spoken script exceeds the size limit.")
    return plan


def spoken_text(plan: dict) -> str:
    return "\n".join(beat["text"] for beat in plan["beats"])


def _snapshot(root: Path, fingerprint: str) -> Path:
    return safe_child(root, f".script-planning/{fingerprint}.json")


def published_script(root: Path, state: dict) -> dict | None:
    """Materialize views from the committed snapshot, repairing interrupted copies."""
    record = state["steps"].get("script")
    if not record or record["tool_version"] != VERSION:
        return None
    snapshot = _snapshot(root, record["output_digest"])
    data = manifest_bytes(snapshot)
    require(digest(data) == record["output_digest"], "Prepared script snapshot checksum mismatch.")
    plan = load_json(snapshot)
    for name, content in (("script.json", data), ("script.txt", (spoken_text(plan) + "\n").encode()),
                          ("voice-style.txt", (plan["voice_style"] + "\n").encode())):
        path = safe_child(root, name)
        if manifest_bytes(path) != content:
            atomic_bytes(path, content)
    return plan


def prepare_script(root: Path, path: Path) -> dict:
    with job_lock(root):
        state = load_state(root)
        require(state["mode"] == "production", "Script planning requires a production job.")
        steps = state["steps"]
        try:
            require(steps.get("research", {}).get("tool_version") == SOURCING_VERSION
                    and steps.get("shots", {}).get("tool_version") == SHOTS_VERSION,
                    "Import verified research and reviewed shot labels before preparing a script.")
            verify_published(root, state)
            payload = load_json(path)
            require(payload.get("provenance") == "real", "Fixture scripts are ineligible for production.")
            research = load_json(safe_child(root, ARTIFACTS["research"]))
            validate_research(research, DEFAULT_LIMITS)
            observations = load_json(safe_child(root, SHOTS_ARTIFACT))
            footage = load_json(safe_child(root, ARTIFACTS["footage"]))
            asset_hashes = {asset["id"]: asset["sha256"] for asset in footage["assets"]}
            for shot in observations["shots"]:
                shot["asset_sha256"] = asset_hashes[shot["asset_id"]]
            plan = build_plan(payload, research, observations)
            plan["evidence_digests"] = {
                name: steps[name]["output_digest"] for name in ("research", "footage", "shots")
            }
            data = json_bytes(plan)
            require(len(data) <= 2 * 1024 * 1024, "Prepared script exceeds the JSON size limit.")
        except (JobError, OSError, UnicodeError) as exc:
            blocker = {"step": "script", "code": "invalid_script_plan", "message": str(exc), "action": ACTION}
            if state["blocker"] is None or state["blocker"]["step"] == "script":
                if state["blocker"] != blocker:
                    save_state(root, {**state, "blocker": blocker})
            raise JobError(f"{exc} {ACTION}") from exc
        fingerprint = digest(data)
        snapshot = _snapshot(root, fingerprint)
        if manifest_bytes(snapshot) != data:
            atomic_bytes(snapshot, data)
        updated = record_step(state, "script", digest(json_bytes(payload)), fingerprint, VERSION)
        updated, request = stage_voice_request(root, updated, spoken_text(plan), plan["voice_style"], fingerprint)
        blocker = state["blocker"]
        if blocker and blocker["step"] != "script":
            step = blocker["step"]
            if step not in state["steps"] or step in updated["steps"]:
                updated = {**updated, "blocker": blocker}
        elif updated["blocker"] and updated["blocker"]["step"] == "script":
            updated = {**updated, "blocker": None}
        if updated != state:
            save_state(root, updated)
        published_script(root, updated)
        return {"artifact": "script.json", "script_file": "script.txt", "style_file": "voice-style.txt",
                "job_id": root.name, "status": updated["status"], "timing_status": plan["timing_status"],
                "request": request,
                "action": "Generate the exact script in Google AI Studio using the supplied style, "
                          "then run import-voice with the PCM WAV and --request-id."}
