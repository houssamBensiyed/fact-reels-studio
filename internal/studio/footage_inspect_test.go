package studio

import (
	"context"
	"image/jpeg"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestInspectFootageCreatesVisibleEvidence(t *testing.T) {
	for _, bin := range []string{"ffprobe", "ffmpeg"} {
		if _, err := exec.LookPath(bin); err != nil {
			t.Skipf("%s is unavailable", bin)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	root := t.TempDir()
	source := filepath.Join(root, "synthetic.mp4")
	if output, err := exec.CommandContext(ctx, "ffmpeg", "-v", "error", "-nostdin", "-filter_threads", "1",
		"-f", "lavfi", "-i", "color=red:s=400x300:r=24:d=3,drawbox=x=0:y=0:w=iw:h=ih:color=blue:t=fill:enable='gte(t,1.5)'",
		"-f", "lavfi", "-i", "sine=frequency=500:duration=3", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", source).CombinedOutput(); err != nil {
		t.Fatalf("create synthetic inspection fixture: %v\n%s", err, output)
	}

	r, err := InspectFootage(root, "synthetic.mp4", "fixture-shot", 250, 2750)
	if err != nil {
		t.Fatal(err)
	}
	if r.SchemaVersion != 1 || r.StartMS != 250 || r.EndMS != 2750 ||
		!reflect.DeepEqual(r.SampleTimesMS, []int64{458, 875, 1291, 1708, 2125, 2541}) {
		t.Fatalf("incorrect sample addresses in receipt: %+v", r)
	}
	checks := map[string]string{"synthetic.mp4": r.AssetSHA256, r.SheetPath: r.SheetSHA256, r.MotionPath: r.MotionSHA256}
	for name, want := range checks {
		data, err := os.ReadFile(filepath.Join(root, name))
		if err != nil || digest(data) != want {
			t.Fatalf("receipt hash for %s differs from bytes: %v", name, err)
		}
	}
	var saved FootageInspection
	if err := readJSON(filepath.Join(root, r.ReceiptPath), &saved); err != nil || !reflect.DeepEqual(r, saved) {
		t.Fatalf("incorrect persisted receipt: %+v, %v", saved, err)
	}
	file, err := os.Open(filepath.Join(root, r.SheetPath))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	sheet, err := jpeg.Decode(file)
	if err != nil {
		t.Fatal(err)
	}
	if sheet.Bounds().Dx() != 768 || sheet.Bounds().Dy() != 512 {
		t.Fatalf("incorrect contact sheet dimensions: %s", sheet.Bounds())
	}
	for i := range r.SampleTimesMS {
		x, y := i%3*256+128, i/3*256+128
		red, green, blue, _ := sheet.At(x, y).RGBA()
		if green > 10000 || (i < 3 && (red < 55000 || blue > 10000)) ||
			(i >= 3 && (blue < 55000 || red > 10000)) {
			t.Errorf("incorrect sample frame %d at %d ms: RGB (%d,%d,%d)", i, r.SampleTimesMS[i], red, green, blue)
		}
	}
	probe, err := exec.CommandContext(ctx, "ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
		"-of", "csv=p=0", filepath.Join(root, r.MotionPath)).Output()
	if err != nil || strings.TrimSpace(string(probe)) != "h264" {
		t.Fatalf("expected a muted H.264 motion preview: %q, %v", probe, err)
	}
	if again, err := InspectFootage(root, "synthetic.mp4", "fixture-shot", 250, 2750); err != nil || !reflect.DeepEqual(r, again) {
		t.Fatalf("same inspection did not return intact cached artifacts: %+v, %v", again, err)
	}
	if _, err := InspectFootage(root, "synthetic.mp4", "fixture-shot", 200, 2750); err == nil ||
		!strings.Contains(err.Error(), "already used") {
		t.Fatalf("inspection should not replace an existing review: %v", err)
	}
	if _, err := InspectFootage(root, "synthetic.mp4", "outside", 250, 3001); err == nil ||
		!strings.Contains(err.Error(), "exceeds the probed video duration") {
		t.Fatalf("inspection should reject an interval past the actual media: %v", err)
	}
	if err := os.WriteFile(filepath.Join(root, r.SheetPath), []byte("wrong bytes"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := InspectFootage(root, "synthetic.mp4", "fixture-shot", 250, 2750); err == nil ||
		!strings.Contains(err.Error(), "differ from the receipt") {
		t.Fatalf("inspection should reject changed output bytes: %v", err)
	}
}

func TestInspectFootageRejectsUnsafePathsAndRanges(t *testing.T) {
	root := t.TempDir()
	p := filepath.Join(root, "source")
	if err := os.WriteFile(p, []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(p, filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	for _, check := range []struct {
		file, id, want string
		start, end     int64
	}{
		{"source", "../escape", "valid ID", 0, 100},
		{"source", "test", "positive window", -1, 100},
		{"source", "test", "positive window", 100, 100},
		{"source", "test", "positive window", 0, 10001},
		{p, "test", "job-local", 0, 100},
		{"link", "test", "symlink", 0, 100},
	} {
		if _, err := InspectFootage(root, check.file, check.id, check.start, check.end); err == nil ||
			!strings.Contains(err.Error(), check.want) {
			t.Errorf("InspectFootage(%v) error = %v, want %q", check, err, check.want)
		}
	}
}
