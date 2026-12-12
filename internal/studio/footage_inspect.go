package studio

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"image/draw"
	"image/jpeg"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"time"
)

const (
	maxInspectionWindowMS = 10000
	inspectionSamples     = 6
	inspectionCell        = 256
	maxInspectionSheet    = 2 << 20
	maxInspectionMotion   = 12 << 20
)

// Reject manifests and network streams. The input must be a local media file.
const inspectionFormats = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,mxf,ogg,flv"

type FootageInspection struct {
	SchemaVersion int     `json:"schema_version"`
	AssetSHA256   string  `json:"asset_sha256"`
	StartMS       int64   `json:"start_ms"`
	EndMS         int64   `json:"end_ms"`
	SampleTimesMS []int64 `json:"sample_times_ms"`
	SheetPath     string  `json:"sheet_path"`
	SheetSHA256   string  `json:"sheet_sha256"`
	MotionPath    string  `json:"motion_path"`
	MotionSHA256  string  `json:"motion_sha256"`
	ReceiptPath   string  `json:"receipt_path"`
}

// InspectFootage produces a job-local sheet and muted motion preview for a
// half-open window of the original clip. It records both output hashes.
func InspectFootage(root, input, id string, startMS, endMS int64) (FootageInspection, error) {
	var empty FootageInspection
	if !jobIDPattern.MatchString(id) {
		return empty, errors.New("footage inspection requires a valid ID")
	}
	if startMS < 0 || endMS <= startMS || endMS-startMS > maxInspectionWindowMS {
		return empty, errors.New("footage inspection requires a positive window of at most 10000 ms")
	}
	source, err := previewInput(root, input, maxPreviewAsset)
	if err != nil {
		return empty, fmt.Errorf("footage inspection input: %w", err)
	}
	source, err = filepath.Abs(source)
	if err != nil {
		return empty, err
	}
	assetHash, err := inspectMediaHash(source, maxPreviewAsset)
	if err != nil {
		return empty, err
	}
	dir, err := safeChild(root, "visual-review")
	if err != nil {
		return empty, err
	}
	receipt := FootageInspection{
		SchemaVersion: 1, AssetSHA256: assetHash, StartMS: startMS, EndMS: endMS,
		SheetPath: filepath.Join("visual-review", id+".jpg"), MotionPath: filepath.Join("visual-review", id+".mp4"),
		ReceiptPath: filepath.Join("visual-review", id+".json"),
	}
	for i := int64(0); i < inspectionSamples; i++ {
		receipt.SampleTimesMS = append(receipt.SampleTimesMS, startMS+(2*i+1)*(endMS-startMS)/(2*inspectionSamples))
	}
	sheet, err := safeChild(dir, id+".jpg")
	if err != nil {
		return empty, err
	}
	motion, err := safeChild(dir, id+".mp4")
	if err != nil {
		return empty, err
	}
	record, err := safeChild(dir, id+".json")
	if err != nil {
		return empty, err
	}
	var cached FootageInspection
	if err := readJSON(record, &cached); err == nil {
		if cached.SchemaVersion != receipt.SchemaVersion || cached.AssetSHA256 != assetHash ||
			cached.StartMS != startMS || cached.EndMS != endMS || cached.SheetPath != receipt.SheetPath ||
			cached.MotionPath != receipt.MotionPath || cached.ReceiptPath != receipt.ReceiptPath ||
			!slices.Equal(cached.SampleTimesMS, receipt.SampleTimesMS) {
			return empty, errors.New("inspection ID is already used for another review")
		}
		sheetHash, sheetErr := inspectMediaHash(sheet, maxInspectionSheet)
		motionHash, motionErr := inspectMediaHash(motion, maxInspectionMotion)
		if sheetErr != nil || motionErr != nil || cached.SheetSHA256 != sheetHash || cached.MotionSHA256 != motionHash {
			return empty, errors.New("cached footage inspection artifacts differ from the receipt; use a new inspection ID")
		}
		return cached, nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return empty, err
	}

	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	durationMS, err := inspectVideoDuration(ctx, source)
	if err != nil {
		return empty, err
	}
	if endMS > durationMS {
		return empty, fmt.Errorf("inspection end %d ms exceeds the probed video duration of %d ms", endMS, durationMS)
	}
	if err := os.MkdirAll(dir, 0700); err != nil {
		return empty, err
	}
	work, err := os.MkdirTemp(dir, ".inspect-")
	if err != nil {
		return empty, err
	}
	defer os.RemoveAll(work)
	sheetTemp := filepath.Join(work, "sheet.jpg")
	motionTemp := filepath.Join(work, "motion.mp4")
	recordTemp := filepath.Join(work, "receipt.json")
	if err := buildInspectionSheet(ctx, source, work, sheetTemp, receipt.SampleTimesMS); err != nil {
		return empty, err
	}
	motionCommand := inspectionFFmpeg(ctx, source, startMS, "-t", inspectionSeconds(endMS-startMS),
		"-vf", "fps=24:start_time=0,"+inspectionScale(480, 640),
		"-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
		"-fs", strconv.Itoa(maxInspectionMotion), "-movflags", "+faststart", motionTemp)
	if err := runPreviewCommand(motionCommand); err != nil {
		return empty, fmt.Errorf("footage inspection motion clip: %w", err)
	}
	motionDurationMS, err := inspectVideoDuration(ctx, motionTemp)
	if err != nil {
		return empty, fmt.Errorf("footage inspection motion clip: %w", err)
	}
	if delta := motionDurationMS - (endMS - startMS); delta < -42 || delta > 42 {
		return empty, errors.New("footage inspection motion clip does not cover the requested window")
	}
	receipt.SheetSHA256, err = inspectMediaHash(sheetTemp, maxInspectionSheet)
	if err != nil {
		return empty, err
	}
	receipt.MotionSHA256, err = inspectMediaHash(motionTemp, maxInspectionMotion)
	if err != nil {
		return empty, err
	}
	if err := verifyPreviewAsset(source, assetHash); err != nil {
		return empty, fmt.Errorf("footage changed during inspection: %w", err)
	}
	if err := atomicJSON(recordTemp, receipt); err != nil {
		return empty, err
	}
	if err := os.Link(sheetTemp, sheet); err != nil {
		return empty, err
	}
	if err := os.Link(motionTemp, motion); err != nil {
		os.Remove(sheet)
		return empty, err
	}
	if err := os.Link(recordTemp, record); err != nil {
		os.Remove(sheet)
		os.Remove(motion)
		return empty, err
	}
	return receipt, nil
}

func inspectVideoDuration(ctx context.Context, source string) (int64, error) {
	cmd := exec.CommandContext(ctx, "ffprobe", "-v", "error", "-protocol_whitelist", "file",
		"-format_whitelist", inspectionFormats, "-select_streams", "V:0", "-show_entries",
		"stream=duration:format=duration", "-of", "json", source)
	output, err := cmd.Output()
	if err != nil {
		return 0, fmt.Errorf("ffprobe could not inspect footage: %w", err)
	}
	var probe struct {
		Streams []struct{ Duration string }
		Format  struct{ Duration string }
	}
	if err := json.Unmarshal(output, &probe); err != nil || len(probe.Streams) != 1 {
		return 0, errors.New("inspection input requires a video stream")
	}
	for _, value := range []string{probe.Streams[0].Duration, probe.Format.Duration} {
		duration, err := strconv.ParseFloat(value, 64)
		if err == nil && duration > 0 && duration < 1e12 {
			return int64(duration*1000 + 0.5), nil
		}
	}
	return 0, errors.New("could not establish the footage duration")
}

func buildInspectionSheet(ctx context.Context, source, work, path string, samples []int64) error {
	sheet := image.NewRGBA(image.Rect(0, 0, 3*inspectionCell, 2*inspectionCell))
	draw.Draw(sheet, sheet.Bounds(), image.Black, image.Point{}, draw.Src)
	samplePath := filepath.Join(work, "sample.jpg")
	for i, ms := range samples {
		cmd := inspectionFFmpeg(ctx, source, ms, "-vf", inspectionScale(inspectionCell, inspectionCell),
			"-frames:v", "1", "-q:v", "3", samplePath)
		if err := runPreviewCommand(cmd); err != nil {
			return fmt.Errorf("sample at %d ms: %w", ms, err)
		}
		f, err := os.Open(samplePath)
		if err != nil {
			return fmt.Errorf("missing decoded video frame at %d ms: %w", ms, err)
		}
		frame, err := jpeg.Decode(f)
		f.Close()
		if err != nil {
			return err
		}
		if err := os.Remove(samplePath); err != nil {
			return err
		}
		size := frame.Bounds().Size()
		x := i%3*inspectionCell + (inspectionCell-size.X)/2
		y := i/3*inspectionCell + (inspectionCell-size.Y)/2
		draw.Draw(sheet, image.Rect(x, y, x+size.X, y+size.Y), frame, frame.Bounds().Min, draw.Src)
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	if err := jpeg.Encode(f, sheet, &jpeg.Options{Quality: 88}); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

func inspectionFFmpeg(ctx context.Context, source string, startMS int64, args ...string) *exec.Cmd {
	base := []string{"-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-filter_threads", "1",
		"-threads", "1", "-max_pixels", "67108864", "-protocol_whitelist", "file", "-format_whitelist", inspectionFormats,
		"-ss", inspectionSeconds(startMS), "-i", source, "-map", "0:V:0", "-an", "-sn", "-dn", "-threads", "1"}
	return exec.CommandContext(ctx, "ffmpeg", append(base, args...)...)
}

func inspectionSeconds(ms int64) string {
	return fmt.Sprintf("%d.%03d", ms/1000, ms%1000)
}

func inspectionScale(width, height int) string {
	return fmt.Sprintf("scale=w='max(2,2*floor(min(%d,%d*dar)/2))':h='max(2,2*floor(min(%d,%d/dar)/2))',setsar=1",
		width, height, height, width)
}

func inspectMediaHash(path string, limit int64) (string, error) {
	info, err := os.Stat(path)
	if err != nil {
		return "", err
	}
	if !info.Mode().IsRegular() || info.Size() == 0 || info.Size() > limit {
		return "", errors.New("inspection input or output exceeds its regular-file size limits")
	}
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	hash := sha256.New()
	n, err := io.Copy(hash, io.LimitReader(f, limit+1))
	if err != nil {
		return "", err
	}
	if n == 0 || n > limit {
		return "", errors.New("inspection input or output exceeds its regular-file size limits")
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}
