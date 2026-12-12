package studio

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	apifyTaskBaseURL = "https://api.apify.com/v2/actor-tasks/"
	apifyResultMax   = 10
	apifyResponseMax = 256 << 10
)

var (
	apifyTaskIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]+(~[A-Za-z0-9_-]+)?$`)

	errApifyQuery       = errors.New("Apify discovery requires a nonempty UTF-8 query of at most 512 bytes")
	errApifyPlatform    = errors.New("Apify discovery platform must be tiktok or youtube")
	errApifyLimit       = errors.New("Apify discovery limit must be between 1 and 10")
	errApifyConfig      = errors.New("set APIFY_TOKEN and APIFY_DISCOVERY_TASK_ID for an authorized discovery task")
	errApifyTaskID      = errors.New("APIFY_DISCOVERY_TASK_ID must be a task ID or owner~task-name")
	errApifyAuth        = errors.New("Apify rejected the API token")
	errApifyTaskAccess  = errors.New("Apify task is unavailable; verify the task ID and permissions")
	errApifyQuota       = errors.New("Apify task reached a plan, spending, or rate limit")
	errApifyTimeout     = errors.New("Apify discovery timed out; check the existing task run before invoking again")
	errApifyResponse    = errors.New("Apify task did not return bounded discovery rows with valid post URLs")
	errApifyUnavailable = errors.New("Apify discovery task request failed")
)

// ApifyCandidate holds candidate metadata from an operator-configured task.
type ApifyCandidate struct {
	PostURL     string `json:"post_url"`
	Title       string `json:"title"`
	Description string `json:"description"`
}

// DiscoverApifyFootage runs one opted-in task with a normalized discovery contract.
func DiscoverApifyFootage(query, platform string, limit int) ([]ApifyCandidate, error) {
	client := &http.Client{Timeout: 55 * time.Second}
	return discoverApifyFootage(client, apifyTaskBaseURL, os.Getenv("APIFY_DISCOVERY_TASK_ID"), os.Getenv("APIFY_TOKEN"), query, platform, limit)
}

func discoverApifyFootage(client *http.Client, baseURL, taskID, token, query, platform string, limit int) ([]ApifyCandidate, error) {
	query = strings.TrimSpace(query)
	if query == "" || len(query) > 512 || !utf8.ValidString(query) {
		return nil, errApifyQuery
	}
	if platform != "tiktok" && platform != "youtube" {
		return nil, errApifyPlatform
	}
	if limit < 1 || limit > apifyResultMax {
		return nil, errApifyLimit
	}
	taskID, token = strings.TrimSpace(taskID), strings.TrimSpace(token)
	if taskID == "" || token == "" {
		return nil, errApifyConfig
	}
	if len(taskID) > 128 || !apifyTaskIDPattern.MatchString(taskID) {
		return nil, errApifyTaskID
	}
	params := url.Values{
		"format":            {"json"},
		"fields":            {"post_url,title,description"},
		"limit":             {strconv.Itoa(limit)},
		"maxItems":          {strconv.Itoa(limit)},
		"maxTotalChargeUsd": {"0.10"},
		"timeout":           {"45"},
		"restartOnError":    {"false"},
	}
	body, err := json.Marshal(struct {
		Query    string `json:"query"`
		Platform string `json:"platform"`
		Limit    int    `json:"limit"`
	}{Query: query, Platform: platform, Limit: limit})
	if err != nil {
		return nil, errApifyUnavailable
	}
	endpoint := baseURL + taskID + "/run-sync-get-dataset-items?" + params.Encode()
	request, err := http.NewRequest(http.MethodPost, endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, errApifyUnavailable
	}
	request.Header.Set("Authorization", "Bearer "+token)
	request.Header.Set("Content-Type", "application/json")
	request.GetBody = nil
	noRedirect := *client
	noRedirect.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}
	response, err := noRedirect.Do(request)
	if err != nil {
		return nil, apifyTransportError(err)
	}
	defer response.Body.Close()
	switch response.StatusCode {
	case http.StatusCreated, http.StatusOK:
		return readApifyCandidates(response.Body, platform, limit)
	case http.StatusUnauthorized:
		return nil, errApifyAuth
	case http.StatusForbidden, http.StatusNotFound:
		return nil, errApifyTaskAccess
	case http.StatusPaymentRequired, http.StatusTooManyRequests:
		return nil, errApifyQuota
	case http.StatusRequestTimeout, http.StatusGatewayTimeout:
		return nil, errApifyTimeout
	default:
		return nil, errApifyUnavailable
	}
}

func apifyTransportError(err error) error {
	var networkErr net.Error
	if errors.As(err, &networkErr) && networkErr.Timeout() {
		return errApifyTimeout
	}
	return errApifyUnavailable
}

func readApifyCandidates(body io.Reader, platform string, limit int) ([]ApifyCandidate, error) {
	raw, err := io.ReadAll(io.LimitReader(body, apifyResponseMax+1))
	if err != nil {
		return nil, apifyTransportError(err)
	}
	var rows []ApifyCandidate
	if len(raw) > apifyResponseMax || !utf8.Valid(raw) || json.Unmarshal(raw, &rows) != nil || rows == nil || len(rows) > limit {
		return nil, errApifyResponse
	}
	seen := make(map[string]bool)
	candidates := make([]ApifyCandidate, 0, len(rows))
	for _, row := range rows {
		post, id := canonicalApifyPost(strings.TrimSpace(row.PostURL), platform)
		if post == "" || len(row.Title) > 1024 || len(row.Description) > 8192 || seen[id] {
			continue
		}
		row.PostURL = post
		seen[id] = true
		candidates = append(candidates, row)
	}
	if len(rows) > 0 && len(candidates) == 0 {
		return nil, errApifyResponse
	}
	return candidates, nil
}

func canonicalApifyPost(raw, platform string) (string, string) {
	if len(raw) > 2048 {
		return "", ""
	}
	post, err := socialPost(raw)
	if err != nil {
		return "", ""
	}
	if id, ok := strings.CutPrefix(post, "https://www.youtube.com/watch?v="); ok && platform == "youtube" {
		return post, id
	}
	if strings.HasPrefix(post, "https://www.tiktok.com/") && platform == "tiktok" {
		return post, post[strings.LastIndexByte(post, '/')+1:]
	}
	return "", ""
}
