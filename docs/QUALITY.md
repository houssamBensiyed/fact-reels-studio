# Acceptance and quality gates

## Development definition of done
A phase is done only when its required tests run successfully and the evidence is recorded in `docs/STATUS.md`. Keep mocked tests distinct from local live tests. A blocked live gate remains blocked until the user supplies the needed asset, consent or environment. Use one small fixture per behavior; never fill repo with media. Tests may generate temporary synthetic assets for codec, crop, font and timing checks; no fixture is eligible for production export.

## Production checklist (fail closed)
1. Fact evidence: every factual beat has verified sources and no unresolved contradictions. Mark beliefs/uncertain facts as attributed or omit.
2. Rights: each used real asset has documented clearance for intended reuse; attribution and source audio terms respected. Real shot evidence, no unrelated generic replacement, no stripped watermarks. Reject unknown.
3. Voice: valid PCM WAV (normalized via approved importer later), audio hash and request ID match, transcript actually matches or has approved corrections, no truncation/clipping, target duration reviewed if out of bounds.
4. Timeline: coverage across narration, meaningful visual match, source times valid, no black/unintended gaps, output in range, stable crop, no distorted clips. Inspect hook and payoff as well as shot boundaries.
5. Captions: actual speech timestamps, correct Arabic RTL/shaping, <=2 lines, short chunks, center/safe region placement; inspect representative frames, mixed numbers/punctuation, longest words, busy backgrounds and critical actions. Use a local font that supports Arabic and ensure libass shaping, not reversed strings. No claims of visual QA based solely on ffprobe.
6. Technical: FFprobe confirms 1080x1920, H.264, AAC, yuv420p, 30 fps for final; audio/video duration within agreed tolerance (e.g. 100 ms after encoding), peak levels checked, intelligible narration, no unintended music. Preview output separate from final.
7. Originality/metadata: original script and meaningful editing; title/description match topic, <=5 relevant hashtags, citations/credits and QA report exported. No fake "like button" bait, no promises of monetization or virality.
8. Human review when needed: if actual media cannot be viewed/listened to in environment, require local/manual confirmation; do not mark visual/voice gates passed. Do not publish automatically.

## Cost control
Render short low-resolution previews and only render final once after checks. Cache ffprobe, contact sheets, alignment and draft outputs by input hash/tool settings. Inspect targeted frames and concise logs rather than repeated full video or repository scans. Use deterministic unit/integration tests; no agent per clip or word.
