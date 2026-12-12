"""Phase 02 checks with locally generated pictures and tones."""
from __future__ import annotations

from fractions import Fraction
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from examples.media_fixture import generate
from reelstudio import media
from reelstudio.captions import load_cues, make_ass
from reelstudio.jobs import JobError

REPOSITORY = Path(__file__).resolve().parents[1]


class CaptionTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "cues.json"

    def write_cues(self, *cues):
        self.path.write_text(json.dumps({"schema_version": 1, "cues": cues}, ensure_ascii=False), encoding="utf-8")

    def test_ass_centisecond_boundaries_keep_logical_arabic_order(self) -> None:
        self.write_cues({"start_ms": 101, "end_ms": 897, "text": "ظهرت 3 ألوان،\nوين الوسط؟",
                         "emphasis": [{"start_ms": 301, "end_ms": 502, "word_start": 1, "word_end": 3}]})
        ass = make_ass(load_cues(self.path, 900), "Noto Sans Arabic")
        events = [line for line in ass.splitlines() if line.startswith("Dialogue:")]
        self.assertEqual([line.split(",")[1:3] for line in events], [
            ["0:00:00.11", "0:00:00.31"], ["0:00:00.31", "0:00:00.51"], ["0:00:00.51", "0:00:00.90"],
        ])
        self.assertIn("\u200fظهرت 3 ألوان،\u200f" + r"\N" + "\u200fوين الوسط؟\u200f", events[0])
        self.assertIn(r"{\c&H4ADFFF&}3 ألوان،{\c}", events[1])
        self.assertNotIn("4ADFFF", events[2])

    def test_rejects_invalid_caption_time_layout_and_ass_syntax(self) -> None:
        cue = {"start_ms": 10, "end_ms": 200, "text": "وسط الشاشة"}
        cases = (
            ({**cue, "start_ms": -1},), ({**cue, "end_ms": 501},),
            ({**cue, "end_ms": 10},), ({**cue, "start_ms": True},),
            ({**cue, "start_ms": 101, "end_ms": 102},),
            ({**cue, "start_ms": 1, "end_ms": 20},),
            (cue, {**cue, "start_ms": 50, "end_ms": 300}),
            ({**cue, "text": "واحد"},), ({**cue, "text": "هذه أكثر من خمس كلمات هنا"},),
            ({**cue, "text": "في\nوسط\nالشاشة"},), ({**cue, "text": r"{\pos(1,2)} وسط الشاشة"},),
            ({**cue, "text": "وسط \u202eالشاشة"},),
            ({**cue, "emphasis": [{"start_ms": 50, "end_ms": 250, "word_start": 0, "word_end": 1}]},),
            ({**cue, "emphasis": [{"start_ms": 50, "end_ms": 150, "word_start": 0, "word_end": 3}]},),
            ({**cue, "emphasis": [{"start_ms": 11, "end_ms": 30, "word_start": 0, "word_end": 1}]},),
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(JobError):
                self.write_cues(*case)
                load_cues(self.path, 500)


class MediaUnitTests(unittest.TestCase):
    def test_center_crop_respects_source_display_aspect(self) -> None:
        for width, height, sar in ((640, 360, Fraction(1)), (360, 640, Fraction(1)),
                                   (720, 576, Fraction(16, 15)), (400, 1000, Fraction(1))):
            with self.subTest(width=width, height=height, sar=sar):
                crop_w, crop_h, x, y = media.crop_geometry(width, height, sar)
                self.assertAlmostEqual(crop_w * sar / crop_h, 9 / 16, delta=0.007)
                self.assertLessEqual(x + crop_w, width)
                self.assertLessEqual(y + crop_h, height)
                self.assertLessEqual(abs(x - (width - crop_w) / 2), 2)
                self.assertLessEqual(abs(y - (height - crop_h) / 2), 2)
                self.assertEqual(crop_w % 2 + crop_h % 2 + x % 2 + y % 2, 0)
        with self.assertRaisesRegex(JobError, "aspect-safe"):
            media.crop_geometry(16, 16)

    def test_missing_tools_report_actionable_errors(self) -> None:
        with mock.patch.object(media.shutil, "which", return_value=None):
            report = media.media_capabilities()
            self.assertTrue(report["issues"])
            self.assertFalse(report["libass"])
            with tempfile.TemporaryDirectory() as directory:
                clip = Path(directory) / "input.mp4"
                clip.write_bytes(b"synthetic fixture placeholder")
                with self.assertRaisesRegex(JobError, "(?i)ffprobe"):
                    media.probe_media(clip)


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        capabilities = media.media_capabilities()
        if capabilities["issues"]:
            raise unittest.SkipTest("Real render needs local media dependencies: " + "; ".join(capabilities["issues"]))
        directory = tempfile.TemporaryDirectory(prefix="reelstudio-media-test-")
        cls.addClassCleanup(directory.cleanup)
        cls.directory = Path(directory.name)
        cls.clip, cls.narration, cls.cues = generate(cls.directory)
        cls.preview = cls.directory / "preview.mp4"
        cls.preview_result = media.render_media(cls.clip, cls.narration, cls.cues, cls.preview,
                                                 start_ms=500, synthetic=True)
        cls.ffmpeg = shutil.which("ffmpeg")

    def decode(self, path: Path, *args: str) -> bytes:
        return subprocess.run([self.ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(path), *args, "pipe:1"],
                              capture_output=True, timeout=15, check=True).stdout

    def frame(self, seconds: float) -> bytes:
        frame = self.decode(self.preview, "-ss", str(seconds), "-map", "0:v:0", "-frames:v", "1",
                            "-pix_fmt", "rgb24", "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo")
        self.assertEqual(len(frame), 540 * 960 * 3)
        return frame

    def rgb(self, frame: bytes, x: int, y: int) -> tuple[int, ...]:
        offset = (y * 540 + x) * 3
        return tuple(frame[offset:offset + 3])

    def color_bounds(self, frame, predicate, top, bottom):
        pixels = [(x, y) for y in range(top, bottom) for x in range(540) if predicate(*self.rgb(frame, x, y))]
        if pixels:
            xs, ys = zip(*pixels)
            return min(xs), min(ys), max(xs), max(ys)
        return None

    def assert_profile(self, path: Path, width: int, height: int) -> None:
        probe = media.probe_media(path)
        self.assertEqual([stream["codec_type"] for stream in probe["streams"]], ["video", "audio"])
        video, audio = probe["streams"]
        self.assertEqual((video["codec_name"], video["pix_fmt"], Fraction(video["avg_frame_rate"])),
                         ("h264", "yuv420p", 30))
        self.assertEqual((video["width"], video["height"], video["sample_aspect_ratio"]),
                         (width, height, "1:1"))
        self.assertEqual(audio["codec_name"], "aac")
        for item in (probe["format"], video, audio):
            self.assertAlmostEqual(float(item["duration"]), 2.0, delta=0.1)

    def test_preview_streams_crop_trim_and_primary_audio(self) -> None:
        self.assert_profile(self.preview, 540, 960)
        frame = self.frame(0.1)
        for x in (5, 535):
            r, g, b = self.rgb(frame, x, 100)
            self.assertGreater(b, g)
            self.assertGreater(g, r)
        square = self.color_bounds(frame, lambda r, g, b: r < 50 and g > 180 and b > 180, 0, 240)
        self.assertIsNotNone(square)
        left, top, right, bottom = square
        self.assertAlmostEqual(right - left, bottom - top, delta=6)
        self.assertAlmostEqual((left + right) / 2, 269.5, delta=3)
        raw = self.decode(self.preview, "-ss", "0.3", "-t", "1", "-map", "0:a:0",
                          "-ac", "1", "-ar", "8000", "-f", "s16le")
        samples = [sample for (sample,) in struct.iter_unpack("<h", raw)]

        def magnitude(frequency):
            return math.hypot(*(sum(sample * trig(2 * math.pi * frequency * i / 8000)
                                    for i, sample in enumerate(samples)) for trig in (math.sin, math.cos)))

        self.assertGreater(max(samples), 1000)
        self.assertGreater(magnitude(660), 25 * magnitude(220))
        self.assertTrue(self.preview_result["source_audio_muted"])
        self.assertFalse(self.preview_result["publishable"])

    def test_rendered_cue_and_emphasis_timing(self) -> None:
        white = lambda r, g, b: min(r, g, b) > 200
        yellow = lambda r, g, b: r > 180 and g > 145 and b < 125
        before, plain, active, ended, gap, second, after = [
            self.frame(t) for t in (0.10, 0.33, 0.63, 0.95, 1.16, 1.43, 1.96)
        ]
        for frame in (before, gap, after):
            self.assertIsNone(self.color_bounds(frame, white, 390, 570))
        for frame in (plain, active, ended, second):
            box = self.color_bounds(frame, white, 390, 570)
            self.assertIsNotNone(box)
            x1, y1, x2, y2 = box
            self.assertGreater(x1, 42)
            self.assertLess(x2, 498)
            self.assertAlmostEqual((y1 + y2) / 2, 480, delta=12)
        self.assertIsNone(self.color_bounds(plain, yellow, 390, 570))
        self.assertIsNone(self.color_bounds(ended, yellow, 390, 570))
        emphasized = self.color_bounds(active, yellow, 390, 480)
        unchanged = self.color_bounds(active, white, 390, 480)
        self.assertIsNotNone(emphasized)
        self.assertIsNotNone(unchanged)
        self.assertLess(emphasized[2], unchanged[0], "Highlighting changed the mixed Arabic/number word order")

    def test_final_profile_cli_and_cache(self) -> None:
        output = self.directory / "final-test.mp4"
        cmd = [sys.executable, "-m", "reelstudio", "render-media", str(self.clip), str(self.narration),
               str(self.cues), str(output), "--start-ms", "500", "--profile", "final-test", "--synthetic"]
        first = subprocess.run(cmd, cwd=REPOSITORY, capture_output=True, text=True, timeout=60)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(json.loads(first.stdout)["synthetic"])
        self.assert_profile(output, 1080, 1920)
        published_at = output.stat().st_mtime_ns
        second = subprocess.run(cmd, cwd=REPOSITORY, capture_output=True, text=True, timeout=20)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertTrue(json.loads(second.stdout)["cache_hit"])
        self.assertEqual(output.stat().st_mtime_ns, published_at)

    def test_out_of_bounds_source_trim_fails_without_output(self) -> None:
        output = self.directory / "should-not-exist.mp4"
        with self.assertRaises(JobError):
            media.render_media(self.clip, self.narration, self.cues, output, start_ms=1500, synthetic=True)
        self.assertFalse(output.exists())

    def test_unmanaged_output_is_preserved(self) -> None:
        output = self.directory / "existing.mp4"
        output.write_bytes(b"existing file")
        with self.assertRaises(JobError):
            media.render_media(self.clip, self.narration, self.cues, output, synthetic=True)
        self.assertEqual(output.read_bytes(), b"existing file")

    def test_managed_output_changed_during_rerender_is_preserved(self) -> None:
        output = self.directory / "managed.mp4"
        media.render_media(self.clip, self.narration, self.cues, output, synthetic=True)
        foreign = self.directory / "foreign"
        foreign.write_bytes(b"unrelated replacement")
        command = media._command

        def replace_during_encode(args, **kwargs):
            result = command(args, **kwargs)
            if args[-1] == "render.mp4":
                foreign.replace(output)
            return result

        with mock.patch.object(media, "_command", side_effect=replace_during_encode):
            with self.assertRaisesRegex(JobError, "changed during rendering"):
                media.render_media(self.clip, self.narration, self.cues, output, start_ms=500, synthetic=True)
        self.assertEqual(output.read_bytes(), b"unrelated replacement")


if __name__ == "__main__":
    unittest.main()
