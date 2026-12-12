package studio

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

const DefaultGeminiTTSModel = "gemini-3.8-flash-lite-tts"
const DefaultGeminiTTSVoice = "Kore"

var geminiVoiceName = regexp.MustCompile(`^[A-Z][A-Za-z]{1,31}$`)

type GeminiVoiceOptions struct {
	RequestID       string
	Model           string
	Voice           string
	ConfirmFreeTier bool
	AllowPaid       bool
	Retry           bool
}

type geminiVoiceAttempt struct {
	SchemaVersion int    `json:"schema_version"`
	RequestID     string `json:"request_id"`
	ChannelID     string `json:"channel_id"`
	Locale        string `json:"locale"`
	Model         string `json:"model"`
	Voice         string `json:"voice"`
	Number        int    `json:"attempt_number"`
	Status        string `json:"status"`
	Blocker       string `json:"blocker,omitempty"`
	UpdatedAt     string `json:"updated_at"`
}

// GenerateGeminiVoice opts an existing voice request into generation. The key is
// held in memory, and the resulting WAV goes through the shared import gateway.
func GenerateGeminiVoice(root string, options GeminiVoiceOptions) (VoiceMetadata, error) {
	return generateGeminiVoice(root, options, os.Getenv("GEMINI_API_KEY"), func(req VoiceRequest, key string) ([]byte, error) {
		ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
		defer cancel()
		return synthesizeGemini(ctx, http.DefaultClient, geminiTTSEndpoint, key, options.Model, options.Voice, req)
	})
}

func generateGeminiVoice(root string, options GeminiVoiceOptions, key string, synthesize func(VoiceRequest, string) ([]byte, error)) (VoiceMetadata, error) {
	if !requestIDPattern.MatchString(options.RequestID) {
		return VoiceMetadata{}, errors.New("generate-voice requires the active --request-id")
	}
	if options.Model != DefaultGeminiTTSModel && options.Model != "gemini-3.8-flash-tts" {
		return VoiceMetadata{}, errors.New("unsupported Gemini TTS model")
	}
	if !geminiVoiceName.MatchString(options.Voice) {
		return VoiceMetadata{}, errors.New("provide a Gemini prebuilt voice name")
	}
	unlock, err := lockVoice(root)
	if err != nil {
		return VoiceMetadata{}, err
	}
	defer unlock()
	state, err := LoadState(root)
	if err != nil {
		return VoiceMetadata{}, err
	}
	req, folder, err := loadVoiceRequest(root, state, options.RequestID)
	if err != nil {
		return VoiceMetadata{}, err
	}
	if state.Voice != nil {
		voiceFile, err := safeChild(folder, "voiceover.wav")
		if err != nil {
			return VoiceMetadata{}, err
		}
		data, err := readLimited(voiceFile, maxWAV)
		if err != nil || digest(data) != state.Voice.SHA256 {
			return VoiceMetadata{}, errors.New("saved voice is missing or changed; restore it with import-voice")
		}
		return *state.Voice, nil
	}
	if options.ConfirmFreeTier == options.AllowPaid {
		return VoiceMetadata{}, errors.New("choose --confirm-free-tier after checking project billing, or --allow-paid")
	}
	if strings.TrimSpace(key) == "" {
		return VoiceMetadata{}, errors.New("set GEMINI_API_KEY or use the manual WAV handoff")
	}
	path := filepath.Join(folder, "gemini-attempt.json")
	var previous geminiVoiceAttempt
	err = readJSON(path, &previous)
	if err == nil {
		if previous.SchemaVersion != 1 || previous.RequestID != req.RequestID || previous.ChannelID != req.ChannelID || previous.Locale != req.Locale {
			return VoiceMetadata{}, errors.New("Gemini attempt state integrity check failed")
		}
		if !options.Retry || previous.Number != 1 || previous.Status != "blocked" || !canRetryGemini(previous.Blocker) {
			return VoiceMetadata{}, errors.New("a Gemini attempt is already recorded; review gemini-attempt.json or use import-voice")
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return VoiceMetadata{}, err
	} else if options.Retry {
		return VoiceMetadata{}, errors.New("no prior Gemini rejection is recorded for this request")
	}
	attempt := geminiVoiceAttempt{SchemaVersion: 1, RequestID: req.RequestID, ChannelID: req.ChannelID,
		Locale: req.Locale, Model: options.Model, Voice: options.Voice, Number: previous.Number + 1, Status: "submitted", UpdatedAt: now()}
	// Record before sending. A crash, timeout, or lost response is ambiguous and
	// must block another call for the same request.
	if err := atomicJSON(path, attempt); err != nil {
		return VoiceMetadata{}, err
	}
	data, err := synthesize(req, key)
	if err != nil {
		return VoiceMetadata{}, blockGemini(path, attempt, geminiBlocker(err))
	}
	info, err := importVoiceData(root, folder, state, data, "gemini-api")
	if err != nil {
		return VoiceMetadata{}, blockGemini(path, attempt, "import_failed")
	}
	attempt.Status = "imported"
	attempt.UpdatedAt = now()
	return info, atomicJSON(path, attempt)
}

func canRetryGemini(blocker string) bool {
	return blocker == "authentication" || blocker == "permission_or_billing" || blocker == "quota"
}

func geminiBlocker(err error) string {
	switch {
	case errors.Is(err, errGeminiAuth):
		return "authentication"
	case errors.Is(err, errGeminiPermission):
		return "permission_or_billing"
	case errors.Is(err, errGeminiActionRequired):
		return "user_action_required"
	case errors.Is(err, errGeminiQuota):
		return "quota"
	case errors.Is(err, errGeminiTimeout):
		return "timeout"
	case errors.Is(err, errGeminiResponse):
		return "invalid_response"
	default:
		return "service_unavailable"
	}
}

func blockGemini(path string, attempt geminiVoiceAttempt, reason string) error {
	attempt.Status = "blocked"
	attempt.Blocker = reason
	attempt.UpdatedAt = now()
	if err := atomicJSON(path, attempt); err != nil {
		return fmt.Errorf("Gemini generation blocked (%s); could not update attempt state: %w", reason, err)
	}
	return fmt.Errorf("Gemini generation blocked (%s); use import-voice to supply a matching WAV", reason)
}
