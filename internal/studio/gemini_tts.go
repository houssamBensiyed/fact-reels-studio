package studio

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"strings"
)

const geminiTTSEndpoint = "https://generativelanguage.googleapis.com/v1beta/interactions"
const geminiWAVRate = 24000

var (
	errGeminiAuth           = errors.New("Gemini API credential is missing or rejected")
	errGeminiPermission     = errors.New("Gemini API access, billing, or consent is blocked")
	errGeminiActionRequired = errors.New("Gemini API interaction requires user action")
	errGeminiQuota          = errors.New("Gemini API quota or rate limit reached")
	errGeminiTimeout        = errors.New("Gemini API request timed out")
	errGeminiResponse       = errors.New("Gemini API did not return a complete, valid PCM WAV")
	errGeminiUnavailable    = errors.New("Gemini API request failed")
)

type geminiSpeechAnnotation struct {
	Type  string `json:"type"`
	Style string `json:"style"`
}

type geminiSpeechInput struct {
	Type        string                   `json:"type"`
	Text        string                   `json:"text"`
	Annotations []geminiSpeechAnnotation `json:"annotations"`
}

type geminiSpeechTurn struct {
	Type    string              `json:"type"`
	Content []geminiSpeechInput `json:"content"`
}

type geminiSpeechFormat struct {
	Type       string `json:"type"`
	MIMEType   string `json:"mime_type"`
	SampleRate int    `json:"sample_rate"`
}

type geminiVoice struct {
	Voice string `json:"voice"`
}

type geminiSpeechConfig struct {
	SpeechConfig []geminiVoice `json:"speech_config"`
}

type geminiSpeechRequest struct {
	Model            string             `json:"model"`
	Store            bool               `json:"store"`
	Input            []geminiSpeechTurn `json:"input"`
	ResponseFormat   geminiSpeechFormat `json:"response_format"`
	GenerationConfig geminiSpeechConfig `json:"generation_config"`
}

type geminiSpeechResponse struct {
	Status string `json:"status"`
	Model  string `json:"model"`
	Steps  []struct {
		Type    string `json:"type"`
		Content []struct {
			Type     string `json:"type"`
			MIMEType string `json:"mime_type"`
			Data     string `json:"data"`
		} `json:"content"`
	} `json:"steps"`
}

// synthesizeGemini performs one synchronous, stateless Interactions request.
// The endpoint is fixed in the CLI and injectable here for local HTTP tests.
func synthesizeGemini(ctx context.Context, client *http.Client, endpoint, apiKey, model, voice string, req VoiceRequest) ([]byte, error) {
	apiKey = strings.TrimSpace(apiKey)
	if apiKey == "" {
		return nil, errGeminiAuth
	}
	payload := geminiSpeechRequest{
		Model: model,
		Input: []geminiSpeechTurn{{
			Type: "user_input",
			Content: []geminiSpeechInput{{
				Type:        "text",
				Text:        req.Script,
				Annotations: []geminiSpeechAnnotation{{Type: "speech_metadata", Style: req.Style}},
			}},
		}},
		ResponseFormat:   geminiSpeechFormat{Type: "audio", MIMEType: "audio/wav", SampleRate: geminiWAVRate},
		GenerationConfig: geminiSpeechConfig{SpeechConfig: []geminiVoice{{Voice: voice}}},
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, errGeminiUnavailable
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, errGeminiUnavailable
	}
	request.GetBody = nil
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("x-goog-api-key", apiKey)
	if client == nil {
		client = http.DefaultClient
	}
	withoutRedirects := *client
	withoutRedirects.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}
	response, err := withoutRedirects.Do(request)
	if err != nil {
		return nil, geminiTransportError(err)
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return nil, geminiHTTPError(response.StatusCode, response.Body)
	}
	return readGeminiWAV(response.Body, model)
}

func geminiTransportError(err error) error {
	var networkErr net.Error
	if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &networkErr) && networkErr.Timeout()) {
		return errGeminiTimeout
	}
	return errGeminiUnavailable
}

func geminiHTTPError(status int, body io.Reader) error {
	switch status {
	case http.StatusUnauthorized:
		return errGeminiAuth
	case http.StatusTooManyRequests:
		return errGeminiQuota
	case http.StatusRequestTimeout, http.StatusGatewayTimeout:
		return errGeminiTimeout
	case http.StatusPaymentRequired, http.StatusPreconditionFailed, http.StatusUnavailableForLegalReasons:
		return errGeminiPermission
	case http.StatusBadRequest, http.StatusForbidden:
		var envelope struct {
			Error struct {
				Status  string `json:"status"`
				Details []struct {
					Reason string `json:"reason"`
				} `json:"details"`
			} `json:"error"`
		}
		if err := json.NewDecoder(io.LimitReader(body, 16<<10)).Decode(&envelope); err == nil {
			for _, detail := range envelope.Error.Details {
				switch detail.Reason {
				case "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_NOT_FOUND":
					return errGeminiAuth
				}
			}
			switch envelope.Error.Status {
			case "UNAUTHENTICATED":
				return errGeminiAuth
			case "PERMISSION_DENIED", "FAILED_PRECONDITION":
				return errGeminiPermission
			case "RESOURCE_EXHAUSTED":
				return errGeminiQuota
			}
		}
		if status == http.StatusForbidden {
			return errGeminiPermission
		}
	}
	return errGeminiUnavailable
}

func readGeminiWAV(body io.Reader, model string) ([]byte, error) {
	// Bound base64 expansion using the WAV gateway's 180 second limit and leave
	// room for the RIFF header and Interactions metadata.
	maxResponse := base64.StdEncoding.EncodedLen(180*geminiWAVRate*2) + (2 << 20)
	raw, err := io.ReadAll(io.LimitReader(body, int64(maxResponse)+1))
	if err != nil {
		return nil, geminiTransportError(err)
	}
	var result geminiSpeechResponse
	if len(raw) > maxResponse || json.Unmarshal(raw, &result) != nil {
		return nil, errGeminiResponse
	}
	if result.Status == "requires_action" {
		return nil, errGeminiActionRequired
	}
	if result.Status != "completed" || (result.Model != "" && result.Model != model) {
		return nil, errGeminiResponse
	}
	// The REST response's last model-output audio block is the generated result.
	for i := len(result.Steps) - 1; i >= 0; i-- {
		step := result.Steps[i]
		if step.Type != "model_output" {
			continue
		}
		for j := len(step.Content) - 1; j >= 0; j-- {
			part := step.Content[j]
			if part.Type != "audio" {
				continue
			}
			if part.MIMEType != "audio/wav" {
				return nil, errGeminiResponse
			}
			wav, err := base64.StdEncoding.DecodeString(part.Data)
			if err != nil {
				return nil, errGeminiResponse
			}
			metadata, err := InspectWAV(wav)
			if err != nil || metadata.SampleRate != geminiWAVRate || metadata.Channels != 1 || metadata.SampleWidth != 2 {
				return nil, errGeminiResponse
			}
			return wav, nil
		}
	}
	return nil, errGeminiResponse
}
