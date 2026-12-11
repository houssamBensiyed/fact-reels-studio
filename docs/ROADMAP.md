# Development roadmap

Run one phase per task. Default main model Sol Medium; choose Sol High only where noted/needed. The agent roles are automatically selected according to AGENTS.md. The suggestions below are not instructions to spawn every named agent.

| Phase / prompt | Deliverable | Default agent use |
|---|---|---|
| 00 `00-bootstrap.txt` | Verify tools, models, config, tests and phase plan | Main Sol + one harmless Luna smoke if supported |
| 01 `01-foundation.txt` | Harden resumable job engine, manual voice, artifact validation | backend + test_worker, or main Sol alone |
| 02 `02-media-slice.txt` | Working vertical draft from local clip + WAV + supplied cues | media + test_worker |
| 03 `03-facts-sourcing.txt` | Evidence and rights-gated real footage discovery/import | research + test_worker if useful |
| 04 `04-footage-intelligence.txt` | Shot/contact-sheet indexing and verified action segments | media or backend + editor if independent |
| 05 `05-script-planning.txt` | Claim- and shot-linked Arabic script and voice request | editor + main Sol validation |
| 06 `06-alignment-editing.txt` | Local word alignment, dynamic scene cuts, animated center captions | media + test_worker; Sol High integration if needed |
| 07 `07-integrated-qa.txt` | One fully checked real reel, resume pipeline, export bundle | backend/main Sol + independent reviewer; Astra only for hard issues |
| 08 `08-browser-voice-optional.txt` | Optional authorized local Google AI Studio adapter | backend + test_worker; no live run without permission |
| 09 `09-batch-hardening.txt` | Bounded batch jobs, recovery, documentation and release tests | backend/main Sol + reviewer if needed |

Phase 00 verifies actual client support; 01-07 are the mandatory MVP. Phase 08 can be skipped and later resumed. 09 can follow 07 without 08. Browser mode is not needed for a functioning product. Phases 01-06 may advance after their mandatory implementation/offline gates pass if a separately listed live check lacks an authorized asset or local capability; mark that live check pending and carry it to phase 07. Never mark an unperformed live test passed. Phase 07 requires a real end-to-end pass for production readiness. Only request user input when genuinely blocking (e.g. an authorized source clip, manual voice WAV, visual check, permissions). Otherwise make and document sensible reversible choices.

For each phase use `Read AGENTS.md and docs/STATUS.md. Execute prompts/dev/<filename> exactly. Verify, update status and stop.` New session recommended to limit accumulated context. Commit or review changes after each successful phase using the user's normal Git workflow. Do not spawn more agents to review every micro-change.
