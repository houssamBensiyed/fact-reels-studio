package studio

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const fixtureApifyToken = "fixture-apify-token"

func TestDiscoverApifyFootageTaskContract(t *testing.T) {
	const search = "l'étoile filante"
	var requests atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.Method != http.MethodPost || r.URL.Path != "/v2/actor-tasks/owner~task-name/run-sync-get-dataset-items" ||
			r.Header.Get("Authorization") != "Bearer "+fixtureApifyToken || r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected Apify request method, path, or headers")
		}
		want := map[string]string{
			"format": "json", "fields": "post_url,title,description", "limit": "4", "maxItems": "4",
			"maxTotalChargeUsd": "0.10", "timeout": "45", "restartOnError": "false",
		}
		query := r.URL.Query()
		if len(query) != len(want) {
			t.Error("unexpected Apify query parameter count")
		}
		for key, value := range want {
			if query.Get(key) != value {
				t.Errorf("unexpected Apify query parameter %s", key)
			}
		}
		var input map[string]any
		if err := json.NewDecoder(r.Body).Decode(&input); err != nil || len(input) != 3 ||
			input["query"] != search || input["platform"] != "tiktok" || input["limit"] != float64(4) {
			t.Errorf("unexpected Apify task input %v (error %v)", input, err)
		}
		w.WriteHeader(http.StatusCreated)
		io.WriteString(w, `[
			{"post_url":"https://tiktok.com/@original/video/123456?tracking=drop#fragment","title":"Lumière","description":"Étoile","download_url":"https://example.invalid/clip.mp4"},
			{"post_url":"https://www.tiktok.com/@renamed/video/123456"},
			{"post_url":"https://www.tiktok.com.example.invalid/@fake/video/987"},
			{"post_url":"https://youtu.be/abcDEF-1234"}
		]`)
	}))
	defer server.Close()
	client := server.Client()
	client.Timeout = 3 * time.Second
	candidates, err := discoverApifyFootage(client, server.URL+"/v2/actor-tasks/", "owner~task-name", fixtureApifyToken, " "+search+" ", "tiktok", 4)
	if err != nil || len(candidates) != 1 || requests.Load() != 1 {
		t.Fatalf("candidates=%+v, requests=%d, error=%v", candidates, requests.Load(), err)
	}
	if candidates[0] != (ApifyCandidate{PostURL: "https://www.tiktok.com/@original/video/123456", Title: "Lumière", Description: "Étoile"}) {
		t.Fatalf("unexpected metadata: %+v", candidates[0])
	}
}

func TestDiscoverApifyFootageYouTubeCanonicalization(t *testing.T) {
	data := `[
		{"post_url":"https://youtu.be/abcDEF-1234?t=3"},
		{"post_url":"https://www.youtube.com/shorts/abcDEF-1234"},
		{"post_url":"https://m.youtube.com/watch?v=abcDEF-1235&feature=share"},
		{"post_url":"https://www.youtube.com/watch?v=abcDEF-1234&v=abcDEF-1236"},
		{"post_url":"https://www.youtube.com@unrelated.invalid/watch?v=abcDEF-1236"},
		{"post_url":"http://youtu.be/abcDEF-1236"},
		{"post_url":"https://tiktok.com/@creator/video/123456"}
	]`
	candidates, err := readApifyCandidates(strings.NewReader(data), "youtube", 7)
	if err != nil || len(candidates) != 2 || candidates[0].PostURL != "https://www.youtube.com/watch?v=abcDEF-1234" ||
		candidates[1].PostURL != "https://www.youtube.com/watch?v=abcDEF-1235" {
		t.Fatalf("candidates=%+v, error=%v", candidates, err)
	}
}

func TestDiscoverApifyFootagePreflight(t *testing.T) {
	t.Setenv("APIFY_DISCOVERY_TASK_ID", "")
	t.Setenv("APIFY_TOKEN", "")
	cases := []struct {
		query    string
		platform string
		limit    int
		want     error
	}{
		{"  ", "tiktok", 5, errApifyQuery},
		{strings.Repeat("x", 513), "tiktok", 5, errApifyQuery},
		{"query", "other", 5, errApifyPlatform},
		{"query", "tiktok", 0, errApifyLimit},
		{"query", "tiktok", 11, errApifyLimit},
		{"query", "tiktok", 5, errApifyConfig},
	}
	for _, tc := range cases {
		if _, err := DiscoverApifyFootage(tc.query, tc.platform, tc.limit); !errors.Is(err, tc.want) {
			t.Errorf("error=%v, want=%v", err, tc.want)
		}
	}
	t.Setenv("APIFY_DISCOVERY_TASK_ID", "other-path?x=y")
	t.Setenv("APIFY_TOKEN", fixtureApifyToken)
	if _, err := DiscoverApifyFootage("query", "tiktok", 1); !errors.Is(err, errApifyTaskID) {
		t.Fatalf("unsafe task ID error=%v, want=%v", err, errApifyTaskID)
	}
}

func TestDiscoverApifyFootageErrors(t *testing.T) {
	cases := []struct {
		name   string
		status int
		body   string
		want   error
	}{
		{"auth", http.StatusUnauthorized, fixtureApifyToken, errApifyAuth},
		{"forbidden", http.StatusForbidden, fixtureApifyToken, errApifyTaskAccess},
		{"not found", http.StatusNotFound, fixtureApifyToken, errApifyTaskAccess},
		{"billing", http.StatusPaymentRequired, fixtureApifyToken, errApifyQuota},
		{"quota", http.StatusTooManyRequests, fixtureApifyToken, errApifyQuota},
		{"redirect", http.StatusTemporaryRedirect, fixtureApifyToken, errApifyUnavailable},
		{"timeout", http.StatusRequestTimeout, fixtureApifyToken, errApifyTimeout},
		{"server", http.StatusInternalServerError, fixtureApifyToken, errApifyUnavailable},
		{"null response", http.StatusCreated, `null`, errApifyResponse},
		{"malformed response", http.StatusCreated, `{"foo":"bar"}`, errApifyResponse},
		{"oversized response", http.StatusCreated, strings.Repeat("x", apifyResponseMax+1), errApifyResponse},
		{"unusable all rows", http.StatusCreated, `[{"post_url":"https://tiktok.com/@username"}]`, errApifyResponse},
		{"exceeds result limit", http.StatusCreated, `[{"post_url":"https://tiktok.com/@name/video/12345"},{}]`, errApifyResponse},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			var requests atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				requests.Add(1)
				w.Header().Set("Location", "/other")
				w.WriteHeader(tc.status)
				io.WriteString(w, tc.body)
			}))
			defer server.Close()
			client := server.Client()
			client.Timeout = 3 * time.Second
			got, err := discoverApifyFootage(client, server.URL+"/", "fixture", fixtureApifyToken, "query", "tiktok", 1)
			if got != nil || !errors.Is(err, tc.want) || strings.Contains(err.Error(), fixtureApifyToken) || requests.Load() != 1 {
				t.Fatalf("candidates=%v, requests=%d, error=%v, want=%v", got, requests.Load(), err, tc.want)
			}
		})
	}
}

func TestDiscoverApifyFootageEmpty(t *testing.T) {
	output, err := readApifyCandidates(strings.NewReader(`[]`), "tiktok", 1)
	if err != nil || output == nil || len(output) != 0 {
		t.Fatalf("expected an empty candidate list, got %#v with error %v", output, err)
	}
}

func TestDiscoverApifyFootageClientTimeout(t *testing.T) {
	var requests atomic.Int32
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusCreated)
		w.(http.Flusher).Flush()
		<-release
	}))
	defer server.Close()
	defer close(release)
	client := server.Client()
	client.Timeout = 150 * time.Millisecond
	_, err := discoverApifyFootage(client, server.URL+"/", "fixture", fixtureApifyToken, "query", "tiktok", 1)
	if !errors.Is(err, errApifyTimeout) || requests.Load() != 1 {
		t.Fatalf("requests=%d, error=%v", requests.Load(), err)
	}
}
