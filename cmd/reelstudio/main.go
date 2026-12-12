package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"runtime"
	"strings"

	"fact-reels-studio/internal/studio"
)

func run(args []string, out io.Writer) error {
	global := flag.NewFlagSet("reelstudio", flag.ContinueOnError)
	global.SetOutput(io.Discard)
	channels := global.String("channels", studio.ChannelPath, "channel profile directory")
	config := global.String("config", "config/production.example.json", "production editing config")
	workspace := global.String("workspace", "workspace", "workspace directory")
	if err := global.Parse(args); err != nil {
		return err
	}
	args = global.Args()
	if len(args) == 0 {
		return errors.New("usage: reelstudio [--workspace DIR] doctor | apify-discover --platform PLATFORM --query PHRASE | tiktok-list [--limit N] [--match PHRASE] | new ID --language CODE [--channel ID] | batch-new ID --language CODE --count N [--channel ID] [--topic TEXT] | batch-job ID --index N | batch-status ID | status ID | request-voice ID --script FILE [--style FILE] | import-voice ID AUDIO [--request-id ID] | generate-voice ID --provider gemini-api --request-id ID [--confirm-free-tier | --allow-paid] | plan-cuts --duration-ms N | validate-timeline FILE | inspect-footage ID --input FILE --shot ID --start-ms N --end-ms N | render-preview ID --plan FILE --output FILE [--full-size]")
	}
	var result any
	var err error
	cmd := args[0]
	if cmd == "apify-discover" {
		f := flag.NewFlagSet(cmd, flag.ContinueOnError)
		f.SetOutput(io.Discard)
		query := f.String("query", "", "describe the visible action to find")
		platform := f.String("platform", "", "tiktok or youtube")
		limit := f.Int("limit", 10, "maximum candidates")
		if e := f.Parse(args[1:]); e != nil || f.NArg() != 0 || strings.TrimSpace(*query) == "" || *platform == "" {
			return errors.New("usage: apify-discover --platform tiktok|youtube --query PHRASE [--limit N]")
		}
		result, err = studio.DiscoverApifyFootage(*query, *platform, *limit)
	} else if cmd == "tiktok-list" {
		f := flag.NewFlagSet(cmd, flag.ContinueOnError)
		f.SetOutput(io.Discard)
		limit := f.Int("limit", 10, "number of recent videos from the authorized creator, 1–20")
		match := f.String("match", "", "case-insensitive phrase in the returned titles or descriptions")
		if e := f.Parse(args[1:]); e != nil || f.NArg() != 0 {
			return errors.New("usage: tiktok-list [--limit N] [--match PHRASE]")
		}
		videos, e := studio.ListTikTokVideos(*limit)
		if e != nil {
			return e
		}
		result = matchTikTokVideos(videos, *match)
	} else if cmd == "doctor" {
		if len(args) != 1 {
			return errors.New("doctor takes no arguments")
		}
		tools := map[string]string{}
		for _, name := range []string{"ffmpeg", "ffprobe", "fc-match", "git", "codex", "go"} {
			tools[name], _ = exec.LookPath(name)
		}
		result = map[string]any{"go": runtime.Version(), "os": runtime.GOOS, "arch": runtime.GOARCH, "tools": tools, "note": "Presence is not proof of codec, font, browser, or Codex capability. Codex normally runs on host."}
	} else if cmd == "plan-cuts" || cmd == "validate-timeline" {
		c, e := studio.LoadEditConfig(*config)
		if e != nil {
			return e
		}
		if cmd == "plan-cuts" {
			f := flag.NewFlagSet(cmd, flag.ContinueOnError)
			f.SetOutput(io.Discard)
			duration := f.Int64("duration-ms", 0, "actual narration duration in milliseconds")
			if e = f.Parse(args[1:]); e != nil {
				return e
			}
			if *duration <= 0 || f.NArg() != 0 {
				return errors.New("plan-cuts requires --duration-ms N")
			}
			windows, e := studio.PlanCutWindows(c, *duration)
			if e != nil {
				return e
			}
			result = map[string]any{"duration_ms": *duration, "cut_count": len(windows), "windows": windows, "scope": "Initial timing grid only; adapt to aligned narration and observed footage."}
		} else {
			if len(args) != 2 {
				return errors.New("validate-timeline requires one timeline JSON file")
			}
			t, e := studio.LoadEditingTimeline(args[1])
			if e != nil {
				return e
			}
			report := studio.ValidateEditingTimeline(c, t)
			if !report.Valid {
				enc := json.NewEncoder(out)
				enc.SetIndent("", "  ")
				if e = enc.Encode(report); e != nil {
					return e
				}
				return errors.New("timeline failed editing validation")
			}
			result = report
		}
	} else {
		if len(args) < 2 {
			return errors.New("job ID required")
		}
		id := args[1]
		rest := args[2:]
		switch cmd {
		case "batch-new":
			f := flag.NewFlagSet(cmd, flag.ContinueOnError)
			f.SetOutput(io.Discard)
			language := f.String("language", "", "required batch language")
			channelID := f.String("channel", "", "optional channel ID")
			count := f.Int("count", 0, "target number of reels")
			topic := f.String("topic", "", "optional topic/category")
			if e := f.Parse(rest); e != nil {
				return e
			}
			if f.NArg() != 0 {
				return errors.New("unexpected batch-new arguments")
			}
			profile, e := studio.LoadChannel(*channels, *language, *channelID)
			if e != nil {
				return e
			}
			result, err = studio.NewBatch(*workspace, id, *count, profile, *topic)
		case "batch-job":
			f := flag.NewFlagSet(cmd, flag.ContinueOnError)
			f.SetOutput(io.Discard)
			index := f.Int("index", 0, "one-based batch slot")
			if e := f.Parse(rest); e != nil {
				return e
			}
			if f.NArg() != 0 {
				return errors.New("unexpected batch-job arguments")
			}
			result, err = studio.EnsureBatchJob(*workspace, id, *index)
		case "batch-status":
			if len(rest) != 0 {
				return errors.New("batch-status takes only batch ID")
			}
			result, err = studio.GetBatchProgress(*workspace, id)
		case "new":
			f := flag.NewFlagSet(cmd, flag.ContinueOnError)
			f.SetOutput(io.Discard)
			language := f.String("language", "", "required narration language/locale")
			channelID := f.String("channel", "", "optional channel ID")
			if e := f.Parse(rest); e != nil {
				return e
			}
			if f.NArg() != 0 {
				return errors.New("unexpected new arguments")
			}
			profile, e := studio.LoadChannel(*channels, *language, *channelID)
			if e != nil {
				return e
			}
			result, err = studio.NewJob(*workspace, id, profile)
		case "status", "request-voice", "import-voice", "generate-voice", "render-preview", "inspect-footage":
			root, e := studio.JobDir(*workspace, id)
			if e != nil {
				return e
			}
			switch cmd {
			case "inspect-footage":
				f := flag.NewFlagSet(cmd, flag.ContinueOnError)
				f.SetOutput(io.Discard)
				input := f.String("input", "", "video path relative to the job")
				shot := f.String("shot", "", "unique visual review ID")
				start := f.Int64("start-ms", 0, "first source millisecond")
				end := f.Int64("end-ms", 0, "exclusive source end millisecond")
				if e := f.Parse(rest); e != nil || f.NArg() != 0 || *input == "" || *shot == "" || *end <= *start {
					return errors.New("inspect-footage requires --input FILE --shot ID --start-ms N --end-ms N")
				}
				result, err = studio.InspectFootage(root, *input, *shot, *start, *end)
			case "render-preview":
				f := flag.NewFlagSet(cmd, flag.ContinueOnError)
				f.SetOutput(io.Discard)
				plan := f.String("plan", "", "preview plan relative to job directory")
				output := f.String("output", "", "new preview MP4 path")
				fullSize := f.Bool("full-size", false, "render 1080x1920 instead of 540x960")
				if e := f.Parse(rest); e != nil || *plan == "" || *output == "" || f.NArg() != 0 {
					return errors.New("render-preview requires --plan FILE and --output FILE")
				}
				edit, e := studio.LoadEditConfig(*config)
				if e != nil {
					return e
				}
				result, err = studio.RenderPreview(root, edit, *plan, *output, *fullSize)
			case "status":
				if len(rest) != 0 {
					return errors.New("status takes only job ID")
				}
				result, err = studio.LoadState(root)
			case "request-voice":
				f := flag.NewFlagSet(cmd, flag.ContinueOnError)
				f.SetOutput(io.Discard)
				script := f.String("script", "", "script file")
				style := f.String("style", "", "style file")
				if e = f.Parse(rest); e != nil {
					return e
				}
				if *script == "" || f.NArg() != 0 {
					return errors.New("request-voice requires --script FILE (optional --style FILE)")
				}
				result, err = studio.RequestVoice(root, *script, *style)
			case "import-voice":
				if len(rest) == 0 {
					return errors.New("import-voice requires audio path")
				}
				audio := rest[0]
				f := flag.NewFlagSet(cmd, flag.ContinueOnError)
				f.SetOutput(io.Discard)
				req := f.String("request-id", "", "expected active request ID")
				if e = f.Parse(rest[1:]); e != nil {
					return e
				}
				if f.NArg() != 0 {
					return errors.New("unexpected import-voice arguments")
				}
				result, err = studio.ImportVoice(root, audio, *req)
			case "generate-voice":
				f := flag.NewFlagSet(cmd, flag.ContinueOnError)
				f.SetOutput(io.Discard)
				provider := f.String("provider", "", "explicit provider opt-in: gemini-api")
				var options studio.GeminiVoiceOptions
				f.StringVar(&options.RequestID, "request-id", "", "active voice request ID")
				f.StringVar(&options.Model, "model", studio.DefaultGeminiTTSModel, "Gemini TTS model")
				f.StringVar(&options.Voice, "voice", studio.DefaultGeminiTTSVoice, "Gemini prebuilt voice")
				f.BoolVar(&options.ConfirmFreeTier, "confirm-free-tier", false, "confirm the key belongs to a free-tier project")
				f.BoolVar(&options.AllowPaid, "allow-paid", false, "permit calls with a key that may incur charges")
				f.BoolVar(&options.Retry, "retry", false, "retry a definitive authentication, permission, or quota rejection after resolving it")
				if e := f.Parse(rest); e != nil {
					return errors.New("invalid generate-voice arguments")
				}
				if *provider != "gemini-api" || f.NArg() != 0 {
					return errors.New("generate-voice requires --provider gemini-api")
				}
				result, err = studio.GenerateGeminiVoice(root, options)
			}
		default:
			return fmt.Errorf("unknown command: %s", cmd)
		}
	}
	if err != nil {
		return err
	}
	enc := json.NewEncoder(out)
	enc.SetIndent("", "  ")
	enc.SetEscapeHTML(false)
	return enc.Encode(result)
}
func matchTikTokVideos(videos []studio.TikTokVideo, phrase string) []studio.TikTokVideo {
	phrase = strings.ToLower(strings.TrimSpace(phrase))
	matched := make([]studio.TikTokVideo, 0, len(videos))
	for _, video := range videos {
		if video.IsAIGC != nil && *video.IsAIGC {
			continue
		}
		if strings.Contains(strings.ToLower(video.Title), phrase) || strings.Contains(strings.ToLower(video.Description), phrase) {
			matched = append(matched, video)
		}
	}
	return matched
}

func main() {
	if err := run(os.Args[1:], os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, "ERROR:", err)
		os.Exit(1)
	}
}
