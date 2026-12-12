package studio

import (
	"errors"
	"fmt"
	"path/filepath"
)

func verifyShotInspection(root string, shot previewSceneShot) error {
	expected := filepath.Join("visual-review", filepath.Base(shot.ID)+".json")
	if !jobIDPattern.MatchString(shot.ID) || shot.VisualReview != expected {
		return errors.New("shot requires its inspect-footage receipt at visual-review/<shot-id>.json")
	}
	path, err := previewInput(root, shot.VisualReview, 32<<10)
	if err != nil {
		return fmt.Errorf("open visual inspection receipt: %w", err)
	}
	var receipt FootageInspection
	if err = readJSON(path, &receipt); err != nil {
		return fmt.Errorf("read visual inspection receipt: %w", err)
	}
	if receipt.SchemaVersion != 1 || receipt.ReceiptPath != expected || receipt.AssetSHA256 != shot.SHA256 ||
		receipt.StartMS != shot.StartMS || receipt.EndMS != shot.EndMS {
		return errors.New("visual inspection receipt does not match the reviewed source bytes and range")
	}
	if len(receipt.SampleTimesMS) != inspectionSamples {
		return errors.New("visual inspection receipt requires six sampled frames")
	}
	for i, at := range receipt.SampleTimesMS {
		if at < shot.StartMS || at >= shot.EndMS || (i > 0 && at <= receipt.SampleTimesMS[i-1]) {
			return errors.New("visual inspection sample timestamps must be ordered within the reviewed range")
		}
	}
	if receipt.SheetPath != filepath.Join("visual-review", shot.ID+".jpg") ||
		receipt.MotionPath != filepath.Join("visual-review", shot.ID+".mp4") {
		return errors.New("visual inspection media paths do not match the reviewed shot")
	}
	for _, artifact := range []struct {
		path, sha string
		limit     int64
	}{
		{receipt.SheetPath, receipt.SheetSHA256, maxInspectionSheet},
		{receipt.MotionPath, receipt.MotionSHA256, maxInspectionMotion},
	} {
		path, err := previewInput(root, artifact.path, artifact.limit)
		if err != nil {
			return fmt.Errorf("open visual inspection media: %w", err)
		}
		hash, err := inspectMediaHash(path, artifact.limit)
		if err != nil {
			return fmt.Errorf("read visual inspection media: %w", err)
		}
		if hash != artifact.sha {
			return errors.New("visual inspection media changed after generation")
		}
	}
	return nil
}
