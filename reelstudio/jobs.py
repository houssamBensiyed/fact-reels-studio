"""Starter-only job store. Phase 01 adds locking and generalized dependency invalidation."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone

JOB_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")

class JobError(Exception):
    pass

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def safe_child(parent: Path, name: str) -> Path:
    candidate = parent / name
    if candidate.is_symlink() or not candidate.resolve().is_relative_to(parent.resolve()):
        raise JobError(f"Unsafe path: {candidate}")
    return candidate

def job_dir(workspace: Path, job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id):
        raise JobError("Job ID must be 1-64 letters, digits, underscores or hyphens, starting with a letter/digit.")
    return safe_child(safe_child(workspace, "jobs"), job_id)

def atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise JobError(f"Refusing symlink: {path}")
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def atomic_json(path: Path, payload: dict) -> None:
    atomic_bytes(path, (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))

def load_json(path: Path) -> dict:
    if path.is_symlink():
        raise JobError(f"Refusing symlink: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JobError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise JobError(f"Invalid object: {path}")
    return payload

def new_job(workspace: Path, job_id: str) -> Path:
    root = job_dir(workspace, job_id)
    try:
        root.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise JobError(f"Job already exists: {job_id}; use status or resume.") from exc
    atomic_json(root / "state.json", {
        "schema_version": 1, "job_id": job_id, "status": "draft", "request_id": None,
        "voice": None, "updated_at": utc_now(),
    })
    return root

def load_state(root: Path) -> dict:
    state = load_json(root / "state.json")
    if state.get("schema_version") != 1 or state.get("job_id") != root.name:
        raise JobError("Unsupported or inconsistent starter job state")
    if state.get("status") not in {"draft", "awaiting_voice", "voice_ready"}:
        raise JobError("Invalid starter job status")
    request_id = state.get("request_id")
    if state["status"] == "draft":
        if request_id is not None or state.get("voice") is not None:
            raise JobError("Draft state contains unexpected voice data")
    else:
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{64}", request_id):
            raise JobError("Invalid active voice request ID")
        if state["status"] == "voice_ready" and not isinstance(state.get("voice"), dict):
            raise JobError("Voice-ready state has no voice metadata")
        if state["status"] == "awaiting_voice" and state.get("voice") is not None:
            raise JobError("Awaiting-voice state has unexpected voice data")
    return state

def save_state(root: Path, state: dict) -> None:
    state = {**state, "updated_at": utc_now()}
    atomic_json(root / "state.json", state)
