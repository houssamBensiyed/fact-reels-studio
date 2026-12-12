# Agent policy and usage budget

The main agent is the coordinator and integration owner, not an eighth spawned agent. Available roles are definitions, not a standing team of seven active sessions. Each task should use only the roles that materially improve quality or parallel speed.

| Role | Preferred model / effort | When to use |
|---|---|---|
| Main (default) | GPT-6.2 Sol / medium | Planning, integration, bounded work; high on difficult integration |
| backend | GPT-6.2 Sol / medium | Core state, providers, CLI |
| media | GPT-6.2 Sol / medium | Timing, audio, rendering, caption engineering |
| research | GPT-6.2 Sol / medium | Evidence, discovery, media rights |
| editor | GPT-6.1 Terra / medium | Visual analysis, native multilingual scripts, scene matching |
| test_worker | GPT-6 Luna / high | Focused tests, simple code or bug fixes |
| reviewer | GPT-6.2 Sol / high | Independent correctness review; never writes fixes |
| architect | GPT-6.2 Astra / high | Rare design or hard bug escalation; no code edits |

Model IDs and current standalone custom-agent schema were checked against OpenAI docs on 2026-12-11. Account/client availability is NOT verified. If a named model is unavailable, choose an available economical equivalent and compatible effort (Sol medium as first fallback); document the actual model and, if necessary, update that role config with user-approved settings. A client that cannot honor custom configurations should not pretend it did. Native role instructions are advisory, not a security boundary; all workers inherit parent permissions.

## How to decide

1. Read the requested task and relevant files; if a trivial or sequential task, do it in the main Sol session. Record why no delegation was useful.
2. If one independent workstream exists, assign one specialist. If two are genuinely independent, assign both with disjoint file ownership. Do not spawn a third concurrently. Ordinarily <=2 total spawned agents per phase, including review. If a review is required, reserve one slot/assignment for it.
3. Each assignment names task, allowed paths, input artifacts, expected output, test command, constraints and stop condition. The parent owns shared schema/config and resolves integration conflicts. Workers report summaries, not enormous logs.
4. Review and fix are distinct. For a critical review, a read-only Sol High reviewer returns concrete findings. Only if hard/high-risk, escalate to Astra High instead of default reviewer (or after explicit approval for another spawn). Send fixes to original specialist or Luna for small repairs; main Sol can apply a targeted fix if the delegation budget is exhausted. Re-run tests; do not loop review agents indefinitely.
5. Use a fresh session per phase. Persist decisions and test evidence in `docs/STATUS.md`. Do not run the same analysis again just because the chat reset. Use Standard speed. No Ultra/Extra High or automatic recursive fanout. Monitor the actual usage indicator if accessible; never predict a guaranteed number of tasks per rolling window.

## Production limits (initial defaults)
- One reel at a time, one chosen topic, up to 3 candidate topics, 12 search queries, 10 candidate clips and 24 sampled frames per shortlisted clip. Hard failures or rights uncertainty -> reject, select an eligible alternative or queue a use-specific review; don't expand searches indefinitely. These are software/task budgets, not the service's billing limit.
- Reuse verified sources, footage indexes and rendered intermediates by content hash. Across languages, share only eligible research/footage after revalidation; regenerate language-dependent artifacts. Keep Docker dependencies and local build/model caches warm. Pass concise claim IDs, shot IDs and contact sheets to models, not raw videos/transcripts repeatedly. Sample denser only for a relevant action where necessary. Deterministic cut detection, audio alignment, encoding and checks should not invoke Codex.
- Max two retries for a transient operation (with backoff); no retries on consent/auth/rights/quota blockers. One revision of script/timeline after QA, then stop for review if unresolved. Never keep an agent alive waiting for human-generated voice.
- Default voice provider `manual`. No browser automation or API unless explicitly configured. Single reel stops at `awaiting_voice`; a batch groups requests (default 10) and processes other runnable jobs before handing off. Provide exact script/style/locale/request IDs. Resume with matching WAVs; no re-search.
- For large batches, use the same persisted manifest and small work groups. No per-reel fresh team, no agent per clip, no Astra per script. Reuse bounded specialist assignments for several distinct reels when useful. Keep one active job by default; use deterministic queue/status commands, cache outputs, and compact checkpoints before limits. No guarantee about how many reels fit in a five-hour window.

## Native capability check and sequential fallback
Phase 00: inspect actual runtime/client, verify trusted project config and recognized agent definitions. If native tools are visible, spawn one `test_worker` for a harmless read-only smoke task (list test names, no edits); inspect actual outcome and model metadata if surfaced. A TOML parse alone is not proof of native support. If tools, model selection or role loading are unavailable, record it and use main Sol to carry out the same roles in sequence. For Astra-only sessions, return a code-free handoff for Sol instead of violating the architecture-only restriction. Subsequent tasks automatically recheck capability and do not re-run the smoke unless config/runtime changed.

## Official references
- https://developers.openai.com/codex/subagents (custom agents and delegation)
- https://developers.openai.com/codex/config-reference (configuration keys)
- https://developers.openai.com/codex/models (models and IDs)
- https://developers.openai.com/codex/pricing (usage varies by context, model, effort, and tools)
