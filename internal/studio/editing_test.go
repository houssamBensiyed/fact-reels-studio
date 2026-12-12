package studio

import (
	"encoding/json"
	"strings"
	"testing"
)

func editFixture(t *testing.T) (EditConfig, EditingTimeline) {
	t.Helper()
	c, err := LoadEditConfig("../../config/production.example.json")
	if err != nil {
		t.Fatal(err)
	}
	v, err := LoadEditingTimeline("../../examples/timeline-fixture.json")
	if err != nil {
		t.Fatal(err)
	}
	return c, v
}

func TestPlanCutWindowsDefaultRange(t *testing.T) {
	c, _ := editFixture(t)
	if c.TargetDurationSeconds != [2]int64{30, 45} || c.Editing.MinClipMS != 2000 || c.Editing.MaxClipMS != 4000 {
		t.Fatal(c)
	}
	// Every integer-millisecond duration in the default range is feasible
	// with all initial windows in the preferred 3-4 second range.
	for d := int64(30000); d <= 45000; d++ {
		w, err := PlanCutWindows(c, d)
		if err != nil {
			t.Fatal(d, err)
		}
		var pos int64
		for _, v := range w {
			n := v.OutputOutMS - v.OutputInMS
			if v.OutputInMS != pos || n < 3000 || n > 4000 {
				t.Fatal(d, w)
			}
			pos = v.OutputOutMS
		}
		if pos != d {
			t.Fatal(d, w)
		}
	}
	w, err := PlanCutWindows(c, 36000)
	if err != nil || len(w) != 10 || w[0].OutputOutMS != 3600 {
		t.Fatal(w, err)
	}
	for _, d := range []int64{-1, 0, 29999, 45001} {
		if _, err := PlanCutWindows(c, d); err == nil {
			t.Fatal("accepted out of range", d)
		}
	}
}

func TestPlanCutWindowsCustomPolicy(t *testing.T) {
	c, _ := editFixture(t)
	c.TargetDurationSeconds = [2]int64{5, 5}
	c.Editing.MinClipMS = 2000
	c.Editing.PreferredMinClipMS = 3000
	w, err := PlanCutWindows(c, 5000)
	if err != nil || len(w) != 2 || w[0].OutputOutMS != 2500 {
		t.Fatal(w, err)
	}
	c.Editing.MinClipMS = 3000
	if _, err := PlanCutWindows(c, 5000); err == nil {
		t.Fatal("infeasible policy accepted")
	}
	c.Editing.MaxClipMS = 1000
	if err := c.Validate(); err == nil {
		t.Fatal("invalid policy accepted")
	}
}

func TestEditingTimelineFixture(t *testing.T) {
	c, v := editFixture(t)
	r := ValidateEditingTimeline(c, v)
	if !r.Valid || !r.FixtureOnly || r.OriginalSourceCount != 3 || r.CutCount != 10 {
		t.Fatalf("%+v", r)
	}
	var n int64
	for _, x := range r.SourceCoverageMS {
		n += x
	}
	if n != v.DurationMS || !strings.Contains(r.Scope, "Structural timing and declared provenance") {
		t.Fatalf("%+v", r)
	}
}

func TestEditingTimelineWithoutRightsMetadata(t *testing.T) {
	c, v := editFixture(t)
	for i := range v.Assets {
		v.Assets[i].RightsRef = ""
	}
	v.Cuts[0].SourceAudio = "cleared_ambience"
	v.Cuts[0].AudioRightsRef = ""
	if report := ValidateEditingTimeline(c, v); !report.Valid {
		t.Fatalf("optional legacy metadata was required: %v", report.Errors)
	}
}

func TestEditingTimelineRejectsDefects(t *testing.T) {
	cases := []struct {
		name, match string
		change      func(*EditingTimeline)
	}{
		{"too long", "outside 2000-4000ms", func(v *EditingTimeline) { v.Cuts[0].OutputOutMS = 4100; v.Cuts[0].SourceOutMS = 4100 }},
		{"too short", "outside 2000-4000ms", func(v *EditingTimeline) { v.Cuts[0].OutputOutMS = 1900; v.Cuts[0].SourceOutMS = 1900 }},
		{"gap", "output gap or overlap", func(v *EditingTimeline) { v.Cuts[1].OutputInMS++ }},
		{"overlap", "output gap or overlap", func(v *EditingTimeline) { v.Cuts[1].OutputInMS-- }},
		{"missing tail", "not declared duration", func(v *EditingTimeline) { v.Cuts = v.Cuts[:len(v.Cuts)-1] }},
		{"bounds", "source interval outside asset bounds", func(v *EditingTimeline) { v.Cuts[0].SourceOutMS = 60001 }},
		{"negative source", "source interval outside asset bounds", func(v *EditingTimeline) { v.Cuts[0].SourceInMS = -1 }},
		{"speed change", "source/output lengths differ", func(v *EditingTimeline) { v.Cuts[0].SourceOutMS = 3000 }},
		{"missing asset", "unknown asset", func(v *EditingTimeline) { v.Cuts[0].AssetID = "missing" }},
		{"missing commentary", "missing observed shot", func(v *EditingTimeline) { v.Cuts[0].BeatIDs = nil }},
		{"missing post", "missing declared source", func(v *EditingTimeline) { v.Assets[0].SourceRef = "" }},
		{"missing author", "missing declared source", func(v *EditingTimeline) { v.Assets[0].Author = "" }},
		{"missing media hash", "missing declared source", func(v *EditingTimeline) { v.Assets[0].SHA256 = "" }},
		{"unknown audio", "source audio must be", func(v *EditingTimeline) { v.Cuts[0].SourceAudio = "original" }},
		{"unmarked fixture", "must be real footage", func(v *EditingTimeline) { v.FixtureOnly = false }},
		{"real asset in fixture", "require only synthetic fixture assets", func(v *EditingTimeline) { v.Assets[0].Kind = "real" }},
		{"unknown schema", "unsupported editing timeline version", func(v *EditingTimeline) { v.SchemaVersion = 99 }},
		{"duplicate asset", "duplicate asset", func(v *EditingTimeline) { v.Assets = append(v.Assets, v.Assets[0]) }},
		{"same bytes renamed source", "identical asset bytes", func(v *EditingTimeline) { v.Assets[1].SHA256 = v.Assets[0].SHA256 }},
		{"fake consecutive switch", "near-contiguous excerpts", func(v *EditingTimeline) {
			v.Cuts[1].AssetID = v.Cuts[0].AssetID
			v.Cuts[1].SourceInMS = 3600
			v.Cuts[1].SourceOutMS = 7200
		}},
		{"mirror contiguous switch", "near-contiguous excerpts", func(v *EditingTimeline) {
			v.Assets[1].OriginalSourceID = v.Assets[0].OriginalSourceID
			v.Assets[1].SourceOffsetMS = 3700
		}},
		{"reverse contiguous switch", "near-contiguous excerpts", func(v *EditingTimeline) {
			v.Cuts[0].SourceInMS = 3600
			v.Cuts[0].SourceOutMS = 7200
			v.Cuts[1].AssetID = v.Cuts[0].AssetID
		}},
		{"nonconsecutive repeat", "overlapping/repeated original footage", func(v *EditingTimeline) { v.Cuts[3].SourceInMS = 100; v.Cuts[3].SourceOutMS = 3700 }},
		{"mirror repeat", "overlapping/repeated original footage", func(v *EditingTimeline) { v.Assets[1].OriginalSourceID = v.Assets[0].OriginalSourceID }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			c, v := editFixture(t)
			tc.change(&v)
			r := ValidateEditingTimeline(c, v)
			if r.Valid || !strings.Contains(strings.Join(r.Errors, "\n"), tc.match) {
				t.Fatalf("%+v", r)
			}
		})
	}
}

func TestEditingTimelineSingleSourceWarning(t *testing.T) {
	c, v := editFixture(t)
	v.Assets = v.Assets[:1]
	v.Assets[0].DurationMS = 90000
	for i := range v.Cuts {
		v.Cuts[i].AssetID = v.Assets[0].ID
		v.Cuts[i].SourceInMS = int64(i * 8000)
		v.Cuts[i].SourceOutMS = v.Cuts[i].SourceInMS + 3600
	}
	r := ValidateEditingTimeline(c, v)
	if !r.Valid || r.OriginalSourceCount != 1 || !strings.Contains(strings.Join(r.Warnings, "\n"), "Only one declared original recording") {
		t.Fatalf("%+v", r)
	}
}

func TestEditingTimelineShortAllowedAndDeterministic(t *testing.T) {
	c, v := editFixture(t)
	// A 2.8-second cut and two 4-second cuts replace three 3.6-second cuts.
	durations := []int64{2800, 4000, 4000}
	var pos int64
	for i, d := range durations {
		x := &v.Cuts[i]
		x.OutputInMS = pos
		x.OutputOutMS = pos + d
		x.SourceOutMS = x.SourceInMS + d
		pos += d
	}
	r := ValidateEditingTimeline(c, v)
	if !r.Valid || !strings.Contains(strings.Join(r.Warnings, "\n"), "below preferred") {
		t.Fatalf("%+v", r)
	}
	a, _ := json.Marshal(r)
	b, _ := json.Marshal(ValidateEditingTimeline(c, v))
	if string(a) != string(b) {
		t.Fatal("nondeterministic report")
	}
}
