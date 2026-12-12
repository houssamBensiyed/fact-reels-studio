package studio

import (
	"errors"
	"fmt"
	"strings"
)

type previewAudioCue struct {
	Path      string `json:"path"`
	StartMS   int    `json:"start_ms"`
	SourceMS  int    `json:"source_ms"`
	LengthMS  int    `json:"length_ms"`
	GainDB    int    `json:"gain_db"`
	FadeInMS  int    `json:"fade_in_ms"`
	FadeOutMS int    `json:"fade_out_ms"`
}

func previewAudioMix(root string, cues []previewAudioCue, samples int) ([]string, string, error) {
	if len(cues) > 24 {
		return nil, "", errors.New("preview allows up to 24 music and effect cues")
	}
	voice := fmt.Sprintf("[1:a:0]aresample=48000,apad,atrim=end_sample=%d,asetpts=N/SR/TB", samples)
	if len(cues) == 0 {
		return nil, voice + "[mix]", nil
	}
	var inputs []string
	filters := []string{voice + ",aformat=channel_layouts=stereo,volume=-2dB[narration]"}
	tracks := "[narration]"
	durationMS := samples / 48
	for i, cue := range cues {
		if cue.StartMS < 0 || cue.StartMS >= durationMS || cue.LengthMS <= 0 || cue.LengthMS > durationMS-cue.StartMS ||
			cue.SourceMS < 0 || cue.SourceMS > 3600000 || cue.GainDB < -60 || cue.GainDB > -10 ||
			cue.FadeInMS < 0 || cue.FadeOutMS < 0 || cue.FadeOutMS > cue.LengthMS || cue.FadeInMS > cue.LengthMS-cue.FadeOutMS {
			return nil, "", fmt.Errorf("audio cue %d has invalid timing, fades, or gain (require -60 to -10 dB)", i+1)
		}
		path, err := previewInput(root, cue.Path, maxWAV)
		if err != nil {
			return nil, "", fmt.Errorf("audio cue %d: %w", i+1, err)
		}
		inputs = append(inputs, "-protocol_whitelist", "file", "-format_whitelist", "mp3,wav,flac,ogg,mov",
			"-ss", fmt.Sprintf("%d.%03d", cue.SourceMS/1000, cue.SourceMS%1000), "-i", path)
		track := fmt.Sprintf("[cue%d]", i)
		filters = append(filters, fmt.Sprintf(
			"[%d:a:0]aresample=48000,aformat=channel_layouts=stereo,atrim=end_sample=%d,asetpts=N/SR/TB,"+
				"volume=%ddB%s%s,adelay=%d:all=1%s",
			i+2, cue.LengthMS*48, cue.GainDB, audioFade("in", 0, cue.FadeInMS),
			audioFade("out", cue.LengthMS-cue.FadeOutMS, cue.FadeOutMS), cue.StartMS, track))
		tracks += track
	}
	filters = append(filters, fmt.Sprintf("%samix=inputs=%d:duration=first:normalize=0,alimiter=limit=0.90:level=false:latency=true[mix]", tracks, len(cues)+1))
	return inputs, strings.Join(filters, ";"), nil
}

func audioFade(direction string, startMS, lengthMS int) string {
	if lengthMS == 0 {
		return ""
	}
	return fmt.Sprintf(",afade=t=%s:ss=%d:ns=%d", direction, startMS*48, lengthMS*48)
}
