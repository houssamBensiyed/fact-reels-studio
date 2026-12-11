"""Phase 01 acceptance checks using generated, synthetic audio fixtures."""
from __future__ import annotations

import concurrent.futures
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest import mock

from reelstudio import jobs, voice
from reelstudio.jobs import JobError, load_state, new_job
from reelstudio.voice import import_voice, request_voice


REPOSITORY = Path(__file__).resolve().parents[1]


def synthetic_wav(seconds: float = 1.0, value: int = 0) -> bytes:
    """Return generated PCM silence or a constant sample, never real narration."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes((value.to_bytes(2, "little", signed=True)) * int(16000 * seconds))
    return buffer.getvalue()


class FoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.root = new_job(self.workspace, "foundation01")
        self.script = self.base / "script.txt"
        self.script.write_text("تجربة صوت", encoding="utf-8")
        self.style = self.base / "style.txt"
        self.style.write_text("Conversational Arabic", encoding="utf-8")
        self.audio = self.base / "voice.wav"
        self.audio.write_bytes(synthetic_wav())

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "reelstudio", "--workspace", str(self.workspace), *args],
            cwd=REPOSITORY,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )

    def make_request(self) -> dict:
        return request_voice(self.root, self.script, self.style)

    def test_separate_process_demo_resume_and_voice_import(self) -> None:
        fresh = self.cli("new", "separate01")
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        state = json.loads(fresh.stdout)
        self.assertEqual(state["mode"], "demo")

        request = self.cli(
            "request-voice", "separate01", "--script", str(self.script), "--style", str(self.style)
        )
        self.assertEqual(request.returncode, 0, request.stderr)
        request_data = json.loads(request.stdout)
        self.assertTrue(request_data["request_id"])

        resumed = self.cli("resume", "separate01")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(json.loads(resumed.stdout)["next_gate"], "import_voice")

        imported = self.cli(
            "import-voice", "separate01", str(self.audio), "--request-id", request_data["request_id"]
        )
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(json.loads(imported.stdout)["request_id"], request_data["request_id"])

        final_resume = self.cli("resume", "separate01")
        self.assertEqual(final_resume.returncode, 0, final_resume.stderr)
        self.assertEqual(json.loads(final_resume.stdout)["next_gate"], "align")
        final_state = json.loads(self.cli("status", "separate01").stdout)
        self.assertEqual(final_state["status"], "voice_ready")
        self.assertFalse(final_state["voice"]["transcript_verified"])

    def test_production_job_starts_at_research_and_cannot_request_voice_early(self) -> None:
        created = self.cli("new", "production01", "--production")
        self.assertEqual(created.returncode, 0, created.stderr)
        state = json.loads(created.stdout)
        self.assertEqual(state["mode"], "production")
        self.assertEqual(self.cli("resume", "production01").returncode, 0)
        self.assertEqual(json.loads(self.cli("resume", "production01").stdout)["next_gate"], "research")
        blocked = self.cli(
            "request-voice", "production01", "--script", str(self.script), "--style", str(self.style)
        )
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("research", blocked.stderr.lower())

    def test_repeated_request_preserves_ready_voice_and_artifacts(self) -> None:
        request = self.make_request()
        imported = import_voice(self.root, self.audio, request["request_id"])
        state_before = (self.root / "state.json").read_bytes()
        request_path = self.root / "voice" / request["request_id"] / "request.json"
        request_before = request_path.read_bytes()
        audio_before = (self.root / imported["path"]).read_bytes()

        repeated = self.make_request()

        self.assertEqual(repeated["request_id"], request["request_id"])
        self.assertEqual(load_state(self.root)["status"], "voice_ready")
        self.assertEqual((self.root / "state.json").read_bytes(), state_before)
        self.assertEqual(request_path.read_bytes(), request_before)
        self.assertEqual((self.root / imported["path"]).read_bytes(), audio_before)

    def test_script_and_style_changes_invalidate_voice_and_reject_stale_request(self) -> None:
        first = self.make_request()
        import_voice(self.root, self.audio, first["request_id"])
        original_audio = (self.root / load_state(self.root)["voice"]["path"]).read_bytes()

        self.script.write_text("نص مختلف", encoding="utf-8")
        second = self.make_request()
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio, first["request_id"])
        self.assertEqual(original_audio, (self.root / first["output_file"]).read_bytes())

        import_voice(self.root, self.audio, second["request_id"])
        self.style.write_text("A different style", encoding="utf-8")
        third = self.make_request()
        self.assertNotEqual(second["request_id"], third["request_id"])
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")
        self.assertIsNone(load_state(self.root)["voice"])

    def test_changed_recording_is_content_hashed_and_keeps_previous_recording(self) -> None:
        request = self.make_request()
        first_metadata = import_voice(self.root, self.audio, request["request_id"])
        first_recording = (self.root / first_metadata["path"]).read_bytes()
        self.audio.write_bytes(synthetic_wav(value=25))
        second_metadata = import_voice(self.root, self.audio, request["request_id"])

        self.assertNotEqual(first_metadata["sha256"], second_metadata["sha256"])
        self.assertEqual(first_recording, (self.root / first_metadata["path"]).read_bytes())
        state = load_state(self.root)
        self.assertEqual(state["voice"]["sha256"], second_metadata["sha256"])
        self.assertNotEqual(first_metadata["path"], second_metadata["path"])

    def test_invalid_and_truncated_audio_do_not_advance_job(self) -> None:
        request = self.make_request()
        self.audio.write_bytes(b"not a WAV")
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio, request["request_id"])
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")

        self.audio.write_bytes(synthetic_wav()[:-100])
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio, request["request_id"])
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")

    def test_failed_atomic_state_replace_keeps_previous_ready_state_and_retries(self) -> None:
        initial = self.make_request()
        import_voice(self.root, self.audio, initial["request_id"])
        before = load_state(self.root)
        before_bytes = (self.root / "state.json").read_bytes()
        self.script.write_text("Edited script", encoding="utf-8")
        real_replace = jobs.os.replace

        def fail_state_replace(source: os.PathLike[str] | str, target: os.PathLike[str] | str) -> None:
            if Path(target).name == "state.json":
                raise OSError("simulated interrupted state publication")
            real_replace(source, target)

        with mock.patch.object(jobs.os, "replace", side_effect=fail_state_replace):
            with self.assertRaises(OSError):
                self.make_request()

        self.assertEqual((self.root / "state.json").read_bytes(), before_bytes)
        self.assertEqual(load_state(self.root), before)
        retry = self.make_request()
        self.assertNotEqual(retry["request_id"], initial["request_id"])
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")

    def test_process_exit_before_recording_commit_preserves_previous_state(self) -> None:
        request = self.make_request()
        original = import_voice(self.root, self.audio, request["request_id"])
        self.audio.write_bytes(synthetic_wav(value=30))
        crash = """
import os
from pathlib import Path
import sys
from reelstudio import jobs, voice

replace = jobs.os.replace
def interrupt(source, target):
    if Path(target).name == "state.json":
        os._exit(37)
    replace(source, target)

jobs.os.replace = interrupt
voice.import_voice(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
"""
        process = subprocess.run(
            [sys.executable, "-c", crash, str(self.root), str(self.audio), request["request_id"]],
            cwd=REPOSITORY, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(process.returncode, 37, process.stderr)
        self.assertEqual(load_state(self.root)["voice"], original)
        retry = self.cli("import-voice", self.root.name, str(self.audio))
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertNotEqual(load_state(self.root)["voice"]["sha256"], original["sha256"])

    def test_downstream_invalidation_and_production_request_id_gate(self) -> None:
        root = new_job(self.workspace, "production", mode="production")

        def complete(state, *steps):
            for step in steps:
                fingerprint = jobs.digest(step.encode())
                state = jobs.record_step(state, step, fingerprint, fingerprint, "synthetic-test/1")
            return state

        def save(state):
            with jobs.job_lock(root):
                jobs.save_state(root, state)

        script_artifact = root / "script.json"
        jobs.atomic_json(script_artifact, {"beats": [{"text": self.script.read_text(encoding="utf-8")}]})
        prepared = jobs.digest(script_artifact.read_bytes())
        state = complete(load_state(root), "research", "footage", "shots")
        save(jobs.record_step(state, "script", prepared, prepared, "synthetic-test/1"))
        mismatched = self.base / "unprepared.txt"
        mismatched.write_text("Unprepared text", encoding="utf-8")
        with self.assertRaisesRegex(JobError, "differs from the prepared script"):
            request_voice(root, mismatched, self.style)
        request = request_voice(root, self.script, self.style)
        with self.assertRaisesRegex(JobError, "--request-id"):
            import_voice(root, self.audio)
        first = import_voice(root, self.audio, request["request_id"])
        save(complete(load_state(root), "align", "timeline", "preview", "qc", "export"))
        before = (root / "state.json").read_bytes()
        self.assertEqual(import_voice(root, self.audio, request["request_id"]), first)
        self.assertEqual((root / "state.json").read_bytes(), before)

        self.audio.write_bytes(synthetic_wav(value=1))
        import_voice(root, self.audio, request["request_id"])
        state = load_state(root)
        self.assertEqual(set(state["steps"]), {"research", "footage", "shots", "script",
                                              "request_voice", "import_voice"})
        self.assertEqual(jobs.next_gate(state), "align")
        save(complete(state, "align", "timeline", "preview", "qc", "export"))
        self.style.write_text("Changed style", encoding="utf-8")
        request_voice(root, self.script, self.style)
        state = load_state(root)
        self.assertEqual(set(state["steps"]), {"research", "footage", "shots", "script", "request_voice"})
        self.assertEqual(state["status"], "awaiting_voice")
        self.assertTrue((root / first["path"]).is_file())

        changed = jobs.digest(b"changed footage fixture")
        state = jobs.record_step(state, "footage", changed, changed, "synthetic-test/1")
        self.assertEqual(jobs.next_gate(state), "shots")
        self.assertEqual(set(state["steps"]), {"research", "footage"})
        self.assertIsNone(state["request_id"])

    def test_starter_job_state_is_readable_and_upgraded_on_mutation(self) -> None:
        self.script.write_bytes(b"Legacy first line\r\nLegacy second line\r\n")
        request = self.make_request()
        self.assertEqual(request["script"], "Legacy first line\nLegacy second line")
        imported = import_voice(self.root, self.audio, request["request_id"])
        state_path = self.root / "state.json"
        old_state = load_state(self.root)
        old_state = {key: old_state[key] for key in ("job_id", "status", "request_id", "voice", "updated_at")}
        old_state["schema_version"] = 1
        jobs.atomic_json(state_path, old_state)
        request_path = self.root / request["output_file"]
        jobs.atomic_json(request_path.with_name("request.json"),
                         {key: value for key, value in request.items() if key != "schema_version"})

        state = load_state(self.root)
        self.assertEqual(state["schema_version"], 2)
        self.assertEqual(state["mode"], "demo")
        self.assertEqual(state["voice"], imported)
        self.assertEqual(self.make_request()["request_id"], request["request_id"])
        self.assertEqual(jobs.load_json(state_path)["schema_version"], 1)
        self.audio.write_bytes(synthetic_wav(value=2))
        import_voice(self.root, self.audio, request["request_id"])
        self.assertEqual(jobs.load_json(state_path)["schema_version"], 2)

    def test_concurrent_requests_and_imports_leave_valid_state_and_release_lock(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            requests = list(pool.map(lambda _: self.make_request(), range(6)))
        self.assertEqual({item["request_id"] for item in requests}, {requests[0]["request_id"]})

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            metadata = list(pool.map(lambda _: import_voice(self.root, self.audio, requests[0]["request_id"]), range(6)))
        self.assertEqual({item["sha256"] for item in metadata}, {metadata[0]["sha256"]})
        self.assertEqual(load_state(self.root)["status"], "voice_ready")
        # A subsequent mutation confirms no stale lock remains after concurrent work.
        self.script.write_text("New request after concurrency", encoding="utf-8")
        self.make_request()
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")

    def test_corrupt_manifest_and_symlinked_artifact_are_rejected(self) -> None:
        state_path = self.root / "state.json"
        original = state_path.read_bytes()
        state_path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(JobError):
            load_state(self.root)
        state_path.write_bytes(original)

        request = self.make_request()
        state = load_state(self.root)
        jobs.atomic_json(state_path, {**state, "status": "voice_ready"})
        with self.assertRaisesRegex(JobError, "transition"):
            load_state(self.root)
        jobs.atomic_json(state_path, state)
        metadata = import_voice(self.root, self.audio, request["request_id"])
        recording = self.root / metadata["path"]
        recording.write_bytes(synthetic_wav(value=42))
        with self.assertRaisesRegex(JobError, "checksum"):
            load_state(self.root)
        recording.write_bytes(synthetic_wav())

        request_path = self.root / "voice" / request["request_id"] / "request.json"
        external = self.base / "external-request.json"
        request_path.rename(external)
        request_path.symlink_to(external)
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio, request["request_id"])

    def test_missing_ffmpeg_has_actionable_error_for_non_wav_import(self) -> None:
        # Compressed input enters normalization; the test needs no installed codec.
        compressed = self.base / "voice.mp3"
        compressed.write_bytes(b"synthetic unsupported audio fixture")
        request = self.make_request()
        with mock.patch.object(voice.shutil, "which", return_value=None):
            with self.assertRaisesRegex(JobError, "(?i)ffmpeg"):
                import_voice(self.root, compressed, request["request_id"])
        blocker = load_state(self.root)["blocker"]
        self.assertEqual(blocker["code"], "missing_ffmpeg")
        self.assertIn("PCM WAV", blocker["action"])
        import_voice(self.root, self.audio, request["request_id"])
        self.assertIsNone(load_state(self.root)["blocker"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is not installed, so normalization cannot be exercised")
    def test_ffmpeg_normalizes_generated_mp3_to_pcm_wav(self) -> None:
        source = self.base / "synthetic.mp3"
        with wave.open(str(self.audio), "wb") as tone:
            tone.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            tone.writeframes(b"".join(
                round(5000 * math.sin(2 * math.pi * 440 * i / 16000)).to_bytes(2, "little", signed=True)
                for i in range(16000)
            ))
        encoded = subprocess.run(
            [shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "wav", "-i", str(self.audio), "-codec:a", "libmp3lame", str(source)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        request = self.make_request()
        metadata = import_voice(self.root, source, request["request_id"])
        self.assertTrue(metadata["path"].endswith(".wav"))
        with (self.root / metadata["path"]).open("rb") as audio_file:
            with wave.open(audio_file, "rb") as normalized:
                self.assertEqual(normalized.getcomptype(), "NONE")
                self.assertEqual(normalized.getsampwidth(), 2)
                self.assertEqual(normalized.getnchannels(), 1)
                self.assertEqual(normalized.getframerate(), 48000)
                self.assertAlmostEqual(normalized.getnframes(), 48000, delta=2400)
                data = normalized.readframes(normalized.getnframes())
                peak = max(abs(int.from_bytes(data[i:i+2], "little", signed=True))
                           for i in range(0, len(data), 2))
                self.assertGreater(peak, 3000)
                self.assertLess(peak, 7000)


if __name__ == "__main__":
    unittest.main()
