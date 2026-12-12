"""Run via python -m reelstudio (no installation required)."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import sys
from .alignment import align_job, published_alignment
from .delivery import QC_ACTION, export_job, published_export, published_qc, qc_job
from .editing import published_preview, render_job
from .footage_index import build_index
from .jobs import JobError, job_dir, job_lock, load_state, new_job, next_gate, safe_child
from .media import media_capabilities, probe_media, render_media
from .script_planning import prepare_script, published_script
from .shots import REVIEW_ACTION, import_shots, index_footage, search_shots
from .sourcing import import_input, sourcing_limits, validate_input, verify_published
from .timeline import published_timeline, timeline_job
from .voice import import_voice, read_request, request_voice

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fact Reels Studio")
    p.add_argument("--workspace", type=Path, default=Path("workspace"), help="Local job workspace (before command)")
    cmds = p.add_subparsers(dest="command", required=True)
    cmds.add_parser("doctor", help="Inspect tools (does not install or authenticate)")
    for command in ("new", "status", "resume"):
        sub = cmds.add_parser(command)
        sub.add_argument("job_id")
        if command == "new":
            sub.add_argument("--production", action="store_true", help="Require production prerequisite gates")
    req = cmds.add_parser("request-voice")
    req.add_argument("job_id")
    req.add_argument("--script", required=True, type=Path)
    req.add_argument("--style", required=True, type=Path)
    imp = cmds.add_parser("import-voice")
    imp.add_argument("job_id")
    imp.add_argument("audio", type=Path)
    imp.add_argument("--request-id", help="Active request fingerprint (required in production)")
    for command, help_text in (
        ("research", "Import reviewed research into a production job"),
        ("discover-footage", "Record footage candidates without acquiring files"),
        ("import-footage", "Import authorized local footage into a production job"),
        ("validate-research", "Validate a research manifest offline"),
        ("validate-footage", "Validate candidate metadata or a local footage manifest offline"),
    ):
        sub = cmds.add_parser(command, help=help_text)
        if not command.startswith("validate-"):
            sub.add_argument("job_id")
        sub.add_argument("manifest", type=Path)
        sub.add_argument("--config", type=Path, help="Production JSON with sourcing limits")
        if command == "validate-footage":
            sub.add_argument("--job-root", type=Path, help="Base for paths in an installed footage manifest")
    index = cmds.add_parser("index-footage", help="Index an authorized asset already imported into a production job")
    index.add_argument("job_id")
    index.add_argument("asset_id")
    fixture = cmds.add_parser("index-fixture", help="Index a marked development fixture outside production jobs")
    fixture.add_argument("clip", type=Path)
    for sub in (index, fixture):
        sub.add_argument("--start-ms", type=int, help="Targeted refinement start in source milliseconds")
        sub.add_argument("--end-ms", type=int, help="Targeted refinement end in source milliseconds")
    labels = cmds.add_parser("import-shots", help="Validate and import shot labels based on indexed frames")
    labels.add_argument("job_id")
    labels.add_argument("manifest", type=Path)
    script = cmds.add_parser("prepare-script", help="Import a reviewed script, plan provisional scenes and request manual voice")
    script.add_argument("job_id")
    script.add_argument("manifest", type=Path)
    search = cmds.add_parser("search-shots", help="Search imported shot observations and evidence")
    search.add_argument("job_id")
    search.add_argument("--action", help="Case-insensitive substring of observed action")
    search.add_argument("--asset-id")
    search.add_argument("--evidence-key", help="Index key of a referenced contact sheet")
    search.add_argument("--review", choices=("all", "pending", "reviewed"), default="reviewed")
    align = cmds.add_parser("align", help="Import reviewed Arabic word timings or request optional Groq transcription")
    align.add_argument("job_id")
    alignment_input = align.add_mutually_exclusive_group()
    alignment_input.add_argument("--groq", action="store_true", help="Send the active WAV to Groq for word timing")
    alignment_input.add_argument("--review", type=Path, help="Reviewed word timing file bound to the current WAV")
    timeline = cmds.add_parser("timeline", help="Plan actual cuts and captions from reviewed footage and aligned speech")
    timeline.add_argument("job_id")
    timeline.add_argument("--options", type=Path, help="Reviewed action boxes, ambience choices and duration exception")
    edit = cmds.add_parser("render", help="Render the committed timeline")
    edit.add_argument("job_id")
    profile = edit.add_mutually_exclusive_group(required=True)
    profile.add_argument("--preview", action="store_true")
    profile.add_argument("--final-test", action="store_true")
    edit.add_argument("--review", type=Path, help="Passed review of the current preview, required for final-test")
    qc = cmds.add_parser("qc", help="Record production QC for an inspected final-test render")
    qc.add_argument("job_id")
    qc.add_argument("--final-receipt", required=True, help="Job-relative review_receipt printed by render --final-test")
    qc.add_argument("--review", required=True, type=Path, help="Final review bound to the current rendered media")
    qc.add_argument("--metadata", required=True, type=Path, help="The title, description, hashtags and license inspected in review")
    export = cmds.add_parser("export", help="Create a local delivery bundle after production QC")
    export.add_argument("job_id")
    export.add_argument("--metadata", required=True, type=Path, help="Reviewed title, description, hashtags and license")
    probe = cmds.add_parser("probe-media", help="Inspect a local clip with FFprobe")
    probe.add_argument("clip", type=Path)
    render = cmds.add_parser("render-media", help="Render a development preview or final-profile test")
    render.add_argument("clip", type=Path)
    render.add_argument("narration", type=Path)
    render.add_argument("cues", type=Path)
    render.add_argument("output", type=Path)
    render.add_argument("--start-ms", type=int, default=0, help="Start of the source clip segment")
    render.add_argument("--profile", choices=("preview", "final-test"), default="preview")
    provenance = render.add_mutually_exclusive_group(required=True)
    provenance.add_argument("--synthetic", action="store_true", help="Mark generated fixture input")
    provenance.add_argument("--authorized-clip", action="store_true", help="Attest that the local clip is authorized for this test")
    return p

def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            result = {"python": sys.version.split()[0], "tools": {n: shutil.which(n) for n in ("git", "ffmpeg", "ffprobe", "codex", "node")},
                      "note": "PCM WAV import requires only Python. Other supported voice formats require FFmpeg.",
                      "media": media_capabilities()}
        elif args.command == "probe-media":
            result = probe_media(args.clip)
        elif args.command == "render-media":
            result = render_media(args.clip, args.narration, args.cues, args.output,
                                  start_ms=args.start_ms, profile=args.profile, synthetic=args.synthetic)
        elif args.command == "index-fixture":
            cache = safe_child(args.workspace, ".cache/footage-fixtures")
            result = build_index(args.clip, cache, start_ms=args.start_ms, end_ms=args.end_ms)
            result.update(provenance="fixture", contact_sheet=str(cache / result["key"] / "contact.jpg"))
        elif args.command == "new":
            root = new_job(args.workspace, args.job_id, mode="production" if args.production else "demo")
            result = load_state(root)
        elif args.command in ("validate-research", "validate-footage"):
            result = validate_input(args.command.removeprefix("validate-"), args.manifest,
                                    sourcing_limits(args.config), job_root=getattr(args, "job_root", None))
        else:
            root = job_dir(args.workspace, args.job_id)
            if args.command in ("status", "resume"):
                with job_lock(root):
                    result = load_state(root)
                    verify_published(root, result)
                    published_script(root, result)
                    published_alignment(root, result)
                    published_timeline(root, result)
                    published_preview(root, result)
                    published_qc(root, result)
                    delivery = published_export(root, result)
                result["next_gate"] = next_gate(result)
                blocker = result["blocker"]
                if delivery and not blocker and result["next_gate"] is None:
                    result["export_directory"] = delivery["directory"]
                if (args.command == "resume" and blocker
                        and (blocker["step"] in result["steps"] or blocker["step"] == result["next_gate"])):
                    result["next_gate"] = blocker["step"]
                    result["action"] = blocker["action"]
                    if blocker["step"] == "import_voice":
                        result["request"] = read_request(root, result["request_id"])
                elif args.command == "resume" and result["next_gate"] == "import_voice":
                    result["request"] = read_request(root, result["request_id"])
                    result["action"] = "Record the script with the supplied style, then import audio with --request-id."
                elif args.command == "resume" and result["next_gate"] == "request_voice":
                    result["action"] = "Run request-voice with --script and --style."
                elif args.command == "resume" and result["next_gate"] == "research":
                    result["action"] = "Run research with a reviewed research manifest."
                elif args.command == "resume" and result["next_gate"] == "footage":
                    candidate_path = safe_child(root, "footage/candidates.json")
                    if candidate_path.is_file():
                        result["candidates"] = candidate_path.relative_to(root).as_posix()
                        result["action"] = "Use the saved candidates and run import-footage with authorized local files."
                    else:
                        result["action"] = "Record candidates with discover-footage, then use import-footage with authorized local files."
                elif args.command == "resume" and result["next_gate"] == "shots":
                    result["action"] = f"Run index-footage on an installed asset. {REVIEW_ACTION}"
                elif args.command == "resume" and result["next_gate"] == "script":
                    result["action"] = "Review the current claims and contact sheets, then run prepare-script with the script manifest."
                elif args.command == "resume" and result["next_gate"] == "align":
                    result["action"] = "Run align with a reviewed word timing file or opt in to Groq transcription."
                elif args.command == "resume" and result["next_gate"] == "timeline":
                    result["action"] = "Run timeline against the active alignment and review its selected cuts."
                elif args.command == "resume" and result["next_gate"] == "preview":
                    result["action"] = "Run render --preview, then inspect and listen to the output."
                elif args.command == "resume" and result["next_gate"] == "qc":
                    result["action"] = QC_ACTION
                elif args.command == "resume" and result["next_gate"] == "export":
                    result["action"] = "Run export with reviewed title, description, hashtags and applicable license."
            elif args.command == "request-voice":
                result = request_voice(root, args.script, args.style)
            elif args.command == "import-voice":
                result = import_voice(root, args.audio, args.request_id)
            elif args.command == "index-footage":
                result = index_footage(root, args.asset_id, start_ms=args.start_ms, end_ms=args.end_ms)
            elif args.command == "import-shots":
                result = import_shots(root, args.manifest)
            elif args.command == "prepare-script":
                result = prepare_script(root, args.manifest)
            elif args.command == "align":
                alignment = align_job(root, groq=args.groq, review=args.review)
                result = {"artifact": "alignment.json", "words": len(alignment["tokens"]),
                          "duration_ms": alignment["duration_ms"], "method": alignment["provenance"]["method"]}
            elif args.command == "timeline":
                result = timeline_job(root, args.options)
            elif args.command == "render":
                result = render_job(root, profile="preview" if args.preview else "final-test", review=args.review)
            elif args.command == "qc":
                result = qc_job(root, args.final_receipt, args.review, args.metadata)
            elif args.command == "export":
                result = export_job(root, args.metadata)
            elif args.command == "search-shots":
                result = search_shots(root, action=args.action, asset_id=args.asset_id,
                                      evidence_key=args.evidence_key, review=args.review)
            else:
                kind = {"research": "research", "discover-footage": "discovery", "import-footage": "footage"}[args.command]
                result = import_input(root, kind, args.manifest, sourcing_limits(args.config))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (JobError, OSError, UnicodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
