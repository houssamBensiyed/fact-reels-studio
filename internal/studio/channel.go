package studio

import (
	"fmt"
	"regexp"
	"strings"
	"unicode/utf8"
)

// Channel is snapshotted at job creation. A locale is a practical BCP-47
// subset: language, optional script, optional region, optional variants.
// More languages need configuration, not a new pipeline or compiled code.
type Channel struct {
	ID              string `json:"id"`
	Locale          string `json:"locale"`
	Direction       string `json:"direction"`
	NarrationStyle  string `json:"narration_style"`
	VoiceStyle      string `json:"voice_style"`
	CaptionFont     string `json:"caption_font"`
	CaptionMaxWords int    `json:"caption_max_words"`
	MetadataStyle   string `json:"metadata_style"`
}

var localePattern = regexp.MustCompile(`(?i)^[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|[0-9]{3}))?(-([a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*$`)

func primaryLanguage(locale string) string {
	return strings.ToLower(strings.SplitN(locale, "-", 2)[0])
}

func (c Channel) Validate() error {
	if !jobIDPattern.MatchString(c.ID) || !localePattern.MatchString(c.Locale) {
		return fmt.Errorf("invalid channel ID or locale: %q / %q", c.ID, c.Locale)
	}
	if c.Direction != "ltr" && c.Direction != "rtl" {
		return fmt.Errorf("channel direction must be ltr or rtl")
	}
	if c.CaptionMaxWords < 1 || c.CaptionMaxWords > 12 {
		return fmt.Errorf("caption_max_words must be 1-12")
	}
	for _, value := range []string{c.NarrationStyle, c.VoiceStyle, c.CaptionFont, c.MetadataStyle} {
		if !utf8.ValidString(value) || strings.TrimSpace(value) == "" || len(value) > 4096 {
			return fmt.Errorf("missing or invalid channel style/font field")
		}
	}
	return nil
}

// LoadChannel requires an explicit language. Bare language codes may resolve
// a configured default region; explicit regions must match exactly.
func LoadChannel(dir, language, channelID string) (Channel, error) {
	var c Channel
	if !localePattern.MatchString(language) {
		return c, fmt.Errorf("explicit language required (e.g. de, en, fr-FR, es, ar)")
	}
	if channelID == "" {
		channelID = "facts-" + primaryLanguage(language)
	}
	if !jobIDPattern.MatchString(channelID) {
		return c, fmt.Errorf("invalid channel ID")
	}
	path, err := safeChild(dir, channelID+".json")
	if err != nil {
		return c, err
	}
	if err = readJSON(path, &c); err != nil {
		return c, fmt.Errorf("load channel %s (add a profile for new locales): %w", channelID, err)
	}
	if err = c.Validate(); err != nil {
		return c, err
	}
	if c.ID != channelID {
		return c, fmt.Errorf("channel ID does not match filename")
	}
	if strings.Contains(language, "-") {
		if !strings.EqualFold(language, c.Locale) {
			return c, fmt.Errorf("requested locale %s does not match channel locale %s", language, c.Locale)
		}
	} else if primaryLanguage(language) != primaryLanguage(c.Locale) {
		return c, fmt.Errorf("requested language %s does not match channel locale %s", language, c.Locale)
	}
	return c, nil
}

// ChannelPath is the default profile location for the CLI.
const ChannelPath = "config/channels"

// RequestStyle retains the chosen locale even when the user supplies a custom style.
func (c Channel) RequestStyle(style string) string {
	return "Narration language/locale: " + c.Locale + ". Read only the supplied script, without translating it.\n" + style
}
