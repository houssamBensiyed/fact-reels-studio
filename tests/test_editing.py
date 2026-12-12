"""Phase 06 editing. Generated clips and artificial Arabic timing are fixtures."""
from array import array
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from math import cos, pi, sin
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reelstudio import captions, delivery, jobs, timeline
from reelstudio.__main__ import main
from reelstudio.edit_render import render_timeline
from reelstudio.footage_index import _decode_times
from reelstudio.media import _tool, crop_geometry, probe_media
from test_sourcing import footage_fixture, research_fixture


class EditingTests(unittest.TestCase):
    def test_delivery_requires_matching_share_alike_metadata(self):
        with TemporaryDirectory(prefix="phase07-metadata-fixture-") as directory:
            path = Path(directory) / "metadata.json"
            payload = {"schema_version": 1, "title": "Fixture", "description": "Rights fixture",
                       "hashtags": ["#fixture"]}
            jobs.atomic_json(path, payload)
            with self.assertRaisesRegex(jobs.JobError, "CC-BY-SA-3.0 is required"):
                delivery._checked_metadata(path, "CC-BY-SA-3.0")
            jobs.atomic_json(path, payload | {"license": "CC-BY-SA-3.0"})
            metadata, checksum = delivery._checked_metadata(path, "CC-BY-SA-3.0")
            self.assertEqual(metadata["license_url"], "https://creativecommons.org/licenses/by-sa/3.0/")
            self.assertEqual(checksum, jobs.digest(path.read_bytes()))

    def test_cut_validation_rejects_gap_overlap_wrong_speed_and_bounds(self):
        cut = {"start_ms": 0, "end_ms": 100, "source_start_ms": 50, "source_end_ms": 150}
        second = {"start_ms": 100, "end_ms": 200, "source_start_ms": 0, "source_end_ms": 100}
        timeline._check_cuts([cut, second], 200)
        for edit in ({"start_ms": 101}, {"start_ms": 99}, {"source_start_ms": -1}, {"end_ms": 201}):
            with self.subTest(edit=edit), self.assertRaisesRegex(jobs.JobError, "Cuts must cover"):
                timeline._check_cuts([cut, second | edit], 200)
        with self.assertRaisesRegex(jobs.JobError, "tail"):
            timeline._check_cuts([cut], 200)

    def test_arabic_order_highlights_two_lines_and_clear_action(self):
        words = [{"text": word, "start_ms": i * 180, "end_ms": i * 180 + 150}
                 for i, word in enumerate("وش صار بعد ٣ ثواني؟".split())]
        cut = {"start_ms": 0, "end_ms": 1000, "action_band": [440, 520]}
        cues = timeline._group_words(words, [cut])
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0]["text"].split(), [word["text"] for word in words])
        self.assertEqual(cues[0]["y"], 360)
        self.assertIn("\n", cues[0]["text"])
        self.assertEqual(cues[0]["emphasis"][3], {"start_ms": 540, "end_ms": 690, "word_start": 3, "word_end": 4})
        ass = captions.make_ass(captions.parse_cues(cues, 1000), "Noto Sans Arabic")
        self.assertIn(r"\pos(270,360)", ass)
        self.assertIn(r"\c&H4ADFFF&}٣", ass)
        with self.assertRaisesRegex(jobs.JobError, "No readable"):
            timeline._group_words(words, [cut | {"action_band": [300, 660]}])
        with self.assertRaisesRegex(jobs.JobError, "too long"):
            captions.caption_lines("ك" * 19, min_words=1)

    def test_crop_can_shift_to_protect_action(self):
        video = {"width": 320, "height": 160}
        shot = {"shot_id": "fixture", "focal_point": [0.5, 0.5]}
        crop, band = timeline._framing(video, shot, [0.06, 0.15, 0.18, 0.25])
        self.assertEqual(crop[2], 18)
        self.assertEqual(band, [144, 240])
        with self.assertRaisesRegex(jobs.JobError, "would clip"):
            timeline._framing(video, shot, [0.01, 0.15, 0.9, 0.25])

    def test_offset_source_cut_and_licensed_ambience_mix(self):
        with TemporaryDirectory(prefix="phase06-offset-fixture-") as directory:
            root = Path(directory)
            clip, audio, output = (root / name for name in ("source.mp4", "voice.wav", "preview.mp4"))
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=red:s=320x160:r=25:d=1.2", "-f", "lavfi", "-i",
                            "color=blue:s=320x160:r=25:d=1.8", "-f", "lavfi", "-i", "sine=f=220:r=48000:d=3",
                            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
                            "-c:v", "libx264", "-threads", "1", "-c:a", "aac", "-output_ts_offset", "0.55",
                            str(clip)], check=True, timeout=30)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=660:r=48000:d=2.034",
                            str(audio)], check=True, timeout=30)
            video, ambience = probe_media(clip)["streams"]
            time_base, pts, _ = _decode_times(clip, "mov", video, _tool("ffprobe"))
            self.assertGreater(pts[0], 0)
            common = {"asset_id": "fixture", "video_stream": video["index"], "audio_stream": ambience["index"],
                      "first_pts": pts[0], "time_base": str(time_base), "crop": list(crop_geometry(320, 160))}
            plan = {"duration_ms": 2034, "provenance": "fixture",
                    "voice": {"path": audio.name, "sha256": jobs.digest(audio.read_bytes())},
                    "assets": {"fixture": {"local_file": clip.name, "sha256": jobs.digest(clip.read_bytes()),
                                           "audio": {"policy": "same_license"}}},
                    "cuts": [common | {"start_ms": 0, "end_ms": 1001, "source_start_ms": 37,
                                       "source_end_ms": 1038, "ambience_gain": 0},
                             common | {"start_ms": 1001, "end_ms": 2034, "source_start_ms": 1555,
                                       "source_end_ms": 2588, "ambience_gain": 0.12}],
                    "cues": [{"text": "تخيل الرقم ١٢، هنا؟", "start_ms": 100, "end_ms": 900}]}
            report = render_timeline(root, plan, output, profile="preview")
            self.assertEqual(report["metadata"]["streams"][0]["nb_frames"], "62")
            pixel = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(output), "-vf",
                                             r"select=eq(n\,30)+eq(n\,31),crop=2:2:0:0",
                                             "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                                            timeout=30)
            self.assertEqual(len(pixel), 24)
            self.assertGreater(pixel[0], 200)
            self.assertLess(pixel[2], 30)
            self.assertLess(pixel[12], 30)
            self.assertGreater(pixel[14], 200)
            pcm = array("h", subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(output),
                                                     "-vn", "-f", "s16le", "-"], timeout=30))
            if sys.byteorder != "little":
                pcm.byteswap()

            def amplitude(frequency, start):
                region = pcm[start:start + 24000]
                unit = 2 * pi * frequency / 48000
                real = sum(sample * cos(i * unit) for i, sample in enumerate(region))
                imag = sum(sample * sin(i * unit) for i, sample in enumerate(region))
                return 2 * abs(complex(real, imag)) / len(region)

            self.assertLess(amplitude(220, 9600), 20)
            self.assertGreater(amplitude(220, 57600), 250)
            for start in (9600, 57600):
                self.assertGreater(amplitude(660, start), 2800)

    def test_integrated_cli_renders_and_exports_only_through_checked_gates(self):
        directory = TemporaryDirectory(prefix="phase06-editing-fixture-")
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        workspace = base / "workspace"
        job = "fixture-only"
        clip = base / "synthetic-source.mp4"
        audio = base / "synthetic-tone.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x406080:s=96x160:r=8:d=40",
                        "-c:v", "libx264", "-threads", "1", str(clip)], check=True, timeout=30)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=660:r=48000:d=3.23",
                        str(audio)], check=True, timeout=30)

        def run(*args, status=0):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(["--workspace", str(workspace), args[0], job, *map(str, args[1:])])
            self.assertEqual(code, status, stderr.getvalue())
            return json.loads(stdout.getvalue()) if not status else stderr.getvalue()

        def write(name, data):
            path = base / name
            jobs.atomic_json(path, data)
            return path

        # Fictional grant and observations in this isolated test exercise production state
        # wiring. The clip and recording are generated and never used for a release.
        run("new", "--production")
        root = jobs.job_dir(workspace, job)
        self.assertEqual(run("resume")["next_gate"], "research")
        self.assertIn("Fixtures", run("research", write("fixture-research.json", research_fixture()), status=1))
        run("research", write("fictional-research.json", research_fixture() | {"provenance": "real"}))
        footage = footage_fixture(clip) | {"provenance": "real"}
        discovery = {key: footage[key] for key in ("schema_version", "provenance", "candidates")}
        run("discover-footage", write("fixture-discovery.json", discovery))
        self.assertEqual(run("resume")["candidates"], "footage/candidates.json")
        run("import-footage", write("fictional-rights.json", footage))
        index = run("index-footage", "asset-a")
        labels, beats, words = [], [], []
        lines = ("شفت هاللون؟", "الحين صار واضح.", "تغير اللون فجأة.", "وش اللي صار؟")
        for i, (role, spoken) in enumerate(zip(("hook", "context", "process", "payoff"), lines)):
            shot_id = f"fictional-{role}"
            time = next(frame["timestamp_ms"] for frame in index["frames"]
                        if i * 10000 <= frame["timestamp_ms"] < (i + 1) * 10000)
            labels.append({"shot_id": shot_id, "asset_id": "asset-a", "start_ms": i * 10000,
                           "end_ms": (i + 1) * 10000, "observed_action": "Fixture color card",
                           "confidence": 1, "reviewed": True, "focal_point": [0.6, 0.5],
                           "evidence": [{"index_key": index["key"], "timestamp_ms": time}]})
            beats.append({"id": role, "role": role, "estimated_ms": 8000,
                          "sentences": [{"text": spoken, "kind": "factual", "claim_ids": ["mock-claim"]}],
                          "candidates": [{"shot_id": shot_id, "rationale": "Fixture colors", "visual_match": 3}]})
            for j, token in enumerate(spoken.split()):
                start = i * 775 + j * 180 + 150
                words.append({"text": token, "start_ms": start, "end_ms": start + 150})
        run("import-shots", write("fictional-shots.json", {"schema_version": 1, "provenance": "real", "shots": labels}))
        request = run("prepare-script", write("fictional-script.json", {
            "schema_version": 1, "provenance": "real", "language": "ar", "dialect": "Gulf",
            "voice_style": "Fixture only", "beats": beats, "target_duration_ms": 32000,
        }))["request"]
        request_id = request["request_id"]
        waiting = run("resume")
        self.assertEqual(waiting["next_gate"], "import_voice")
        self.assertEqual(waiting["request"], request)
        self.assertIn("stale", run("import-voice", audio, "--request-id", "0" * 64, status=1))
        imported = run("import-voice", audio, "--request-id", request_id)
        review = {"schema_version": 1, "request_id": request_id, "voice_sha256": imported["sha256"],
                  "reviewer": "Fixture test", "notes": "Artificial timing data for generated audio", "words": words}
        self.assertIn("Fixture timing", run("align", "--review", write(
            "marked-fixture-timing.json", review | {"provenance": "fixture"}), status=1))
        run("align", "--review", write("fixture-alignment.json", review))
        self.assertIn("duration review", run("timeline", status=1))
        options = {"schema_version": 1, "duration_review": "Short synthetic test fixture.",
                   "shots": {"fictional-hook": {"action_box": [0.4, 0.46, 0.6, 0.54]}}}
        self.assertIn("not cleared", run("timeline", "--options", write(
            "rejected-options.json", options | {"shots": {"fictional-hook": {"ambience": True}}}), status=1))
        plan = run("timeline", "--options", write("fixture-options.json", options))
        self.assertEqual(plan["duration_ms"], 3230)
        self.assertEqual(plan["cuts"], 4)
        data = jobs.load_json(root / "timeline.json")
        self.assertEqual([cut["start_ms"] for cut in data["cuts"]], [0, 925, 1700, 2475])
        self.assertEqual(data["cues"][0]["y"], 360)
        preview = run("render", "--preview")
        self.assertEqual([preview["width"], preview["height"]], [540, 960])
        self.assertTrue(run("render", "--preview")["cache_hit"])
        self.assertEqual(run("resume")["next_gate"], "qc")
        checks = {"schema_version": 1, "timeline_sha256": plan["sha256"],
                  "preview_sha256": preview["output_sha256"], "reviewer": "Automated fixture gate",
                  "visual_passed": True, "audio_passed": True, "visual_notes": "Fixture approval for gate test.",
                  "audio_notes": "Fixture approval for gate test."}
        wrong = write("stale-preview.json", checks | {"preview_sha256": "0" * 64})
        self.assertIn("stale", run("render", "--final-test", "--review", wrong, status=1))
        valid = write("fixture-preview.json", checks)
        final = run("render", "--final-test", "--review", valid)
        metadata = probe_media(Path(final["output"]))
        self.assertEqual([stream["codec_name"] for stream in metadata["streams"]], ["h264", "aac"])
        self.assertEqual(metadata["streams"][0]["nb_frames"], "97")
        self.assertEqual([final["width"], final["height"]], [1080, 1920])
        self.assertFalse(final["publishable"])
        receipt = jobs.load_json(root / final["review_receipt"])
        self.assertEqual(receipt["preview_review"], checks)
        self.assertEqual(receipt["output_sha256"], final["output_sha256"])
        self.assertTrue(run("render", "--final-test", "--review", valid)["cache_hit"])

        metadata = {"schema_version": 1, "title": "Fixture only", "description": "Synthetic test.",
                    "hashtags": ["#fixture"]}
        metadata_path = write("fixture-metadata.json", metadata)
        final_review = {"schema_version": 1, "provenance": "real", "reviewer": "Fixture reviewer",
                        "timeline_sha256": plan["sha256"], "preview_sha256": preview["output_sha256"],
                        "metadata_sha256": jobs.digest(metadata_path.read_bytes()),
                        "final_sha256": final["output_sha256"], "checks": {
                            area: {"passed": True, "notes": f"Simulated {area} review for test only."}
                            for area in ("facts", "rights", "visual", "audio", "originality", "metadata")}}
        qc_input = write("fixture-final-review.json", final_review)
        qc_args = ("qc", "--metadata", metadata_path, "--final-receipt", final["review_receipt"], "--review")
        self.assertIn("before export", run("export", "--metadata", metadata_path, status=1))
        self.assertFalse((root / "export").exists())
        self.assertIn("review_receipt", run("qc", "--metadata", metadata_path, "--final-receipt",
                                           "../outside.json", "--review", qc_input, status=1))
        self.assertIn("real provenance", run(*qc_args, write(
            "marked-fixture-review.json", final_review | {"provenance": "fixture"}), status=1))
        self.assertIn("stale", run(*qc_args, write(
            "stale-final-review.json", final_review | {"final_sha256": "0" * 64}), status=1))
        failed_review = write("failed-final-review.json", final_review | {
            "checks": final_review["checks"] | {"visual": {"passed": False, "notes": "Fixture obstructed"}}
        })
        self.assertIn("visual review must pass", run(*qc_args, failed_review, status=1))
        report = run(*qc_args, qc_input)
        self.assertEqual(report["status"], "qc_passed")
        self.assertTrue(run(*qc_args, qc_input)["cache_hit"])
        self.assertEqual(run("resume")["next_gate"], "export")
        changed_metadata = write("unreviewed-title.json", metadata | {"title": "Unreviewed fixture title"})
        self.assertIn("differs from the reviewed file", run("export", "--metadata", changed_metadata, status=1))
        too_many = write("too-many-tags.json", metadata | {"hashtags": [f"#fixture{i}" for i in range(6)]})
        self.assertIn("five distinct", run("export", "--metadata", too_many, status=1))
        run("import-voice", audio, "--request-id", request_id)
        self.assertEqual(run("resume")["blocker"]["step"], "export")
        self.assertIn("visual review must pass", run(*qc_args, failed_review, status=1))
        self.assertEqual(run("resume")["blocker"]["step"], "qc")
        self.assertIn("Resolve the qc blocker", run("export", "--metadata", metadata_path, status=1))
        run(*qc_args, qc_input)
        with patch("reelstudio.delivery.save_result", side_effect=OSError("fixture interrupted commit")):
            self.assertIn("interrupted commit", run("export", "--metadata", metadata_path, status=1))
        self.assertNotIn("export", jobs.load_state(root)["steps"])
        exported = run("export", "--metadata", metadata_path)
        self.assertTrue(exported["cache_hit"])
        self.assertFalse(exported["published"])
        bundle = root / exported["directory"]
        self.assertEqual(set(exported["files"]), {"final.mp4", "metadata.json", "credits.json", "sources.json", "qc.json"})
        for name, checksum in exported["files"].items():
            self.assertEqual(jobs.digest((bundle / name).read_bytes()), checksum)
        self.assertEqual(jobs.load_json(bundle / "sources.json")["claims"][0]["id"], "mock-claim")
        self.assertEqual(jobs.load_json(bundle / "credits.json")["assets"][0]["source_audio"], "excluded")
        self.assertEqual(run("resume")["export_directory"], exported["directory"])
        self.assertTrue(run("export", "--metadata", metadata_path)["cache_hit"])
        (bundle / "metadata.json").write_text("tampered fixture", encoding="utf-8")
        self.assertIn("checksum mismatch", run("resume", status=1))
        jobs.atomic_json(bundle / "metadata.json", metadata)
        self.assertEqual(run("resume")["status"], "exported")

        refused_review = write("refused-preview.json", checks | {"visual_passed": False})
        self.assertIn("must pass", run("render", "--final-test", "--review", refused_review, status=1))
        self.assertEqual(run("resume")["next_gate"], "qc")
        self.assertIn("no longer current", run(*qc_args, qc_input, status=1))
        self.assertIn("Fixtures", run("research", base / "fixture-research.json", status=1))
        run("research", base / "fictional-research.json")
        self.assertEqual(run("resume")["blocker"]["step"], "qc")
        self.assertIn("Resolve the qc blocker", run("export", "--metadata", metadata_path, status=1))
        self.assertTrue(run("render", "--final-test", "--review", valid)["cache_hit"])
        run(*qc_args, qc_input)
        self.assertTrue(run("export", "--metadata", metadata_path)["cache_hit"])

        # A revised alignment invalidates both dependent steps and the preview approval.
        review["words"][0]["start_ms"] += 10
        run("align", "--review", write("fixture-alignment.json", review))
        self.assertEqual(run("resume")["next_gate"], "timeline")
        self.assertNotIn("export_directory", run("resume"))
        self.assertIn("Plan the current timeline", run("render", "--preview", status=1))
        run("timeline", "--options", write("fixture-options.json", options))
        run("render", "--preview")
        self.assertIn("stale", run("render", "--final-test", "--review", valid, status=1))
