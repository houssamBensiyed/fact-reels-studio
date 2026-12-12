"""Manual voice provider and immutable, request-bound recording imports."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import Protocol
import wave

from .jobs import (JobError, atomic_bytes, atomic_json, digest, initial_state,
                   is_digest, job_lock, load_json, load_state, record_step,
                   safe_child, save_state, unique_keys)

MAX_TEXT_BYTES = 64 * 1024
MAX_WAV_BYTES = 50 * 1024 * 1024
FFMPEG_TIMEOUT = 30
FORMATS = {".mp3": "mp3", ".m4a": "mov", ".aac": "aac", ".flac": "flac", ".ogg": "ogg", ".opus": "ogg"}
MANUAL_VERSION = "manual/1"


class VoiceInputError(JobError):
    def __init__(self, message: str, *, code: str = "invalid_audio",
                 action: str = "Supply a complete PCM WAV for the active request."):
        super().__init__(message)
        self.code = code
        self.action = action


def read_file(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise JobError(f"Expected a regular file: {path}")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise JobError(f"File exceeds {limit} bytes: {path}")
    return data


def text_input(path: Path) -> str:
    text = read_file(path, MAX_TEXT_BYTES).decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise JobError("Empty script/style")
    return text


def fingerprint(script: str, style: str, script_sha256: str | None = None) -> str:
    binding = {"script": script, "style": style, "provider": "manual"}
    if script_sha256 is not None:
        binding["script_sha256"] = script_sha256
    payload = json.dumps(binding, ensure_ascii=False, sort_keys=True)
    return digest(payload.encode("utf-8"))


def request_dir(root: Path, request_id: str) -> Path:
    if not is_digest(request_id):
        raise JobError("Invalid voice request ID")
    return safe_child(root, f"voice/{request_id}")


def recording_path(request_id: str, sha256: str) -> str:
    return f"voice/{request_id}/recordings/{sha256}/voiceover.wav"


def inspect_wav(data: bytes) -> dict:
    try:
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE" or len(data) < 12:
            raise JobError("Invalid PCM WAV header")
        end = struct.unpack_from("<I", data, 4)[0] + 8
        if end > len(data) or end < 12:
            raise JobError("Truncated WAV container")
        if end != len(data):
            raise JobError("Unexpected data after WAV container")
        cursor = 12
        found = {}
        while cursor < end:
            if cursor + 8 > end:
                raise JobError("Truncated WAV chunk header")
            chunk, size = struct.unpack_from("<4sI", data, cursor)
            start = cursor + 8
            cursor = start + size
            if cursor > end:
                raise JobError("Truncated WAV data")
            if chunk in (b"fmt ", b"data"):
                if chunk in found:
                    raise JobError("Duplicate WAV format or data chunk")
                found[chunk] = (start, size)
            # Python's WAV writer omits the final pad for odd-width mono data.
            if cursor < end:
                cursor += size % 2
        if b"fmt " not in found or b"data" not in found or found[b"fmt "][1] < 16:
            raise JobError("Missing WAV format or data")
        _, _, _, byte_rate, block_size, bits = struct.unpack_from("<HHIIHH", data, found[b"fmt "][0])
        with wave.open(io.BytesIO(data), "rb") as reader:
            frames, rate = reader.getnframes(), reader.getframerate()
            channels, width = reader.getnchannels(), reader.getsampwidth()
            if rate < 8000 or rate > 192000 or channels not in (1, 2) or width not in (1, 2, 3, 4):
                raise JobError("Unsupported PCM WAV format")
            duration = frames / rate
            if not 0.1 <= duration <= 180:
                raise JobError("Expected a WAV between 0.1 and 180 seconds")
            if (block_size != channels * width or byte_rate != rate * block_size or bits != width * 8
                    or found[b"data"][1] != frames * block_size):
                raise JobError("Invalid PCM frame layout")
            return {"duration_ms": round(duration * 1000), "sample_rate": rate,
                    "channels": channels, "sample_width": width}
    except (wave.Error, EOFError, ZeroDivisionError) as exc:
        raise JobError(f"Invalid PCM WAV: {exc}") from exc


class VoiceProvider(Protocol):
    def build_request(self, script: str, style: str, script_sha256: str | None = None) -> dict: ...
    def prepare_audio(self, data: bytes, suffix: str) -> tuple[bytes, str]: ...


class ManualVoiceProvider:
    def build_request(self, script: str, style: str, script_sha256: str | None = None) -> dict:
        request_id = fingerprint(script, style, script_sha256)
        request = {"schema_version": 1, "request_id": request_id, "provider": "manual",
                   "script": script, "style": style, "expected_input": "PCM WAV",
                   "output_file": f"voice/{request_id}/voiceover.wav"}
        if script_sha256 is not None:
            request.update(schema_version=2, script_sha256=script_sha256)
        return request

    def prepare_audio(self, data: bytes, suffix: str) -> tuple[bytes, str]:
        if suffix == ".wav" or data.startswith(b"RIFF"):
            return data, MANUAL_VERSION
        if suffix not in FORMATS:
            raise VoiceInputError("Unsupported voice format; use PCM WAV, MP3, M4A, AAC, FLAC, Ogg or Opus.")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise VoiceInputError("FFmpeg is required to normalize this audio format.", code="missing_ffmpeg",
                                  action="Install FFmpeg on PATH or export a PCM WAV and retry the import.")
        try:
            version = subprocess.run([ffmpeg, "-version"], capture_output=True, check=True,
                                     timeout=5).stdout.decode("utf-8", errors="replace").splitlines()[0]
            with tempfile.TemporaryDirectory(prefix="reelstudio-voice-") as directory:
                source, output = Path(directory) / "input", Path(directory) / "output.wav"
                source.write_bytes(data)
                subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                                "-protocol_whitelist", "file", "-f", FORMATS[suffix], "-i", str(source),
                                "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1",
                                "-t", "181", "-fs", str(MAX_WAV_BYTES), "-c:a", "pcm_s16le",
                                "-ar", "48000", "-ac", "1", "-f", "wav", str(output)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=True, timeout=FFMPEG_TIMEOUT)
                return read_file(output, MAX_WAV_BYTES), version
        except subprocess.TimeoutExpired as exc:
            raise VoiceInputError("FFmpeg voice normalization timed out.", code="ffmpeg_timeout") from exc
        except (subprocess.CalledProcessError, OSError, IndexError) as exc:
            raise VoiceInputError("FFmpeg could not normalize the supplied audio.") from exc


MANUAL: VoiceProvider = ManualVoiceProvider()


def production_script(root: Path, state: dict) -> tuple[str, str | None]:
    if not {"script", "shots"} <= state["steps"].keys():
        raise JobError("Production voice requires completed research, reviewed shots and a prepared script; run resume.")
    from .script_planning import published_script, spoken_text
    prepared = published_script(root, state)
    if prepared is not None:
        return spoken_text(prepared), prepared["voice_style"]
    path = safe_child(root, "script.json")
    artifact = read_file(path, 2 * MAX_TEXT_BYTES)
    if digest(artifact) != state["steps"]["script"]["output_digest"]:
        raise JobError("Prepared script checksum mismatch; rerun the script gate before requesting or importing voice.")
    # The script gate owns claim and shot eligibility. The voice gate binds its exact spoken text.
    try:
        beats = json.loads(artifact.decode("utf-8"), object_pairs_hook=unique_keys)["beats"]
        if not isinstance(beats, list) or not beats:
            raise ValueError
        text = "\n".join(beat["text"] for beat in beats).strip()
        if not text or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError
        return text, None
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise JobError("Invalid prepared script; expected a list of beats with spoken text.") from exc


def read_request(root: Path, request_id: str) -> dict:
    folder = request_dir(root, request_id)
    payload = load_json(safe_child(folder, "request.json"))
    if (not isinstance(payload.get("script"), str) or not payload["script"].strip()
            or not isinstance(payload.get("style"), str) or not payload["style"].strip()
            or any(len(payload[key].encode("utf-8")) > MAX_TEXT_BYTES for key in ("script", "style"))
            or payload.get("provider") != "manual"):
        raise JobError("Invalid voice request manifest")
    script_sha256 = payload.get("script_sha256")
    if "script_sha256" in payload and not is_digest(script_sha256):
        raise JobError("Invalid prepared script digest in voice request")
    expected = MANUAL.build_request(payload["script"], payload["style"], script_sha256)
    if expected["request_id"] != request_id:
        raise JobError("Voice request integrity check failed")
    # Starter manifests did not declare a version. Their shape and fingerprint are otherwise identical.
    if "schema_version" not in payload and script_sha256 is None:
        expected.pop("schema_version")
    elif type(payload.get("schema_version")) is not int:
        raise JobError("Invalid voice request schema")
    if payload != expected:
        raise JobError("Unsupported or corrupted voice request manifest")
    return payload


def validate_voice_state(root: Path, state: dict) -> None:
    request_id = state["request_id"]
    if request_id is None:
        return
    request = read_request(root, request_id)
    from .script_planning import VERSION
    script = state["steps"].get("script", {})
    expected_binding = script["output_digest"] if script.get("tool_version") == VERSION else None
    if request.get("script_sha256") != expected_binding:
        raise JobError("Voice request is bound to a different prepared script.")
    if state["steps"]["request_voice"]["input_digest"] != request_id:
        raise JobError("Voice request input digest mismatch")
    voice = state["voice"]
    if voice is None:
        return
    expected = {f"voice/{request_id}/voiceover.wav", recording_path(request_id, voice["sha256"])}
    if voice["path"] not in expected or voice.get("transcript_verified") is not False:
        raise JobError("Invalid recording path or transcript verification flag")
    data = read_file(safe_child(root, voice["path"]), MAX_WAV_BYTES)
    if digest(data) != voice["sha256"]:
        raise JobError("Voice recording checksum mismatch; restore the recorded artifact from backup.")
    if any(type(voice.get(key)) is not int or voice[key] != value for key, value in inspect_wav(data).items()):
        raise JobError("Voice recording metadata mismatch")


def upgrade_starter(root: Path, old: dict) -> dict:
    state = initial_state(root.name, "demo")
    state["updated_at"] = old.get("updated_at")
    status, request_id, voice = old.get("status"), old.get("request_id"), old.get("voice")
    if old.get("job_id") != root.name or not {"request_id", "voice"} <= old.keys():
        raise JobError("Inconsistent starter job state")
    if status in ("awaiting_voice", "voice_ready") and is_digest(request_id):
        state = record_step(state, "request_voice", request_id, request_id, MANUAL_VERSION)
        if status == "voice_ready" and isinstance(voice, dict) and is_digest(voice.get("sha256")):
            state = record_step(state, "import_voice", voice["sha256"], voice["sha256"], MANUAL_VERSION)
            state["voice"] = voice
        elif status != "awaiting_voice" or voice is not None:
            raise JobError("Invalid starter voice metadata")
    elif status != "draft" or request_id is not None or voice is not None:
        raise JobError("Invalid starter job state")
    return state


def stage_voice_request(root: Path, state: dict, script: str, style: str,
                        script_sha256: str | None = None) -> tuple[dict, dict]:
    """Write an immutable request while the caller holds the job lock."""
    payload = MANUAL.build_request(script, style, script_sha256)
    request_id = payload["request_id"]
    target = safe_child(request_dir(root, request_id), "request.json")
    if target.exists():
        payload = read_request(root, request_id)
    else:
        atomic_json(target, payload)
    updated = record_step(state, "request_voice", request_id, request_id, MANUAL_VERSION)
    return updated, payload


def request_voice(root: Path, script_path: Path, style_path: Path) -> dict:
    with job_lock(root):
        state = load_state(root)
        from .sourcing import verify_published
        verify_published(root, state)
        prepared = production_script(root, state) if state["mode"] == "production" else None
        script, style = text_input(script_path), text_input(style_path)
        script_sha256 = None
        if prepared is not None:
            prepared_text, prepared_style = prepared
            if script != prepared_text:
                raise JobError("Voice script differs from the prepared script; use the prepared beat text.")
            if prepared_style is not None:
                if style != prepared_style:
                    raise JobError("Voice style differs from the prepared style; update it with prepare-script.")
                script_sha256 = state["steps"]["script"]["output_digest"]
        updated, payload = stage_voice_request(root, state, script, style, script_sha256)
        if updated != state:
            save_state(root, updated)
        return payload


def import_voice(root: Path, source: Path, expected_request_id: str | None = None) -> dict:
    with job_lock(root):
        state = load_state(root)
        from .sourcing import verify_published
        verify_published(root, state)
        request_id = state["request_id"]
        if request_id is None:
            raise JobError("Create a voice request first")
        if state["mode"] == "production":
            if expected_request_id is None:
                raise JobError("Production voice import requires --request-id; run resume for the active request.")
        if expected_request_id is not None and expected_request_id != request_id:
            raise JobError("The supplied request ID is stale; check the active request before importing")
        if state["mode"] == "production":
            request = read_request(root, request_id)
            script, style = production_script(root, state)
            if request["script"] != script or (style is not None and request["style"] != style):
                raise JobError("Active request script or style differs from the prepared artifact; rerun prepare-script.")
        try:
            original = read_file(source, MAX_WAV_BYTES)
            source_hash = digest(original)
            previous = state["steps"].get("import_voice")
            if previous and previous["input_digest"] == source_hash:
                if state["blocker"] and state["blocker"]["step"] == "import_voice":
                    save_state(root, {**state, "blocker": None})
                return state["voice"]
            data, tool_version = MANUAL.prepare_audio(original, source.suffix.lower())
            info = inspect_wav(data)
        except (JobError, OSError) as exc:
            error = exc if isinstance(exc, VoiceInputError) else VoiceInputError(str(exc))
            blocker = {"step": "import_voice", "code": error.code, "message": str(error), "action": error.action}
            current = state["blocker"]
            if current is None or (current["step"] == "import_voice" and current != blocker):
                save_state(root, {**state, "blocker": blocker})
            raise JobError(f"{error} {error.action}") from exc
        sha256 = digest(data)
        nominal = f"voice/{request_id}/voiceover.wav"
        target = safe_child(root, nominal)
        if target.exists() and digest(read_file(target, MAX_WAV_BYTES)) != sha256:
            target = safe_child(root, recording_path(request_id, sha256))
        if target.exists():
            if digest(read_file(target, MAX_WAV_BYTES)) != sha256:
                raise JobError("Stored recording checksum mismatch; restore the recording from backup.")
        else:
            atomic_bytes(target, data)
        metadata = {**info, "request_id": request_id, "sha256": sha256,
                    "path": target.relative_to(root).as_posix(), "transcript_verified": False}
        updated = record_step(state, "import_voice", source_hash, sha256, tool_version)
        blocker = state["blocker"]
        if blocker and blocker["step"] != "import_voice":
            step = blocker["step"]
            if step not in state["steps"] or step in updated["steps"]:
                updated = {**updated, "blocker": blocker}
        save_state(root, {**updated, "voice": metadata})
        return metadata
