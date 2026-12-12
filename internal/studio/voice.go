package studio

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"unicode/utf8"
)

const maxText = 64 << 10
const maxWAV = 50 << 20

type VoiceRequest struct {
	RequestID     string `json:"request_id"`
	Provider      string `json:"provider"`
	ChannelID     string `json:"channel_id"`
	Locale        string `json:"locale"`
	Script        string `json:"script"`
	Style         string `json:"style"`
	ExpectedInput string `json:"expected_input"`
	OutputFile    string `json:"output_file"`
}
type VoiceMetadata struct {
	RequestID          string `json:"request_id"`
	SHA256             string `json:"sha256"`
	Path               string `json:"path"`
	DurationMS         int    `json:"duration_ms"`
	SampleRate         int    `json:"sample_rate"`
	Channels           int    `json:"channels"`
	SampleWidth        int    `json:"sample_width"`
	TranscriptVerified bool   `json:"transcript_verified"`
	Provider           string `json:"provider,omitempty"`
}

func readLimited(path string, limit int64) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > limit {
		return nil, errors.New("input is not a regular file or exceeds size limit")
	}
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(data)) > limit {
		return nil, errors.New("input exceeds size limit")
	}
	return data, nil
}
func readText(path string) (string, error) {
	data, err := readLimited(path, maxText)
	if err != nil {
		return "", err
	}
	text := strings.TrimSpace(string(data))
	if !utf8.Valid(data) || text == "" {
		return "", errors.New("script/style must be nonempty UTF-8")
	}
	return text, nil
}

// Fingerprints are deterministic for this Go starter. Old Python starter state
// is not promised compatible; start new jobs (or implement migration in phase 01).
func fingerprint(channel Channel, script, style string) string {
	data, _ := json.Marshal(struct {
		Provider string  `json:"provider"`
		Channel  Channel `json:"channel"`
		Script   string  `json:"script"`
		Style    string  `json:"style"`
	}{"manual", channel, script, style})
	return digest(data)
}
func requestDir(root, id string) (string, error) {
	if !requestIDPattern.MatchString(id) {
		return "", errors.New("invalid request ID")
	}
	voice, err := safeChild(root, "voice")
	if err != nil {
		return "", err
	}
	return safeChild(voice, id)
}
func RequestVoice(root, scriptPath, stylePath string) (VoiceRequest, error) {
	unlock, err := lockVoice(root)
	if err != nil {
		return VoiceRequest{}, err
	}
	defer unlock()
	state, err := LoadState(root)
	if err != nil {
		return VoiceRequest{}, err
	}
	script, err := readText(scriptPath)
	if err != nil {
		return VoiceRequest{}, err
	}
	style := state.Channel.VoiceStyle
	if stylePath != "" {
		style, err = readText(stylePath)
		if err != nil {
			return VoiceRequest{}, err
		}
	}
	style = state.Channel.RequestStyle(style)
	id := fingerprint(state.Channel, script, style)
	folder, err := requestDir(root, id)
	if err != nil {
		return VoiceRequest{}, err
	}
	req := VoiceRequest{RequestID: id, Provider: "manual", ChannelID: state.Channel.ID, Locale: state.Channel.Locale, Script: script, Style: style, ExpectedInput: "PCM WAV", OutputFile: "voice/" + id + "/voiceover.wav"}
	if err = atomicJSON(filepath.Join(folder, "request.json"), req); err != nil {
		return req, err
	}
	if state.RequestID == nil || *state.RequestID != id {
		state.RequestID = &id
		state.Status = "awaiting_voice"
		state.Voice = nil
		err = saveState(root, state)
	}
	return req, err
}

// Voice mutations share an advisory lock. The lock is released on process exit.
func lockVoice(root string) (func(), error) {
	path, err := safeChild(root, ".voice.lock")
	if err != nil {
		return nil, err
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		f.Close()
		if errors.Is(err, syscall.EWOULDBLOCK) {
			return nil, errors.New("another voice operation is active for this job")
		}
		return nil, err
	}
	return func() { f.Close() }, nil
}

// InspectWAV validates little-endian RIFF PCM, including chunk bounds, padding,
// consistent format metadata and complete sample frames. No ASR is performed.
func InspectWAV(data []byte) (VoiceMetadata, error) {
	bad := func(s string) (VoiceMetadata, error) { return VoiceMetadata{}, fmt.Errorf("invalid PCM WAV: %s", s) }
	if len(data) < 12 || string(data[:4]) != "RIFF" || string(data[8:12]) != "WAVE" {
		return bad("header")
	}
	end := uint64(binary.LittleEndian.Uint32(data[4:8])) + 8
	if end != uint64(len(data)) {
		return bad("RIFF size mismatch")
	}
	var rate, channels, width, block, bytesPerSec int
	var pcmSize uint64
	haveFmt, haveData := false, false
	for pos := uint64(12); pos < end; {
		if end-pos < 8 {
			return bad("truncated chunk header")
		}
		tag := string(data[pos : pos+4])
		size := uint64(binary.LittleEndian.Uint32(data[pos+4 : pos+8]))
		start := pos + 8
		next := start + size + (size % 2)
		if next > end {
			return bad("truncated chunk or missing padding")
		}
		chunk := data[start : start+size]
		switch tag {
		case "fmt ":
			if haveFmt || size < 16 || binary.LittleEndian.Uint16(chunk[:2]) != 1 {
				return bad("unsupported format (requires PCM)")
			}
			haveFmt = true
			channels = int(binary.LittleEndian.Uint16(chunk[2:4]))
			rate = int(binary.LittleEndian.Uint32(chunk[4:8]))
			bytesPerSec = int(binary.LittleEndian.Uint32(chunk[8:12]))
			block = int(binary.LittleEndian.Uint16(chunk[12:14]))
			bits := int(binary.LittleEndian.Uint16(chunk[14:16]))
			if bits != 8 && bits != 16 && bits != 24 && bits != 32 {
				return bad("unsupported bit depth")
			}
			width = bits / 8
			if (channels != 1 && channels != 2) || rate < 8000 || rate > 192000 || block != channels*width || bytesPerSec != rate*block {
				return bad("inconsistent format metadata")
			}
		case "data":
			if haveData || !haveFmt {
				return bad("missing/duplicate data or format")
			}
			haveData = true
			pcmSize = size
		}
		pos = next
	}
	if !haveFmt || !haveData || block == 0 || pcmSize%uint64(block) != 0 {
		return bad("incomplete frames")
	}
	frames := pcmSize / uint64(block)
	r := uint64(rate)
	if frames*10 < r || frames > 180*r {
		return bad("duration outside 0.1–180 seconds")
	}
	return VoiceMetadata{DurationMS: int((frames*1000 + r/2) / r), SampleRate: rate, Channels: channels, SampleWidth: width}, nil
}
func ImportVoice(root, source, expected string) (VoiceMetadata, error) {
	unlock, err := lockVoice(root)
	if err != nil {
		return VoiceMetadata{}, err
	}
	defer unlock()
	state, err := LoadState(root)
	if err != nil {
		return VoiceMetadata{}, err
	}
	_, folder, err := loadVoiceRequest(root, state, expected)
	if err != nil {
		return VoiceMetadata{}, err
	}
	data, err := readLimited(source, maxWAV)
	if err != nil {
		return VoiceMetadata{}, err
	}
	return importVoiceData(root, folder, state, data, "")
}

func loadVoiceRequest(root string, state State, expected string) (VoiceRequest, string, error) {
	if state.RequestID == nil {
		return VoiceRequest{}, "", errors.New("create a voice request first")
	}
	id := *state.RequestID
	if expected != "" && expected != id {
		return VoiceRequest{}, "", errors.New("stale voice request ID")
	}
	folder, err := requestDir(root, id)
	if err != nil {
		return VoiceRequest{}, "", err
	}
	var req VoiceRequest
	if err = readJSON(filepath.Join(folder, "request.json"), &req); err != nil {
		return VoiceRequest{}, "", err
	}
	if req.RequestID != id || req.Provider != "manual" || req.ChannelID != state.Channel.ID || req.Locale != state.Channel.Locale || fingerprint(state.Channel, req.Script, req.Style) != id {
		return VoiceRequest{}, "", errors.New("voice request integrity check failed")
	}
	return req, folder, nil
}

func importVoiceData(root, folder string, state State, data []byte, provider string) (VoiceMetadata, error) {
	id := *state.RequestID
	info, err := InspectWAV(data)
	if err != nil {
		return info, err
	}
	info.RequestID = id
	info.Provider = provider
	info.SHA256 = digest(data)
	info.Path = "voice/" + id + "/voiceover.wav"
	if err = atomicBytes(filepath.Join(folder, "voiceover.wav"), data); err != nil {
		return info, err
	}
	state.Status = "voice_ready"
	state.Voice = &info
	return info, saveState(root, state)
}
