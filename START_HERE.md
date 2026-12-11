# Start here: first Codex task

1. Import this repository into GitHub (README has the commands). Prefer a private repository.
2. Start Codex in this repository. Use GPT-6.2 Sol at Medium reasoning and Standard speed as the normal default; High for a difficult integration. If the client/account lacks that model, choose its available economical coding model. Do not blindly enable Ultra, Extra High, or Fast.
3. In a **new session**, paste only:

```text
Read START_HERE.md and AGENTS.md. Execute prompts/dev/00-bootstrap.txt exactly. Verify the project-scoped agents and starter tests, update docs/STATUS.md, and stop after Phase 00.
```

4. After the phase is accepted and saved to the branch, run the next phase in a new session. Do not ask Codex to implement all phases at once. Use the template below for subsequent phases:

```text
Read AGENTS.md and docs/STATUS.md. Execute prompts/dev/01-foundation.txt. Follow the phase acceptance gates, record evidence, and stop when this phase is complete or blocked.
```

Replace only the filename with the next phase listed in docs/ROADMAP.md. Do not advance past a failed mandatory gate.

## Environment choices

- Arch Linux: Python 3.11+ and Git; add FFmpeg with libass/Arabic shaping for media phases. Example: `sudo pacman -S --needed python git ffmpeg` (review before running; do not perform a partial system upgrade). FFmpeg capabilities must be probed, not assumed.
- Codex CLI: use ChatGPT sign-in if available and permitted; API-key sessions use separate billing. `codex` starts the interactive session. Use `/model` to inspect available models, `/status` if supported to inspect usage, and `/subagents` where supported. Do not assume CLI slash commands exist in every client.
- Phase 00 verifies current client capabilities and agent loading. If unavailable, the documented sequential fallback is valid; never claim a delegation occurred unless it did.
- Browser integration is optional, local, and uses an authorized dedicated profile with interactive sign-in. The manual voice gateway is the default.
- Keep network access, permission prompts and workspace security controls enabled. Do not grant unrestricted shell/network access just to automate a reel.

## Starter status

The ZIP contains initial working commands, tests, specs, prompts and agent configurations. No actual real footage search, ASR alignment, video rendering or browser automation has been implemented yet. Those are the development phases. No actual Codex quota or agent-loading verification can be inferred from this archive alone.
