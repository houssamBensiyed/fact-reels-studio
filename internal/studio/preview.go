package studio

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const previewFPS = 30
const maxPreviewAsset = 512 << 20

type previewPlan struct {
	SchemaVersion int               `json:"schema_version"`
	RequestID     string            `json:"request_id"`
	Timeline      string            `json:"timeline"`
	SceneMatches  string            `json:"scene_matches,omitempty"`
	Captions      string            `json:"captions"`
	Assets        map[string]string `json:"assets"`
	Audio         []previewAudioCue `json:"audio,omitempty"`
	Focus         []struct {
		X *int `json:"x"`
		Y *int `json:"y"`
	} `json:"focus"`
}

type PreviewResult struct {
	Output     string `json:"output"`
	Width      int    `json:"width"`
	Height     int    `json:"height"`
	Frames     int    `json:"frames"`
	FPS        int    `json:"fps"`
	DurationMS int64  `json:"duration_ms"`
	Cuts       int    `json:"cuts"`
	Scope      string `json:"scope"`
}

// previewInput accepts regular job-local inputs with no symlink components.
func previewInput(root, relative string, limit int64) (string, error) {
	if relative == "." || !filepath.IsLocal(relative) || filepath.Clean(relative) != relative {
		return "", fmt.Errorf("invalid job-local preview path %q", relative)
	}
	path := root
	for _, name := range strings.Split(relative, string(filepath.Separator)) {
		var err error
		path, err = safeChild(path, name)
		if err != nil {
			return "", err
		}
	}
	info, err := os.Stat(path)
	if err != nil {
		return "", err
	}
	if !info.Mode().IsRegular() || info.Size() == 0 || info.Size() > limit {
		return "", fmt.Errorf("preview input %q must be a nonempty regular file within the size limit", relative)
	}
	return path, nil
}

func verifyPreviewAsset(path, expected string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	h := sha256.New()
	n, err := io.Copy(h, io.LimitReader(f, maxPreviewAsset+1))
	if err != nil {
		return err
	}
	if n > maxPreviewAsset || hex.EncodeToString(h.Sum(nil)) != expected {
		return errors.New("source bytes differ from the validated timeline")
	}
	return nil
}

func previewFrame(ms int64) int {
	return int((ms*previewFPS + 500) / 1000)
}

// RenderPreview assembles reviewed local excerpts and supplied ASS into a draft.
// It uses the active request's verified WAV bytes and the Go timeline validator.
func RenderPreview(root string, config EditConfig, planName, output string, fullSize bool) (PreviewResult, error) {
	var result PreviewResult
	planPath, err := previewInput(root, planName, 2<<20)
	if err != nil {
		return result, err
	}
	var plan previewPlan
	if err = readJSON(planPath, &plan); err != nil {
		return result, err
	}
	if plan.SchemaVersion != 1 || !requestIDPattern.MatchString(plan.RequestID) {
		return result, errors.New("preview plan requires schema version 1 and an active request ID")
	}
	state, err := LoadState(root)
	if err != nil {
		return result, err
	}
	request, _, err := loadVoiceRequest(root, state, plan.RequestID)
	if err != nil {
		return result, err
	}
	if state.Voice == nil {
		return result, errors.New("import approved narration before rendering a preview")
	}
	voicePath, err := previewInput(root, state.Voice.Path, maxWAV)
	if err != nil {
		return result, err
	}
	wav, err := readLimited(voicePath, maxWAV)
	if err != nil {
		return result, err
	}
	if digest(wav) != state.Voice.SHA256 {
		return result, errors.New("narration differs from the imported WAV")
	}
	voice, err := InspectWAV(wav)
	if err != nil {
		return result, err
	}
	timelinePath, err := previewInput(root, plan.Timeline, 2<<20)
	if err != nil {
		return result, err
	}
	timeline, err := LoadEditingTimeline(timelinePath)
	if err != nil {
		return result, err
	}
	report := ValidateEditingTimeline(config, timeline)
	if !report.Valid {
		return result, fmt.Errorf("preview timeline: %s", strings.Join(report.Errors, "; "))
	}
	if err := verifySocialPreviewProvenance(timeline); err != nil {
		return result, err
	}
	if err := verifyPreviewSceneMatches(root, plan.SceneMatches, request.RequestID, state.Voice.SHA256, request.Script, timeline); err != nil {
		return result, err
	}
	if int64(voice.DurationMS) != timeline.DurationMS || len(plan.Focus) != len(timeline.Cuts) {
		return result, errors.New("preview requires the measured WAV duration and one focal position per timeline cut")
	}
	capsPath, err := previewInput(root, plan.Captions, 512<<10)
	if err != nil {
		return result, err
	}
	captions, err := readLimited(capsPath, 512<<10)
	if err != nil {
		return result, err
	}
	audioInputs, mixFilter, err := previewAudioMix(root, plan.Audio, previewFrame(timeline.DurationMS)*1600)
	if err != nil {
		return result, err
	}

	assetPaths := make(map[string]string, len(timeline.Assets))
	for _, asset := range timeline.Assets {
		path, err := previewInput(root, plan.Assets[asset.ID], maxPreviewAsset)
		if err != nil {
			return result, fmt.Errorf("asset %s: %w", asset.ID, err)
		}
		if err = verifyPreviewAsset(path, asset.SHA256); err != nil {
			return result, fmt.Errorf("asset %s: %w", asset.ID, err)
		}
		assetPaths[asset.ID] = path
	}
	width, height := 540, 960
	if fullSize {
		width, height = 1080, 1920
	}
	filters := make([]string, len(timeline.Cuts))
	for i, cut := range timeline.Cuts {
		focus := plan.Focus[i]
		if focus.X == nil || focus.Y == nil || cut.SourceAudio != "muted" {
			return result, fmt.Errorf("cut %d requires explicit x/y focus and muted source audio", i+1)
		}
		filter, err := VerticalCropFilter(width, height, *focus.X, *focus.Y)
		if err != nil {
			return result, fmt.Errorf("cut %d: %w", i+1, err)
		}
		filters[i] = "fps=30:start_time=0," + filter
	}
	if !strings.EqualFold(filepath.Ext(output), ".mp4") {
		return result, errors.New("preview output must be a new MP4 file")
	}
	output, err = filepath.Abs(output)
	if err != nil {
		return result, err
	}
	if _, err = os.Lstat(output); !errors.Is(err, os.ErrNotExist) {
		return result, errors.New("preview output is already present or inaccessible")
	}
	work, err := os.MkdirTemp(filepath.Dir(output), ".reel-preview-")
	if err != nil {
		return result, err
	}
	defer os.RemoveAll(work)
	if err = os.WriteFile(filepath.Join(work, "captions.ass"), captions, 0600); err != nil {
		return result, err
	}
	if err = os.WriteFile(filepath.Join(work, "voice.wav"), wav, 0600); err != nil {
		return result, err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	if err = encodePreview(ctx, work, timeline, assetPaths, filters, audioInputs, mixFilter, width, height); err != nil {
		return result, err
	}
	if err = os.Link(filepath.Join(work, "preview.mp4"), output); err != nil {
		return result, err
	}
	return PreviewResult{output, width, height, previewFrame(timeline.DurationMS), previewFPS, timeline.DurationMS,
		len(timeline.Cuts), "Local preview from supplied media and captions. Publication QA is separate."}, nil
}

func encodePreview(ctx context.Context, work string, timeline EditingTimeline, paths map[string]string, filters, audioInputs []string, mixFilter string, width, height int) error {
	ffmpeg := func(args ...string) *exec.Cmd {
		cmd := exec.CommandContext(ctx, "ffmpeg", append([]string{"-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-filter_threads", "1"}, args...)...)
		cmd.Dir = work
		return cmd
	}
	countFrames := func(path string, want int) error {
		cmd := exec.CommandContext(ctx, "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames", "-of", "csv=p=0", path)
		cmd.Dir = work
		b, err := cmd.Output()
		if err != nil {
			return err
		}
		if strings.TrimSpace(string(b)) != strconv.Itoa(want) {
			return fmt.Errorf("%s has %s frames, expected %d", path, strings.TrimSpace(string(b)), want)
		}
		return nil
	}
	var list strings.Builder
	for i, cut := range timeline.Cuts {
		frames := previewFrame(cut.OutputOutMS) - previewFrame(cut.OutputInMS)
		if frames < 1 {
			return fmt.Errorf("cut %d has no frames on the 30 fps timeline", i+1)
		}
		name := fmt.Sprintf("cut-%04d.mp4", i)
		cmd := ffmpeg("-threads", "1", "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,ogg,mpeg,mpegts",
			"-ss", fmt.Sprintf("%d.%03d", cut.SourceInMS/1000, cut.SourceInMS%1000), "-i", paths[cut.AssetID],
			"-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters[i], "-frames:v", strconv.Itoa(frames),
			"-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-crf", "16",
			"-pix_fmt", "yuv420p", "-video_track_timescale", "30000", name)
		if err := runPreviewCommand(cmd); err != nil {
			return fmt.Errorf("cut %d: %w", i+1, err)
		}
		if err := countFrames(name, frames); err != nil {
			return err
		}
		fmt.Fprintf(&list, "file '%s'\n", name)
	}
	if err := os.WriteFile(filepath.Join(work, "cuts.txt"), []byte(list.String()), 0600); err != nil {
		return err
	}
	total := previewFrame(timeline.DurationMS)
	// A raw frame pipe supplies fresh CFR timestamps across all the source cuts
	// while keeping temporary disk usage to encoded media.
	decode := ffmpeg("-threads", "1", "-f", "concat", "-safe", "1", "-i", "cuts.txt",
		"-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1")
	pipe, err := decode.StdoutPipe()
	if err != nil {
		return err
	}
	if err := decode.Start(); err != nil {
		pipe.Close()
		return err
	}
	args := []string{"-f", "rawvideo", "-video_size", fmt.Sprintf("%dx%d", width, height), "-pixel_format", "yuv420p",
		"-framerate", "30", "-i", "pipe:0", "-i", "voice.wav"}
	args = append(args, audioInputs...)
	output := ffmpeg(append(args, "-map", "0:v:0", "-map", "[mix]", "-filter_complex_threads", "1", "-filter_complex", mixFilter,
		"-vf", "ass=captions.ass",
		"-c:v", "libx264", "-threads", "2", "-preset", "superfast", "-crf", "21",
		"-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "preview.mp4")...)
	output.Stdin = pipe
	err = runPreviewCommand(output)
	pipe.Close()
	decodeErr := decode.Wait()
	if err != nil {
		return err
	}
	if decodeErr != nil {
		return fmt.Errorf("read preview cuts: %w", decodeErr)
	}
	return countFrames("preview.mp4", total)
}

func runPreviewCommand(cmd *exec.Cmd) error {
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("%s: %w: %.1200s", filepath.Base(cmd.Path), err, stderr.String())
	}
	return nil
}
