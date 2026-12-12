import io
import tempfile
from pathlib import Path
import unittest
import wave
from reelstudio.jobs import JobError, job_dir, load_state, new_job
from reelstudio.voice import import_voice, request_voice

class StarterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.root = new_job(self.workspace, "reel01")
        self.script = self.base / "script.txt"
        self.script.write_text("\u062a\u062c\u0631\u0628\u0629 \u0635\u0648\u062a", encoding="utf-8")
        self.style = self.base / "style.txt"
        self.style.write_text("Conversational Arabic", encoding="utf-8")
        self.audio = self.base / "fixture.wav"
        with wave.open(str(self.audio), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)  # synthetic silence, NOT real narration

    def request(self):
        return request_voice(self.root, self.script, self.style)

    def test_draft_and_duplicate(self):
        self.assertEqual(load_state(self.root)["status"], "draft")
        with self.assertRaises(JobError):
            new_job(self.workspace, "reel01")

    def test_handoff_resume_idempotent(self):
        req = self.request()
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")
        info = import_voice(self.root, self.audio, req["request_id"])
        self.assertEqual(info["duration_ms"], 1000)
        self.assertFalse(info["transcript_verified"])
        self.assertTrue((self.root / info["path"]).is_file())
        self.assertEqual(self.request()["request_id"], req["request_id"])
        self.assertEqual(load_state(self.root)["status"], "voice_ready")
        self.assertEqual(load_state(self.root)["voice"]["sha256"], info["sha256"])

    def test_changed_script_invalidates_voice(self):
        first = self.request()
        import_voice(self.root, self.audio, first["request_id"])
        self.script.write_text("Changed script", encoding="utf-8")
        second = self.request()
        self.assertNotEqual(first["request_id"], second["request_id"])
        state = load_state(self.root)
        self.assertEqual(state["status"], "awaiting_voice")
        self.assertIsNone(state["voice"])
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio, first["request_id"])

    def test_invalid_audio_does_not_advance(self):
        self.request()
        self.audio.write_bytes(b"not a wave")
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio)
        self.assertEqual(load_state(self.root)["status"], "awaiting_voice")

    def test_import_requires_request(self):
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio)

    def test_reject_traversal(self):
        for bad in ("../escape", "/absolute", "", ".", "a/b"):
            with self.subTest(bad=bad), self.assertRaises(JobError):
                job_dir(self.workspace, bad)

    def test_reject_truncated_audio(self):
        self.request()
        self.audio.write_bytes(self.audio.read_bytes()[:-200])
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio)

    def test_reject_request_symlink(self):
        req = self.request()
        folder = self.root / "voice" / req["request_id"]
        target = folder / "request.json"
        elsewhere = self.base / "other.json"
        target.rename(elsewhere)
        target.symlink_to(elsewhere)
        with self.assertRaises(JobError):
            import_voice(self.root, self.audio)

if __name__ == "__main__":
    unittest.main()
