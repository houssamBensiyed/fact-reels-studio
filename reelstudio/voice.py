"""Manual PCM WAV handoff: no API, browser session, or agent wait loop."""
from __future__ import annotations
import io
import json
from pathlib import Path
import wave
from .jobs import JobError, atomic_bytes, atomic_json, digest, load_json, load_state, safe_child, save_state

MAX_TEXT_BYTES = 64 * 1024
MAX_WAV_BYTES = 50 * 1024 * 1024

def text_input(path: Path) -> str:
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise JobError("Script/style exceeds starter limit")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise JobError("Empty script/style")
    return text

def fingerprint(script: str, style: str) -> str:
    payload = json.dumps({"script": script, "style": style, "provider": "manual"}, ensure_ascii=False, sort_keys=True)
    return digest(payload.encode("utf-8"))

def request_dir(root: Path, request_id: str) -> Path:
    return safe_child(safe_child(root, "voice"), request_id)

def request_voice(root: Path, script_path: Path, style_path: Path) -> dict:
    state = load_state(root)
    script, style = text_input(script_path), text_input(style_path)
    request_id = fingerprint(script, style)
    folder = request_dir(root, request_id)
    payload = {"request_id": request_id, "provider": "manual", "script": script, "style": style,
               "expected_input": "PCM WAV", "output_file": f"voice/{request_id}/voiceover.wav"}
    atomic_json(folder / "request.json", payload)
    # Repeating the exact same active request does not lose an imported voice.
    if state["request_id"] != request_id:
        save_state(root, {**state, "status": "awaiting_voice", "request_id": request_id, "voice": None})
    return payload

def inspect_wav(data: bytes) -> dict:
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            frames, rate, channels, width = w.getnframes(), w.getframerate(), w.getnchannels(), w.getsampwidth()
            if rate < 8000 or rate > 192000 or channels not in (1, 2) or width not in (1, 2, 3, 4):
                raise JobError("Unsupported PCM WAV format")
            duration = frames / rate
            if not 0.1 <= duration <= 180:
                raise JobError("Expected a WAV between 0.1 and 180 seconds")
            if len(w.readframes(frames)) != frames * channels * width:
                raise JobError("Truncated WAV data")
            return {"duration_ms": round(duration * 1000), "sample_rate": rate,
                    "channels": channels, "sample_width": width}
    except (wave.Error, EOFError, ZeroDivisionError) as exc:
        raise JobError(f"Invalid PCM WAV: {exc}") from exc

def import_voice(root: Path, source: Path, expected_request_id: str | None = None) -> dict:
    state = load_state(root)
    request_id = state.get("request_id")
    if state["status"] not in {"awaiting_voice", "voice_ready"} or not request_id:
        raise JobError("Create a voice request first")
    if expected_request_id is not None and expected_request_id != request_id:
        raise JobError("The supplied request ID is stale; check the active request before importing")
    folder = request_dir(root, request_id)
    request = load_json(folder / "request.json")
    if (request.get("request_id") != request_id or not isinstance(request.get("script"), str)
            or not isinstance(request.get("style"), str)
            or fingerprint(request["script"], request["style"]) != request_id):
        raise JobError("Voice request integrity check failed")
    if source.stat().st_size > MAX_WAV_BYTES:
        raise JobError("WAV exceeds 50 MiB starter limit")
    with source.open("rb") as handle:
        data = handle.read(MAX_WAV_BYTES + 1)
    if len(data) > MAX_WAV_BYTES:
        raise JobError("WAV exceeds 50 MiB starter limit")
    info = inspect_wav(data)
    target = safe_child(folder, "voiceover.wav")
    metadata = {**info, "request_id": request_id, "sha256": digest(data),
                "path": target.relative_to(root).as_posix(), "transcript_verified": False}
    atomic_bytes(target, data)
    save_state(root, {**state, "status": "voice_ready", "voice": metadata})
    return metadata
