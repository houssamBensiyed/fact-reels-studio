"""Phase 04 fixtures exercise real FFmpeg and simulated production state."""
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reelstudio import footage_index, jobs, shots, sourcing


def make_fixture(path: Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error",
                    "-f", "lavfi", "-i", "color=black:s=192x108:r=10:d=1",
                    "-f", "lavfi", "-i", "color=white:s=192x108:r=10:d=1",
                    "-f", "lavfi", "-i", "color=black:s=192x108:r=10:d=1",
                    "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                    "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True, timeout=15)


class FootageIntelligenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(prefix="phase04-fixture-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.base = Path(cls.temp.name)
        cls.fixture = cls.base / "synthetic-cuts.mp4"
        make_fixture(cls.fixture)
        cls.cache = cls.base / "index"
        cls.index = footage_index.build_index(cls.fixture, cls.cache)

    def test_hard_cuts_match_actual_frame_times_and_cover_video(self):
        self.assertEqual(self.index["duration_ms"], 3000)
        self.assertEqual(self.index["shots"], [{"start_ms": 0, "end_ms": 1000},
                                               {"start_ms": 1000, "end_ms": 2000},
                                               {"start_ms": 2000, "end_ms": 3000}])
        times = [frame["timestamp_ms"] for frame in self.index["frames"]]
        self.assertEqual(times, sorted(set(times)))
        self.assertLessEqual(len(times), 24)
        self.assertTrue(all(0 <= time < 3000 and time % 100 == 0 for time in times))
        self.assertGreater((self.cache / self.index["key"] / "contact.jpg").stat().st_size, 1000)

    def test_positive_native_timestamp_offset_keeps_source_relative_cuts(self):
        shifted = self.base / "synthetic-offset.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(self.fixture), "-c", "copy",
                        "-output_ts_offset", "1.75", str(shifted)],
                       check=True, capture_output=True, timeout=15)
        indexed = footage_index.build_index(shifted, self.cache)
        self.assertGreater(indexed["first_pts"], 0)
        self.assertEqual(indexed["shots"], self.index["shots"])
        self.assertEqual(indexed["sheet_sha256"], self.index["sheet_sha256"])
        for frame, original in zip(indexed["frames"], self.index["frames"], strict=True):
            self.assertEqual(frame["timestamp_ms"], original["timestamp_ms"])
            self.assertEqual(frame["pts"] - original["pts"], indexed["first_pts"])

    def test_refinement_clamps_and_preserves_source_time(self):
        refined = footage_index.build_index(self.fixture, self.cache, start_ms=2350, end_ms=3500)
        self.assertEqual(refined["range"], {"start_ms": 2350, "end_ms": 3000})
        self.assertEqual(refined["shots"], [])
        self.assertEqual([frame["timestamp_ms"] for frame in refined["frames"]],
                         [2400, 2500, 2600, 2700, 2800, 2900])
        lower = footage_index.build_index(self.fixture, self.cache, start_ms=-400, end_ms=400)
        self.assertEqual(lower["range"], {"start_ms": 0, "end_ms": 400})
        for bounds in ({"start_ms": 3000, "end_ms": 4000}, {"start_ms": 1000},
                       {"start_ms": 2500, "end_ms": 2000}):
            with self.subTest(bounds=bounds), self.assertRaises(jobs.JobError):
                footage_index.build_index(self.fixture, self.cache, **bounds)

    def test_cache_reuses_unchanged_artifacts_and_invalidates_on_inputs(self):
        key = self.index["key"]
        sheet = self.cache / key / "contact.jpg"
        before = sheet.stat().st_mtime_ns
        self.assertEqual(footage_index.build_index(self.fixture, self.cache), self.index)
        self.assertEqual(sheet.stat().st_mtime_ns, before)
        window = footage_index.build_index(self.fixture, self.cache, start_ms=0, end_ms=600)
        self.assertNotEqual(window["key"], key)
        changed = self.base / "synthetic-changed.mp4"
        changed.write_bytes(self.fixture.read_bytes() + b"\0\0\0\x08free")
        new = footage_index.build_index(changed, self.cache)
        self.assertNotEqual(new["source_sha256"], self.index["source_sha256"])
        self.assertNotEqual(new["key"], key)

    def test_cache_rebuilds_a_damaged_sheet(self):
        cache = self.base / "damaged-index"
        index = footage_index.build_index(self.fixture, cache)
        path = cache / index["key"] / "contact.jpg"
        path.write_bytes(b"damaged")
        with self.assertRaises(jobs.JobError):
            footage_index.load_index(cache, index["key"])
        rebuilt = footage_index.build_index(self.fixture, cache)
        self.assertEqual(rebuilt, index)
        self.assertGreater(path.stat().st_size, 1000)

    def test_fixture_cli_marks_and_isolates_output(self):
        workspace = self.base / "fixture-cli"
        result = subprocess.run([sys.executable, "-m", "reelstudio", "--workspace", str(workspace),
                                 "index-fixture", str(self.fixture)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["provenance"], "fixture")
        self.assertTrue(Path(output["contact_sheet"]).is_relative_to(workspace / ".cache/footage-fixtures"))
        self.assertFalse((workspace / "jobs").exists())

    def setUp(self):
        temp = TemporaryDirectory(dir=self.base)
        self.addCleanup(temp.cleanup)
        self.root = jobs.new_job(Path(temp.name), "synthetic-job", mode="production")
        self.fingerprint = jobs.digest(b"test-only dependency")
        state = jobs.load_state(self.root)
        for step in ("research", "footage"):
            state = jobs.record_step(state, step, self.fingerprint, self.fingerprint, "fixture-test/1")
        jobs.save_state(self.root, state)
        asset = jobs.safe_child(self.root, "synthetic-cuts.mp4")
        asset.write_bytes(self.fixture.read_bytes())
        self.assets = {"clip-a": {"id": "clip-a", "sha256": self.index["source_sha256"],
                                  "local_file": asset.name}}
        self.payload = {"schema_version": 1, "provenance": "real", "shots": [
            {"shot_id": "dark-frame", "asset_id": "clip-a", "start_ms": 0, "end_ms": 1000,
             "observed_action": "Black fills the frame", "confidence": 0.9, "reviewed": True,
             "evidence": [{"index_key": self.index["key"], "timestamp_ms": self.index["frames"][0]["timestamp_ms"]}],
             "focal_point": [0.5, 0.5], "crop_hint": "Center the frame"}
        ]}
        self.label_path = self.root / "synthetic-labels.json"

    def test_invalid_labels_fail_closed(self):
        # The mocked clearance boundary represents a hypothetical accepted asset.
        cases = [
            ({"asset_id": "no-such-asset"}, "Unknown installed asset"),
            ({"end_ms": 3001}, "beyond the video stream"),
            ({"start_ms": True}, "Invalid half-open time range"),
            ({"observed_action": " "}, "observed action"),
            ({"confidence": float("nan")}, "Invalid confidence"),
            ({"confidence": 0.2}, "Refine or leave"),
            ({"reviewed": 1}, "review flag"),
            ({"focal_point": [1.2, 0]}, "normalized"),
            ({"evidence": [{"index_key": self.index["key"], "timestamp_ms": 999}]}, "Missing indexed frame"),
            ({"evidence": [{"index_key": "../outside", "timestamp_ms": 0}]}, "Invalid evidence index"),
            ({"evidence": [{"index_key": self.index["key"], "timestamp_ms": 1000}]}, "outside"),
            ({"provenance": "fixture"}, "Fixture shot is ineligible"),
        ]
        with patch.object(shots, "_assets", return_value=self.assets), patch.object(shots, "_cache", return_value=self.cache):
            for change, error in cases:
                with self.subTest(change=change):
                    payload = copy.deepcopy(self.payload)
                    payload["shots"][0].update(change)
                    jobs.atomic_json(self.label_path, payload)
                    with self.assertRaisesRegex(jobs.JobError, error):
                        shots.import_shots(self.root, self.label_path)
        state = jobs.load_state(self.root)
        self.assertEqual(jobs.next_gate(state), "shots")
        self.assertEqual(state["blocker"]["step"], "shots")
        self.assertFalse((self.root / shots.ARTIFACT).exists())

    def test_fixture_footage_and_fixture_labels_are_rejected(self):
        jobs.atomic_json(self.root / "footage/manifest.json", {"provenance": "fixture"})
        with self.assertRaisesRegex(jobs.JobError, "Fixture footage"):
            shots.index_footage(self.root, "clip-a")
        jobs.atomic_json(self.label_path, {**self.payload, "provenance": "fixture"})
        with patch.object(shots, "_assets", return_value=self.assets):
            with self.assertRaisesRegex(jobs.JobError, "Fixture shot labels"):
                shots.import_shots(self.root, self.label_path)

    def test_missing_sheet_blocks_completed_review_until_index_is_rebuilt(self):
        cache = self.root / "footage/index/clip-a"
        jobs.atomic_json(self.label_path, self.payload)
        # A fixture stands in for the accepted asset after the sourcing boundary.
        with patch.object(shots, "_assets", return_value=self.assets):
            result = shots.index_footage(self.root, "clip-a")
            shots.import_shots(self.root, self.label_path)
            state = jobs.load_state(self.root)
            (self.root / result["contact_sheet"]).unlink()
            with patch.object(shots, "_installed_assets", return_value=self.assets):
                with self.assertRaisesRegex(jobs.JobError, "Rebuild the relevant index"):
                    shots.verify_published_shots(self.root, state, {})
                shots.index_footage(self.root, "clip-a")
                shots.verify_published_shots(self.root, state, {})
            self.assertEqual(footage_index.load_index(cache, result["key"]), self.index)

    def test_mixed_fixture_asset_provenance_is_rejected(self):
        from test_sourcing import footage_fixture
        manifest = footage_fixture(self.fixture) | {"provenance": "real"}
        manifest["assets"][0]["provenance"] = "fixture"
        jobs.atomic_json(self.label_path, manifest)
        with self.assertRaisesRegex(jobs.JobError, "provenance conflicts"):
            sourcing.import_input(self.root, "footage", self.label_path, sourcing.DEFAULT_LIMITS)
        with self.assertRaisesRegex(jobs.JobError, "provenance conflicts"):
            shots._installed_assets(manifest)

    def test_review_import_search_recovery_and_invalidation(self):
        pending = {**self.payload["shots"][0], "shot_id": "pending-label", "confidence": 0.5, "reviewed": False}
        self.payload["shots"].append(pending)
        jobs.atomic_json(self.label_path, self.payload)
        with patch.object(shots, "_assets", return_value=self.assets), patch.object(shots, "_cache", return_value=self.cache):
            with patch.object(shots, "published_shots", side_effect=OSError("interrupted alias publication")):
                with self.assertRaisesRegex(OSError, "interrupted alias"):
                    shots.import_shots(self.root, self.label_path)
            state = jobs.load_state(self.root)
            self.assertEqual(state["status"], "footage_ready")
            self.assertEqual(jobs.next_gate(state), "script")
            result = shots.search_shots(self.root, action="BLACK", asset_id="clip-a", evidence_key=self.index["key"])
            self.assertEqual([shot["shot_id"] for shot in result["shots"]], ["dark-frame"])
            self.assertEqual(result["shots"][0]["evidence"][0]["sheet_sha256"], self.index["sheet_sha256"])
            self.assertEqual(len(shots.search_shots(self.root, review="pending")["shots"]), 1)
            self.assertEqual(len(shots.search_shots(self.root, action="absent")["shots"]), 0)
            self.assertEqual(shots.import_shots(self.root, self.label_path)["pending"], 1)
            self.assertEqual(jobs.load_state(self.root), state)
            changed = jobs.digest(b"different footage")
            jobs.save_state(self.root, jobs.record_step(state, "footage", changed, changed, "fixture-test/1"))
            with self.assertRaisesRegex(jobs.JobError, "Import reviewed shot labels"):
                shots.search_shots(self.root)

    def test_index_footage_binds_build_to_installed_checksum(self):
        with patch.object(shots, "_assets", return_value=self.assets):
            result = shots.index_footage(self.root, "clip-a")
            self.assertEqual(result["asset_id"], "clip-a")
            self.assertTrue((self.root / result["contact_sheet"]).is_file())
            (self.root / "synthetic-cuts.mp4").write_bytes(b"changed fixture")
            with self.assertRaisesRegex(jobs.JobError, "checksum mismatch"):
                shots.index_footage(self.root, "clip-a")
