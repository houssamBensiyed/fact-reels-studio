"""Versioned job state, dependency records, and durable local writes."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import time

JOB_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
SHA256 = re.compile(r"[a-f0-9]{64}")
SCHEMA_VERSION = 2
LOCK_TIMEOUT = 5

# Insertion order defines resume priority. A transcript review belongs to alignment.
STEPS = {
    "research": ((), "researched"),
    "footage": ((), "draft"),
    "shots": (("footage",), "footage_ready"),
    "script": (("research", "shots"), "script_ready"),
    "request_voice": (("script",), "awaiting_voice"),
    "import_voice": (("request_voice",), "voice_ready"),
    "align": (("import_voice",), "aligned"),
    "timeline": (("align", "shots"), "timeline_ready"),
    "preview": (("timeline",), "preview_ready"),
    "qc": (("preview",), "qc_passed"),
    "export": (("qc",), "exported"),
}
DEMO_STEPS = {"request_voice", "import_voice", "align"}


class JobError(Exception):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_digest(value: object) -> bool:
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def safe_child(parent: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if (not relative.parts or relative.is_absolute() or ".." in relative.parts
            or "\\" in name or "\x00" in name or relative.as_posix() != name):
        raise JobError(f"Unsafe relative path: {name}")
    if parent.is_symlink():
        raise JobError(f"Refusing symlink: {parent}")
    candidate = parent
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise JobError(f"Refusing symlink: {candidate}")
    return candidate


def job_dir(workspace: Path, job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id):
        raise JobError("Job ID must be 1-64 letters, digits, underscores or hyphens, starting with a letter/digit.")
    if workspace.is_symlink():
        raise JobError(f"Refusing symlink: {workspace}")
    return safe_child(workspace, f"jobs/{job_id}")


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_directory(path: Path) -> None:
    if path.is_symlink():
        raise JobError(f"Refusing symlink: {path}")
    if not path.is_dir():
        ensure_directory(path.parent)
        path.mkdir(exist_ok=True)
        sync_directory(path.parent)


@contextmanager
def job_lock(root: Path):
    if not root.is_dir() or root.is_symlink():
        raise JobError(f"Job directory unavailable: {root}; check the job ID or run new.")
    lock = safe_child(root, ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise JobError(f"Invalid job lock: {lock}")
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JobError(f"Job busy: {root.name}; retry after the active command finishes.") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def atomic_bytes(path: Path, data: bytes) -> None:
    ensure_directory(path.parent)
    if path.is_symlink():
        raise JobError(f"Refusing symlink: {path}")
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        sync_directory(path.parent)
    finally:
        Path(temp).unlink(missing_ok=True)


def json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def atomic_json(path: Path, payload: dict) -> None:
    atomic_bytes(path, json_bytes(payload))


def unique_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(path: Path) -> dict:
    if not path.is_file() or path.is_symlink():
        raise JobError(f"Expected a regular JSON file: {path}")
    try:
        with path.open(encoding="utf-8") as handle:
            raw = handle.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("JSON exceeds size limit")
        payload = json.loads(raw, object_pairs_hook=unique_keys)
    except (OSError, ValueError, RecursionError) as exc:
        raise JobError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise JobError(f"Invalid JSON object: {path}")
    return payload


def initial_state(job_id: str, mode: str) -> dict:
    return {"schema_version": SCHEMA_VERSION, "job_id": job_id, "mode": mode,
            "status": "draft", "request_id": None, "voice": None, "steps": {},
            "blocker": None, "updated_at": utc_now()}


def new_job(workspace: Path, job_id: str, *, mode: str = "demo") -> Path:
    if mode not in ("demo", "production"):
        raise JobError("Mode must be demo or production")
    root = job_dir(workspace, job_id)
    ensure_directory(root)
    with job_lock(root):
        target = safe_child(root, "state.json")
        if target.exists():
            raise JobError(f"Job already exists: {job_id}; use status or resume.")
        if any(item.name != ".lock" and not item.name.startswith(".tmp-") for item in root.iterdir()):
            raise JobError("Job state is missing beside existing artifacts; restore state.json from backup.")
        atomic_json(target, initial_state(job_id, mode))
    return root


def dependencies(state: dict, step: str) -> tuple[str, ...]:
    if state["mode"] == "demo" and step == "request_voice":
        return ()
    return STEPS[step][0]


def next_gate(state: dict) -> str | None:
    allowed = DEMO_STEPS if state["mode"] == "demo" else STEPS
    for step in STEPS:
        if (step in allowed and step not in state["steps"]
                and all(dep in state["steps"] for dep in dependencies(state, step))):
            return step
    return None


def current_status(state: dict) -> str:
    steps = state["steps"]
    status = "draft"
    order = ("request_voice", "import_voice", "align") if state["mode"] == "demo" else STEPS
    for step in order:
        if step not in steps:
            break
        if step != "footage":
            status = STEPS[step][1]
    return status


def record_step(state: dict, step: str, input_digest: str, output_digest: str, tool_version: str) -> dict:
    steps = state["steps"].copy()
    if step not in STEPS or (state["mode"] == "demo" and step not in DEMO_STEPS):
        raise JobError(f"Step {step} is unavailable in {state['mode']} mode")
    deps = dependencies(state, step)
    if any(dep not in steps for dep in deps):
        raise JobError(f"Step {step} requires: {', '.join(deps)}")
    record = {"dependencies": {dep: steps[dep]["output_digest"] for dep in deps},
              "input_digest": input_digest, "output_digest": output_digest,
              "tool_version": tool_version, "status": "complete", "error": None}
    if steps.get(step) == record:
        return state
    steps[step] = record
    for name in STEPS:
        if name in steps and any(dep not in steps or steps[dep]["output_digest"] != value
                                 for dep, value in steps[name]["dependencies"].items()):
            del steps[name]
    return {**state, "steps": steps, "status": current_status({**state, "steps": steps}),
            "request_id": steps.get("request_voice", {}).get("output_digest"),
            "voice": state["voice"] if "import_voice" in steps else None,
            "blocker": None}


def validate_state(root: Path, state: dict) -> None:
    if type(state.get("schema_version")) is not int or state["schema_version"] != SCHEMA_VERSION:
        raise JobError("Unsupported job state schema; use a compatible ReelStudio version.")
    if state.get("job_id") != root.name or state.get("mode") not in ("demo", "production"):
        raise JobError("Inconsistent job ID or mode")
    try:
        timestamp = datetime.fromisoformat(state["updated_at"])
        if timestamp.tzinfo is None:
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise JobError("Invalid state timestamp") from exc
    steps = state.get("steps")
    allowed = DEMO_STEPS if state["mode"] == "demo" else STEPS
    if not isinstance(steps, dict) or any(step not in allowed for step in steps):
        raise JobError("Invalid step records")
    for step, record in steps.items():
        if (not isinstance(record, dict) or record.get("status") != "complete"
                or "error" not in record or record["error"] is not None
                or not is_digest(record.get("input_digest")) or not is_digest(record.get("output_digest"))
                or not isinstance(record.get("tool_version"), str) or not record["tool_version"]):
            raise JobError(f"Invalid step record: {step}")
    for step, record in steps.items():
        deps = dependencies(state, step)
        if (any(dep not in steps for dep in deps) or record.get("dependencies") !=
                {dep: steps[dep]["output_digest"] for dep in deps}):
            raise JobError(f"Invalid step dependencies: {step}")
    if state.get("status") != current_status(state):
        raise JobError("Invalid job state transition or status")
    if not {"request_id", "voice", "blocker"} <= state.keys():
        raise JobError("Missing job state fields")
    if state["request_id"] != steps.get("request_voice", {}).get("output_digest"):
        raise JobError("Invalid active voice request ID")
    voice = state["voice"]
    if "import_voice" in steps:
        if (not isinstance(voice, dict) or voice.get("request_id") != state["request_id"]
                or voice.get("sha256") != steps["import_voice"]["output_digest"]
                or not isinstance(voice.get("path"), str)):
            raise JobError("Invalid active voice metadata")
    elif voice is not None:
        raise JobError("Unexpected active voice metadata")
    blocker = state["blocker"]
    if blocker is not None:
        if (not isinstance(blocker, dict)
                or any(not isinstance(blocker.get(key), str) or not blocker[key]
                       for key in ("step", "code", "message", "action"))
                or blocker["step"] not in allowed):
            raise JobError("Invalid job blocker")


def load_state(root: Path) -> dict:
    path = safe_child(root, "state.json")
    if not path.exists() and root.is_dir():
        raise JobError("Job initialization was interrupted or state was lost; run new for an empty job or restore state.json.")
    state = load_json(path)
    # Voice artifact validation also supplies the explicit starter compatibility reader.
    from .voice import validate_voice_state, upgrade_starter
    if type(state.get("schema_version")) is int and state["schema_version"] == 1:
        state = upgrade_starter(root, state)
    validate_state(root, state)
    validate_voice_state(root, state)
    return state


def save_state(root: Path, state: dict) -> None:
    """Publish a state snapshot while holding job_lock, after writing its artifacts."""
    state = {**state, "updated_at": utc_now()}
    validate_state(root, state)
    atomic_json(safe_child(root, "state.json"), state)
