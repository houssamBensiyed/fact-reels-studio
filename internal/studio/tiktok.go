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
	"strings"
	"time"
)

const (
	tikTokListEndpoint = "https://open.tiktokapis.com/v2/video/list/"
	tikTokListFields   = "id,title,video_description,share_url,duration,width,height,is_aigc"
	tikTokPageSize     = 20
	tikTokResponseMax  = 256 << 10
)

var (
	errTikTokLimit       = errors.New("TikTok video list limit must be between 1 and 20")
	errTikTokToken       = errors.New("set TIKTOK_ACCESS_TOKEN to a creator-authorized TikTok Display API token")
	errTikTokAuth        = errors.New("TikTok rejected the access token")
	errTikTokScope       = errors.New("TikTok access is blocked; verify that the creator granted the video.list scope")
	errTikTokQuota       = errors.New("TikTok Display API rate limit reached")
	errTikTokTimeout     = errors.New("TikTok Display API request timed out")
	errTikTokResponse    = errors.New("TikTok Display API returned an invalid video list")
	errTikTokUnavailable = errors.New("TikTok Display API video list request failed")
)

// TikTokVideo is candidate metadata from the creator's public posts. The API
// flag can be unknown and does not replace review of the actual footage.
type TikTokVideo struct {
	ID          string `json:"id"`
	Title       string `json:"title"`
	Description string `json:"video_description"`
	ShareURL    string `json:"share_url"`
	Duration    int    `json:"duration"` // Seconds, as reported by Display API.
	Width       int    `json:"width"`
	Height      int    `json:"height"`
	IsAIGC      *bool  `json:"is_aigc"`
}

type tikTokVideoListResponse struct {
	Data *struct {
		Videos []TikTokVideo `json:"videos"`
	} `json:"data"`
	Error struct {
		Code string `json:"code"`
	} `json:"error"`
}

// ListTikTokVideos reads one page of the consenting creator's public metadata.
func ListTikTokVideos(limit int) ([]TikTokVideo, error) {
	client := &http.Client{Timeout: 15 * time.Second}
	return listTikTokVideos(client, tikTokListEndpoint, os.Getenv("TIKTOK_ACCESS_TOKEN"), limit)
}

func listTikTokVideos(client *http.Client, endpoint, token string, limit int) ([]TikTokVideo, error) {
	if limit < 1 || limit > tikTokPageSize {
		return nil, errTikTokLimit
	}
	token = strings.TrimSpace(token)
	if token == "" {
		return nil, errTikTokToken
	}
	requestURL, err := url.Parse(endpoint)
	if err != nil {
		return nil, errTikTokUnavailable
	}
	query := requestURL.Query()
	query.Set("fields", tikTokListFields)
	requestURL.RawQuery = query.Encode()
	body, err := json.Marshal(struct {
		MaxCount int `json:"max_count"`
	}{MaxCount: limit})
	if err != nil {
		return nil, errTikTokUnavailable
	}
	request, err := http.NewRequest(http.MethodPost, requestURL.String(), bytes.NewReader(body))
	if err != nil {
		return nil, errTikTokUnavailable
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
		return nil, tikTokTransportError(err)
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		return nil, errTikTokUnavailable
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, tikTokResponseMax+1))
	if err != nil {
		return nil, tikTokTransportError(err)
	}
	if len(raw) > tikTokResponseMax {
		return nil, errTikTokResponse
	}
	var result tikTokVideoListResponse
	if err := json.Unmarshal(raw, &result); err != nil {
		if response.StatusCode != http.StatusOK {
			return nil, tikTokStatusError(response.StatusCode, "")
		}
		return nil, errTikTokResponse
	}
	if response.StatusCode != http.StatusOK || result.Error.Code != "ok" {
		return nil, tikTokStatusError(response.StatusCode, result.Error.Code)
	}
	if result.Data == nil || len(result.Data.Videos) > limit {
		return nil, errTikTokResponse
	}
	for _, video := range result.Data.Videos {
		if video.ID == "" {
			return nil, errTikTokResponse
		}
	}
	if result.Data.Videos == nil {
		return []TikTokVideo{}, nil
	}
	return result.Data.Videos, nil
}

func tikTokTransportError(err error) error {
	var networkErr net.Error
	if errors.As(err, &networkErr) && networkErr.Timeout() {
		return errTikTokTimeout
	}
	return errTikTokUnavailable
}

func tikTokStatusError(status int, code string) error {
	switch code {
	case "scope_not_authorized", "scope_permission_missed":
		return errTikTokScope
	case "access_token_invalid":
		return errTikTokAuth
	case "rate_limit_exceeded":
		return errTikTokQuota
	}
	switch status {
	case http.StatusUnauthorized:
		return errTikTokAuth
	case http.StatusForbidden:
		return errTikTokScope
	case http.StatusTooManyRequests:
		return errTikTokQuota
	case http.StatusRequestTimeout, http.StatusGatewayTimeout:
		return errTikTokTimeout
	case http.StatusOK:
		return errTikTokResponse
	default:
		return errTikTokUnavailable
	}
}
