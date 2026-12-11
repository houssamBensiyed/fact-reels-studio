"""Run via python -m reelstudio (no installation required)."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import sys
from .jobs import JobError, job_dir, load_state, new_job
from .voice import import_voice, request_voice

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fact Reels Studio starter")
    p.add_argument("--workspace", type=Path, default=Path("workspace"), help="Local job workspace (before command)")
    cmds = p.add_subparsers(dest="command", required=True)
    cmds.add_parser("doctor", help="Inspect tools (does not install or authenticate)")
    for command in ("new", "status"):
        sub = cmds.add_parser(command)
        sub.add_argument("job_id")
    req = cmds.add_parser("request-voice")
    req.add_argument("job_id")
    req.add_argument("--script", required=True, type=Path)
    req.add_argument("--style", required=True, type=Path)
    imp = cmds.add_parser("import-voice")
    imp.add_argument("job_id")
    imp.add_argument("audio", type=Path)
    imp.add_argument("--request-id", help="Optional expected request fingerprint; recommended for resume")
    return p

def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            result = {"python": sys.version.split()[0], "tools": {n: shutil.which(n) for n in ("git", "ffmpeg", "ffprobe", "codex", "node")},
                      "note": "Only Python is required for starter tests. Tool presence does not establish Codex model/agent support."}
        elif args.command == "new":
            root = new_job(args.workspace, args.job_id)
            result = load_state(root)
        else:
            root = job_dir(args.workspace, args.job_id)
            if args.command == "status":
                result = load_state(root)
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
