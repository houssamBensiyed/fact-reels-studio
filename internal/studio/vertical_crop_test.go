package studio

import (
	"context"
	"encoding/json"
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestVerticalCropFilterRejectsUnsupportedInput(t *testing.T) {
	for _, input := range [][4]int{
		{1920, 1080, 500, 500},
		{540, 1920, 500, 500},
		{540, 960, -1, 500},
		{540, 960, 500, -1},
		{1080, 1920, 1001, 500},
		{1080, 1920, 500, 1001},
	} {
		if filter, err := VerticalCropFilter(input[0], input[1], input[2], input[3]); err == nil || filter != "" {
			t.Errorf("VerticalCropFilter(%v) = %q, %v, want error and empty filter", input, filter, err)
		}
	}
}

func TestVerticalCropFilterFFmpegFixture(t *testing.T) {
	ffmpeg, err := exec.LookPath("ffmpeg")
	if err != nil {
		t.Skip("ffmpeg is unavailable")
	}
	ffprobe, err := exec.LookPath("ffprobe")
	if err != nil {
		t.Skip("ffprobe is unavailable")
	}
	// This synthetic fixture's 2:1 sample aspect ratio makes its effective
	// display width 640 pixels. A crop that ignores SAR captures the center
	// green band in either edge case instead of a solid red or blue frame.
	wide := "color=lime:s=320x360,drawbox=x=0:y=0:w=106:h=360:c=red:t=fill," +
		"drawbox=x=214:y=0:w=106:h=360:c=blue:t=fill,setsar=2/1"
	tall := "color=red:s=64x240,drawbox=x=0:y=120:w=64:h=120:c=blue:t=fill"
	for _, tc := range []struct {
		name, input                   string
		width, height, focusX, focusY int
		channel                       int
	}{
		{"anamorphic-left", wide, 540, 960, 25, 500, 0},
		{"anamorphic-center", wide, 540, 960, 500, 500, 1},
		{"anamorphic-right", wide, 540, 960, 975, 500, 2},
		{"portrait-top", tall, 1080, 1920, 500, 0, 0},
		{"portrait-bottom", tall, 540, 960, 500, 1000, 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			filter, err := VerticalCropFilter(tc.width, tc.height, tc.focusX, tc.focusY)
			if err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			image := filepath.Join(t.TempDir(), "crop.png")
			args := []string{"-v", "error", "-nostdin", "-filter_threads", "1", "-f", "lavfi", "-i", tc.input,
				"-vf", filter, "-frames:v", "1", "-threads", "1", "-pix_fmt", "rgb24", image}
			if output, err := exec.CommandContext(ctx, ffmpeg, args...).CombinedOutput(); err != nil {
				t.Fatalf("FFmpeg fixture failed: %v\n%s", err, output)
			}
			inspectVerticalCropFixture(t, ctx, ffprobe, image, tc.width, tc.height, tc.channel)
		})
	}
}

func inspectVerticalCropFixture(t *testing.T, ctx context.Context, ffprobe, image string, width, height, channel int) {
	t.Helper()
	probe, err := exec.CommandContext(ctx, ffprobe, "-v", "error", "-select_streams", "v:0", "-of", "json",
		"-show_entries", "stream=width,height,sample_aspect_ratio,display_aspect_ratio", image).Output()
	if err != nil {
		t.Fatal(err)
	}
	var result struct {
		Streams []struct {
			Width  int    `json:"width"`
			Height int    `json:"height"`
			SAR    string `json:"sample_aspect_ratio"`
			DAR    string `json:"display_aspect_ratio"`
		} `json:"streams"`
	}
	if err := json.Unmarshal(probe, &result); err != nil {
		t.Fatal(err)
	}
	if len(result.Streams) != 1 {
		t.Fatalf("expected one video stream, ffprobe returned %s", probe)
	}
	geometry := result.Streams[0]
	if geometry.Width != width || geometry.Height != height || geometry.SAR != "1:1" || geometry.DAR != "9:16" {
		t.Fatalf("unexpected output geometry: %+v", geometry)
	}
	// Sample the corners and center so black bars, a wrong focal direction,
	// and horizontal distortion of the anamorphic crop all fail the test.
	file, err := os.Open(image)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	frame, err := png.Decode(file)
	if err != nil {
		t.Fatal(err)
	}
	for _, point := range [][2]int{{10, 10}, {width - 11, 10}, {width / 2, height / 2}, {10, height - 11}, {width - 11, height - 11}} {
		r, g, b, _ := frame.At(point[0], point[1]).RGBA()
		rgb := [3]uint32{r >> 8, g >> 8, b >> 8}
		for i, value := range rgb {
			if (i == channel && value < 200) || (i != channel && value > 40) {
				t.Errorf("pixel %v has RGB %v, expected channel %d to dominate", point, rgb, channel)
				break
			}
		}
	}
}
