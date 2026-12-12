"""Opt-in Arabic transcription and reviewed, request-bound timing imports."""
from __future__ import annotations

from difflib import SequenceMatcher
from http.client import HTTPException, HTTPSConnection
import io
import json
import os
from pathlib import Path
import secrets
import time
import unicodedata
import wave

from .jobs import (JobError, atomic_bytes, digest, is_digest, job_lock, json_bytes,
                   load_json, load_state, record_step, safe_child, save_state, unique_keys)
from .sourcing import manifest_bytes
from .voice import MAX_WAV_BYTES, read_file, read_request

VERSION = "word-alignment/2"
MAX_WORDS = 1200
GROQ_HOST = "api.groq.com"
GROQ_PATH = "/openai/v1/audio/transcriptions"
GROQ_TIMEOUT = 60
GROQ_MAX_WAV_BYTES = 25_000_000
GROQ_MAX_RESPONSE_BYTES = 512 * 1024
GROQ_FIELDS = (("model", "whisper-large-v3"), ("language", "ar"),
               ("response_format", "verbose_json"), ("temperature", "0"),
               ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment"))
OPEN_PUNCTUATION = "\"'“‘«¿¡([{"
CLOSE_PUNCTUATION = "\"'”’»)]}.,!?;:…،؛؟。！？，、"
REVIEW_ACTION = ("Listen to the active WAV and supply reviewed word timings, or import a new recording "
                 "if its spoken script differs materially.")


class AlignmentError(JobError):
    def __init__(self, message: str, *, code: str = "alignment_review_required", action: str = REVIEW_ACTION):
        super().__init__(message)
        self.code = code
        self.action = action


def comparable(text: str) -> str:
    """Normalize spelling for comparison only, retaining internal punctuation and distinct words."""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("ـ", "").translate(str.maketrans("أإآٱ", "اااا"))
    folded = "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char
                     for char in text if not unicodedata.category(char).startswith("M"))
    return folded.lstrip(OPEN_PUNCTUATION).rstrip(CLOSE_PUNCTUATION)


def _word_text(value: object) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 128
            or any(unicodedata.category(char).startswith("C") for char in value)):
        raise AlignmentError("Expected printable word text.")
    return value


def _words(value: object) -> list[dict]:
    if (not isinstance(value, list) or len(value) > MAX_WORDS
            or any(not isinstance(row, dict) for row in value)):
        raise AlignmentError(f"Expected a list of at most {MAX_WORDS} word records.")
    return value


def _numeric(value: object) -> bool:
    return type(value) in (int, float) and -1_000_000 <= value <= 1_000_000


def _segment_quality(raw_word: dict, segments: list[dict]) -> tuple[str | None, dict | None]:
    left, right = raw_word.get("start_seconds"), raw_word.get("end_seconds")
    if not (_numeric(left) and _numeric(right) and 0 <= left < right):
        return None, None
    candidates = [(index, item) for index, item in enumerate(segments)
                  if _numeric(item.get("start")) and _numeric(item.get("end"))
                  and max(left, item["start"]) < min(right, item["end"])]
    if not candidates:
        return "missing_segment_quality", None
    index, segment = max(candidates, key=lambda entry: min(right, entry[1]["end"]) - max(left, entry[1]["start"]))
    logprob, silence, ratio = [segment.get(key) for key in
                                ("avg_logprob", "no_speech_prob", "compression_ratio")]
    if not all(map(_numeric, (logprob, silence, ratio))) or not (logprob <= 0 and 0 <= silence <= 1 and ratio > 0):
        return "missing_segment_quality", {"segment_index": index}
    evidence = {"segment_index": index, "avg_logprob": logprob,
                "no_speech_prob": silence, "compression_ratio": ratio}
    if logprob <= -0.5 or silence >= 0.6 or ratio >= 2.4:
        return "low_segment_quality", evidence
    return None, evidence


def match_words(script: str, words: list[dict], duration_ms: int, *, reviewed: bool = False,
                segments: list[dict] | None = None) -> dict:
    """Return candidate exact display tokens and diagnostics for every script/voice disagreement."""
    display = [_word_text(word) for word in script.split()]
    expected = [comparable(word) for word in display]
    if not 1 <= len(expected) <= MAX_WORDS or not all(expected):
        raise AlignmentError("The script needs timed words with punctuation attached to adjacent words.")
    raw_words = [_word_text(row.get("text")).strip() for row in _words(words)]
    recognized = [(index, word, comparable(word)) for index, word in enumerate(raw_words)
                  if not word or word.strip(OPEN_PUNCTUATION + CLOSE_PUNCTUATION)]
    heard = [folded for _, _, folded in recognized]
    tokens, mismatch_spans, flags = [], [], []
    previous_end = 0
    matcher = SequenceMatcher(None, expected, heard, autojunk=False)
    for tag, i, j, k, end in matcher.get_opcodes():
        if tag != "equal":
            mismatch_spans.append({"kind": tag, "script_range": [i, j], "recognized_range": [k, end],
                                   "script_words": display[i:j],
                                   "recognized_words": [word for _, word, _ in recognized[k:end]]})
            continue
        for display_index, raw_index in zip(range(i, j), range(k, end), strict=True):
            word = words[recognized[raw_index][0]]
            quality = None
            if reviewed:
                start, stop = word.get("start_ms"), word.get("end_ms")
            else:
                left, right = word.get("start_seconds"), word.get("end_seconds")
                start, stop = [round(value * 1000) if _numeric(value) and value >= 0 else None
                               for value in (left, right)]
            if (type(start) is not int or type(stop) is not int
                    or not previous_end <= start < stop <= duration_ms):
                flags.append({"word_index": display_index, "kind": "invalid_or_overlapping_bounds",
                              "start_ms": start, "end_ms": stop})
                continue
            if not reviewed:
                issue, quality = _segment_quality(word, segments or [])
                if issue:
                    flags.append({"word_index": display_index, "kind": issue, "segment_quality": quality})
            tokens.append({"text": display[display_index], "start_ms": start, "end_ms": stop,
                           "confidence": None, "segment_quality": quality, "reviewed": reviewed})
            previous_end = stop
    return {"tokens": tokens, "mismatch_spans": mismatch_spans, "flags": flags}


def _groq_request(wav: bytes) -> dict:
    key = os.environ.get("GROQ_API_KEY", "")
    if not key or not key.isascii() or not all(33 <= ord(char) <= 126 for char in key) or len(key) > 4096:
        raise AlignmentError("Groq requires a valid GROQ_API_KEY in the process environment.",
                             code="missing_groq_key",
                             action="Set GROQ_API_KEY privately or supply reviewed word timings.")
    if len(wav) > GROQ_MAX_WAV_BYTES:
        raise AlignmentError("The WAV exceeds the 25 MB Groq upload limit used by ReelStudio.",
                             code="groq_audio_too_large")
    boundary = secrets.token_hex(24)
    fields = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
              for name, value in GROQ_FIELDS]
    fields.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\n'
                   f'Content-Type: audio/wav\r\n\r\n'.encode(), wav, f"\r\n--{boundary}--\r\n".encode()])
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json",
               "Content-Type": f"multipart/form-data; boundary={boundary}"}
    connection = HTTPSConnection(GROQ_HOST, timeout=GROQ_TIMEOUT)
    try:
        deadline = time.monotonic() + GROQ_TIMEOUT
        connection.request("POST", GROQ_PATH, body=b"".join(fields), headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            action = ("Check the configured Groq project's rate limit and retry explicitly, or use reviewed timings."
                      if response.status == 429 else
                      "Check your Groq project's access and model settings, or use reviewed timings.")
            raise AlignmentError(f"Groq transcription returned HTTP {response.status}.",
                                 code="groq_http_error", action=action)
        body = bytearray()
        while len(body) <= GROQ_MAX_RESPONSE_BYTES:
            if time.monotonic() >= deadline:
                raise TimeoutError
            chunk = response.read1(min(64 * 1024, GROQ_MAX_RESPONSE_BYTES + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
        if len(body) > GROQ_MAX_RESPONSE_BYTES:
            raise AlignmentError("Groq transcription response exceeds the 512 KiB limit.",
                                 code="groq_response_too_large")
    except TimeoutError:
        raise AlignmentError("Groq transcription timed out.", code="groq_timeout") from None
    except (HTTPException, OSError):
        raise AlignmentError("Could not complete the Groq HTTPS transcription request.",
                             code="groq_transport_error") from None
    finally:
        connection.close()
    try:
        result = json.loads(body, object_pairs_hook=unique_keys)
        if (not isinstance(result, dict) or key.encode() in body
                or json.dumps(key)[1:-1].encode() in json_bytes(result)):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise AlignmentError("Groq returned an invalid transcription response.",
                             code="groq_invalid_response") from None
    return result


def _snapshot(root: Path, fingerprint: str) -> Path:
    return safe_child(root, f".alignment/{fingerprint}.json")


def published_alignment(root: Path, state: dict) -> dict | None:
    """Verify the committed snapshot and repair the visible alignment after interruption."""
    record = state["steps"].get("align")
    if not record:
        return None
    path = _snapshot(root, record["output_digest"])
    data = manifest_bytes(path)
    if digest(data) != record["output_digest"]:
        raise JobError("Alignment snapshot checksum mismatch; rerun alignment.")
    result = load_json(path)
    voice = state["voice"]
    if (result.get("schema_version") != 1 or result.get("request_id") != state["request_id"]
            or result.get("voice_sha256") != voice["sha256"]
            or result.get("script_sha256") != state["steps"].get("script", {}).get("output_digest")
            or result.get("input_digest") != record["input_digest"]):
        raise JobError("Alignment is stale for the active voice request or recording.")
    view = safe_child(root, "alignment.json")
    if manifest_bytes(view) != data:
        atomic_bytes(view, data)
    return result


def _attempt_path(root: Path, key: str) -> Path:
    if not is_digest(key):
        raise AlignmentError("Invalid ASR input digest.")
    return safe_child(root, f".alignment/attempts/{key}.json")


def _read_attempt(root: Path, key: str, binding: dict) -> dict:
    envelope = load_json(_attempt_path(root, key))
    result = envelope.get("attempt")
    if (not isinstance(result, dict) or digest(json_bytes(result)) != envelope.get("sha256")
            or result.get("binding") != binding or result.get("input_digest") != key):
        raise AlignmentError("Cached ASR evidence is corrupt or belongs to different audio/script.")
    return result


def _wav_duration(path: Path, expected_hash: str) -> tuple[int, bytes]:
    pcm = read_file(path, MAX_WAV_BYTES)
    if digest(pcm) != expected_hash:
        raise AlignmentError("Voice recording changed during alignment; retry with the active recording.")
    with wave.open(io.BytesIO(pcm), "rb") as wav:
        return wav.getnframes() * 1000 // wav.getframerate(), pcm


def _compute_attempt(root: Path, binding: dict, request: dict, pcm: bytes,
                     duration: int, review: Path | None) -> dict:
    if review is not None:
        raw = load_json(review)
        if raw.get("provenance", "real") != "real":
            raise AlignmentError("Fixture timing reviews are ineligible for accepted alignment.")
        if (type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
                or any(raw.get(field) != binding[field] for field in ("request_id", "voice_sha256"))
                or any(not isinstance(raw.get(field), str) or not raw[field].strip()
                       or len(raw[field]) > 2000 for field in ("reviewer", "notes"))):
            raise AlignmentError("Timing review needs schema 1, the active request ID and WAV hash, reviewer and notes.")
        words = _words(raw.get("words"))
        for word in words:
            if set(word) != {"text", "start_ms", "end_ms"}:
                raise AlignmentError("Reviewed words need text, start_ms and end_ms.")
        prior = raw.get("asr_input_digest")
        evidence = _read_attempt(root, prior, binding) if prior is not None else None
        provenance = {"method": "reviewed_manual", "reviewer": raw["reviewer"], "notes": raw["notes"],
                      "asr_input_digest": prior}
        transcript = " ".join(_word_text(word["text"]) for word in words)
        key = digest(json_bytes({"binding": binding, "review": raw, "engine": VERSION}))
    else:
        provenance = {"method": "groq", "endpoint": f"https://{GROQ_HOST}{GROQ_PATH}",
                      "fields": [list(pair) for pair in GROQ_FIELDS]}
        key = digest(json_bytes({"binding": binding, "adapter": provenance, "engine": VERSION}))
        if _attempt_path(root, key).exists():
            return _read_attempt(root, key, binding)
        raw = _groq_request(pcm)
        words = [{"text": word.get("word"), "start_seconds": word.get("start"), "end_seconds": word.get("end")}
                 for word in _words(raw.get("words", []))]
        transcript = raw.get("text")
        if not isinstance(transcript, str) or raw.get("language") not in ("ar", "arabic", "Arabic"):
            raise AlignmentError("Groq returned an invalid Arabic transcription record.",
                                 code="groq_invalid_response")
        evidence = None
    segments = _words(raw.get("segments") or []) if review is None else None
    match = match_words(request["script"], words, duration, reviewed=review is not None, segments=segments)
    attempt = {**match, "binding": binding, "input_digest": key, "raw": raw, "transcript": transcript,
               "provenance": provenance, "prior_asr": evidence}
    if review is None:
        envelope = {"attempt": attempt, "sha256": digest(json_bytes(attempt))}
        _write_artifact(_attempt_path(root, key), json_bytes(envelope))
    return attempt


def _write_artifact(path: Path, data: bytes) -> None:
    if len(data) > 2 * 1024 * 1024:
        raise AlignmentError("Alignment evidence exceeds the 2 MiB limit.")
    if manifest_bytes(path) != data:
        atomic_bytes(path, data)


def align_job(root: Path, *, groq: bool = False, review: Path | None = None) -> dict:
    if groq and review is not None:
        raise JobError("Select explicit Groq upload or a reviewed timing file.")
    with job_lock(root):
        state = load_state(root)
        if state["voice"] is None:
            raise JobError("Import a recording for the active voice request before alignment.")
        if state["mode"] == "production":
            from .sourcing import verify_published
            verify_published(root, state)
        try:
            if not groq and review is None:
                existing = published_alignment(root, state)
                if existing is not None:
                    return existing
                raise AlignmentError("Specify --groq to upload the active WAV, or --review to import reviewed timings.",
                                     code="alignment_input_required")
            voice = state["voice"]
            request = read_request(root, state["request_id"])
            duration, pcm = _wav_duration(safe_child(root, voice["path"]), voice["sha256"])
            binding = {"request_id": state["request_id"], "voice_sha256": voice["sha256"],
                       "script_sha256": state["steps"].get("script", {}).get("output_digest"),
                       "duration_ms": duration}
            attempt = _compute_attempt(root, binding, request, pcm, duration, review)
            flags, mismatches = attempt["flags"], attempt["mismatch_spans"]
            if flags or mismatches:
                message = f"Alignment needs review: {len(mismatches)} mismatch span(s), {len(flags)} timing or confidence flag(s)."
                if groq:
                    message += f" Evidence: {_attempt_path(root, attempt['input_digest']).relative_to(root)}"
                raise AlignmentError(message)
            result = {**attempt, **binding, "schema_version": 1, "language": "ar", "engine": VERSION}
            data = json_bytes(result)
            fingerprint = digest(data)
            _write_artifact(_snapshot(root, fingerprint), data)
        except (JobError, OSError, UnicodeError) as exc:
            error = exc if isinstance(exc, AlignmentError) else AlignmentError(str(exc))
            blocker = {"step": "align", "code": error.code, "message": str(error), "action": error.action}
            if state["blocker"] != blocker and (not state["blocker"] or state["blocker"]["step"] == "align"):
                save_state(root, {**state, "blocker": blocker})
            raise JobError(f"{error} {error.action}") from exc
        updated = record_step(state, "align", attempt["input_digest"], fingerprint, VERSION)
        if state["blocker"] and state["blocker"]["step"] != "align":
            blocker_step = state["blocker"]["step"]
            if blocker_step not in state["steps"] or blocker_step in updated["steps"]:
                updated = {**updated, "blocker": state["blocker"]}
        elif updated["blocker"] is not None:
            updated = {**updated, "blocker": None}
        if updated != state:
            save_state(root, updated)
        return published_alignment(root, updated)
