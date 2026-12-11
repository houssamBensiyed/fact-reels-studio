"""Phase 05 uses fictional claims, mocked shot observations and synthetic audio."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reelstudio import jobs, script_planning, shots, sourcing, voice
from reelstudio.__main__ import main
from test_foundation import synthetic_wav
from test_sourcing import footage_fixture, research_fixture


FIXTURE = Path(__file__).resolve().parents[1] / "examples/script-planning.fixture.json"


class ScriptPlanningTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="phase05-fixture-")
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.root = jobs.new_job(self.workspace, "fixture-only", mode="production")
        self.payload = jobs.load_json(FIXTURE)
        self.research = research_fixture()
        self.research["claims"] = [
            {**self.research["claims"][0], "id": f"fixture-{name}"}
            for name in ("layout", "approach", "deflection")
        ]
        self.observations = {"provenance": "fixture", "shots": [
            {"shot_id": f"fixture-{name}-shot", "asset_id": "asset-a", "reviewed": True,
             "confidence": 0.9, "start_ms": index * 10_000, "end_ms": (index + 1) * 10_000,
             "evidence": [{"timestamp_ms": index * 10_000 + 1000, "index_key": jobs.digest(b"fake index")}]}
            for index, name in enumerate(("layout", "approach", "deflection", "overhead"))
        ]}
        self.manifest = self.workspace / "fixture-script.json"
        self.audio = self.workspace / "synthetic-voice.wav"
        self.audio.write_bytes(synthetic_wav())

    def plan(self):
        return script_planning.build_plan(self.payload, self.research, self.observations)

    def cli(self, *args, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(["--workspace", str(self.workspace), args[0], self.root.name, *map(str, args[1:])])
        self.assertEqual(code, status, stderr.getvalue())
        return json.loads(stdout.getvalue()) if status == 0 else stderr.getvalue()

    def simulate_reviewed_inputs(self):
        # The handoff exercises production state in isolation. Neither these
        # records nor the mocked visual verification qualify as live acceptance.
        state = jobs.load_state(self.root)
        clip = self.workspace / "synthetic-placeholder.mp4"
        clip.write_bytes(b"fixture placeholder; frames and shot review are mocked")
        footage = footage_fixture(clip)
        for step, payload, artifact, version in (
            ("research", self.research, "research.json", sourcing.VERSION),
            ("footage", footage, "footage/manifest.json", sourcing.VERSION),
            ("shots", self.observations, shots.ARTIFACT, shots.VERSION),
        ):
            output = jobs.json_bytes({**payload, "provenance": "real"})
            fingerprint = jobs.digest(output)
            jobs.atomic_bytes(self.root / artifact, output)
            if step in ("research", "footage"):
                jobs.atomic_bytes(sourcing.snapshot_for(self.root, step, fingerprint), output)
            state = jobs.record_step(state, step, fingerprint, fingerprint, version)
        jobs.save_state(self.root, state)
        verification = patch.object(shots, "verify_published_shots")
        self.addCleanup(verification.stop)
        verification.start()

    def prepare(self, *, status=0):
        jobs.atomic_json(self.manifest, {**self.payload, "provenance": "real"})
        return self.cli("prepare-script", self.manifest, status=status)

    def test_fixture_plan_links_each_sentence_and_has_contiguous_provisional_timing(self):
        plan = self.plan()
        self.assertEqual(plan["provenance"], "fixture")
        self.assertEqual(plan["timing_status"], "provisional")
        end = 0
        for beat in plan["beats"]:
            for sentence in beat["sentences"]:
                self.assertEqual(bool(sentence["claim_ids"]), sentence["kind"] == "factual")
            for scene in beat["scenes"]:
                self.assertEqual(scene["estimated_start_ms"], end)
                end = scene["estimated_end_ms"]
                self.assertEqual(end - scene["estimated_start_ms"], scene["source_end_ms"] - scene["source_start_ms"])
                self.assertIn(scene["shot_id"], beat["eligible_shot_ids"])
                self.assertTrue(scene["evidence"])
        self.assertEqual(end, 35_000)

    def test_rejects_bad_sentence_and_missing_or_unsupported_claims(self):
        for edit, error in (
            ({"claim_ids": []}, "claim IDs"),
            ({"claim_ids": ["unlisted"]}, "Unknown or unsupported claim"),
            ({"text": "جملة أولى. جملة ثانية."}, "one Arabic sentence"),
            ({"kind": "framing"}, "label a sentence"),
        ):
            with self.subTest(edit=edit):
                original = self.payload
                self.payload = deepcopy(original)
                self.payload["beats"][0]["sentences"][0].update(edit)
                with self.assertRaisesRegex(jobs.JobError, f"(?i){error}"):
                    self.plan()
                self.payload = original
        self.research["claims"][2]["status"] = "unverified"
        with self.assertRaisesRegex(jobs.JobError, "Unknown or unsupported claim"):
            self.plan()

    def test_rejects_schema_order_and_mismatched_duration(self):
        for edit, error in (
            ({"schema_version": True}, "schema"),
            ({"language": "en"}, "language"),
            ({"beats": list(reversed(self.payload["beats"]))}, "in order"),
            ({"target_duration_ms": 36_000}, "sum to the target"),
            ({"target_duration_ms": 24_999}, "25–45"),
        ):
            with self.subTest(edit=edit), self.assertRaisesRegex(jobs.JobError, error):
                script_planning.build_plan(self.payload | edit, self.research, self.observations)

    def test_rejects_unknown_pending_irrelevant_and_insufficient_shots(self):
        candidate = self.payload["beats"][0]["candidates"][0]
        shot = self.observations["shots"][2]
        candidate["shot_id"] = "unlisted"
        with self.assertRaisesRegex(jobs.JobError, "Unknown or unreviewed shot"):
            self.plan()
        candidate["shot_id"] = shot["shot_id"]
        shot["reviewed"] = False
        with self.assertRaisesRegex(jobs.JobError, "Unknown or unreviewed shot"):
            self.plan()
        shot["reviewed"] = True
        candidate["visual_match"] = 1
        with self.assertRaisesRegex(jobs.JobError, "Too little relevant footage"):
            self.plan()
        candidate["visual_match"] = 3
        shot["end_ms"] = shot["start_ms"] + 7500
        with self.assertRaisesRegex(jobs.JobError, "500 ms uncovered"):
            self.plan()

    def test_ranks_and_combines_shots_without_double_counting_source_frames(self):
        shots_list = self.observations["shots"]
        shot = shots_list[2]
        shot["end_ms"] = shot["start_ms"] + 5000
        extra = {**shot, "shot_id": "fixture-short-extra", "start_ms": 24_000, "end_ms": 29_000,
                 "evidence": [{"timestamp_ms": 26_000}]}
        shots_list.append(extra)
        hook = self.payload["beats"][0]
        hook["candidates"].insert(0, {"shot_id": extra["shot_id"], "visual_match": 2, "rationale": "Extra view."})
        scenes = self.plan()["beats"][0]["scenes"]
        self.assertEqual([scene["shot_id"] for scene in scenes], [shot["shot_id"], extra["shot_id"]])
        self.assertEqual([(scene["source_start_ms"], scene["source_end_ms"]) for scene in scenes],
                         [(20_000, 25_000), (25_000, 28_000)])
        extra["end_ms"] = 27_500
        with self.assertRaisesRegex(jobs.JobError, "500 ms uncovered"):
            self.plan()

    def test_coverage_reserves_the_only_shot_available_to_a_later_beat(self):
        hook = self.payload["beats"][0]
        layout = self.observations["shots"][0]
        layout["confidence"] = 0.99
        hook["candidates"].append({"shot_id": layout["shot_id"], "visual_match": 3,
                                   "rationale": "Fixture alternative that overlaps the context."})
        plan = self.plan()
        self.assertEqual(plan["beats"][0]["eligible_shot_ids"][0], layout["shot_id"])
        self.assertEqual(plan["beats"][0]["scenes"][0]["shot_id"], "fixture-deflection-shot")
        self.assertEqual(plan["beats"][1]["scenes"][0]["shot_id"], layout["shot_id"])

    def test_production_rejects_unreviewed_inputs_and_marked_fixture_manifest(self):
        self.assertIn("Import verified research", self.prepare(status=1))
        self.assertEqual(jobs.load_state(self.root)["blocker"]["step"], "script")
        self.simulate_reviewed_inputs()
        self.assertIn("Fixture scripts", self.cli("prepare-script", FIXTURE, status=1))
        self.assertIsNone(jobs.load_state(self.root)["request_id"])

    def test_cli_manual_handoff_persists_request_and_reuses_unchanged_audio(self):
        self.simulate_reviewed_inputs()
        self.assertIn("prepare-script", self.cli("resume")["action"])
        result = self.prepare()
        request = result["request"]
        request_id = request["request_id"]
        self.assertEqual(result["status"], "awaiting_voice")
        self.assertEqual(result["timing_status"], "provisional")
        self.assertIn("Google AI Studio", result["action"])
        self.assertEqual(request["script"], (self.root / "script.txt").read_text().strip())
        self.assertEqual(request["style"], (self.root / "voice-style.txt").read_text().strip())
        self.assertEqual(request["script_sha256"], jobs.digest((self.root / "script.json").read_bytes()))
        self.assertEqual(request, self.cli("resume")["request"])
        self.assertEqual("import_voice", self.cli("resume")["next_gate"])
        script_path = self.root / "script.txt"
        style_path = self.root / "voice-style.txt"
        self.assertEqual(request, self.cli("request-voice", "--script", script_path, "--style", style_path))
        wrong_style = self.workspace / "wrong-style.txt"
        wrong_style.write_text("Different style", encoding="utf-8")
        self.assertIn("differs from the prepared style", self.cli(
            "request-voice", "--script", script_path, "--style", wrong_style, status=1))
        audio = self.cli("import-voice", self.audio, "--request-id", request_id)
        self.assertFalse(audio["transcript_verified"])
        before = (self.root / "state.json").read_bytes()
        self.assertEqual(self.prepare()["request"], request)
        self.assertEqual((self.root / "state.json").read_bytes(), before)

    def test_changes_to_style_or_evidence_invalidate_voice_and_stale_request(self):
        self.simulate_reviewed_inputs()
        for change in ("style", "research", "shots", "footage", "text"):
            with self.subTest(change=change):
                old = self.prepare()["request"]
                recording = self.cli("import-voice", self.audio, "--request-id", old["request_id"])
                if change == "style":
                    self.payload["voice_style"] += " نبرة أكثر حيوية."
                elif change == "text":
                    self.payload["beats"][0]["sentences"][1]["text"] = "خلنا نشوف وش يصير قدامنا."
                elif change == "research":
                    self.research["claims"][0]["uncertainty"] = "Revised fixture caveat."
                    revised = self.workspace / "revised-fixture-research.json"
                    jobs.atomic_json(revised, {**self.research, "provenance": "real"})
                    self.cli("research", revised)
                elif change == "footage":
                    state = jobs.load_state(self.root)
                    footage = jobs.load_json(self.root / "footage/manifest.json")
                    footage["assets"][0]["attribution"] += " Revised attribution."
                    revised = jobs.json_bytes(footage)
                    fingerprint = jobs.digest(revised)
                    jobs.atomic_bytes(sourcing.snapshot_for(self.root, "footage", fingerprint), revised)
                    shot_digest = state["steps"]["shots"]["output_digest"]
                    state = jobs.record_step(state, "footage", fingerprint, fingerprint, sourcing.VERSION)
                    self.assertEqual(jobs.next_gate(state), "shots")
                    state = jobs.record_step(state, "shots", shot_digest, shot_digest, shots.VERSION)
                    jobs.save_state(self.root, state)
                else:
                    state = jobs.load_state(self.root)
                    revised = jobs.digest(change.encode())
                    jobs.save_state(self.root, jobs.record_step(
                        state, change, revised, revised, state["steps"][change]["tool_version"]))
                if change in ("research", "shots", "footage"):
                    self.assertEqual(jobs.next_gate(jobs.load_state(self.root)), "script")
                    self.assertIsNone(jobs.load_state(self.root)["request_id"])
                request = self.prepare()["request"]
                self.assertNotEqual(old["request_id"], request["request_id"])
                self.assertIsNone(jobs.load_state(self.root)["voice"])
                self.assertIn("stale", self.cli("import-voice", self.audio, "--request-id", old["request_id"], status=1))
                self.assertTrue((self.root / recording["path"]).is_file())

    def test_interrupted_state_publication_preserves_previous_handoff_and_retry(self):
        self.simulate_reviewed_inputs()
        original = self.prepare()["request"]
        self.payload["voice_style"] += " جرّب نبرة ثانية."
        with patch.object(script_planning, "save_state", side_effect=OSError("interrupted publication")):
            self.assertIn("interrupted publication", self.prepare(status=1))
        self.assertEqual(self.cli("resume")["request"], original)
        self.assertNotEqual(self.prepare()["request"]["request_id"], original["request_id"])
        (self.root / "script.txt").unlink()
        self.cli("resume")
        self.assertTrue((self.root / "script.txt").is_file())

    def test_script_revision_preserves_unrelated_earlier_blocker(self):
        self.simulate_reviewed_inputs()
        self.prepare()
        blocker = {"step": "research", "code": "sourcing_input", "message": "Rejected fixture update.",
                   "action": "Use the accepted research or submit a corrected manifest."}
        state = jobs.load_state(self.root)
        jobs.save_state(self.root, {**state, "blocker": blocker})
        self.payload["voice_style"] += " بأسلوب أوضح."
        self.prepare()
        self.assertEqual(jobs.load_state(self.root)["blocker"], blocker)

    def test_large_valid_plan_is_accepted_by_voice_and_corrupt_request_fails_cleanly(self):
        self.simulate_reviewed_inputs()
        # Long candidate notes can make the plan much larger than its spoken text.
        for beat in self.payload["beats"]:
            shot_id = beat["candidates"][0]["shot_id"]
            shot = next(s for s in self.observations["shots"] if s["shot_id"] == shot_id)
            beat["candidates"][0]["rationale"] = "س" * 4000
            for number in range(5):
                alias = f"{shot_id}-{number}"
                self.observations["shots"].append({**shot, "shot_id": alias})
                beat["candidates"].append({"shot_id": alias, "visual_match": 1, "rationale": "س" * 4000})
        jobs.atomic_json(self.root / shots.ARTIFACT, {**self.observations, "provenance": "real"})
        request = self.prepare()["request"]
        self.assertGreater((self.root / "script.json").stat().st_size, 2 * voice.MAX_TEXT_BYTES)
        self.cli("import-voice", self.audio, "--request-id", request["request_id"])
        path = self.root / "voice" / request["request_id"] / "request.json"
        request.pop("schema_version")
        jobs.atomic_json(path, request)
        self.assertIn("Invalid voice request schema", self.cli("resume", status=1))
