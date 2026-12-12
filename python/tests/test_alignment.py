from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from reelstudio.alignment import _groq_request, align_job, match_words, published_alignment
from reelstudio.jobs import JobError, load_state, new_job
from reelstudio.voice import import_voice, request_voice


SEGMENT = {"start": 0, "end": 1, "avg_logprob": -.1, "no_speech_prob": .01, "compression_ratio": 1.5}


class WordMatchTests(unittest.TestCase):
    def test_normalization_preserves_display_and_exact_timing(self):
        raw = [{"text": " الموج", "start_seconds": 0.05, "end_seconds": 0.32, "confidence": .9},
               {"text": " ،", "start_seconds": 0.32, "end_seconds": 0.32, "confidence": .1},
               {"text": " الان", "start_seconds": 0.32, "end_seconds": 0.44, "confidence": .91},
               {"text": " 12؟", "start_seconds": 0.50, "end_seconds": 0.66, "confidence": .92}]
        result = match_words("الْمَوْجُ، الآن ١٢؟", raw, 1000, segments=[SEGMENT])
        self.assertEqual(result["flags"], [])
        self.assertEqual(result["mismatch_spans"], [])
        self.assertEqual([token["text"] for token in result["tokens"]], ["الْمَوْجُ،", "الآن", "١٢؟"])
        self.assertEqual([token["start_ms"] for token in result["tokens"]], [50, 320, 500])
        self.assertEqual([token["end_ms"] for token in result["tokens"]], [320, 440, 660])

    def test_material_mismatch_and_missing_words_do_not_create_timestamps(self):
        raw = [{"text": word, "start_ms": index * 200, "end_ms": (index + 1) * 200}
               for index, word in enumerate(("شوف", "12", "مرة"))]
        result = match_words("شوف ١٢٣ غطسة مرة", raw, 1000, reviewed=True)
        self.assertEqual([token["text"] for token in result["tokens"]], ["شوف", "مرة"])
        self.assertEqual(result["mismatch_spans"],
                         [{"kind": "replace", "script_range": [1, 3], "recognized_range": [1, 2],
                           "script_words": ["١٢٣", "غطسة"], "recognized_words": ["12"]}])

    def test_segment_quality_inverted_overlap_and_past_end_are_flagged(self):
        raw = [{"text": word, "start_seconds": start, "end_seconds": end}
               for word, start, end in (("شوف", 0.1, 0.4), ("هذا", 0.3, 0.5),
                                        ("الموج", 0.6, 0.59), ("هنا", 0.8, 1.1))]
        result = match_words("شوف هذا الموج هنا", raw, 1000, segments=[{**SEGMENT, "avg_logprob": -1}])
        self.assertEqual([flag["kind"] for flag in result["flags"]],
                         ["low_segment_quality", "invalid_or_overlapping_bounds",
                          "invalid_or_overlapping_bounds", "invalid_or_overlapping_bounds"])


class AlignmentJobTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.root = new_job(self.base, "word-proof")
        script, style = self.base / "script.txt", self.base / "style.txt"
        script.write_text("شوف الموج، الآن", encoding="utf-8")
        style.write_text("لهجة خليجية", encoding="utf-8")
        request_voice(self.root, script, style)
        self.wav = self.base / "synthetic.wav"
        self.write_wav()
        self.voice = import_voice(self.root, self.wav)
        self.review = self.base / "review.json"
        self.review_data = {"schema_version": 1, "request_id": self.voice["request_id"],
                            "voice_sha256": self.voice["sha256"], "reviewer": "synthetic test fixture",
                            "notes": "Simulated timings for the generated WAV fixture",
                            "words": [{"text": text, "start_ms": start, "end_ms": end}
                                      for text, start, end in (("شوف", 30, 300), ("الموج", 310, 600),
                                                               ("الان", 600, 950))]}

    def write_wav(self, pattern=b"\0\0"):
        with wave.open(str(self.wav), "wb") as output:
            output.setparams((1, 2, 8000, 8000, "NONE", "not compressed"))
            output.writeframes(pattern * 8000)

    def write_review(self):
        self.review.write_text(json.dumps(self.review_data), encoding="utf-8")

    def test_reviewed_import_is_idempotent_and_repairs_view(self):
        self.write_review()
        result = align_job(self.root, review=self.review)
        state = load_state(self.root)
        self.assertEqual(state["status"], "aligned")
        self.assertEqual(result["transcript"], "شوف الموج الان")
        self.assertEqual(result["tokens"][1]["text"], "الموج،")
        self.assertTrue(result["tokens"][1]["reviewed"])
        self.assertIsNone(result["tokens"][1]["confidence"])
        (self.root / "alignment.json").unlink()
        self.assertEqual(align_job(self.root), result)
        self.assertEqual(align_job(self.root, review=self.review), result)
        self.assertEqual(load_state(self.root), state)

    def test_new_audio_invalidates_alignment_and_review_binding(self):
        self.write_review()
        align_job(self.root, review=self.review)
        self.write_wav(b"\x01\0")
        import_voice(self.root, self.wav)
        state = load_state(self.root)
        self.assertIsNone(published_alignment(self.root, state))
        self.assertEqual(state["status"], "voice_ready")
        with self.assertRaisesRegex(JobError, "active request ID and WAV hash"):
            align_job(self.root, review=self.review)
        self.assertEqual(load_state(self.root)["blocker"]["step"], "align")

    def test_cache_retains_flagged_groq_evidence_for_review(self):
        raw = {"language": "arabic", "text": "شوف الموج الان",
               "segments": [{**SEGMENT, "avg_logprob": -.75, "text": "شوف الموج الان"}],
               "words": [{"word": row["text"], "start": row["start_ms"] / 1000, "end": row["end_ms"] / 1000}
                         for row in self.review_data["words"]]}
        with patch("reelstudio.alignment._groq_request", return_value=raw) as transcribe:
            for _ in range(2):
                with self.assertRaisesRegex(JobError, "3 timing or confidence"):
                    align_job(self.root, groq=True)
            transcribe.assert_called_once_with(self.wav.read_bytes())
        paths = list((self.root / ".alignment" / "attempts").glob("*.json"))
        self.assertEqual(len(paths), 1)
        self.review_data["asr_input_digest"] = paths[0].stem
        self.write_review()
        result = align_job(self.root, review=self.review)
        self.assertEqual(result["prior_asr"]["raw"], raw)
        self.assertIsNone(load_state(self.root)["blocker"])

    def test_groq_requires_opt_in_and_uses_segment_evidence_without_word_confidence(self):
        words = [{"word": row["text"], "start": row["start_ms"] / 1000, "end": row["end_ms"] / 1000}
                 for row in self.review_data["words"]]
        raw = {"language": "arabic", "text": "شوف الموج الان", "words": words, "segments": [SEGMENT]}
        with patch("reelstudio.alignment._groq_request", return_value=raw) as transcribe:
            with self.assertRaisesRegex(JobError, "Specify --groq"):
                align_job(self.root)
            transcribe.assert_not_called()
            result = align_job(self.root, groq=True)
            self.assertEqual(align_job(self.root), result)
            self.assertEqual(align_job(self.root, groq=True), result)
            transcribe.assert_called_once()
        self.assertEqual(result["tokens"][0]["segment_quality"]["segment_index"], 0)
        self.assertIsNone(result["tokens"][0]["confidence"])
        self.assertEqual(result["raw"]["words"], words)

    def test_missing_segment_metadata_requires_review(self):
        words = [{"word": row["text"], "start": row["start_ms"] / 1000, "end": row["end_ms"] / 1000}
                 for row in self.review_data["words"]]
        raw = {"language": "arabic", "text": "شوف الموج الان", "words": words, "segments": []}
        with patch("reelstudio.alignment._groq_request", return_value=raw):
            with self.assertRaisesRegex(JobError, "3 timing or confidence"):
                align_job(self.root, groq=True)
        self.assertEqual(load_state(self.root)["status"], "voice_ready")

    def test_snapshot_reusable_after_interrupted_state_publication(self):
        self.write_review()
        with patch("reelstudio.alignment.save_state", side_effect=OSError("injected interruption")):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                align_job(self.root, review=self.review)
        self.assertEqual(load_state(self.root)["status"], "voice_ready")
        snapshots = list((self.root / ".alignment").glob("*.json"))
        self.assertEqual(len(snapshots), 1)
        original = snapshots[0].stat().st_mtime_ns
        self.assertEqual(align_job(self.root, review=self.review)["duration_ms"], 1000)
        self.assertEqual(snapshots[0].stat().st_mtime_ns, original)


class GroqTransportTests(unittest.TestCase):
    def setUp(self):
        self.key = "test-groq-key-secret"
        self.wav = b"RIFFsynthetic-test-wav"
        key_patch = patch.dict(os.environ, {"GROQ_API_KEY": self.key})
        key_patch.start()
        self.addCleanup(key_patch.stop)
        connection = patch("reelstudio.alignment.HTTPSConnection")
        self.connection = connection.start()
        self.addCleanup(connection.stop)

    def set_response(self, status, body):
        response = self.connection.return_value.getresponse.return_value
        response.status = status
        response.read1.side_effect = BytesIO(body).read1

    def test_only_wav_and_recognition_settings_uploaded(self):
        report = {"language": "arabic", "text": "الموج", "words": [], "segments": []}
        self.set_response(200, json.dumps(report).encode())
        self.assertEqual(_groq_request(self.wav), report)
        request = self.connection.return_value.request
        self.connection.assert_called_once_with("api.groq.com", timeout=60)
        self.assertEqual(request.call_args.args, ("POST", "/openai/v1/audio/transcriptions"))
        body = request.call_args.kwargs["body"]
        headers = request.call_args.kwargs["headers"]
        self.assertIn(self.wav, body)
        self.assertIn(b"whisper-large-v3", body)
        self.assertIn(b'verbose_json', body)
        self.assertEqual(body.count(b"timestamp_granularities[]"), 2)
        self.assertNotIn(b'name="prompt"', body)
        self.assertNotIn(self.key.encode(), body)
        self.assertEqual(headers["Authorization"], f"Bearer {self.key}")

    def test_missing_key_and_oversized_wav_do_not_connect(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            with self.assertRaisesRegex(JobError, "GROQ_API_KEY"):
                _groq_request(self.wav)
        with patch("reelstudio.alignment.GROQ_MAX_WAV_BYTES", 3):
            with self.assertRaisesRegex(JobError, "upload limit"):
                _groq_request(self.wav)
        self.connection.assert_not_called()

    def test_redirect_and_rate_limit_are_not_retried_and_response_body_is_private(self):
        for status in (302, 429):
            with self.subTest(status=status):
                self.connection.reset_mock()
                self.set_response(status, self.key.encode())
                with self.assertRaisesRegex(JobError, f"HTTP {status}") as ctx:
                    _groq_request(self.wav)
                self.assertNotIn(self.key, str(ctx.exception))
                self.connection.return_value.request.assert_called_once()
                self.connection.return_value.getresponse.return_value.read1.assert_not_called()

    def test_bounded_response_and_echoed_credential_are_rejected(self):
        self.set_response(200, b"a" * 10)
        with patch("reelstudio.alignment.GROQ_MAX_RESPONSE_BYTES", 8):
            with self.assertRaisesRegex(JobError, "response exceeds"):
                _groq_request(self.wav)
        self.set_response(200, json.dumps({"text": self.key}).encode())
        with self.assertRaisesRegex(JobError, "invalid transcription response") as ctx:
            _groq_request(self.wav)
        self.assertNotIn(self.key, str(ctx.exception))

    def test_timeout_does_not_repeat_upload(self):
        self.connection.return_value.getresponse.side_effect = TimeoutError(self.key)
        with self.assertRaisesRegex(JobError, "timed out") as ctx:
            _groq_request(self.wav)
        self.assertNotIn(self.key, str(ctx.exception))
        self.connection.return_value.request.assert_called_once()
