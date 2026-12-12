package studio

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const testGeminiModel = "gemini-3.8-flash-lite-tts"
const testGeminiKey = "mock-gemini-credential"

func fixtureGeminiWAV() []byte {
	wav := fixtureWAV()
	binary.LittleEndian.PutUint32(wav[24:], geminiWAVRate)
	binary.LittleEndian.PutUint32(wav[28:], 2*geminiWAVRate)
	return wav
}

func TestSynthesizeGeminiRequestAndWAV(t *testing.T) {
	wav := fixtureGeminiWAV()
	var requests atomic.Int32
	const script = "صوتٌ عربيّ.\nLiteral \"quotes\"."
	const style = "Narration language/locale: ar.\nClear and conversational."
	var want any
	const wantJSON = `{
		"model":"gemini-3.8-flash-lite-tts", "store":false,
		"input":[{"type":"user_input","content":[{"type":"text", "text":"صوتٌ عربيّ.\nLiteral \"quotes\".",
		"annotations":[{"type":"speech_metadata","style":"Narration language/locale: ar.\nClear and conversational."}]}]}],
		"response_format":{"type":"audio","mime_type":"audio/wav","sample_rate":24000},
		"generation_config":{"speech_config":[{"voice":"Kore"}]}
	}`
	if err := json.Unmarshal([]byte(wantJSON), &want); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.Method != http.MethodPost || r.URL.Path != "/v1beta/interactions" || r.URL.RawQuery != "" ||
			r.Header.Get("x-goog-api-key") != testGeminiKey || r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected request target, method, or headers")
		}
		var sent any
		if err := json.NewDecoder(r.Body).Decode(&sent); err != nil || !reflect.DeepEqual(sent, want) {
			t.Errorf("unexpected request JSON: %#v, error: %v", sent, err)
		}
		fmt.Fprintf(w, `{"status":"completed","model":%q,"steps":[
			{"type":"model_output","content":[{"type":"audio","mime_type":"audio/wav","data":"earlier block"}]},
			{"type":"model_output","content":[{"type":"audio","mime_type":"audio/wav","data":%q},{"type":"text"}]},
			{"type":"user_input","content":[{"type":"audio","mime_type":"audio/wav","data":"wrong step"}]}
		]}`, testGeminiModel, base64.StdEncoding.EncodeToString(wav))
	}))
	defer server.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	got, err := synthesizeGemini(ctx, server.Client(), server.URL+"/v1beta/interactions", testGeminiKey, testGeminiModel, "Kore", VoiceRequest{
		Script: script, Style: style, Locale: "ar", ChannelID: "facts-ar",
	})
	if err != nil || !bytes.Equal(got, wav) || requests.Load() != 1 {
		t.Fatalf("WAV bytes=%d, requests=%d, error=%v", len(got), requests.Load(), err)
	}
}

func TestSynthesizeGeminiBlockers(t *testing.T) {
	wav := base64.StdEncoding.EncodeToString(fixtureGeminiWAV())
	const response = `{"status":%q,"model":%q,"steps":[{"type":"model_output","content":[{"type":"audio","mime_type":%q,"data":%q}]}]}`
	cases := []struct {
		name   string
		status int
		body   string
		want   error
	}{
		{"auth", http.StatusUnauthorized, testGeminiKey, errGeminiAuth},
		{"key rejected", http.StatusBadRequest, `{"error":{"status":"INVALID_ARGUMENT","details":[{"reason":"API_KEY_INVALID"}]}}`, errGeminiAuth},
		{"permission", http.StatusForbidden, testGeminiKey, errGeminiPermission},
		{"billing", http.StatusBadRequest, `{"error":{"status":"FAILED_PRECONDITION"}}`, errGeminiPermission},
		{"action required after submission", http.StatusOK, `{"status":"requires_action"}`, errGeminiActionRequired},
		{"quota", http.StatusTooManyRequests, testGeminiKey, errGeminiQuota},
		{"server timeout", http.StatusGatewayTimeout, testGeminiKey, errGeminiTimeout},
		{"service error", http.StatusServiceUnavailable, testGeminiKey, errGeminiUnavailable},
		{"incomplete", http.StatusOK, fmt.Sprintf(response, "incomplete", testGeminiModel, "audio/wav", wav), errGeminiResponse},
		{"wrong model", http.StatusOK, fmt.Sprintf(response, "completed", "other-model", "audio/wav", wav), errGeminiResponse},
		{"wrong MIME type", http.StatusOK, fmt.Sprintf(response, "completed", testGeminiModel, "audio/l16", wav), errGeminiResponse},
		{"wrong WAV rate", http.StatusOK, fmt.Sprintf(response, "completed", testGeminiModel, "audio/wav", base64.StdEncoding.EncodeToString(fixtureWAV())), errGeminiResponse},
		{"malformed base64", http.StatusOK, fmt.Sprintf(response, "completed", testGeminiModel, "audio/wav", "not valid"), errGeminiResponse},
		{"malformed WAV", http.StatusOK, fmt.Sprintf(response, "completed", testGeminiModel, "audio/wav", "dGVzdA=="), errGeminiResponse},
		{"missing audio", http.StatusOK, `{"status":"completed","steps":[{"type":"model_output","content":[{"type":"audio","mime_type":"audio/wav","uri":"https://example.invalid/wav"}]}]}`, errGeminiResponse},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			var requests atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				requests.Add(1)
				w.WriteHeader(tc.status)
				io.WriteString(w, tc.body)
			}))
			defer server.Close()
			ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			defer cancel()
			got, err := synthesizeGemini(ctx, server.Client(), server.URL, testGeminiKey, testGeminiModel, "Kore", VoiceRequest{})
			if len(got) != 0 || requests.Load() != 1 || !errors.Is(err, tc.want) || strings.Contains(err.Error(), testGeminiKey) {
				t.Fatalf("WAV bytes=%d, requests=%d, error=%v, want=%v", len(got), requests.Load(), err, tc.want)
			}
		})
	}
}

func TestSynthesizeGeminiDoesNotFollowRedirects(t *testing.T) {
	var requests atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.URL.Path == "/" {
			http.Redirect(w, r, "/other-origin", http.StatusFound)
		}
	}))
	defer server.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	_, err := synthesizeGemini(ctx, server.Client(), server.URL, testGeminiKey, testGeminiModel, "Kore", VoiceRequest{})
	if !errors.Is(err, errGeminiUnavailable) || requests.Load() != 1 {
		t.Fatalf("requests=%d, error=%v", requests.Load(), err)
	}
}

func TestSynthesizeGeminiMissingKeyDoesNotSendRequest(t *testing.T) {
	var requests atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer server.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	_, err := synthesizeGemini(ctx, server.Client(), server.URL, " \n ", testGeminiModel, "Kore", VoiceRequest{})
	if !errors.Is(err, errGeminiAuth) || requests.Load() != 0 {
		t.Fatalf("requests=%d, error=%v", requests.Load(), err)
	}
}

func TestSynthesizeGeminiDeadlineDuringDownload(t *testing.T) {
	var requests atomic.Int32
	flushed := make(chan struct{}, 1)
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusOK)
		fmt.Fprint(w, `{"status":"completed",`)
		w.(http.Flusher).Flush()
		flushed <- struct{}{}
		<-release
	}))
	defer server.Close()
	defer close(release)
	ctx, cancel := context.WithTimeout(context.Background(), 250*time.Millisecond)
	defer cancel()
	_, err := synthesizeGemini(ctx, server.Client(), server.URL, testGeminiKey, testGeminiModel, "Kore", VoiceRequest{})
	select {
	case <-flushed:
	default:
		t.Fatal("mock response never began")
	}
	if !errors.Is(err, errGeminiTimeout) || requests.Load() != 1 {
		t.Fatalf("requests=%d, error=%v", requests.Load(), err)
	}
}
