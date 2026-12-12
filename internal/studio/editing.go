package studio

import (
	"errors"
	"fmt"
	"sort"
	"strings"
)

// EditingPolicy is a creative timing policy, not a copyright safe harbor.
// Durations are integer milliseconds; source intervals are half-open.
type EditingPolicy struct {
	MinClipMS             int64 `json:"min_clip_ms"`
	PreferredMinClipMS    int64 `json:"preferred_min_clip_ms"`
	PreferredClipMS       int64 `json:"preferred_clip_ms"`
	MaxClipMS             int64 `json:"max_clip_ms"`
	SourceJoinToleranceMS int64 `json:"source_join_tolerance_ms"`
	PreferMultipleSources bool  `json:"prefer_multiple_sources"`
}

type EditConfig struct {
	SchemaVersion         int           `json:"schema_version"`
	TargetDurationSeconds [2]int64      `json:"target_duration_seconds"`
	Editing               EditingPolicy `json:"editing"`
}

func LoadEditConfig(path string) (EditConfig, error) {
	var c EditConfig
	if err := readJSON(path, &c); err != nil {
		return c, err
	}
	return c, c.Validate()
}

func (c EditConfig) Validate() error {
	if c.SchemaVersion != 2 {
		return errors.New("unsupported production config version")
	}
	p := c.Editing
	if c.TargetDurationSeconds[0] < 1 || c.TargetDurationSeconds[1] < c.TargetDurationSeconds[0] || c.TargetDurationSeconds[1] > 600 {
		return errors.New("invalid reel duration range (1-600 seconds)")
	}
	if p.MinClipMS < 1 || p.MinClipMS > p.PreferredMinClipMS || p.PreferredMinClipMS > p.PreferredClipMS || p.PreferredClipMS > p.MaxClipMS || p.MaxClipMS > 600000 {
		return errors.New("invalid editing timing policy: require min <= preferred min <= preferred <= max")
	}
	if p.SourceJoinToleranceMS < 0 || p.SourceJoinToleranceMS >= p.MinClipMS {
		return errors.New("invalid source join tolerance")
	}
	return nil
}

func (c EditConfig) checkDuration(ms int64) error {
	if ms < c.TargetDurationSeconds[0]*1000 || ms > c.TargetDurationSeconds[1]*1000 {
		return fmt.Errorf("duration %dms outside configured %d-%d second range", ms, c.TargetDurationSeconds[0], c.TargetDurationSeconds[1])
	}
	return nil
}

type CutWindow struct {
	OutputInMS  int64 `json:"output_in_ms"`
	OutputOutMS int64 `json:"output_out_ms"`
}

// PlanCutWindows gives a balanced initial timing grid with no undersized tail.
// Phase 06 must adapt the windows to observed actions and aligned narration;
// these windows are not a selected or rights-reviewed footage timeline.
func PlanCutWindows(c EditConfig, durationMS int64) ([]CutWindow, error) {
	if err := c.Validate(); err != nil {
		return nil, err
	}
	if err := c.checkDuration(durationMS); err != nil {
		return nil, err
	}
	p := c.Editing
	lo := (durationMS + p.MaxClipMS - 1) / p.MaxClipMS
	hi := durationMS / p.MinClipMS
	if lo > hi {
		return nil, errors.New("no feasible cut count for duration and policy")
	}
	if preferredHi := durationMS / p.PreferredMinClipMS; preferredHi >= lo {
		hi = preferredHi
	}
	n := (durationMS + p.PreferredClipMS/2) / p.PreferredClipMS
	if n < lo {
		n = lo
	}
	if n > hi {
		n = hi
	}
	if n > 10000 {
		return nil, errors.New("cut plan exceeds 10000 windows")
	}
	base, remainder := durationMS/n, durationMS%n
	out := make([]CutWindow, 0, n)
	var pos int64
	for i := int64(0); i < n; i++ {
		length := base
		if i < remainder {
			length++
		}
		out = append(out, CutWindow{pos, pos + length})
		pos += length
	}
	return out, nil
}

// A source ID names the underlying original recording, not a URL or a local
// encode. All mirrors/extracts must share it, with offsets into original time.
// Source metadata is asserted input; this validator does not authenticate it.
type TimelineAsset struct {
	ID               string `json:"id"`
	OriginalSourceID string `json:"original_source_id"`
	SourceOffsetMS   int64  `json:"source_offset_ms"`
	SourceRef        string `json:"source_ref"`
	Author           string `json:"author"`
	SHA256           string `json:"sha256"`
	DurationMS       int64  `json:"duration_ms"`
	RightsRef        string `json:"rights_ref"`
	Kind             string `json:"kind"` // real or fixture
}

type TimelineCut struct {
	AssetID        string   `json:"asset_id"`
	ShotID         string   `json:"shot_id"`
	BeatIDs        []string `json:"beat_ids"`
	VisualReason   string   `json:"visual_reason"`
	SourceInMS     int64    `json:"source_in_ms"`
	SourceOutMS    int64    `json:"source_out_ms"`
	OutputInMS     int64    `json:"output_in_ms"`
	OutputOutMS    int64    `json:"output_out_ms"`
	SourceAudio    string   `json:"source_audio"` // muted or cleared_ambience
	AudioRightsRef string   `json:"audio_rights_ref,omitempty"`
}

type EditingTimeline struct {
	SchemaVersion int             `json:"schema_version"`
	DurationMS    int64           `json:"duration_ms"`
	FixtureOnly   bool            `json:"fixture_only"`
	Assets        []TimelineAsset `json:"assets"`
	Cuts          []TimelineCut   `json:"cuts"`
}

type TimelineReport struct {
	Valid               bool             `json:"valid"`
	FixtureOnly         bool             `json:"fixture_only"`
	CutCount            int              `json:"cut_count"`
	OriginalSourceCount int              `json:"original_source_count"`
	SourceCoverageMS    map[string]int64 `json:"source_coverage_ms"`
	Errors              []string         `json:"errors"`
	Warnings            []string         `json:"warnings"`
	Scope               string           `json:"scope"`
}

func LoadEditingTimeline(path string) (EditingTimeline, error) {
	var t EditingTimeline
	err := readJSON(path, &t)
	return t, err
}

// ValidateEditingTimeline is a deterministic timing/provenance-structure check.
// It is deliberately not a rights, factual, caption, media, or final QC gate.
// The later production pipeline must verify actual assets, source IDs and
// offsets, exact rights reviews and beat/shot IDs against their manifests.
func ValidateEditingTimeline(c EditConfig, t EditingTimeline) TimelineReport {
	r := TimelineReport{FixtureOnly: t.FixtureOnly, CutCount: len(t.Cuts), SourceCoverageMS: map[string]int64{}, Errors: []string{}, Warnings: []string{}, Scope: "Timing and declared provenance only; not copyright clearance, media verification, or export approval."}
	fail := func(format string, args ...any) { r.Errors = append(r.Errors, fmt.Sprintf(format, args...)) }
	if err := c.Validate(); err != nil {
		fail("config: %v", err)
		return r
	}
	if t.SchemaVersion != 1 {
		fail("unsupported editing timeline version")
	}
	if err := c.checkDuration(t.DurationMS); err != nil {
		fail("%v", err)
		return r
	}
	if len(t.Cuts) == 0 || len(t.Cuts) > 10000 {
		fail("require 1-10000 cuts")
		return r
	}
	if len(t.Assets) == 0 || len(t.Assets) > 10000 {
		fail("require 1-10000 assets")
		return r
	}
	const maxSourceMS = int64(365 * 24 * 60 * 60 * 1000)
	assets := map[string]TimelineAsset{}
	hashes := map[string]TimelineAsset{}
	for _, a := range t.Assets {
		if !jobIDPattern.MatchString(a.ID) || !jobIDPattern.MatchString(a.OriginalSourceID) {
			fail("invalid asset/source ID %q", a.ID)
		}
		if _, ok := assets[a.ID]; ok {
			fail("duplicate asset %q", a.ID)
		}
		if a.Kind != "real" && !(t.FixtureOnly && a.Kind == "fixture") {
			fail("asset %q must be real footage (fixtures only in marked tests)", a.ID)
		}
		if strings.TrimSpace(a.SourceRef) == "" || strings.TrimSpace(a.Author) == "" || strings.TrimSpace(a.RightsRef) == "" || !requestIDPattern.MatchString(a.SHA256) {
			fail("asset %q missing declared source, author, rights reference, or SHA-256", a.ID)
		}
		if a.DurationMS <= 0 || a.DurationMS > maxSourceMS || a.SourceOffsetMS < 0 || a.SourceOffsetMS > maxSourceMS-a.DurationMS {
			fail("asset %q invalid original/source duration", a.ID)
		}
		if prev, ok := hashes[a.SHA256]; ok && (prev.OriginalSourceID != a.OriginalSourceID || prev.SourceOffsetMS != a.SourceOffsetMS || prev.DurationMS != a.DurationMS) {
			fail("identical asset bytes must share original source ID, offset and duration: %q, %q", prev.ID, a.ID)
		}
		hashes[a.SHA256] = a
		assets[a.ID] = a
	}
	type span struct {
		in, out int64
		index   int
		source  string
	}
	spans := map[string][]span{}
	usedShots := map[string]bool{}
	p := c.Editing
	var position int64
	var previous *span
	short := 0
	for i, cut := range t.Cuts {
		index := i + 1
		if cut.OutputInMS != position {
			fail("cut %d: output gap or overlap (expected %dms)", index, position)
		}
		position = cut.OutputOutMS
		outputOK := cut.OutputInMS >= 0 && cut.OutputOutMS > cut.OutputInMS && cut.OutputOutMS <= t.DurationMS
		if !outputOK {
			fail("cut %d: invalid output interval", index)
		}
		var length int64
		if outputOK {
			length = cut.OutputOutMS - cut.OutputInMS
			if length < p.MinClipMS || length > p.MaxClipMS {
				fail("cut %d: duration %dms outside %d-%dms", index, length, p.MinClipMS, p.MaxClipMS)
			}
			if length < p.PreferredMinClipMS {
				short++
			}
		}
		if strings.TrimSpace(cut.ShotID) == "" || len(cut.BeatIDs) == 0 || strings.TrimSpace(cut.VisualReason) == "" {
			fail("cut %d: missing observed shot, narration beat, or visual reason", index)
		}
		for _, beat := range cut.BeatIDs {
			if strings.TrimSpace(beat) == "" {
				fail("cut %d: empty narration beat ID", index)
			}
		}
		if cut.ShotID != "" {
			key := cut.AssetID + "\x00" + cut.ShotID
			if usedShots[key] {
				r.Warnings = append(r.Warnings, fmt.Sprintf("cut %d reuses a shot ID; inspect for repetitive visuals", index))
			}
			usedShots[key] = true
		}
		switch cut.SourceAudio {
		case "muted":
		case "cleared_ambience":
			if strings.TrimSpace(cut.AudioRightsRef) == "" {
				fail("cut %d: ambience requires a separate audio rights reference", index)
			}
		default:
			fail("cut %d: source audio must be muted or explicitly cleared ambience", index)
		}
		a, ok := assets[cut.AssetID]
		if !ok {
			fail("cut %d: unknown asset %q", index, cut.AssetID)
			previous = nil
			continue
		}
		if cut.SourceInMS < 0 || cut.SourceOutMS <= cut.SourceInMS || cut.SourceOutMS > a.DurationMS || a.DurationMS > maxSourceMS || a.SourceOffsetMS < 0 || a.SourceOffsetMS > maxSourceMS-a.DurationMS {
			fail("cut %d: source interval outside asset bounds", index)
			previous = nil
			continue
		}
		if outputOK && cut.SourceOutMS-cut.SourceInMS != length {
			fail("cut %d: source/output lengths differ; baseline uses real-time footage", index)
		}
		s := span{a.SourceOffsetMS + cut.SourceInMS, a.SourceOffsetMS + cut.SourceOutMS, index, a.OriginalSourceID}
		if previous != nil && previous.source == s.source {
			// Check both chronological directions: merely cutting a continuous
			// source interval into short chunks is not a meaningful switch.
			gap := s.in - previous.out
			reverseGap := previous.in - s.out
			if (gap >= 0 && gap <= p.SourceJoinToleranceMS) || (reverseGap >= 0 && reverseGap <= p.SourceJoinToleranceMS) {
				fail("cuts %d and %d: near-contiguous excerpts of the same original recording; choose a genuinely distinct shot", previous.index, index)
			}
		}
		previous = &s
		spans[s.source] = append(spans[s.source], s)
		if outputOK {
			r.SourceCoverageMS[s.source] += length
		}
	}
	if position != t.DurationMS {
		fail("cuts cover through %dms, not declared duration %dms", position, t.DurationMS)
	}
	// Sorted interval comparison catches repeated original footage even through
	// renamed/mirrored extracts, in O(n log n) rather than O(n^2).
	sourceIDs := make([]string, 0, len(spans))
	for id := range spans {
		sourceIDs = append(sourceIDs, id)
	}
	sort.Strings(sourceIDs)
	for _, id := range sourceIDs {
		v := spans[id]
		sort.Slice(v, func(i, j int) bool {
			if v[i].in == v[j].in {
				return v[i].index < v[j].index
			}
			return v[i].in < v[j].in
		})
		longest := v[0]
		for _, s := range v[1:] {
			if s.in < longest.out {
				fail("cuts %d and %d: overlapping/repeated original footage from %q", longest.index, s.index, id)
			}
			if s.out > longest.out {
				longest = s
			}
		}
	}
	r.OriginalSourceCount = len(spans)
	if p.PreferMultipleSources && r.OriginalSourceCount < 2 {
		r.Warnings = append(r.Warnings, "Only one declared original recording; prefer independent relevant sources when available and review cumulative use. Not a rights decision.")
	}
	if short > 0 {
		r.Warnings = append(r.Warnings, fmt.Sprintf("%d cuts below preferred %dms; allowed within hard bounds, verify pacing", short, p.PreferredMinClipMS))
	}
	if t.FixtureOnly {
		r.Warnings = append(r.Warnings, "Fixture-only timeline; never eligible for publication.")
	}
	r.Valid = len(r.Errors) == 0
	return r
}
