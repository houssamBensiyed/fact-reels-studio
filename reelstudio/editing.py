"""Job entry points for checked previews and final-profile development renders."""
from __future__ import annotations

from pathlib import Path

from .edit_render import render_timeline
from .jobs import JobError, atomic_bytes, digest, job_lock, json_bytes, load_json, load_state, safe_child
from .media import MAX_OUTPUT_BYTES, _file_digest
from .sourcing import manifest_bytes, require
from .timeline import block, plan_context, published_timeline, read_result, save_result

VERSION = "edit-preview/1"
ACTION = "Check the current timeline, local FFmpeg, Arabic font and source files, then rerun render --preview."


def published_preview(root: Path, state: dict) -> dict | None:
    record = read_result(root, state, "preview", VERSION)
    if record is not None:
        path = safe_child(root, record["path"])
        require(path.is_file() and _file_digest(path, MAX_OUTPUT_BYTES) == record["output_sha256"],
                "Preview bytes differ from the committed receipt. Restore the preview or render it again.")
    return record


def _review(path: Path, preview: dict, timeline_digest: str) -> dict:
    review = load_json(path)
    require(type(review.get("schema_version")) is int and review["schema_version"] == 1
            and review.get("timeline_sha256") == timeline_digest
            and review.get("preview_sha256") == preview["output_sha256"],
            "Preview review is stale or unbound. Review the current preview and record both hashes.")
    require(all(isinstance(review.get(key), str) and review[key].strip() and len(review[key]) <= 2000
                for key in ("reviewer", "visual_notes", "audio_notes")),
            "Record who inspected the preview and their findings for video and audio.")
    require(review.get("visual_passed") is True and review.get("audio_passed") is True,
            "Visual and audio preview review must pass before a final-profile render.")
    return {key: review[key] for key in ("schema_version", "timeline_sha256", "preview_sha256", "reviewer",
                                         "visual_passed", "audio_passed", "visual_notes", "audio_notes")}


def render_job(root: Path, *, profile: str, review: Path | None = None) -> dict:
    require(profile in ("preview", "final-test"), "Choose preview or final-test.")
    require((profile == "final-test") == (review is not None),
            "Supply a reviewed current preview with --final-test --review.")
    with job_lock(root):
        state = load_state(root)
        approval = None
        try:
            plan_context(root, state)
            blocker = state["blocker"]
            if blocker and (blocker["step"] == "timeline" or (review is not None and blocker["step"] == "preview")):
                raise JobError(f"Resolve the {blocker['step']} blocker before rendering. {blocker['action']}")
            timeline = published_timeline(root, state)
            require(timeline is not None, "Plan the current timeline before rendering.")
            key = state["steps"]["timeline"]["output_digest"]
            if review is not None:
                preview = published_preview(root, state)
                require(preview is not None, "Render and inspect the current preview first.")
                approval = _review(review, preview, key)
            relative = f"renders/{key}/{profile}.mp4"
            output = safe_child(root, relative)
            render = render_timeline(root, timeline, output, profile=profile)
        except (JobError, OSError, UnicodeError) as exc:
            if profile == "preview":
                block(root, state, "preview", exc, ACTION)
            raise
        receipt = {key: render[key] for key in ("fingerprint", "output_sha256", "width", "height", "duration_ms",
                                                 "audio_peak_dbfs", "source_audio_muted", "font")}
        receipt.update(schema_version=1, timeline_sha256=key, path=relative, profile=profile,
                       provenance=timeline["provenance"], publishable=False)
        if approval is None:
            state = save_result(root, state, "preview", render["fingerprint"], receipt, VERSION)
        else:
            data = json_bytes({**receipt, "preview_review": approval})
            review_path = f"renders/{key}/reviews/{digest(data)}.json"
            path = safe_child(root, review_path)
            if manifest_bytes(path) != data:
                atomic_bytes(path, data)
            receipt["review_receipt"] = review_path
        return {**receipt, "status": state["status"], "output": str(output), "cache_hit": render["cache_hit"]}
