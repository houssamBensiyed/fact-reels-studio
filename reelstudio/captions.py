"""Validate supplied caption timing and emit centered, shaped Arabic ASS events."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import unicodedata

from .jobs import JobError, load_json

MAX_CUES = 200
MAX_LINE_CHARACTERS = 18
FPS = 30


@dataclass(frozen=True)
class Emphasis:
    start: int
    end: int
    word_start: int
    word_end: int


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    lines: tuple[tuple[str, ...], ...]
    emphasis: tuple[Emphasis, ...]
    y: int | None = None


def caption_lines(text: object, *, min_words: int = 2) -> tuple[tuple[str, ...], ...]:
    if (not isinstance(text, str) or len(text) > 256 or any(
            char in "{}\\" or (char != "\n" and unicodedata.category(char)[0] == "C")
            or char in "\u2028\u2029" for char in text)):
        raise JobError("Caption text contains unsupported ASS syntax or control characters")
    lines = tuple(tuple(line.split()) for line in text.split("\n"))
    words = tuple(word for line in lines for word in line)
    if not min_words <= len(words) <= 5 or not 1 <= len(lines) <= 2 or any(not line for line in lines):
        raise JobError(f"Captions require {min_words}–5 words and up to two nonempty lines")

    def line_length(line: tuple[str, ...]) -> int:
        return sum(not unicodedata.category(char).startswith("M") for char in " ".join(line))

    if all(line_length(line) <= MAX_LINE_CHARACTERS for line in lines):
        return lines
    if len(lines) == 1 and len(words) > 1:
        splits = [(words[:i], words[i:]) for i in range(1, len(words))]
        best = min(splits, key=lambda parts: max(map(line_length, parts)))
        if all(line_length(line) <= MAX_LINE_CHARACTERS for line in best):
            return best
    raise JobError("Caption line is too long for the safe area; shorten the group or adjust the line break")


def interval(item: object, minimum: int, maximum: int, label: str, *, require_frame: bool = True) -> tuple[int, int]:
    if not isinstance(item, dict):
        raise JobError(f"Expected an object for {label}")
    start, end = item.get("start_ms"), item.get("end_ms")
    if type(start) is not int or type(end) is not int or not minimum <= start < end <= maximum:
        raise JobError(f"{label} timestamps must be ordered integer milliseconds within {minimum}–{maximum}")
    if require_frame and first_frame(start) == first_frame(end):
        raise JobError(f"{label} does not cover a frame at {FPS} fps after ASS timestamp rounding")
    return start, end


def load_cues(path: Path, duration_ms: int) -> tuple[Cue, ...]:
    payload = load_json(path)
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise JobError("Unsupported caption cue schema; expected schema_version 1")
    return parse_cues(payload.get("cues"), duration_ms, timed_words=False)


def parse_cues(raw_cues: object, duration_ms: int, *, timed_words: bool = True) -> tuple[Cue, ...]:
    if not isinstance(raw_cues, list) or not 1 <= len(raw_cues) <= MAX_CUES:
        raise JobError(f"Expected 1–{MAX_CUES} caption cues")
    cues = []
    previous_end = 0
    for index, raw in enumerate(raw_cues, 1):
        label = f"Cue {index}"
        start, end = interval(raw, previous_end, duration_ms, label)
        lines = caption_lines(raw.get("text"), min_words=1 if timed_words else 2)
        y = raw.get("y", 480) if timed_words else None
        if timed_words and (type(y) is not int or not 360 <= y <= 600):
            raise JobError(f"{label} vertical position must be within 360–600 on the 960-unit canvas")
        count = sum(map(len, lines))
        raw_emphasis = raw.get("emphasis", [])
        if not isinstance(raw_emphasis, list) or len(raw_emphasis) > 5:
            raise JobError(f"{label} permits up to five emphasis intervals")
        emphasis = []
        for item in raw_emphasis:
            active_start, active_end = interval(item, emphasis[-1].end if emphasis else start, end,
                                                 f"{label} emphasis", require_frame=not timed_words)
            first, last = item.get("word_start"), item.get("word_end")
            if type(first) is not int or type(last) is not int or not 0 <= first < last <= count:
                raise JobError(f"{label} emphasis needs a valid half-open word range")
            emphasis.append(Emphasis(active_start, active_end, first, last))
        cues.append(Cue(start, end, lines, tuple(emphasis), y))
        previous_end = end
    return tuple(cues)


def centiseconds(milliseconds: int) -> int:
    return (milliseconds + 9) // 10


def first_frame(milliseconds: int) -> int:
    return (centiseconds(milliseconds) * FPS + 99) // 100


def ass_time(milliseconds: int) -> str:
    seconds, hundredths = divmod(centiseconds(milliseconds), 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{hundredths:02}"


def event_text(lines: tuple[tuple[str, ...], ...], emphasis: Emphasis | None) -> str:
    result = []
    offset = 0
    for line in lines:
        words = line
        if emphasis:
            first = max(0, emphasis.word_start - offset)
            last = min(len(line), emphasis.word_end - offset)
            if first < last:
                active = r"{\c&H4ADFFF&}" + " ".join(line[first:last]) + r"{\c}"
                words = line[:first] + (active,) + line[last:]
        offset += len(line)
        # Bound each line in RTL so neutral punctuation stays with its text.
        result.append("\u200f" + " ".join(words) + "\u200f")
    return r"\N".join(result)


def make_ass(cues: tuple[Cue, ...], font_family: str) -> str:
    if not font_family or any(char in font_family for char in ",\n\r{}\\"):
        raise JobError("Invalid ASS font family")
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 540", "PlayResY: 960", "WrapStyle: 2",
             "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
             "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
             "Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Caption,{font_family},36,&H00FFFFFF,&H00FFFFFF,&H00101419,&H00000000,"
             "-1,0,0,0,100,100,0,0,1,3,0,5,42,42,0,-1", "", "[Events]",
             "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for cue in cues:
        intervals = []
        cursor = cue.start
        for active in cue.emphasis:
            intervals.append((cursor, active.start, None))
            intervals.append((active.start, active.end, active))
            cursor = active.end
        intervals.append((cursor, cue.end, None))
        for start, end, active in intervals:
            if first_frame(start) < first_frame(end):
                text = event_text(cue.lines, active)
                if cue.y is not None:
                    entrance = r"\alpha&H70&\t(0,45,\alpha&H00&)" if start == cue.start and end - start >= 100 else ""
                    text = rf"{{\pos(270,{cue.y}){entrance}}}" + text
                lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"
