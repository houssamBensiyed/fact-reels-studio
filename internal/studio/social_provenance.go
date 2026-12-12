package studio

import (
	"errors"
	"fmt"
	"net/url"
	"regexp"
	"strings"
)

var tiktokPostPath = regexp.MustCompile(`^/@[A-Za-z0-9._]+/video/[0-9]+$`)
var youtubePostID = regexp.MustCompile(`^[A-Za-z0-9_-]{11}$`)

func tiktokPost(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.User != nil ||
		(u.Host != "www.tiktok.com" && u.Host != "tiktok.com") || !tiktokPostPath.MatchString(u.EscapedPath()) {
		return "", errors.New("expected a canonical TikTok creator video URL")
	}
	return "https://www.tiktok.com" + u.Path, nil
}

func socialPost(raw string) (string, error) {
	if post, err := tiktokPost(raw); err == nil {
		return post, nil
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.User != nil {
		return "", errors.New("expected a TikTok or YouTube video URL")
	}
	var id string
	switch u.Host {
	case "youtube.com", "www.youtube.com", "m.youtube.com":
		if u.EscapedPath() == "/watch" && len(u.Query()["v"]) == 1 {
			id = u.Query().Get("v")
		} else if path, ok := strings.CutPrefix(u.EscapedPath(), "/shorts/"); ok {
			id = path
		}
	case "youtu.be":
		id = strings.TrimPrefix(u.EscapedPath(), "/")
	}
	if !youtubePostID.MatchString(id) {
		return "", errors.New("expected a TikTok or YouTube video URL")
	}
	return "https://www.youtube.com/watch?v=" + id, nil
}

// verifySocialPreviewProvenance checks original post identity after structural
// timeline validation. The caller separately compares the local file hashes.
func verifySocialPreviewProvenance(timeline EditingTimeline) error {
	if timeline.FixtureOnly {
		return nil
	}
	originalByPost := make(map[string]string, len(timeline.Assets))
	for _, asset := range timeline.Assets {
		post, err := socialPost(asset.SourceRef)
		if err != nil {
			return fmt.Errorf("asset %q requires a TikTok or YouTube source post: %w", asset.ID, err)
		}
		if previous, exists := originalByPost[post]; exists && previous != asset.OriginalSourceID {
			return fmt.Errorf("asset %q must share the original recording ID used for this post", asset.ID)
		}
		originalByPost[post] = asset.OriginalSourceID
	}
	return nil
}
