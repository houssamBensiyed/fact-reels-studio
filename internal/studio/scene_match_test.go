package studio

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestVerifyPreviewSceneMatches(t *testing.T) {
	const sceneName = "scene-review.json"
	const script = "The première opens.\n ثم يبدأ الاختبار."
	requestID := strings.Repeat("a", 64)
	voiceHash := strings.Repeat("b", 64)
	assetHash := strings.Repeat("c", 64)
	for _, tc := range []struct {
		name string
		edit func(*previewSceneReview, *EditingTimeline)
		want string
	}{
		{"passes with pauses and cross-beat cut", nil, ""},
		{"stale request", func(r *previewSceneReview, _ *EditingTimeline) { r.RequestID = strings.Repeat("d", 64) }, "active narration"},
		{"stale audio", func(r *previewSceneReview, _ *EditingTimeline) { r.VoiceSHA256 = strings.Repeat("d", 64) }, "WAV hash"},
		{"changed text", func(r *previewSceneReview, _ *EditingTimeline) { r.Beats[0].Text = "The premiere opens." }, "text differs"},
		{"overlapping beats", func(r *previewSceneReview, _ *EditingTimeline) { r.Beats[1].StartMS = 1699 }, "nonoverlapping"},
		{"beat past voice", func(r *previewSceneReview, _ *EditingTimeline) { r.Beats[1].EndMS = 4001 }, "narration interval"},
		{"missing beat on cross-beat cut", func(_ *previewSceneReview, v *EditingTimeline) { v.Cuts[0].BeatIDs = []string{"b1"} }, "overlapping"},
		{"misordered beats", func(_ *previewSceneReview, v *EditingTimeline) { v.Cuts[0].BeatIDs = []string{"b2", "b1"} }, "overlapping"},
		{"silence-only cut", func(r *previewSceneReview, _ *EditingTimeline) {
			r.Beats[0].EndMS = 1700
			r.Beats[1].StartMS, r.Beats[1].EndMS = 1800, 2000
		}, "cut 2 beat IDs"},
		{"missing shot", func(_ *previewSceneReview, v *EditingTimeline) { v.Cuts[1].ShotID = "unreviewed" }, "outside its observed shot"},
		{"changed asset bytes", func(r *previewSceneReview, _ *EditingTimeline) { r.Shots[0].SHA256 = strings.Repeat("d", 64) }, "matching real asset"},
		{"missing visual review", func(r *previewSceneReview, _ *EditingTimeline) { r.Shots[0].VisualReview = "" }, "inspect-footage receipt"},
		{"changed visual range", func(r *previewSceneReview, _ *EditingTimeline) { r.Shots[0].EndMS++ }, "source bytes and range"},
		{"cut outside observation", func(_ *previewSceneReview, v *EditingTimeline) { v.Cuts[0].SourceInMS = 1999 }, "outside its observed shot"},
		{"cut outside match range", func(r *previewSceneReview, _ *EditingTimeline) { r.Matches[0].EndMS = 3999 }, "no approved visual match"},
		{"asset differs from reviewed shot", func(_ *previewSceneReview, v *EditingTimeline) { v.Cuts[0].AssetID = "other" }, "uses another asset"},
		{"approval missing", func(r *previewSceneReview, _ *EditingTimeline) { r.Matches[0].Status = "pending" }, "approved excerpt"},
		{"visual reason missing", func(r *previewSceneReview, _ *EditingTimeline) { r.Matches[0].VisualReason = " " }, "visual reason"},
		{"matching another beat", func(r *previewSceneReview, _ *EditingTimeline) { r.Matches[0].BeatID = "b2" }, "no approved visual match"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			root := t.TempDir()
			review := previewSceneReview{
				SchemaVersion: 2, RequestID: requestID, VoiceSHA256: voiceHash, ReviewedBy: "Fixture reviewer",
				Beats: []previewSceneBeat{{"b1", "The première opens.", 100, 1700}, {"b2", "ثم يبدأ الاختبار.", 1850, 3900}},
				Shots: []previewSceneShot{
					{"door", "original", assetHash, 2000, 4000, "The door opens and test equipment comes into view.", "visual-review/door.json"},
					{"test", "original", assetHash, 7500, 10000, "A green light appears on the equipment.", "visual-review/test.json"},
				},
				Matches: []previewSceneMatch{
					{"b1", "door", 2000, 4000, "approved", "Door swings open on cue."},
					{"b2", "door", 2000, 4000, "approved", "Equipment becomes visible as the narration mentions the test."},
					{"b2", "test", 8000, 10000, "approved", "Green light signals the test starting."},
				},
			}
			if err := os.Mkdir(filepath.Join(root, "visual-review"), 0700); err != nil {
				t.Fatal(err)
			}
			for _, shot := range review.Shots {
				sheet := []byte("fixture contact sheet")
				motion := []byte("fixture motion preview")
				inspection := FootageInspection{SchemaVersion: 1, AssetSHA256: assetHash, StartMS: shot.StartMS, EndMS: shot.EndMS,
					SheetPath: "visual-review/" + shot.ID + ".jpg", SheetSHA256: digest(sheet),
					MotionPath: "visual-review/" + shot.ID + ".mp4", MotionSHA256: digest(motion), ReceiptPath: shot.VisualReview}
				for i := int64(0); i < 6; i++ {
					inspection.SampleTimesMS = append(inspection.SampleTimesMS, shot.StartMS+i*200)
				}
				put(t, filepath.Join(root, inspection.SheetPath), sheet)
				put(t, filepath.Join(root, inspection.MotionPath), motion)
				if err := atomicJSON(filepath.Join(root, inspection.ReceiptPath), inspection); err != nil {
					t.Fatal(err)
				}
			}
			timeline := EditingTimeline{
				DurationMS: 4000,
				Assets:     []TimelineAsset{{ID: "original", SHA256: assetHash, DurationMS: 10000, Kind: "real"}},
				Cuts: []TimelineCut{
					{AssetID: "original", ShotID: "door", BeatIDs: []string{"b1", "b2"}, SourceInMS: 2000, SourceOutMS: 4000, OutputInMS: 0, OutputOutMS: 2000},
					{AssetID: "original", ShotID: "test", BeatIDs: []string{"b2"}, SourceInMS: 8000, SourceOutMS: 10000, OutputInMS: 2000, OutputOutMS: 4000},
				},
			}
			if tc.edit != nil {
				tc.edit(&review, &timeline)
			}
			if err := atomicJSON(filepath.Join(root, sceneName), review); err != nil {
				t.Fatal(err)
			}
			err := verifyPreviewSceneMatches(root, sceneName, requestID, voiceHash, script, timeline)
			if tc.want == "" && err != nil || tc.want != "" && (err == nil || !strings.Contains(err.Error(), tc.want)) {
				t.Fatalf("verifyPreviewSceneMatches error = %v, want %q", err, tc.want)
			}
		})
	}
}

func TestVerifyPreviewSceneMatchesRequiresJobLocalReviewForRealFootage(t *testing.T) {
	root, external := t.TempDir(), t.TempDir()
	target := filepath.Join(external, "scene-review.json")
	if err := atomicJSON(target, previewSceneReview{}); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(target, filepath.Join(root, "linked.json")); err != nil {
		t.Fatal(err)
	}
	if err := verifyPreviewSceneMatches(root, "", "", "", "", EditingTimeline{FixtureOnly: true}); err != nil {
		t.Fatalf("fixture unexpectedly required real scene review: %v", err)
	}
	for _, path := range []string{"", "missing.json", target, "linked.json"} {
		if err := verifyPreviewSceneMatches(root, path, "", "", "", EditingTimeline{}); err == nil ||
			!strings.Contains(err.Error(), "job-local scene review") {
			t.Errorf("expected real preview to reject %q: %v", path, err)
		}
	}
}

func TestVerifyShotInspectionRejectsChangedMedia(t *testing.T) {
	root := t.TempDir()
	if err := os.Mkdir(filepath.Join(root, "visual-review"), 0700); err != nil {
		t.Fatal(err)
	}
	sheet, motion := []byte("fixture sheet"), []byte("fixture motion")
	shot := previewSceneShot{ID: "reef", SHA256: strings.Repeat("a", 64), StartMS: 100, EndMS: 2100, VisualReview: "visual-review/reef.json"}
	receipt := FootageInspection{SchemaVersion: 1, ReceiptPath: shot.VisualReview, AssetSHA256: shot.SHA256,
		StartMS: shot.StartMS, EndMS: shot.EndMS, SampleTimesMS: []int64{100, 300, 500, 700, 900, 1100},
		SheetPath: "visual-review/reef.jpg", SheetSHA256: digest(sheet),
		MotionPath: "visual-review/reef.mp4", MotionSHA256: digest(motion)}
	put(t, filepath.Join(root, receipt.SheetPath), sheet)
	put(t, filepath.Join(root, receipt.MotionPath), motion)
	if err := atomicJSON(filepath.Join(root, shot.VisualReview), receipt); err != nil {
		t.Fatal(err)
	}
	if err := verifyShotInspection(root, shot); err != nil {
		t.Fatalf("initial visual inspection: %v", err)
	}
	put(t, filepath.Join(root, receipt.MotionPath), []byte("wrong motion excerpt"))
	if err := verifyShotInspection(root, shot); err == nil || !strings.Contains(err.Error(), "changed after generation") {
		t.Fatalf("altered inspection accepted: %v", err)
	}
}
