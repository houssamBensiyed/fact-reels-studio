package studio

import (
	"strings"
	"testing"
)

func TestVerifySocialPreviewProvenance(t *testing.T) {
	const post = "https://www.tiktok.com/@creator/video/12345"
	for _, tc := range []struct {
		name string
		edit func(*EditingTimeline)
		want string
	}{
		{"accepts a TikTok post without rights fields", func(*EditingTimeline) {}, ""},
		{"accepts matching YouTube aliases", func(p *EditingTimeline) {
			p.Assets[0].SourceRef = "https://youtu.be/ABCdef12345"
			p.Assets[1].SourceRef = "https://www.youtube.com/shorts/ABCdef12345"
			p.Assets[1].OriginalSourceID = p.Assets[0].OriginalSourceID
		}, ""},
		{"rejects inconsistent recording IDs across YouTube aliases", func(p *EditingTimeline) {
			p.Assets[0].SourceRef = "https://youtu.be/ABCdef12345"
			p.Assets[1].SourceRef = "https://www.youtube.com/watch?v=ABCdef12345"
		}, "must share the original recording ID"},
		{"rejects external platform", func(p *EditingTimeline) {
			p.Assets[0].SourceRef = "https://www.example.com/watch?v=ABCdef12345"
		}, "requires a TikTok or YouTube source post"},
		{"rejects deceptive host", func(p *EditingTimeline) {
			p.Assets[0].SourceRef = "https://www.tiktok.com.example/@creator/video/12345"
		}, "requires a TikTok or YouTube source post"},
		{"allows a structural fixture without a social post", func(p *EditingTimeline) {
			p.FixtureOnly = true
			for i := range p.Assets {
				p.Assets[i].Kind = "fixture"
				p.Assets[i].SourceRef = "synthetic test fixture"
			}
		}, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			timeline := EditingTimeline{Assets: []TimelineAsset{
				{ID: "clip", OriginalSourceID: "first", SourceRef: post, Kind: "real"},
				{ID: "other", OriginalSourceID: "second", SourceRef: "https://www.tiktok.com/@second/video/54321", Kind: "real"},
			}}
			tc.edit(&timeline)
			err := verifySocialPreviewProvenance(timeline)
			if tc.want == "" && err != nil {
				t.Fatal(err)
			}
			if tc.want != "" && (err == nil || !strings.Contains(err.Error(), tc.want)) {
				t.Fatalf("got %v, want %q", err, tc.want)
			}
		})
	}
}
