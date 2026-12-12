"""Hash-bound production review and local delivery of a single reel."""
from __future__ import annotations

from fractions import Fraction
import os
from pathlib import Path
import re
import tempfile

from .captions import FPS, parse_cues
from .edit_render import _frame, _verify_output
from .editing import check_preview_review, published_preview
from .jobs import (JobError, atomic_bytes, digest, ensure_directory, is_digest,
                   job_lock, json_bytes, load_json, load_state, safe_child, sync_directory)
from .media import MAX_OUTPUT_BYTES, PROFILES, _file_digest, _regular_file, probe_media
from .sourcing import (ARTIFACTS, LICENSES, asset_entries, hash_local, manifest_bytes,
                       require, sourcing_limits, validate_research)
from .timeline import block, plan_context, published_timeline, read_result, save_result

QC_VERSION = "production-qc/1"
EXPORT_VERSION = "local-export/1"
QC_ACTION = "Review the current preview and final-test render, then submit the hash-bound final review."
EXPORT_ACTION = "Check the current QC, delivery metadata and local export directory, then retry export."
REVIEW_AREAS = ("facts", "rights", "visual", "audio", "originality", "metadata")
JSON_FILES = ("metadata.json", "credits.json", "sources.json", "qc.json")


def _media_hash(path: Path) -> str:
    return _file_digest(_regular_file(path, MAX_OUTPUT_BYTES), MAX_OUTPUT_BYTES)


def _final_receipt(root: Path, relative: str, preview: dict, key: str) -> dict:
    directory = f"renders/{key}/reviews"
    filename = Path(relative).name
    fingerprint = Path(filename).stem
    require(is_digest(fingerprint) and relative == f"{directory}/{fingerprint}.json",
            "Use the review_receipt path printed by render --final-test for the current timeline.")
    approval = load_json(safe_child(root, f"renders/{key}/current-final-review.json"))
    require(approval.get("receipt") == relative, "Final-test approval is no longer current. Review the preview again.")
    path = safe_child(root, relative)
    require(digest(manifest_bytes(path)) == fingerprint, "Final-test receipt checksum mismatch.")
    receipt = load_json(path)
    require(type(receipt.get("schema_version")) is int and receipt["schema_version"] == 1
            and receipt.get("provenance") == "real" and receipt.get("profile") == "final-test"
            and receipt.get("timeline_sha256") == key
            and receipt.get("path") == f"renders/{key}/final-test.mp4"
            and is_digest(receipt.get("output_sha256")) and is_digest(receipt.get("fingerprint")),
            "Final-test receipt is stale, invalid or derived from a fixture.")
    check_preview_review(receipt.get("preview_review"), preview, key)
    peak = receipt.get("audio_peak_dbfs")
    require(type(peak) in (int, float) and -float("inf") < peak < 0,
            "The final decoded audio peak must be finite and below clipping.")
    font = receipt.get("font")
    require(isinstance(font, dict) and isinstance(font.get("family"), str) and bool(font["family"].strip()),
            "The final receipt must identify the Arabic caption font.")
    encoded = load_json(safe_child(root, receipt["path"] + ".render.json"))
    require(all(receipt.get(field) == encoded.get(field) for field in
                ("profile", "fingerprint", "output_sha256", "audio_peak_dbfs", "font")),
            "Final-test receipt conflicts with the verified encoding manifest.")
    return receipt


def _final_review(path: Path, binding: dict) -> dict:
    review = load_json(path)
    require(type(review.get("schema_version")) is int and review["schema_version"] == 1
            and review.get("provenance") == "real", "Final review requires schema 1 and real provenance.")
    require(all(review.get(field) == value for field, value in binding.items()),
            "Final review is stale or unbound. Use the current timeline, preview and final SHA-256 values.")
    reviewer = review.get("reviewer")
    require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 2000,
            "Final review needs the name of the reviewer.")
    checks = review.get("checks")
    require(isinstance(checks, dict) and set(checks) == set(REVIEW_AREAS),
            "Record findings for facts, rights, visual, audio, originality and metadata.")
    for area, check in checks.items():
        require(isinstance(check, dict) and check.get("passed") is True
                and isinstance(check.get("notes"), str)
                and 0 < len(check["notes"].strip()) <= 2000,
                f"Final {area} review must pass with specific findings.")
    return {"reviewer": reviewer.strip(), "checks": {
        area: {"passed": True, "notes": checks[area]["notes"].strip()} for area in REVIEW_AREAS}}


def _evidence(root: Path, state: dict) -> tuple[dict, dict, dict, dict]:
    plan, alignment, observations, footage = plan_context(root, state)
    timeline = published_timeline(root, state)
    require(timeline is not None, "Plan the current timeline before production QC.")
    research = load_json(safe_child(root, ARTIFACTS["research"]))
    require(all(artifact.get("provenance") == "real"
                for artifact in (research, footage, observations, plan, timeline)),
            "Fixtures are ineligible for production QC or export.")
    limits = sourcing_limits()
    validate_research(research, limits)
    claims = {claim["id"]: claim for claim in research["claims"]}
    used_claims = set()
    for beat in plan["beats"]:
        for sentence in beat["sentences"]:
            ids = sentence["claim_ids"]
            require((sentence["kind"] == "factual" and bool(ids) and set(ids) <= claims.keys())
                    or (sentence["kind"] == "framing" and not ids),
                    f"Unverified claim in prepared beat {beat['id']}.")
            used_claims.update(ids)
    require(bool(used_claims), "A fact reel requires at least one supported spoken claim.")
    claims = [claims[key] for key in sorted(used_claims)]
    used_sources = {entry["source_id"] for claim in claims for entry in claim["evidence"]}
    sources = {"claims": claims, "sources": [src for src in research["sources"] if src["id"] in used_sources],
               "script": [{"id": beat["id"], "sentences": beat["sentences"]} for beat in plan["beats"]]}

    require(alignment["language"] == "ar" and alignment["tokens"] and not alignment["flags"]
            and not alignment["mismatch_spans"]
            and alignment["raw"].get("provenance", "real") == "real"
            and alignment["provenance"]["method"] in ("reviewed_manual", "groq"),
            "Production QC requires accepted alignment against the actual Arabic recording.")
    parse_cues(timeline["cues"], timeline["duration_ms"])
    assets = {asset["id"]: asset for asset, _, _ in asset_entries(footage, limits)}
    used_assets = {cut["asset_id"] for cut in timeline["cuts"]}
    require(used_assets and used_assets == timeline["assets"].keys()
            and all(timeline["assets"][key] == assets.get(key) for key in used_assets),
            "Timeline footage differs from the current rights-cleared assets.")
    credits = {"assets": [], "required_license": None}
    for asset_id in sorted(used_assets):
        asset = assets[asset_id]
        hash_local(safe_child(root, asset["local_file"]), asset["sha256"])
        detail = asset["rights"]
        license_id = detail["license"]
        if license_id.startswith("CC-BY-SA-"):
            require(credits["required_license"] in (None, license_id),
                    "Used footage has differing ShareAlike terms. Select compatible footage.")
            credits["required_license"] = license_id
        original_audio = any(cut["ambience_gain"] for cut in timeline["cuts"] if cut["asset_id"] == asset_id)
        require(not original_audio or asset["audio"]["policy"] == "same_license",
                "Timeline uses source audio without a matching license.")
        credit = {key: asset[key] for key in ("id", "title", "author", "attribution", "source_url", "sha256")}
        credits["assets"].append({**credit, "license": license_id, "license_url": detail.get("license_url"),
                                  "rights_verified_at": detail["verified_at"],
                                  "rights_evidence_url": detail.get("evidence_url"),
                                  "source_audio": "mixed" if original_audio else "excluded",
                                  "changes": "Trimmed and framed for 9:16, with Arabic narration and captions."})
    return timeline, alignment, credits, sources


def qc_job(root: Path, final_receipt: str, review_path: Path, metadata_path: Path) -> dict:
    with job_lock(root):
        state = load_state(root)
        require(state["mode"] == "production", "Production QC requires a production job.")
        try:
            blocker = state["blocker"]
            require(not blocker or blocker["step"] in ("qc", "export"),
                    f"Resolve the {blocker['step'] if blocker else ''} blocker before QC.")
            timeline, alignment, credits, sources = _evidence(root, state)
            preview = published_preview(root, state)
            require(preview is not None, "Render and review a preview before production QC.")
            key = state["steps"]["timeline"]["output_digest"]
            receipt = _final_receipt(root, final_receipt, preview, key)
            _, metadata_sha256 = _checked_metadata(metadata_path, credits["required_license"])
            binding = {"timeline_sha256": key, "preview_sha256": preview["output_sha256"],
                       "final_sha256": receipt["output_sha256"], "metadata_sha256": metadata_sha256}
            review = _final_review(review_path, binding)
            path = safe_child(root, receipt["path"])
            require(_media_hash(path) == binding["final_sha256"], "Final render differs from its verified receipt.")
            inputs = digest(json_bytes({**binding, "receipt": final_receipt, "review": review}))
            previous = state["steps"].get("qc")
            if previous and previous["input_digest"] == inputs:
                report = read_result(root, state, "qc", QC_VERSION)
            else:
                duration = timeline["duration_ms"]
                metadata = probe_media(path)
                metrics = _verify_output(metadata, PROFILES["final-test"], Fraction(duration, 1000),
                                         _frame(duration))
                video, audio = metadata["streams"]
                require(_media_hash(path) == binding["final_sha256"], "Final render changed during QC.")
                report = {"schema_version": 1, "result": "passed", "provenance": "real", "blockers": [],
                          "job_id": state["job_id"], "review": review, "final_receipt": final_receipt,
                          "preview_review": receipt["preview_review"], "final_path": receipt["path"],
                          "tested_hashes": {**binding, **{
                              f"{step}_sha256": state["steps"][step]["output_digest"]
                              for step in ("research", "footage", "shots", "script", "align")},
                              "voice_sha256": state["voice"]["sha256"]},
                          "alignment_method": alignment["provenance"]["method"],
                          "checks": ["verified_claim_links", "cleared_footage", "arabic_word_timing",
                                     "reviewed_visual_audio_originality", "final_streams_and_peak"],
                          "metrics": {**{name: value for name, value in metrics.items() if name != "metadata"},
                                      "video_codec": video["codec_name"], "pixel_format": video["pix_fmt"],
                                      "fps": FPS, "frames": int(video["nb_frames"]), "audio_codec": audio["codec_name"],
                                      "audio_channels": audio["channels"], "audio_rate": int(audio["sample_rate"]),
                                      "audio_peak_dbfs": receipt["audio_peak_dbfs"],
                                      "font": receipt["font"]["family"]},
                          "claim_count": len(sources["claims"]), "asset_count": len(credits["assets"])}
            updated = save_result(root, state, "qc", inputs, report, QC_VERSION)
        except (JobError, OSError, UnicodeError) as exc:
            if blocker and blocker["step"] == "export":
                state = {**state, "blocker": None}
            block(root, state, "qc", exc, QC_ACTION)
            raise
        return {"status": updated["status"], "artifact": "qc.json", "result": report["result"],
                "sha256": updated["steps"]["qc"]["output_digest"],
                "cache_hit": previous is not None and previous["input_digest"] == inputs}


def published_qc(root: Path, state: dict) -> dict | None:
    report = read_result(root, state, "qc", QC_VERSION)
    if report is not None:
        require(report.get("result") == "passed" and report.get("provenance") == "real"
                and report.get("blockers") == [], "Current QC report is ineligible for export.")
        key = state["steps"]["timeline"]["output_digest"]
        approval = load_json(safe_child(root, f"renders/{key}/current-final-review.json"))
        require(approval.get("receipt") == report["final_receipt"], "Final-test approval changed after QC.")
        require(_media_hash(safe_child(root, report["final_path"])) == report["tested_hashes"]["final_sha256"],
                "Final render differs from the committed QC report.")
    return report


def _metadata(path: Path, required_license: str | None) -> dict:
    payload = load_json(path)
    require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1,
            "Export metadata requires schema 1.")
    result = {"schema_version": 1}
    for field, limit in (("title", 150), ("description", 4000)):
        value = payload.get(field)
        require(isinstance(value, str) and 0 < len(value.strip()) <= limit and "#" not in value,
                f"Supply an export {field} of up to {limit} characters. Give hashtags in the separate list.")
        result[field] = value.strip()
    tags = payload.get("hashtags")
    require(isinstance(tags, list) and len(tags) <= 5
            and all(isinstance(tag, str) and re.fullmatch(r"#[\w]{1,64}", tag) for tag in tags)
            and len({tag.casefold() for tag in tags}) == len(tags),
            "Supply up to five distinct hashtags starting with # and containing no spaces.")
    result["hashtags"] = tags
    require(payload.get("license") == required_license,
            f"{required_license} is required for this ShareAlike export." if required_license
            else "Omit the derivative license when none is required by the recorded grants.")
    if required_license:
        result.update(license=required_license, license_url=LICENSES[required_license])
    return result


def _checked_metadata(path: Path, required_license: str | None) -> tuple[dict, str]:
    require(path.is_file() and not path.is_symlink(), "Supply a regular delivery metadata JSON file.")
    raw = manifest_bytes(path)
    metadata = _metadata(path, required_license)
    require(raw == manifest_bytes(path), "Delivery metadata changed while it was being read.")
    return metadata, digest(raw)


def _verify_bundle(directory: Path, files: dict) -> None:
    require(directory.is_dir() and {entry.name for entry in directory.iterdir()} == files.keys(),
            "Export bundle is incomplete or has unexpected files. Restore it or move it aside and retry export.")
    for name, expected in files.items():
        path = safe_child(directory, name)
        actual = _media_hash(path) if name == "final.mp4" else digest(manifest_bytes(path))
        require(actual == expected, f"Export bundle checksum mismatch for {name}.")


def published_export(root: Path, state: dict) -> dict | None:
    receipt = read_result(root, state, "export", EXPORT_VERSION)
    if receipt is not None:
        _verify_bundle(safe_child(root, receipt["directory"]), receipt["files"])
    return receipt


def export_job(root: Path, metadata_path: Path) -> dict:
    with job_lock(root):
        state = load_state(root)
        require(state["mode"] == "production", "Export requires a production job.")
        try:
            blocker = state["blocker"]
            require(not blocker or blocker["step"] == "export",
                    f"Resolve the {blocker['step'] if blocker else ''} blocker before export.")
            report = published_qc(root, state)
            require(report is not None, "Pass production QC before export.")
            _, _, credits, sources = _evidence(root, state)
            metadata, metadata_sha256 = _checked_metadata(metadata_path, credits["required_license"])
            require(metadata_sha256 == report["tested_hashes"]["metadata_sha256"],
                    "Delivery metadata differs from the reviewed file. Run QC with the revised metadata.")
            payloads = dict(zip(JSON_FILES, (metadata, credits, sources, report)))
            documents = {name: json_bytes(payload) for name, payload in payloads.items()}
            files = {name: digest(data) for name, data in documents.items()}
            files["final.mp4"] = report["tested_hashes"]["final_sha256"]
            key = digest(json_bytes(files))
            relative = f"export/{key}"
            destination = safe_child(root, relative)
            reused = destination.exists()
            if not reused:
                ensure_directory(destination.parent)
                source = safe_child(root, report["final_path"])
                with tempfile.TemporaryDirectory(prefix=".delivery-", dir=destination.parent) as folder:
                    staged = Path(folder) / "bundle"
                    ensure_directory(staged)
                    hash_local(source, files["final.mp4"], copy=staged / "final.mp4")
                    for name, data in documents.items():
                        atomic_bytes(staged / name, data)
                    _verify_bundle(staged, files)
                    sync_directory(staged)
                    os.rename(staged, destination)
            _verify_bundle(destination, files)
            sync_directory(destination.parent)
            receipt = {"schema_version": 1, "directory": relative, "files": files,
                       "qc_sha256": state["steps"]["qc"]["output_digest"], "published": False}
            updated = save_result(root, state, "export", key, receipt, EXPORT_VERSION)
        except (JobError, OSError, UnicodeError) as exc:
            block(root, state, "export", exc, EXPORT_ACTION)
            raise
        return {**receipt, "status": updated["status"], "output": str(destination), "cache_hit": reused}
