# Multilingual channel policy

## Production input

Ask for script language only if missing from a new production request. For a single-language batch, ask once at most; all reels inherit the saved batch profile and the original target count. Resume from the stored ID without asking again. The user may give a language name or code; map unambiguous names to the configured default language (German = de, English = en, French = fr, Spanish = es, Arabic = ar). If they give a locale, honor it rather than silently substituting another locale. The CLI accepts an explicit BCP-47-style code (language, optional script/region/variants), not a language name. For a missing profile, create or request a suitable configuration before production and disclose the chosen locale/dialect. No language fallback or auto-translation without user direction.

## Profiles

Store channel profiles under `config/channels/<channel_id>.json`. IDs are stable and unique. Each profile declares `id`, `locale`, `direction` (`ltr` or `rtl`), `narration_style`, `voice_style`, `caption_font`, `caption_max_words` and `metadata_style`. Profile changes affect new jobs only. `new ID --language de` resolves `facts-de.json`; `--channel ID` explicitly chooses another profile; a bare language must match the profile's primary language, and an explicit locale must match the complete locale. A new language profile doesn't require recompiling the Go core. Actual ASR/font/render support for a new language must be verified before publishable output; do not claim universal speech or typography support merely because configuration works.

Example: save the following as `config/channels/facts-pt-br.json`, then run `./studio new portugal01 --language pt-BR --channel facts-pt-br` (choose an appropriate ID for your reel).

```json
{
  "id": "facts-pt-br",
  "locale": "pt-BR",
  "direction": "ltr",
  "narration_style": "Natural Brazilian Portuguese, concise and conversational.",
  "voice_style": "Curious Brazilian Portuguese documentary narration, clear and brisk.",
  "caption_font": "Noto Sans",
  "caption_max_words": 5,
  "metadata_style": "Original Brazilian Portuguese title, description and relevant hashtags."
}
```

Add another profile for a second channel in the same language, or a different region. The supplied German default is standard German rather than a regional dialect. English en-US, French fr-FR, Spanish es-419 and broadly understandable Arabic ar are initial editable choices, not requirements.

## State, research and media

- Required locale and channel are snapshotted in job state before research or script work. A resumed job must honor that snapshot; a different language creates a separate job. Store voice request ID, locale and channel together; never reuse a different language's voice, captions or alignment. Old Python/Go-v1 starter states are not compatible with this version; use fresh starter jobs or add an explicit migration in Phase 01.
- A topic can have shared claims/sources, footage licenses and indexes independent of narration language. Search the source event's local-language names even when producing German or another output language. Phase 09 introduces a content-addressed shared topic cache with rights scope, source dates, hashes, access controls, and revalidation. Before then a single job owns its artifacts. Never cross-use footage with incompatible territory, platform, commercial or derivative permissions.
- Adapt storytelling and wording natively, not word-for-word translation. Retain verified facts and attribution. Each language has distinct script, voice prompt, WAV, ASR alignment, timing, captions, timeline, QA, localized metadata and output path. Speech duration can differ; do not force an identical timeline between languages. Group subtitles according to language and script; support Unicode punctuation, accents, compounds, RTL shaping, script-specific segmentation and readable line wrapping. Never reverse Arabic characters or strip meaningful accents.
- Phase 07 live acceptance should cover at least one LTR and one RTL run, with actual speech and visible captions. Offline fixtures cover all five profiles. For each additional language, verify alignment and font coverage before declaring it publishable. No duplicate boilerplate spam or automatic publishing.
- Planned export organization: `output/<channel_id>/<job_id>/` with `final.mp4`, localized `metadata.json`, `credits.json` and `qc.json`. The starter currently persists job state in `workspace/jobs/<job_id>/`; rendering/export/shared topic cache are phase deliverables, not implemented now.

## Example production requests (after MVP)

```text
Language: German (de-DE).
Produce one 30-40 second fact reel about an unusual human skill.
Use the manual voice provider. Execute prompts/production/produce-reel.txt.
```

```text
Language: French (fr-FR).
Create a new reel for facts-fr about verified topic <topic_id>.
Reuse eligible research and footage if available; write native French narration.
Execute prompts/production/produce-reel.txt.
```

Single-language bulk production is the primary use case. For example, `Language: German. Quantity: 270 reels. Topic: fascinating real-world facts. Execute prompts/production/batch-reels.txt.` A mixed-language request can be expressed as separate batches (e.g. 270 German and 20 French). Each pending audio request includes batch ID, slot/job ID, channel, locale and request ID. Import into the correct job only. See docs/BATCHES.md for starter commands and the Phase 09 runner.
