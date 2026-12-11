"""Run via python -m reelstudio (no installation required)."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import sys
from .jobs import JobError, job_dir, load_state, new_job, next_gate
from .media import media_capabilities, probe_media, render_media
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
        elif args.command == "new":
            root = new_job(args.workspace, args.job_id, mode="production" if args.production else "demo")
            result = load_state(root)
        else:
            root = job_dir(args.workspace, args.job_id)
            if args.command in ("status", "resume"):
                result = load_state(root)
                result["next_gate"] = next_gate(result)
                if args.command == "resume" and result["next_gate"] == "import_voice":
                    result["request"] = read_request(root, result["request_id"])
                    result["action"] = "Record the script with the supplied style, then import audio with --request-id."
                elif args.command == "resume" and result["next_gate"] == "request_voice":
                    result["action"] = "Run request-voice with --script and --style."
                elif args.command == "resume" and result["next_gate"]:
                    result["action"] = "This gate requires a later development phase."
            elif args.command == "request-voice":
                result = request_voice(root, args.script, args.style)
            else:
                result = import_voice(root, args.audio, args.request_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (JobError, OSError, UnicodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
