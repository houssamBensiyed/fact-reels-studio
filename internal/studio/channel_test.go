package studio

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func testChannel() Channel {
	return Channel{ID: "facts-ar", Locale: "ar", Direction: "rtl", NarrationStyle: "Arabic narration", VoiceStyle: "Clear Arabic", CaptionFont: "Noto Sans Arabic", CaptionMaxWords: 5, MetadataStyle: "Arabic title"}
}

func TestBuiltinChannels(t *testing.T) {
	expected := map[string]string{"de": "de-DE", "en": "en-US", "fr": "fr-FR", "es": "es-419", "ar": "ar"}
	for lang, locale := range expected {
		t.Run(lang, func(t *testing.T) {
			c, e := LoadChannel("../../config/channels", lang, "")
			if e != nil || c.Locale != locale {
				t.Fatalf("%+v %v", c, e)
			}
			if (lang == "ar") != (c.Direction == "rtl") {
				t.Fatal("incorrect writing direction")
			}
		})
	}
}

func TestRejectMissingLanguageAndMismatch(t *testing.T) {
	for _, v := range [][2]string{{"", "facts-de"}, {"fr", "facts-de"}, {"de-AT", "facts-de"}, {"../de", ""}, {"de", "../facts-de"}, {"ja", ""}} {
		if _, e := LoadChannel("../../config/channels", v[0], v[1]); e == nil {
			t.Fatalf("accepted %v", v)
		}
	}
}

func TestCustomChannelAndSnapshot(t *testing.T) {
	base := t.TempDir()
	c := testChannel()
	c.ID = "facts-pt-br"
	c.Locale = "pt-BR"
	c.Direction = "ltr"
	c.VoiceStyle = "Natural Brazilian Portuguese"
	file := filepath.Join(base, c.ID+".json")
	if e := atomicJSON(file, c); e != nil {
		t.Fatal(e)
	}
	loaded, e := LoadChannel(base, "pt-BR", c.ID)
	if e != nil {
		t.Fatal(e)
	}
	workspace := filepath.Join(base, "work")
	if _, e = NewJob(workspace, "test", loaded); e != nil {
		t.Fatal(e)
	}
	c.VoiceStyle = "changed"
	if e = atomicJSON(file, c); e != nil {
		t.Fatal(e)
	}
	root, e := JobDir(workspace, "test")
	if e != nil {
		t.Fatal(e)
	}
	state, e := LoadState(root)
	if e != nil || state.Channel.VoiceStyle != loaded.VoiceStyle {
		t.Fatalf("snapshot lost: %+v %v", state, e)
	}
	script := filepath.Join(base, "script.txt")
	if e = os.WriteFile(script, []byte("Uma curiosidade."), 0600); e != nil {
		t.Fatal(e)
	}
	req, e := RequestVoice(root, script, "")
	if e != nil || req.Locale != "pt-BR" || !strings.Contains(req.Style, loaded.VoiceStyle) {
		t.Fatalf("%+v %v", req, e)
	}
}

func TestLanguageBoundFingerprint(t *testing.T) {
	a := testChannel()
	b := a
	b.ID = "facts-fr"
	b.Locale = "fr-FR"
	if fingerprint(a, "same", "same") == fingerprint(b, "same", "same") {
		t.Fatal("language omitted from fingerprint")
	}
}
