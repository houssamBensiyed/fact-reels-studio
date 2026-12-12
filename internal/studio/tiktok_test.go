package studio

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const fixtureTikTokToken = "fixture-tiktok-token"

func TestListTikTokVideosOnePage(t *testing.T) {
	var requests atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.Method != http.MethodPost || r.URL.Path != "/v2/video/list/" ||
			r.URL.Query().Get("fields") != "id,title,video_description,share_url,duration,width,height,is_aigc" || len(r.URL.Query()) != 1 ||
			r.Header.Get("Authorization") != "Bearer "+fixtureTikTokToken || r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected TikTok request method, path, query, or headers")
		}
		var data map[string]int
		if err := json.NewDecoder(r.Body).Decode(&data); err != nil || len(data) != 1 || data["max_count"] != 3 {
			t.Errorf("unexpected TikTok request body: %v (error %v)", data, err)
		}
		io.WriteString(w, `{"data":{"cursor":16,"has_more":true,"videos":[
			{"id":"7000000000000000001","title":"Étoile","video_description":"A luminous ball","share_url":"https://www.tiktok.com/@creator/video/7000000000000000001","duration":11,"width":1080,"height":1920,"is_aigc":false,"download_url":"https://example.invalid/video.mp4"},
			{"id":"7000000000000000002","is_aigc":true},
			{"id":"7000000000000000003"}
		]},"error":{"code":"ok"}}`)
	}))
	defer server.Close()
	client := server.Client()
	client.Timeout = 3 * time.Second
	videos, err := listTikTokVideos(client, server.URL+"/v2/video/list/", fixtureTikTokToken, 3)
	if err != nil || len(videos) != 3 || requests.Load() != 1 {
		t.Fatalf("videos=%+v, requests=%d, error=%v", videos, requests.Load(), err)
	}
	got := videos[0]
	if got.ID != "7000000000000000001" || got.Title != "Étoile" || got.Description != "A luminous ball" ||
		got.ShareURL != "https://www.tiktok.com/@creator/video/7000000000000000001" || got.Duration != 11 || got.Width != 1080 || got.Height != 1920 ||
		got.IsAIGC == nil || *got.IsAIGC || videos[1].IsAIGC == nil || !*videos[1].IsAIGC || videos[2].IsAIGC != nil {
		t.Fatalf("unexpected TikTok video metadata: %+v", videos)
	}
	result, err := json.Marshal(videos)
	if err != nil || strings.Contains(string(result), "download_url") {
		t.Fatalf("unexpected output metadata: %s (error %v)", result, err)
	}
}

func TestListTikTokVideosPreflight(t *testing.T) {
	t.Setenv("TIKTOK_ACCESS_TOKEN", "")
	for _, limit := range []int{-1, 0, 21} {
		if _, err := ListTikTokVideos(limit); !errors.Is(err, errTikTokLimit) {
			t.Fatalf("ListTikTokVideos(%d) error = %v, want %v", limit, err, errTikTokLimit)
		}
	}
	if _, err := ListTikTokVideos(20); !errors.Is(err, errTikTokToken) {
		t.Fatalf("missing token error = %v, want %v", err, errTikTokToken)
	}
}

func TestListTikTokVideosErrors(t *testing.T) {
	cases := []struct {
		name   string
		status int
		body   string
		want   error
	}{
		{"expired token", http.StatusUnauthorized, `{"error":{"code":"access_token_invalid","message":"` + fixtureTikTokToken + `"}}`, errTikTokAuth},
		{"scope rejected", http.StatusUnauthorized, `{"error":{"code":"scope_not_authorized"}}`, errTikTokScope},
		{"additional scope required", http.StatusBadRequest, `{"error":{"code":"scope_permission_missed"}}`, errTikTokScope},
		{"quota without JSON", http.StatusTooManyRequests, fixtureTikTokToken, errTikTokQuota},
		{"error envelope", http.StatusOK, `{"error":{"code":"rate_limit_exceeded"}}`, errTikTokQuota},
		{"server failure", http.StatusBadGateway, fixtureTikTokToken, errTikTokUnavailable},
		{"oversized response", http.StatusOK, strings.Repeat("x", tikTokResponseMax+1), errTikTokResponse},
		{"bad JSON", http.StatusOK, fixtureTikTokToken, errTikTokResponse},
		{"missing data", http.StatusOK, `{"error":{"code":"ok"}}`, errTikTokResponse},
		{"missing video ID", http.StatusOK, `{"data":{"videos":[{}]},"error":{"code":"ok"}}`, errTikTokResponse},
		{"too many results", http.StatusOK, `{"data":{"videos":[{"id":"1"},{"id":"2"}]},"error":{"code":"ok"}}`, errTikTokResponse},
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
			client := server.Client()
			client.Timeout = 3 * time.Second
			got, err := listTikTokVideos(client, server.URL, fixtureTikTokToken, 1)
			if got != nil || !errors.Is(err, tc.want) || strings.Contains(err.Error(), fixtureTikTokToken) || requests.Load() != 1 {
				t.Fatalf("videos=%v, requests=%d, error=%v, want=%v", got, requests.Load(), err, tc.want)
			}
		})
	}
}

func TestListTikTokVideosEmptyPage(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, `{"data":{"videos":[],"has_more":false},"error":{"code":"ok"}}`)
	}))
	defer server.Close()
	client := server.Client()
	client.Timeout = 3 * time.Second
	videos, err := listTikTokVideos(client, server.URL, fixtureTikTokToken, 20)
	if err != nil || videos == nil || len(videos) != 0 {
		t.Fatalf("expected an empty candidate list, got %#v with error %v", videos, err)
	}
}

func TestListTikTokVideosDoesNotFollowRedirects(t *testing.T) {
	var redirected atomic.Bool
	target := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		redirected.Store(true)
	}))
	defer target.Close()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, target.URL, http.StatusFound)
	}))
	defer server.Close()
	client := server.Client()
	client.Timeout = 3 * time.Second
	if _, err := listTikTokVideos(client, server.URL, fixtureTikTokToken, 1); !errors.Is(err, errTikTokUnavailable) || redirected.Load() {
		t.Fatalf("redirect target reached = %v, error = %v", redirected.Load(), err)
	}
}

func TestListTikTokVideosTimeout(t *testing.T) {
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		w.(http.Flusher).Flush()
		<-release
	}))
	defer server.Close()
	defer close(release)
	client := server.Client()
	client.Timeout = 100 * time.Millisecond
	if _, err := listTikTokVideos(client, server.URL, fixtureTikTokToken, 1); !errors.Is(err, errTikTokTimeout) {
		t.Fatalf("timeout error = %v", err)
	}
}
