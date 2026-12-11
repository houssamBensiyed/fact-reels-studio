"""Bind human-reviewed observations to acquired footage and indexed frames."""
from __future__ import annotations

import math
from pathlib import Path

from .footage_index import build_index, load_index
from .jobs import (JobError, atomic_bytes, digest, is_digest, job_lock, json_bytes,
                   load_json, load_state, record_step, safe_child, save_state)
from .sourcing import (ARTIFACTS, DEFAULT_LIMITS, VERSION as SOURCING_VERSION, asset_entries, hash_local, identifier,
                       manifest_bytes, require, rows, string, verify_published)

VERSION = "shots/1"
ARTIFACT = "footage/shots.json"
MAX_SHOTS = 240
MAX_EVIDENCE = 24
MIN_REVIEWED_CONFIDENCE = 0.8
REVIEW_ACTION = "Inspect the indexed frames, refine the relevant range if needed, and import reviewed shot labels."


def _snapshot(root: Path, fingerprint: str) -> Path:
    return safe_child(root, f"footage/.shot-reviews/{fingerprint}.json")


def published_shots(root: Path, state: dict) -> dict | None:
    """Recover the visible shot manifest from the committed snapshot."""
    record = state["steps"].get("shots")
    if not record or record["tool_version"] != VERSION:
        return None
    fingerprint = record["output_digest"]
    snapshot = manifest_bytes(_snapshot(root, fingerprint))
    require(digest(snapshot) == fingerprint, "Published shot snapshot checksum mismatch.")
    target = safe_child(root, ARTIFACT)
    visible = manifest_bytes(target)
    if visible != snapshot:
        known_version = visible and manifest_bytes(_snapshot(root, digest(visible))) == visible
        require(not target.exists() or known_version, "Published shot artifact checksum mismatch.")
        atomic_bytes(target, snapshot)
    return load_json(target)


def _assets(root: Path, state: dict) -> dict:
    require(state["mode"] == "production", "Shot review requires a production job.")
    require("footage" in state["steps"], "Import authorized local footage before indexing shots.")
    verify_published(root, state, check_shots=False)
    manifest = load_json(safe_child(root, ARTIFACTS["footage"]))
    assets = _installed_assets(manifest)
    require(state["steps"]["footage"]["tool_version"] == SOURCING_VERSION,
            "Reimport footage with the current sourcing workflow before indexing shots.")
    return assets


def _installed_assets(manifest: dict) -> dict:
    require(manifest.get("provenance") == "real", "Fixture footage is ineligible for production shot review.")
    return {asset["id"]: asset for asset, _, _ in asset_entries(manifest, DEFAULT_LIMITS)}


def _cache(root: Path, asset_id: str) -> Path:
    return safe_child(root, f"footage/index/{asset_id}")


def _source(root: Path, asset: dict) -> Path:
    source = safe_child(root, asset["local_file"])
    hash_local(source, asset["sha256"])
    return source


def index_footage(root: Path, asset_id: str, *, start_ms: int | None = None,
                  end_ms: int | None = None) -> dict:
    with job_lock(root):
        state = load_state(root)
        try:
            assets = _assets(root, state)
            require(identifier(asset_id, "asset") in assets, f"Unknown installed asset: {asset_id}")
            asset = assets[asset_id]
            result = build_index(_source(root, asset), _cache(root, asset_id),
                                 start_ms=start_ms, end_ms=end_ms)
            require(result["source_sha256"] == asset["sha256"], "Indexed footage checksum mismatch.")
        except (JobError, OSError, UnicodeError) as exc:
            _block_review(root, state, exc)
            raise
        return {**result, "asset_id": asset_id, "provenance": "real",
                "contact_sheet": f"footage/index/{asset_id}/{result['key']}/contact.jpg"}


def _block_review(root: Path, state: dict, exc: Exception) -> None:
    blocker = state["blocker"]
    if "footage" in state["steps"] and (not blocker or blocker["step"] == "shots"):
        updated = {"step": "shots", "code": "shot_review", "message": str(exc), "action": REVIEW_ACTION}
        if blocker != updated:
            save_state(root, {**state, "blocker": updated})


def _unit(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1 and math.isfinite(value)


def _crop_hints(shot: dict) -> dict:
    hints = {}
    focal = shot.get("focal_point")
    if focal is not None:
        require(isinstance(focal, list) and len(focal) == 2 and all(map(_unit, focal)),
                "focal_point must contain normalized x and y coordinates.")
        hints["focal_point"] = focal
    if "crop_hint" in shot:
        hints["crop_hint"] = string(shot["crop_hint"], "crop hint").strip()
    return hints


def _validate(root: Path, payload: dict, assets: dict) -> dict:
    require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1,
            "Unsupported shot label schema version.")
    require(payload.get("provenance") == "real", "Fixture shot labels are ineligible for production.")
    shots = []
    seen = set()
    sources = set()
    indexes = {}
    for shot in rows(payload.get("shots"), "shots", MAX_SHOTS):
        require(isinstance(shot, dict), "Invalid shot entry.")
        shot_id = identifier(shot.get("shot_id"), "shot")
        require(shot_id not in seen, f"Duplicate shot ID: {shot_id}")
        seen.add(shot_id)
        asset_id = identifier(shot.get("asset_id"), "asset")
        require(asset_id in assets, f"Unknown installed asset: {asset_id}")
        asset = assets[asset_id]
        require(shot.get("provenance", "real") == "real", f"Fixture shot is ineligible: {shot_id}")
        if asset_id not in sources:
            _source(root, asset)
            sources.add(asset_id)
        start, end = shot.get("start_ms"), shot.get("end_ms")
        require(type(start) is int and type(end) is int and 0 <= start < end,
                f"Invalid half-open time range for {shot_id}.")
        action = string(shot.get("observed_action"), "observed action").strip()
        confidence, reviewed = shot.get("confidence"), shot.get("reviewed")
        require(_unit(confidence) and type(reviewed) is bool, f"Invalid confidence or review flag for {shot_id}.")
        require(not reviewed or confidence >= MIN_REVIEWED_CONFIDENCE,
                f"Refine or leave {shot_id} pending. Reviewed shots require confidence of at least 0.8.")
        evidence = []
        references = set()
        for ref in rows(shot.get("evidence"), "frame evidence", MAX_EVIDENCE):
            require(isinstance(ref, dict) and is_digest(ref.get("index_key")), f"Invalid evidence index for {shot_id}.")
            key, time = ref["index_key"], ref.get("timestamp_ms")
            require(type(time) is int and start <= time < end, f"Evidence timestamp outside {shot_id}.")
            require((key, time) not in references, f"Duplicate frame evidence for {shot_id}.")
            references.add((key, time))
            address = (asset_id, key)
            if address not in indexes:
                data = load_index(_cache(root, asset_id), key)
                require(data["source_sha256"] == asset["sha256"], f"Evidence source mismatch for {shot_id}.")
                indexes[address] = (data["duration_ms"], {frame["timestamp_ms"] for frame in data["frames"]},
                                    digest(json_bytes(data)), data["sheet_sha256"])
            duration, timestamps, index_hash, sheet_hash = indexes[address]
            require(end <= duration, f"Shot {shot_id} ends beyond the video stream.")
            require(time in timestamps, f"Missing indexed frame for {shot_id} at {time} ms.")
            binding = {"index_key": key, "timestamp_ms": time, "index_sha256": index_hash,
                       "sheet_sha256": sheet_hash,
                       "contact_sheet": f"footage/index/{asset_id}/{key}/contact.jpg"}
            require(all(ref.get(field, value) == value for field, value in binding.items()),
                    f"Frame evidence changed for {shot_id}; inspect the current sheet.")
            evidence.append(binding)
        shots.append({"shot_id": shot_id, "asset_id": asset_id, "start_ms": start, "end_ms": end,
                      "observed_action": action, "confidence": confidence, "reviewed": reviewed,
                      "evidence": evidence, **_crop_hints(shot)})
    return {"schema_version": 1, "provenance": "real", "shots": shots}


def verify_published_shots(root: Path, state: dict, footage: dict | None) -> None:
    payload = published_shots(root, state)
    if payload is not None:
        require(footage is not None, "Reviewed shots require a verified footage manifest.")
        try:
            _validate(root, payload, _installed_assets(footage))
        except (JobError, OSError, UnicodeError) as exc:
            raise JobError(f"{exc} Rebuild the relevant index with index-footage and review its labels.") from exc


def import_shots(root: Path, path: Path) -> dict:
    with job_lock(root):
        state = load_state(root)
        try:
            assets = _assets(root, state)
            checked = _validate(root, load_json(path), assets)
            reviewed = sum(shot["reviewed"] for shot in checked["shots"])
            require(reviewed > 0, "At least one reviewed shot is required to complete the shots gate.")
            output = json_bytes(checked)
            require(len(output) <= 2 * 1024 * 1024, "Published shot labels exceed the JSON size limit.")
        except (JobError, OSError, UnicodeError) as exc:
            _block_review(root, state, exc)
            raise JobError(f"{exc} {REVIEW_ACTION}") from exc
        fingerprint = digest(output)
        snapshot = _snapshot(root, fingerprint)
        if manifest_bytes(snapshot) != output:
            atomic_bytes(snapshot, output)
        updated = record_step(state, "shots", fingerprint, fingerprint, VERSION)
        blocker = state["blocker"]
        updated = {**updated, "blocker": blocker if blocker and blocker["step"] != "shots" else None}
        if updated != state:
            save_state(root, updated)
        published_shots(root, updated)
        return {"artifact": ARTIFACT, "reviewed": reviewed, "pending": len(checked["shots"]) - reviewed,
                "status": updated["status"]}


def search_shots(root: Path, *, action: str | None = None, asset_id: str | None = None,
                 evidence_key: str | None = None, review: str = "reviewed") -> dict:
    require(evidence_key is None or is_digest(evidence_key), "Invalid evidence index key.")
    require(review in ("all", "pending", "reviewed"), "Invalid review filter.")
    with job_lock(root):
        state = load_state(root)
        assets = _assets(root, state)
        require(asset_id is None or asset_id in assets, f"Unknown installed asset: {asset_id}")
        payload = published_shots(root, state)
        require(payload is not None, "Import reviewed shot labels before searching.")
        shots = _validate(root, payload, assets)["shots"]
        matches = [shot for shot in shots if
                   (action is None or action.casefold() in shot["observed_action"].casefold())
                   and (asset_id is None or asset_id == shot["asset_id"])
                   and (review == "all" or shot["reviewed"] == (review == "reviewed"))
                   and (evidence_key is None or any(ref["index_key"] == evidence_key for ref in shot["evidence"]))]
        return {"provenance": "real", "shots": matches}
