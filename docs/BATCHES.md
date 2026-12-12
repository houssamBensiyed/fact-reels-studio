# Large, resumable production batches

## User contract
A single request defines one script language/channel and target count. Example: `Produce 270 German reels about fascinating real-world facts. Execute prompts/production/batch-reels.txt.` Choose distinct topics automatically if none supplied. Do not ask for language or quantity again during that batch. Mixed-language requests are separate explicit groups, each with its own immutable language and count. Topic/category, duration and provider are optional overrides; otherwise use documented defaults. The default manual voice provider remains available.

## Working starter CLI (not the complete production runner)

```sh
./studio batch-new german270 --language de --count 270 --topic "Fascinating facts"
./studio batch-job german270 --index 1
./studio batch-status german270
./studio request-voice batch-german270-000001 --script examples/demo-script-de.txt
```

The target is persisted in `workspace/batches/german270/batch.json`, with a full channel profile snapshot. The starter supports 1-10000 slots per batch, with a 48-character safe batch ID. Each slot creates an immutable owned job ID such as `batch-german270-000001`; creating/accessing that slot again returns its state instead of allocating another. No language flag is needed for `batch-job`. Profile changes only affect future batches. A duplicate batch ID is rejected; use `batch-status` rather than overwriting it. Starter commands are designed for serialized use; production locking, interrupted creation recovery and full scheduler are Phase 01/09 requirements. The starter only tracks draft, awaiting_voice and voice_ready; it cannot export reels.

## Phase 09 runner contract
- Initialize or reopen a batch exactly once. Process one runnable job at a time by default. Save slot stage, artifact hashes, selected topic, attempts, blockers, evidence, voice request and progress after every successful stage. Keep the full target immutable unless the user explicitly requests a versioned change.
- Continue until the requested count of **distinct, verified, QC-passed final MP4 exports** exists, or a genuine blocker/session or resource limit stops progress. A rejected candidate, draft, script, audio file, or render that failed QC does not count. Replace an invalid topic within its slot under bounded search/attempt budgets, not by inflating the target or silently skipping failures. Deduplicate topics, scripts and substantially identical footage; original factual insight and meaningful commentary are required. Validate output hashes/existence when counting completed reels.
- Reuse verified research and eligible source assets through a content-addressed cache, while keeping scripts, voice, alignment, timelines, metadata and QA independent. Recheck use-specific rights on each export, including across languages and channels. Prefer deterministic code for queue, indexing, render and QC; no agent for every reel/clip. Keep batch state compact and load only needed files.
- First finish any ready jobs. With manual voice, prepare up to 10 outstanding voice requests by default (configurable, not the total batch size), each with exact script, style, locale, batch ID, slot, job ID and request fingerprint. Write a grouped manifest and human-readable handoff. Audio filenames should include stable IDs; reject ambiguous/mismatched imports. Accept a partial group, process all runnable jobs, then prepare remaining requests within the backlog limit. Do not hold a session open waiting. Group rights-review requests similarly. Skip blocked slots while others are runnable, and report a concise list of actions only when needed.
- Respect actual Codex session and usage limits. A request for 270 is a persistent production goal, not authorization to evade quotas or a promise of a single uninterrupted session. Save a checkpoint and return batch ID, completed count, waiting voice/review, runnable count, blocked count and exact resume instruction. No automatic publishing.
- `prompts/production/resume-batch.txt` must reopen the existing manifest and continue the outstanding slots, not create a new batch. Resume uses saved language/count; accept a partial set of voice files or review decisions without restarting. Avoid duplicates after interrupted imports/renders/exports. Report remaining blockers if progress cannot continue.

## Tests required before declaring production ready
Offline 20- and 270-slot simulations, profile inheritance/snapshot, same-slot idempotency, partial voice imports, retry and crash recovery, failure replacement, review invalidation, output deduplication, correct passing-export count, bounded queue and resource usage. Fixtures are not real footage or publishable outputs. Verify actual representative end-to-end runs per supported locale before production.
