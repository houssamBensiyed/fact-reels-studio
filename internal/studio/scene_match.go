package studio

import (
	"errors"
	"fmt"
	"slices"
	"sort"
	"strings"
)

const maxSceneRecords = 10000

type previewSceneReview struct {
	SchemaVersion int                 `json:"schema_version"`
	RequestID     string              `json:"request_id"`
	VoiceSHA256   string              `json:"voice_sha256"`
	ReviewedBy    string              `json:"reviewed_by"`
	Beats         []previewSceneBeat  `json:"beats"`
	Shots         []previewSceneShot  `json:"shots"`
	Matches       []previewSceneMatch `json:"matches"`
}

type previewSceneBeat struct {
	ID      string `json:"id"`
	Text    string `json:"text"`
	StartMS int64  `json:"start_ms"`
	EndMS   int64  `json:"end_ms"`
}

type previewSceneShot struct {
	ID           string `json:"id"`
	AssetID      string `json:"asset_id"`
	SHA256       string `json:"sha256"`
	StartMS      int64  `json:"start_ms"`
	EndMS        int64  `json:"end_ms"`
	Observation  string `json:"observation"`
	VisualReview string `json:"visual_review"`
}

type previewSceneMatch struct {
	BeatID       string `json:"beat_id"`
	ShotID       string `json:"shot_id"`
	StartMS      int64  `json:"start_ms"`
	EndMS        int64  `json:"end_ms"`
	Status       string `json:"status"`
	VisualReason string `json:"visual_reason"`
}

// verifyPreviewSceneMatches checks a review against a structurally validated
// timeline. The caller verifies the voice and asset hashes against local bytes.
func verifyPreviewSceneMatches(root, name, requestID, voiceHash, script string, timeline EditingTimeline) error {
	if timeline.FixtureOnly {
		return nil
	}
	path, err := previewInput(root, name, 2<<20)
	if err != nil {
		return fmt.Errorf("real previews require a job-local scene review: %w", err)
	}
	var review previewSceneReview
	if err := readJSON(path, &review); err != nil {
		return fmt.Errorf("invalid scene review: %w", err)
	}
	if review.SchemaVersion != 2 || strings.TrimSpace(review.ReviewedBy) == "" {
		return errors.New("scene review requires schema version 2 and a reviewer")
	}
	if !requestIDPattern.MatchString(requestID) || !requestIDPattern.MatchString(voiceHash) ||
		review.RequestID != requestID || review.VoiceSHA256 != voiceHash {
		return errors.New("scene review does not match the active narration request and WAV hash")
	}
	if len(review.Beats) == 0 || len(review.Beats) > maxSceneRecords ||
		len(review.Shots) == 0 || len(review.Shots) > maxSceneRecords ||
		len(review.Matches) == 0 || len(review.Matches) > maxSceneRecords {
		return errors.New("scene review requires 1–10000 beats, observed shots, and matches")
	}

	beats, err := reviewSceneBeats(review.Beats, timeline.DurationMS, script)
	if err != nil {
		return err
	}
	assets := make(map[string]TimelineAsset, len(timeline.Assets))
	for _, asset := range timeline.Assets {
		assets[asset.ID] = asset
	}
	shots := make(map[string]previewSceneShot, len(review.Shots))
	for i, shot := range review.Shots {
		asset, exists := assets[shot.AssetID]
		if strings.TrimSpace(shot.ID) == "" || !exists || asset.Kind != "real" ||
			!requestIDPattern.MatchString(shot.SHA256) || shot.SHA256 != asset.SHA256 ||
			shot.StartMS < 0 || shot.EndMS <= shot.StartMS || shot.EndMS > asset.DurationMS ||
			strings.TrimSpace(shot.Observation) == "" {
			return fmt.Errorf("scene review shot %d requires an observation and a valid range on the matching real asset", i+1)
		}
		if _, duplicate := shots[shot.ID]; duplicate {
			return fmt.Errorf("scene review shot %d duplicates a shot ID", i+1)
		}
		if err := verifyShotInspection(root, shot); err != nil {
			return fmt.Errorf("scene review shot %q: %w", shot.ID, err)
		}
		shots[shot.ID] = shot
	}

	type matchKey struct{ beatID, shotID string }
	matches := make(map[matchKey][]previewSceneMatch, len(review.Matches))
	for i, match := range review.Matches {
		shot, exists := shots[match.ShotID]
		if !exists || !beats[match.BeatID] || match.StartMS < shot.StartMS ||
			match.EndMS <= match.StartMS || match.EndMS > shot.EndMS ||
			match.Status != "approved" || strings.TrimSpace(match.VisualReason) == "" {
			return fmt.Errorf("scene review match %d requires an approved excerpt and a visual reason for the recorded beat and shot", i+1)
		}
		key := matchKey{match.BeatID, match.ShotID}
		matches[key] = append(matches[key], match)
	}

	for i, cut := range timeline.Cuts {
		shot, exists := shots[cut.ShotID]
		if !exists || shot.AssetID != cut.AssetID || cut.SourceInMS < shot.StartMS || cut.SourceOutMS > shot.EndMS {
			return fmt.Errorf("cut %d is outside its observed shot range or uses another asset", i+1)
		}
		first := sort.Search(len(review.Beats), func(j int) bool { return review.Beats[j].EndMS > cut.OutputInMS })
		last := sort.Search(len(review.Beats), func(j int) bool { return review.Beats[j].StartMS >= cut.OutputOutMS })
		if first >= last || len(cut.BeatIDs) != last-first {
			return fmt.Errorf("cut %d beat IDs must equal the reviewed narration overlapping its output interval", i+1)
		}
		for j, beat := range review.Beats[first:last] {
			if cut.BeatIDs[j] != beat.ID {
				return fmt.Errorf("cut %d beat IDs must equal the reviewed narration overlapping its output interval", i+1)
			}
			if !slices.ContainsFunc(matches[matchKey{beat.ID, cut.ShotID}], func(match previewSceneMatch) bool {
				return match.StartMS <= cut.SourceInMS && match.EndMS >= cut.SourceOutMS
			}) {
				return fmt.Errorf("cut %d has no approved visual match covering its excerpt for beat %q", i+1, beat.ID)
			}
		}
	}
	return nil
}

func reviewSceneBeats(beats []previewSceneBeat, durationMS int64, script string) (map[string]bool, error) {
	ids := make(map[string]bool, len(beats))
	pieces := make([]string, 0, len(beats))
	var previousEnd int64
	for i, beat := range beats {
		text := strings.Join(strings.Fields(beat.Text), " ")
		if strings.TrimSpace(beat.ID) == "" || ids[beat.ID] || text == "" ||
			beat.StartMS < previousEnd || beat.EndMS <= beat.StartMS || beat.EndMS > durationMS {
			return nil, fmt.Errorf("scene review beat %d requires unique ID, text, and an ordered nonoverlapping narration interval", i+1)
		}
		ids[beat.ID] = true
		previousEnd = beat.EndMS
		pieces = append(pieces, text)
	}
	if strings.Join(pieces, " ") != strings.Join(strings.Fields(script), " ") {
		return nil, errors.New("scene review narration text differs from the active voice request script")
	}
	return ids, nil
}
