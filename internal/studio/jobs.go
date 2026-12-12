// Package studio implements the offline starter job store and manual voice gateway.
// Phase 01 adds per-job locking and generalized artifact dependency invalidation.
package studio

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"time"
)

var jobIDPattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`)
var requestIDPattern = regexp.MustCompile(`^[a-f0-9]{64}$`)

type State struct {
	SchemaVersion int            `json:"schema_version"`
	JobID         string         `json:"job_id"`
	BatchID       string         `json:"batch_id,omitempty"`
	BatchIndex    int            `json:"batch_index,omitempty"`
	Channel       Channel        `json:"channel"`
	Status        string         `json:"status"`
	RequestID     *string        `json:"request_id"`
	Voice         *VoiceMetadata `json:"voice"`
	UpdatedAt     string         `json:"updated_at"`
}

func digest(data []byte) string { sum := sha256.Sum256(data); return hex.EncodeToString(sum[:]) }
func now() string               { return time.Now().UTC().Format(time.RFC3339Nano) }

// Only trusted workspace roots and single-component descendants are accepted.
// This is not a defense against a concurrent malicious filesystem mutator.
func safeChild(parent, name string) (string, error) {
	if name == "" || name == "." || name == ".." || filepath.Base(name) != name || filepath.IsAbs(name) {
		return "", fmt.Errorf("unsafe path component: %q", name)
	}
	p := filepath.Join(parent, name)
	info, err := os.Lstat(p)
	if err == nil && info.Mode()&os.ModeSymlink != 0 {
		return "", fmt.Errorf("refusing symlink: %s", p)
	}
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return "", err
	}
	return p, nil
}

func JobDir(workspace, id string) (string, error) {
	if !jobIDPattern.MatchString(id) {
		return "", fmt.Errorf("invalid job ID: %q", id)
	}
	workspace, err := filepath.Abs(workspace)
	if err != nil {
		return "", err
	}
	// Resolve the caller-selected workspace, rejecting a symlink at its own root.
	if _, err = safeChild(filepath.Dir(workspace), filepath.Base(workspace)); err != nil {
		return "", err
	}
	jobs, err := safeChild(workspace, "jobs")
	if err != nil {
		return "", err
	}
	return safeChild(jobs, id)
}

func atomicBytes(path string, data []byte) error {
	if _, err := safeChild(filepath.Dir(path), filepath.Base(path)); err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(path), ".tmp-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	defer f.Close()
	if _, err = f.Write(data); err != nil {
		return err
	}
	if err = f.Sync(); err != nil {
		return err
	}
	if err = f.Close(); err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}
func atomicJSON(path string, value any) error {
	data, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return err
	}
	return atomicBytes(path, append(data, '\n'))
}
func readJSON(path string, value any) error {
	if _, err := safeChild(filepath.Dir(path), filepath.Base(path)); err != nil {
		return err
	}
	data, err := readLimited(path, 2<<20)
	if err != nil {
		return err
	}
	return json.Unmarshal(data, value)
}
func NewJob(workspace, id string, channel Channel) (State, error) {
	return newJob(workspace, id, channel, "", 0)
}
func newJob(workspace, id string, channel Channel, batchID string, batchIndex int) (State, error) {
	if err := channel.Validate(); err != nil {
		return State{}, err
	}
	root, err := JobDir(workspace, id)
	if err != nil {
		return State{}, err
	}
	if err = os.MkdirAll(filepath.Dir(root), 0700); err != nil {
		return State{}, err
	}
	if err = os.Mkdir(root, 0700); err != nil {
		return State{}, fmt.Errorf("create job (use status for existing jobs): %w", err)
	}
	state := State{SchemaVersion: 2, JobID: id, BatchID: batchID, BatchIndex: batchIndex, Channel: channel, Status: "draft", UpdatedAt: now()}
	err = atomicJSON(filepath.Join(root, "state.json"), state)
	return state, err
}
func LoadState(root string) (State, error) {
	var state State
	if err := readJSON(filepath.Join(root, "state.json"), &state); err != nil {
		return state, err
	}
	if state.SchemaVersion != 2 || state.JobID != filepath.Base(root) {
		return state, errors.New("unsupported or inconsistent job state")
	}
	if state.BatchID != "" {
		if !batchIDPattern.MatchString(state.BatchID) || state.BatchIndex < 1 || state.BatchIndex > MaxBatchCount || state.JobID != batchJobID(state.BatchID, state.BatchIndex) {
			return state, errors.New("invalid batch ownership")
		}
	} else if state.BatchIndex != 0 {
		return state, errors.New("unexpected batch index")
	}
	if err := state.Channel.Validate(); err != nil {
		return state, err
	}
	validReq := state.RequestID != nil && requestIDPattern.MatchString(*state.RequestID)
	switch state.Status {
	case "draft":
		if state.RequestID != nil || state.Voice != nil {
			return state, errors.New("unexpected draft voice data")
		}
	case "awaiting_voice":
		if !validReq || state.Voice != nil {
			return state, errors.New("invalid pending voice state")
		}
	case "voice_ready":
		if !validReq || state.Voice == nil || state.Voice.RequestID != *state.RequestID {
			return state, errors.New("invalid voice-ready state")
		}
	default:
		return state, errors.New("unknown starter status")
	}
	return state, nil
}
func saveState(root string, state State) error {
	state.UpdatedAt = now()
	return atomicJSON(filepath.Join(root, "state.json"), state)
}
