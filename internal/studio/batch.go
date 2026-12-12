package studio

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode/utf8"
)

// Starter persistence only. Phase 09 implements the actual resumable production runner.
const MaxBatchCount = 10000

var batchIDPattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$`)

type Batch struct {
	SchemaVersion int     `json:"schema_version"`
	ID            string  `json:"batch_id"`
	Count         int     `json:"target_count"`
	Channel       Channel `json:"channel"`
	Topic         string  `json:"topic,omitempty"`
	CreatedAt     string  `json:"created_at"`
}

type BatchProgress struct {
	Batch         Batch          `json:"batch"`
	Counts        map[string]int `json:"counts"`
	NextUncreated int            `json:"next_uncreated_index,omitempty"`
	// The starter has no render/export gates yet. Voice-ready is not a finished reel.
	Exported int    `json:"exported"`
	Note     string `json:"note"`
}

func batchDir(workspace, id string) (string, error) {
	if !batchIDPattern.MatchString(id) {
		return "", fmt.Errorf("invalid batch ID: %q (1-48 safe characters)", id)
	}
	root, err := filepath.Abs(workspace)
	if err != nil {
		return "", err
	}
	if _, err = safeChild(filepath.Dir(root), filepath.Base(root)); err != nil {
		return "", err
	}
	parent, err := safeChild(root, "batches")
	if err != nil {
		return "", err
	}
	return safeChild(parent, id)
}

func (b Batch) validate() error {
	if b.SchemaVersion != 1 || !batchIDPattern.MatchString(b.ID) || b.Count < 1 || b.Count > MaxBatchCount {
		return errors.New("invalid batch schema, ID or target count (1-10000)")
	}
	if !utf8.ValidString(b.Topic) || len(b.Topic) > 4096 {
		return errors.New("invalid batch topic")
	}
	if b.CreatedAt == "" {
		return errors.New("missing batch creation timestamp")
	}
	return b.Channel.Validate()
}

func NewBatch(workspace, id string, count int, channel Channel, topic string) (Batch, error) {
	b := Batch{SchemaVersion: 1, ID: id, Count: count, Channel: channel, Topic: strings.TrimSpace(topic), CreatedAt: now()}
	if err := b.validate(); err != nil {
		return Batch{}, err
	}
	root, err := batchDir(workspace, id)
	if err != nil {
		return Batch{}, err
	}
	if err = os.MkdirAll(filepath.Dir(root), 0700); err != nil {
		return Batch{}, err
	}
	if err = os.Mkdir(root, 0700); err != nil {
		return Batch{}, fmt.Errorf("create batch (use batch-status to resume): %w", err)
	}
	if err = atomicJSON(filepath.Join(root, "batch.json"), b); err != nil {
		return Batch{}, err
	}
	return b, nil
}

func LoadBatch(workspace, id string) (Batch, error) {
	var b Batch
	root, err := batchDir(workspace, id)
	if err != nil {
		return b, err
	}
	if err = readJSON(filepath.Join(root, "batch.json"), &b); err != nil {
		return b, err
	}
	if b.ID != id {
		return b, errors.New("batch ID mismatch")
	}
	return b, b.validate()
}

func batchJobID(id string, index int) string { return fmt.Sprintf("batch-%s-%06d", id, index) }

// existingBatchJob never adopts a standalone or differently owned job.
func existingBatchJob(workspace string, b Batch, index int) (State, bool, error) {
	if index < 1 || index > b.Count {
		return State{}, false, errors.New("batch index outside target count")
	}
	id := batchJobID(b.ID, index)
	root, err := JobDir(workspace, id)
	if err != nil {
		return State{}, false, err
	}
	if _, err = os.Stat(root); errors.Is(err, os.ErrNotExist) {
		return State{}, false, nil
	} else if err != nil {
		return State{}, false, err
	}
	s, err := LoadState(root)
	if err != nil {
		return State{}, false, fmt.Errorf("existing batch slot %d: %w", index, err)
	}
	if s.BatchID != b.ID || s.BatchIndex != index || s.Channel != b.Channel {
		return State{}, false, fmt.Errorf("batch slot %d ownership or channel mismatch", index)
	}
	return s, true, nil
}

// EnsureBatchJob uses the immutable batch profile and stable slot ID. The
// production runner must serialize mutations/lock jobs (Phase 01/09).
func EnsureBatchJob(workspace, id string, index int) (State, error) {
	b, err := LoadBatch(workspace, id)
	if err != nil {
		return State{}, err
	}
	s, exists, err := existingBatchJob(workspace, b, index)
	if err != nil || exists {
		return s, err
	}
	return newJob(workspace, batchJobID(id, index), b.Channel, id, index)
}

func GetBatchProgress(workspace, id string) (BatchProgress, error) {
	b, err := LoadBatch(workspace, id)
	if err != nil {
		return BatchProgress{}, err
	}
	p := BatchProgress{Batch: b, Counts: map[string]int{"not_started": 0, "draft": 0, "awaiting_voice": 0, "voice_ready": 0}, Note: "Starter tracks slots and voice handoffs only; no exported reels until production phases are implemented."}
	for i := 1; i <= b.Count; i++ {
		s, exists, e := existingBatchJob(workspace, b, i)
		if e != nil {
			return BatchProgress{}, e
		}
		if !exists {
			p.Counts["not_started"]++
			if p.NextUncreated == 0 {
				p.NextUncreated = i
			}
			continue
		}
		p.Counts[s.Status]++
	}
	return p, nil
}
