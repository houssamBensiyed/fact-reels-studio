"""Offline Phase 03 contracts. All sources and clips in this module are fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reelstudio import jobs, sourcing


PUBLIC = "https://example.org/"


def research_fixture():
    return {"schema_version": 1, "provenance": "fixture", "topic_id": "mock-topic",
            "topics": [{"id": "mock-topic", "title": "Synthetic topic", "native_name": "موضوع"}],
            "queries": [{"topic_id": "mock-topic", "language": "ar", "text": "موضوع اختبار"},
                        {"topic_id": "mock-topic", "language": "en", "text": "synthetic test topic"}],
            "sources": [{"id": "primary", "url": PUBLIC + "fiction", "title": "Fixture report",
                         "publisher": "Fixture institute", "kind": "primary", "date": "2025-01-01",
                         "retrieved_at": "2025-01-02"}],
            "claims": [{"id": "mock-claim", "text": "This is a synthetic claim",
                        "status": "verified", "uncertainty": "Fixture caveat",
                        "evidence": [{"source_id": "primary", "relation": "supports",
                                      "passage": "Synthetic supporting passage"}]}]}


def footage_fixture(clip):
    return {"schema_version": 1, "provenance": "fixture",
            "candidates": [{"id": "clip-a", "title": "Synthetic sample", "provider": "open_collection",
                            "source_url": PUBLIC + "clip", "status": "candidate", "retrieved_at": "2025-01-02"},
                           {"id": "clip-b", "title": "Rejected fixture", "provider": "user_supplied",
                            "source_record": "Synthetic upload", "status": "rejected",
                            "rejection_reason": "License unavailable", "retrieved_at": "2025-01-02"}],
            "assets": [{"id": "asset-a", "candidate_id": "clip-a", "author": "Fixture creator",
                        "attribution": "Synthetic test clip, CC BY 4.0",
                        "acquisition": "manual_authorized", "local_file": clip.name,
                        "sha256": jobs.digest(clip.read_bytes()),
                        "rights": {"status": "cleared", "license": "CC-BY-4.0",
                                   "conflicting_evidence": False, "commercial": True, "derivatives": True,
                                   "publication": True, "evidence_url": PUBLIC + "clip",
                                   "verified_at": "2025-01-02", "evidence": "Synthetic grant for this test",
                                   "license_url": "https://creativecommons.org/licenses/by/4.0/"},
                        "audio": {"policy": "absent"}}]}


class SourcingTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.workspace = self.folder / "workspace"
        self.clip = self.folder / "fixture.mp4"
        self.clip.write_bytes(b"synthetic fixture bytes; probe mocked except integration test")
        self.limits = sourcing.sourcing_limits()

    def write(self, payload, name="input.json"):
        path = self.folder / name
        jobs.atomic_json(path, payload)
        return path

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "reelstudio", "--workspace", str(self.workspace),
                               *map(str, args)], capture_output=True, text=True, timeout=30)

    def fake_probe(self, *extra):
        return patch("reelstudio.sourcing.probe_media", return_value={"format": {}, "streams": [
            {"codec_type": "video", "width": 64, "height": 64}, *extra]})

    def test_research_fixture_validates_on_cli(self):
        result = self.cli("validate-research", self.write(research_fixture()))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"claims": 1, "queries": 2, "provenance": "fixture"})

    def test_unsupported_or_missing_claim_evidence_rejected(self):
        for change in (lambda c: c.update(status="unverified"), lambda c: c.update(evidence=[]),
                       lambda c: c["evidence"][0].update(source_id="missing"),
                       lambda c: c["evidence"][0].update(relation="contradicts"),
                       lambda c: c["evidence"][0].pop("passage"),
                       lambda c: c.update(id="../invalid")):
            with self.subTest(change=change):
                payload = research_fixture()
                change(payload["claims"][0])
                with self.assertRaises(jobs.JobError):
                    sourcing.validate_research(payload, self.limits)

    def test_query_and_clip_limits_from_production_config(self):
        limits = self.limits | {"search_queries": 1, "candidate_clips": 1}
        config = self.write({"limits": limits}, "limited.json")
        result = self.cli("validate-research", self.write(research_fixture()), "--config", config)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("limit of 1", result.stderr)
        footage = footage_fixture(self.clip)
        footage.pop("assets")
        result = self.cli("validate-footage", self.write(footage), "--config", config)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("limit of 1", result.stderr)
        with self.assertRaises(jobs.JobError):
            sourcing.sourcing_limits(self.write({"limits": limits | {"topics": False}}))

    def test_cutoff_for_native_queries_topics_and_urls(self):
        for key, value, message in (("queries", [], "queries"),
                                    ("topics", [{"id": "../bad"}], "ID")):
            payload = research_fixture()
            payload[key] = value
            with self.assertRaisesRegex(jobs.JobError, message):
                sourcing.validate_research(payload, self.limits)
        for url in ("file:///tmp/claim", "https://127.0.0.1/evidence", "http://host.internal/",
                    "https://x@example.org/source", "https://example.org/:bad\n", "https://[bad"):
            with self.subTest(url=url), self.assertRaises(jobs.JobError):
                sourcing.web_url(url, "evidence")

    def test_rejected_clip_cannot_resolve_to_asset(self):
        payload = footage_fixture(self.clip)
        payload["assets"][0]["candidate_id"] = "clip-b"
        with self.assertRaisesRegex(jobs.JobError, "eligible candidate"):
            sourcing.asset_entries(payload, self.limits)
        del payload["candidates"][1]["rejection_reason"]
        with self.assertRaisesRegex(jobs.JobError, "rejection reason"):
            sourcing.asset_entries(payload, self.limits)

    def test_unknown_contradictory_unlicensed_rights_fail_closed(self):
        for field, value in (("status", "unknown"), ("conflicting_evidence", True),
                             ("commercial", False), ("publication", False), ("derivatives", False),
                             ("evidence_url", None), ("evidence", ""), ("license", "CC-BY-ND-4.0"),
                             ("license_url", "https://creativecommons.org/licenses/by-nc/4.0/")):
            with self.subTest(field=field):
                payload = footage_fixture(self.clip)
                payload["assets"][0]["rights"][field] = value
                with self.assertRaises(jobs.JobError):
                    sourcing.asset_entries(payload, self.limits)
        payload = footage_fixture(self.clip)
        asset = payload["assets"][0]
        asset["rights"].update(license="CC-BY-SA-3.0", license_url=sourcing.LICENSES["CC-BY-SA-3.0"])
        with self.assertRaisesRegex(jobs.JobError, "Share-alike"):
            sourcing.asset_entries(payload, self.limits)
        asset["rights"]["accept_share_alike"] = True
        self.assertEqual(len(sourcing.asset_entries(payload, self.limits)), 1)

    def test_private_permission_requires_a_review_record(self):
        payload = footage_fixture(self.clip)
        candidate = payload["candidates"][0]
        candidate.update(provider="creator_permission", source_record="Synthetic creator delivery")
        del candidate["source_url"]
        asset = payload["assets"][0]
        asset.update(acquisition="creator_delivery")
        asset["rights"].update(license="permission")
        with self.assertRaisesRegex(jobs.JobError, "permission record"):
            sourcing.asset_entries(payload, self.limits)
        asset["rights"]["permission_record"] = "Synthetic signed grant identifying raw clip and permitted use"
        with self.fake_probe():
            self.assertEqual(sourcing.validate_input("footage", self.write(payload), self.limits)["assets"], 1)

    def test_local_hash_audio_type_and_path_checks(self):
        original = footage_fixture(self.clip)
        path = self.write(original)
        with self.fake_probe():
            self.assertEqual(sourcing.validate_input("footage", path, self.limits)["assets"], 1)
        with self.fake_probe({"codec_type": "audio"}), self.assertRaisesRegex(jobs.JobError, "contains audio"):
            sourcing.validate_input("footage", path, self.limits)
        for change, message in (({"sha256": "1" * 64}, "checksum mismatch"),
                                ({"audio": {"policy": "unknown"}}, "audio rights"),
                                ({"audio": {"policy": "same_license"}}, "clearance evidence"),
                                ({"local_file": "../fixture.mp4"}, "Unsafe relative path"),
                                ({"local_file": "fixture.avi"}, "Unsupported local footage")):
            with self.subTest(change=change):
                payload = deepcopy(original)
                payload["assets"][0].update(change)
                with self.assertRaisesRegex(jobs.JobError, message):
                    sourcing.validate_input("footage", self.write(payload), self.limits)
        (self.folder / "link.mp4").symlink_to(self.clip)
        original["assets"][0]["local_file"] = "link.mp4"
        with self.assertRaisesRegex(jobs.JobError, "symlink"):
            sourcing.validate_input("footage", self.write(original), self.limits)

    def test_local_clip_size_and_probe_result(self):
        payload = footage_fixture(self.clip)
        path = self.write(payload)
        with patch.object(sourcing, "MAX_CLIP_BYTES", 10), self.assertRaisesRegex(jobs.JobError, "regular clip"):
            sourcing.validate_input("footage", path, self.limits)
        with patch("reelstudio.sourcing.probe_media", return_value={"format": {}, "streams": []}):
            with self.assertRaisesRegex(jobs.JobError, "playable video"):
                sourcing.validate_input("footage", path, self.limits)
        payload["assets"][0]["audio"] = {"policy": "discard"}
        with self.fake_probe({"codec_type": "audio"}):
            self.assertEqual(sourcing.validate_input("footage", self.write(payload), self.limits)["assets"], 1)

    def test_production_rejects_fixture_and_records_blocker(self):
        root = jobs.new_job(self.workspace, "job", mode="production")
        result = self.cli("research", "job", self.write(research_fixture()))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Fixtures are ineligible", result.stderr)
        self.assertEqual(jobs.load_state(root)["blocker"]["step"], "research")
        self.assertFalse((root / "research.json").exists())
        with self.assertRaisesRegex(jobs.JobError, "Fixtures are ineligible"):
            sourcing.import_input(root, "footage", self.write(footage_fixture(self.clip)), self.limits)
        self.assertEqual(jobs.load_state(root)["steps"], {})

    def test_real_ffmpeg_validates_synthetic_fixture_without_production_step(self):
        generated = subprocess.run([sys.executable, "examples/media_fixture.py", str(self.folder / "media")],
                                   capture_output=True, text=True, timeout=30)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        clip = self.folder / "media" / "synthetic-clip.mp4"
        payload = footage_fixture(clip)
        payload["assets"][0].update(local_file="media/synthetic-clip.mp4", audio={"policy": "discard"})
        result = self.cli("validate-footage", self.write(payload))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"candidates": 2, "assets": 1, "provenance": "fixture"})

    def test_specific_evidence_url_required(self):
        payload = footage_fixture(self.clip)
        payload["assets"][0]["rights"]["evidence_url"] = "https://creativecommons.org/licenses/by/4.0/deed.en"
        with self.assertRaisesRegex(jobs.JobError, "specific clip"):
            sourcing.asset_entries(payload, self.limits)

    def test_discovery_rejection_requires_review_and_blocks_used_asset(self):
        # Exercise production-state transitions in an isolated fixture job with a fake probe.
        root = jobs.new_job(self.workspace, "fixture-job", mode="production")
        payload = footage_fixture(self.clip) | {"provenance": "real"}
        discovery = {"schema_version": 1, "provenance": "real", "candidates": deepcopy(payload["candidates"])}
        discovery["candidates"][0].update(status="rejected", rejection_reason="Fixture rights conflict")
        sourcing.import_input(root, "discovery", self.write(discovery), self.limits)
        self.assertEqual(jobs.load_state(root)["steps"], {})
        with self.assertRaisesRegex(jobs.JobError, "recorded status"):
            sourcing.import_input(root, "footage", self.write(payload), self.limits)
        renamed = deepcopy(payload)
        renamed["candidates"][0]["id"] = "clip-renamed"
        with self.assertRaisesRegex(jobs.JobError, "ID or source conflicts"):
            sourcing.import_input(root, "footage", self.write(renamed), self.limits)
        discovery["candidates"][0]["status"] = "candidate"
        with self.assertRaisesRegex(jobs.JobError, "reviewed resolution"):
            sourcing.import_input(root, "discovery", self.write(discovery), self.limits)
        discovery["candidates"][0]["resolution"] = {"evidence": "Test resolution record", "reviewed_at": "2025-01-03"}
        sourcing.import_input(root, "discovery", self.write(discovery), self.limits)
        with self.fake_probe():
            sourcing.import_input(root, "footage", self.write(payload), self.limits)
        state = jobs.load_state(root)
        self.assertEqual(jobs.next_gate(state), "research")
        self.assertIn("footage", state["steps"])
        with jobs.job_lock(root):
            sourcing.verify_published(root, state)
        stored = root / "footage/manifest.json"
        with self.fake_probe():
            self.assertEqual(sourcing.validate_input("footage", stored, self.limits, job_root=root)["assets"], 1)
            before = (root / "state.json").read_bytes()
            sourcing.import_input(root, "footage", stored, self.limits)
            self.assertEqual(before, (root / "state.json").read_bytes())
        discovery["candidates"][0].update(status="rejected", rejection_reason="New conflicting evidence")
        sourcing.import_input(root, "discovery", self.write(discovery), self.limits)
        result = self.cli("resume", "fixture-job")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("recorded rejection", result.stderr)

    def test_publication_recovery_and_unrelated_blocker(self):
        root = jobs.new_job(self.workspace, "fixture-job", mode="production")
        payload = research_fixture() | {"provenance": "real"}
        sourcing.import_input(root, "research", self.write(payload), self.limits)
        with self.assertRaises(jobs.JobError):
            sourcing.import_input(root, "footage", self.write(footage_fixture(self.clip)), self.limits)
        target = root / "research.json"
        original = target.read_bytes()
        payload["claims"][0]["uncertainty"] = "Revised fixture caveat"
        path = self.write(payload)
        with patch.object(sourcing, "save_state", side_effect=OSError("state interrupted")):
            with self.assertRaisesRegex(OSError, "state interrupted"):
                sourcing.import_input(root, "research", path, self.limits)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.cli("resume", "fixture-job").returncode, 0)

        original_write = sourcing.atomic_bytes

        def interrupt_alias(path, data):
            if path == target:
                raise OSError("alias interrupted")
            original_write(path, data)

        with patch.object(sourcing, "atomic_bytes", side_effect=interrupt_alias):
            with self.assertRaisesRegex(OSError, "alias interrupted"):
                sourcing.import_input(root, "research", path, self.limits)
        self.assertEqual(target.read_bytes(), original)
        result = self.cli("resume", "fixture-job")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["blocker"]["step"], "footage")
        self.assertEqual(jobs.load_json(target)["claims"][0]["uncertainty"], "Revised fixture caveat")
        target.write_text("{}")
        self.assertIn("checksum mismatch", self.cli("resume", "fixture-job").stderr)
