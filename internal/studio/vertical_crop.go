package studio

import "fmt"

// VerticalCropFilter creates a full-bleed, square-pixel 9:16 FFmpeg filter.
// Focus coordinates are thousandths of the source frame; the focus is placed
// at the center of the output whenever the source boundaries allow it.
func VerticalCropFilter(width, height, focusX, focusY int) (string, error) {
	if (width != 540 || height != 960) && (width != 1080 || height != 1920) {
		return "", fmt.Errorf("vertical crop requires 540x960 or 1080x1920 dimensions")
	}
	if focusX < 0 || focusX > 1000 || focusY < 0 || focusY > 1000 {
		return "", fmt.Errorf("vertical crop focus must be between 0 and 1000 on each axis")
	}

	// Size the square-pixel image to cover the canvas using the source's display
	// aspect ratio. Round up to even dimensions so chroma subsampling never
	// shrinks the scaled image below the crop.
	scale := fmt.Sprintf("scale=w='2*ceil(max(%d,%d*dar)/2)':h='2*ceil(max(%d,%d/dar)/2)',setsar=1",
		width, height, height, width)
	crop := fmt.Sprintf("crop=w=%d:h=%d:x='2*floor(clip(iw*%d/1000-ow/2,0,iw-ow)/2)':y='2*floor(clip(ih*%d/1000-oh/2,0,ih-oh)/2)'",
		width, height, focusX, focusY)
	return scale + "," + crop, nil
}
