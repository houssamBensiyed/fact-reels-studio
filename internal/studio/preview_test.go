package studio

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"math"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestRenderPreviewWithMusicAndEffect(t *testing.T) {
	for _, binary := range []string{"ffmpeg", "ffprobe"} {
		if _, err := exec.LookPath(binary); err != nil {
			t.Skip(binary + " is unavailable")
		}
	}
	f := setup(t)
	req := request(t, f)
	ffmpeg := func(args ...string) {
		t.Helper()
		cmd := exec.Command("ffmpeg", append([]string{"-nostdin", "-hide_banner", "-loglevel", "error"}, args...)...)
		if output, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("fixture ffmpeg: %v: %s", err, output)
		}
	}
	makeTone := func(path, frequency string, length string) {
		ffmpeg("-f", "lavfi", "-i", "sine=frequency="+frequency+":sample_rate=48000", "-t", length, "-c:a", "pcm_s16le", path)
	}
	narration := filepath.Join(f.root, "test-voice.wav")
	makeTone(narration, "350", "4")
	if _, err := ImportVoice(f.root, narration, req.RequestID); err != nil {
		t.Fatal(err)
	}
	makeTone(filepath.Join(f.root, "test-music.wav"), "760", "4")
	makeTone(filepath.Join(f.root, "test-effect.wav"), "1260", "1")
	timeline := EditingTimeline{SchemaVersion: 1, DurationMS: 4000, FixtureOnly: true}
	assets := map[string]string{}
	for i, color := range []string{"red", "blue"} {
		name := color + ".mp4"
		path := filepath.Join(f.root, name)
		// The fixture source audio must not appear in the two video cuts.
		ffmpeg("-f", "lavfi", "-i", "color="+color+":size=160x90:rate=30:duration=2.2", "-f", "lavfi", "-i",
			"sine=frequency=200:sample_rate=48000", "-shortest", "-c:v", "libx264", "-c:a", "aac", path)
		data, err := readLimited(path, maxPreviewAsset)
		if err != nil {
			t.Fatal(err)
		}
		assets[color] = name
		timeline.Assets = append(timeline.Assets, TimelineAsset{ID: color, OriginalSourceID: color,
			SourceRef: "synthetic fixture", Author: "test", SHA256: digest(data), DurationMS: 2200, Kind: "fixture"})
		timeline.Cuts = append(timeline.Cuts, TimelineCut{AssetID: color, ShotID: color + "-shot",
			BeatIDs: []string{color}, VisualReason: "synthetic cut", SourceInMS: 0, SourceOutMS: 2000,
			OutputInMS: int64(i) * 2000, OutputOutMS: int64(i+1) * 2000, SourceAudio: "muted"})
	}
	writeJSON := func(name string, value any) {
		t.Helper()
		if err := atomicJSON(filepath.Join(f.root, name), value); err != nil {
			t.Fatal(err)
		}
	}
	writeJSON("timeline.json", timeline)
	put(t, filepath.Join(f.root, "captions.ass"), []byte(`[Script Info]
ScriptType: v4.00+
PlayResX: 540
PlayResY: 960
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans,38,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,5,30,30,30,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.10,0:00:01.90,Default,,0,0,0,,Synthetic fixture
`))
	plan := map[string]any{"schema_version": 1, "request_id": req.RequestID, "timeline": "timeline.json", "captions": "captions.ass",
		"assets": assets, "focus": []map[string]int{{"x": 100, "y": 500}, {"x": 900, "y": 500}}}
	cues := []previewAudioCue{
		{Path: "test-music.wav", LengthMS: 4000, GainDB: -16, FadeInMS: 100, FadeOutMS: 100},
		{Path: "test-effect.wav", StartMS: 2200, LengthMS: 250, GainDB: -19},
	}
	cfg := EditConfig{SchemaVersion: 2, TargetDurationSeconds: [2]int64{4, 4},
		Editing: EditingPolicy{MinClipMS: 2000, PreferredMinClipMS: 2000, PreferredClipMS: 2000, MaxClipMS: 4000}}
	out := filepath.Join(t.TempDir(), "preview.mp4")
	// Exercise real-preview preflights with synthetic metadata and no media
	// encode. Past provenance, the scene review must be the first blocker.
	timeline.FixtureOnly = false
	for i := range timeline.Assets {
		timeline.Assets[i].Kind = "real"
	}
	writeJSON("timeline.json", timeline)
	writeJSON("preview.json", plan)
	if _, err := RenderPreview(f.root, cfg, "preview.json", out, false); err == nil || !strings.Contains(err.Error(), "TikTok or YouTube source post") {
		t.Fatalf("missing source provenance gate: %v", err)
	}
	fixturePosts := []string{"https://www.tiktok.com/@syntheticfixture/video/1", "https://www.tiktok.com/@syntheticfixture/video/2"}
	for i := range timeline.Assets {
		timeline.Assets[i].SourceRef = fixturePosts[i]
	}
	writeJSON("timeline.json", timeline)
	for _, legacyManifestPath := range []string{"", "missing-legacy-rights.json"} {
		if legacyManifestPath != "" {
			plan["rights"] = legacyManifestPath
		}
		writeJSON("preview.json", plan)
		if _, err := RenderPreview(f.root, cfg, "preview.json", out, false); err == nil || !strings.Contains(err.Error(), "job-local scene review") {
			t.Fatalf("expected scene review preflight without a rights manifest: %v", err)
		}
	}
	timeline.FixtureOnly = true
	for i := range timeline.Assets {
		timeline.Assets[i].Kind = "fixture"
	}
	writeJSON("timeline.json", timeline)
	bad := cues[1]
	bad.StartMS = 3900
	plan["audio"] = []previewAudioCue{bad}
	writeJSON("preview.json", plan)
	if _, err := RenderPreview(f.root, cfg, "preview.json", out, false); err == nil || !strings.Contains(err.Error(), "audio cue") {
		t.Fatalf("invalid effect gate: %v", err)
	}
	plan["audio"] = cues
	writeJSON("preview.json", plan)
	r, err := RenderPreview(f.root, cfg, "preview.json", out, false)
	if err != nil || r.Cuts != 2 || r.Frames != 120 || r.Width != 540 || r.Height != 960 {
		t.Fatalf("result=%+v err=%v", r, err)
	}
	probe, err := exec.Command("ffprobe", "-v", "error", "-show_entries",
		"stream=codec_name,width,height,channels,nb_frames,duration", "-of", "json", out).Output()
	if err != nil {
		t.Fatal(err)
	}
	var metadata struct {
		Streams []struct {
			Codec    string `json:"codec_name"`
			Duration string `json:"duration"`
			Frames   string `json:"nb_frames"`
			Channels int    `json:"channels"`
			Width    int    `json:"width"`
			Height   int    `json:"height"`
		}
	}
	if err = json.Unmarshal(probe, &metadata); err != nil || len(metadata.Streams) != 2 {
		t.Fatalf("unexpected streams %s: %v", probe, err)
	}
	v, a := metadata.Streams[0], metadata.Streams[1]
	if v.Codec != "h264" || v.Width != 540 || v.Height != 960 || v.Frames != "120" ||
		v.Duration != "4.000000" || a.Codec != "aac" || a.Channels != 2 || a.Duration != v.Duration {
		t.Fatalf("bad render probe: %s", probe)
	}
	pcm, err := exec.Command("ffmpeg", "-v", "error", "-i", out, "-map", "0:a:0", "-ac", "1", "-f", "s16le", "-").Output()
	if err != nil || len(pcm) < 3*48000*2 {
		t.Fatalf("decode preview audio: %v", err)
	}
	// Compare short decoded windows. Expect music near the first line, the
	// effect only at its cue, and no audio from either video source.
	strength := func(startMS, frequency int) float64 {
		var x, y float64
		for i := 0; i < 4800; i++ {
			pos := 2 * (startMS*48 + i)
			sample := float64(int16(binary.LittleEndian.Uint16(pcm[pos:])))
			angle := 2 * math.Pi * float64(i*frequency) / 48000
			x += sample * math.Cos(angle)
			y += sample * math.Sin(angle)
		}
		return math.Hypot(x, y) / 4800
	}
	if strength(50, 760) < 50 || strength(2250, 1260) < 50 || strength(50, 1260) > 10 || strength(2300, 200) > 10 {
		t.Fatal("music onset, effect placement, or source mute did not survive encoding")
	}
	before, err := readLimited(out, 8<<20)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = RenderPreview(f.root, cfg, "preview.json", out, false); err == nil {
		t.Fatal("existing preview was accepted as an output")
	}
	after, err := readLimited(out, 8<<20)
	if err != nil || !bytes.Equal(before, after) {
		t.Fatal("old preview was overwritten")
	}
}
