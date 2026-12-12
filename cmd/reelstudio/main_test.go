package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"fact-reels-studio/internal/studio"
)

func TestTikTokDiscoveryFiltersCandidateMetadata(t *testing.T) {
	tagged := true
	videos := []studio.TikTokVideo{
		{ID: "1", Title: "Coral reef"},
		{ID: "2", Description: "Reef close-up", IsAIGC: &tagged},
		{ID: "3", Description: "Underwater reef"},
		{ID: "4", Title: "Beach"},
	}
	got := matchTikTokVideos(videos, "  REEF  ")
	if len(got) != 2 || got[0].ID != "1" || got[1].ID != "3" {
		t.Fatalf("unexpected candidates: %+v", got)
	}
	t.Setenv("TIKTOK_ACCESS_TOKEN", "")
	if err := run([]string{"tiktok-list", "--match", "reef"}, &bytes.Buffer{}); err == nil || !strings.Contains(err.Error(), "TIKTOK_ACCESS_TOKEN") {
		t.Fatalf("expected missing token gate, got %v", err)
	}
}

func TestCLIGeminiVoiceRequiresOptIn(t *testing.T) {
	t.Setenv("GEMINI_API_KEY", "")
	var output bytes.Buffer
	workspace := filepath.Join(t.TempDir(), "workspace")
	base := []string{"--workspace", workspace, "--channels", "../../config/channels"}
	call := func(args ...string) error {
		output.Reset()
		return run(append(append([]string(nil), base...), args...), &output)
	}
	if err := call("new", "demo", "--language", "de"); err != nil {
		t.Fatal(err)
	}
	if err := call("request-voice", "demo", "--script", "../../examples/demo-script-de.txt"); err != nil {
		t.Fatal(err)
	}
	var req struct {
		RequestID string `json:"request_id"`
		Provider  string `json:"provider"`
	}
	if err := json.Unmarshal(output.Bytes(), &req); err != nil || req.Provider != "manual" {
		t.Fatalf("manual request provider=%q error=%v", req.Provider, err)
	}
	for _, tc := range []struct {
		flags []string
		want  string
	}{
		{nil, "--provider gemini-api"},
		{[]string{"--provider", "gemini-api"}, "--confirm-free-tier"},
		{[]string{"--provider", "gemini-api", "--confirm-free-tier"}, "GEMINI_API_KEY"},
	} {
		args := append([]string{"generate-voice", "demo", "--request-id", req.RequestID}, tc.flags...)
		if err := call(args...); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Fatalf("flags=%v err=%v want %s", tc.flags, err, tc.want)
		}
	}
}

func TestCLIJobLifecycle(t *testing.T) {
	w := filepath.Join(t.TempDir(), "workspace")
	var out bytes.Buffer
	if e := run([]string{"--workspace", w, "--channels", "../../config/channels", "new", "demo", "--language", "de"}, &out); e != nil {
		t.Fatal(e)
	}
	out.Reset()
	if e := run([]string{"--workspace", w, "status", "demo"}, &out); e != nil {
		t.Fatal(e)
	}
	var v map[string]any
	if e := json.Unmarshal(out.Bytes(), &v); e != nil || v["status"] != "draft" || v["channel"].(map[string]any)["locale"] != "de-DE" {
		t.Fatalf("%s %v", out.String(), e)
	}
}
func TestCLIRejectsUnknownCommand(t *testing.T) {
	var out bytes.Buffer
	if e := run([]string{"unknown", "demo"}, &out); e == nil {
		t.Fatal("unknown command succeeded")
	}
}

func TestBatchCLIInheritsLanguage(t *testing.T) {
	w := filepath.Join(t.TempDir(), "workspace")
	var out bytes.Buffer
	prefix := []string{"--workspace", w, "--channels", "../../config/channels"}
	call := func(args ...string) error {
		out.Reset()
		return run(append(append([]string{}, prefix...), args...), &out)
	}
	if e := call("batch-new", "missing", "--count", "270"); e == nil {
		t.Fatal("missing language accepted")
	}
	if e := call("batch-new", "german", "--language", "de", "--count", "270"); e != nil {
		t.Fatal(e)
	}
	if e := call("batch-job", "german", "--index", "270"); e != nil {
		t.Fatal(e)
	}
	var v map[string]any
	if e := json.Unmarshal(out.Bytes(), &v); e != nil || v["channel"].(map[string]any)["locale"] != "de-DE" || v["batch_index"] != float64(270) {
		t.Fatalf("%s %v", out.String(), e)
	}
	if e := call("batch-status", "german"); e != nil {
		t.Fatal(e)
	}
	if e := call("batch-job", "german", "--index", "1", "--language", "fr"); e == nil {
		t.Fatal("language override accepted")
	}
}

func TestCLIEditingCommands(t *testing.T) {
	var out bytes.Buffer
	cfg := []string{"--config", "../../config/production.example.json"}
	call := func(args ...string) error {
		out.Reset()
		return run(append(append([]string{}, cfg...), args...), &out)
	}
	if err := call("plan-cuts", "--duration-ms", "36000"); err != nil {
		t.Fatal(err)
	}
	var plan struct {
		CutCount int `json:"cut_count"`
	}
	if err := json.Unmarshal(out.Bytes(), &plan); err != nil || plan.CutCount != 10 {
		t.Fatal(out.String(), err)
	}
	if err := call("plan-cuts", "--duration-ms", "29999"); err == nil {
		t.Fatal("invalid duration accepted")
	}
	if err := call("validate-timeline", "../../examples/timeline-fixture.json"); err != nil {
		t.Fatal(err)
	}
	var report struct {
		Valid       bool `json:"valid"`
		FixtureOnly bool `json:"fixture_only"`
	}
	if err := json.Unmarshal(out.Bytes(), &report); err != nil || !report.Valid || !report.FixtureOnly {
		t.Fatal(out.String(), err)
	}
	if err := call("validate-timeline", "missing.json"); err == nil {
		t.Fatal("missing file accepted")
	}
	// Invalid timeline JSON is a nonzero result with a structured report.
	path := filepath.Join(t.TempDir(), "invalid.json")
	if err := os.WriteFile(path, []byte(`{"schema_version":1,"duration_ms":36000,"cuts":[]}`), 0600); err != nil {
		t.Fatal(err)
	}
	if err := call("validate-timeline", path); err == nil {
		t.Fatal("empty timeline accepted")
	}
	if err := json.Unmarshal(out.Bytes(), &report); err != nil || report.Valid {
		t.Fatal(out.String(), err)
	}
}
