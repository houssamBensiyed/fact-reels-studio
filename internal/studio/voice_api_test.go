package studio

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func geminiFixture(t *testing.T) (fixture, VoiceRequest, GeminiVoiceOptions, string) {
	t.Helper()
	f := setup(t)
	req := request(t, f)
	options := GeminiVoiceOptions{RequestID: req.RequestID, Model: DefaultGeminiTTSModel,
		Voice: DefaultGeminiTTSVoice, ConfirmFreeTier: true}
	path := filepath.Join(f.root, "voice", req.RequestID, "gemini-attempt.json")
	return f, req, options, path
}

func TestGenerateGeminiVoiceImportsOnce(t *testing.T) {
	f, req, options, path := geminiFixture(t)
	calls := 0
	synthesize := func(got VoiceRequest, key string) ([]byte, error) {
		calls++
		if got != req || key != "fixture-key" {
			t.Fatal("generation did not receive the original voice request")
		}
		var attempt geminiVoiceAttempt
		if err := readJSON(path, &attempt); err != nil || attempt.Status != "submitted" || attempt.RequestID != req.RequestID {
			t.Fatalf("missing pre-submission checkpoint: %+v %v", attempt, err)
		}
		if _, err := generateGeminiVoice(f.root, options, "fixture-key", nil); err == nil {
			t.Fatal("concurrent generation succeeded")
		}
		if _, err := ImportVoice(f.root, f.audio, req.RequestID); err == nil {
			t.Fatal("concurrent manual import succeeded")
		}
		return fixtureWAV(), nil
	}
	info, err := generateGeminiVoice(f.root, options, "fixture-key", synthesize)
	if err != nil || info.Provider != "gemini-api" || info.RequestID != req.RequestID || info.TranscriptVerified {
		t.Fatalf("voice=%+v err=%v", info, err)
	}
	if saved := state(t, f, "voice_ready").Voice; *saved != info {
		t.Fatal("voice was not persisted")
	}
	if again, err := generateGeminiVoice(f.root, options, "", synthesize); err != nil || again != info || calls != 1 {
		t.Fatalf("cached voice=%+v err=%v calls=%d", again, err, calls)
	}
}

func TestGenerateGeminiVoiceBlocksAndPreservesManualFallback(t *testing.T) {
	for _, tc := range []struct {
		reason string
		err    error
	}{
		{"authentication", errGeminiAuth}, {"permission_or_billing", errGeminiPermission}, {"quota", errGeminiQuota},
		{"user_action_required", errGeminiActionRequired},
		{"timeout", errGeminiTimeout}, {"service_unavailable", errors.New("fixture-key should never appear")},
		{"import_failed", nil},
	} {
		t.Run(tc.reason, func(t *testing.T) {
			f, req, options, path := geminiFixture(t)
			calls := 0
			synthesize := func(VoiceRequest, string) ([]byte, error) {
				calls++
				return []byte("invalid WAV"), tc.err
			}
			for range 2 {
				if _, err := generateGeminiVoice(f.root, options, "fixture-key", synthesize); err == nil || strings.Contains(err.Error(), "fixture-key") {
					t.Fatalf("unexpected generation result: %v", err)
				}
			}
			if calls != 1 {
				t.Fatalf("submitted %d times", calls)
			}
			var attempt geminiVoiceAttempt
			if err := readJSON(path, &attempt); err != nil || attempt.Status != "blocked" || attempt.Blocker != tc.reason {
				t.Fatalf("checkpoint=%+v err=%v", attempt, err)
			}
			state(t, f, "awaiting_voice")
			if _, err := ImportVoice(f.root, f.audio, req.RequestID); err != nil {
				t.Fatal(err)
			}
			state(t, f, "voice_ready")
		})
	}
}

func TestGenerateGeminiVoiceChecksRequestAndConsent(t *testing.T) {
	f, _, options, path := geminiFixture(t)
	if _, err := generateGeminiVoice(f.root, options, "", nil); err == nil {
		t.Fatal("accepted missing key")
	}
	options.ConfirmFreeTier = false
	if _, err := generateGeminiVoice(f.root, options, "fixture-key", nil); err == nil {
		t.Fatal("accepted missing billing choice")
	}
	options.AllowPaid = true
	options.RequestID = strings.Repeat("a", 64)
	if _, err := generateGeminiVoice(f.root, options, "fixture-key", nil); err == nil {
		t.Fatal("accepted stale request")
	}
	if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("preflight created a generation attempt: %v", err)
	}
}

func TestGenerateGeminiVoiceRetryOnlyAfterDefinitiveRejection(t *testing.T) {
	for _, tc := range []struct {
		initial error
		calls   int
	}{{errGeminiQuota, 2}, {errGeminiTimeout, 1}, {errGeminiActionRequired, 1}} {
		t.Run(tc.initial.Error(), func(t *testing.T) {
			f, _, options, _ := geminiFixture(t)
			calls := 0
			synthesize := func(VoiceRequest, string) ([]byte, error) {
				calls++
				return nil, tc.initial
			}
			_, _ = generateGeminiVoice(f.root, options, "fixture-key", synthesize)
			options.Retry = true
			_, _ = generateGeminiVoice(f.root, options, "fixture-key", synthesize)
			_, _ = generateGeminiVoice(f.root, options, "fixture-key", synthesize)
			if calls != tc.calls {
				t.Fatalf("submissions=%d want %d", calls, tc.calls)
			}
		})
	}
}
