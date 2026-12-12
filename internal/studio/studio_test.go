package studio

import (
	"encoding/binary"
	"os"
	"path/filepath"
	"testing"
)

// Synthetic silence for tests only, never publishable narration.
func fixtureWAV() []byte {
	data := make([]byte, 44+32000)
	copy(data, "RIFF")
	binary.LittleEndian.PutUint32(data[4:], uint32(len(data)-8))
	copy(data[8:], "WAVEfmt ")
	binary.LittleEndian.PutUint32(data[16:], 16)
	binary.LittleEndian.PutUint16(data[20:], 1)
	binary.LittleEndian.PutUint16(data[22:], 1)
	binary.LittleEndian.PutUint32(data[24:], 16000)
	binary.LittleEndian.PutUint32(data[28:], 32000)
	binary.LittleEndian.PutUint16(data[32:], 2)
	binary.LittleEndian.PutUint16(data[34:], 16)
	copy(data[36:], "data")
	binary.LittleEndian.PutUint32(data[40:], 32000)
	return data
}
func put(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

type fixture struct{ workspace, root, script, style, audio string }

func setup(t *testing.T) fixture {
	t.Helper()
	base := t.TempDir()
	w := filepath.Join(base, "workspace")
	if _, err := NewJob(w, "reel01", testChannel()); err != nil {
		t.Fatal(err)
	}
	root, err := JobDir(w, "reel01")
	if err != nil {
		t.Fatal(err)
	}
	f := fixture{w, root, filepath.Join(base, "script.txt"), filepath.Join(base, "style.txt"), filepath.Join(base, "voice.wav")}
	put(t, f.script, []byte("\u062a\u062c\u0631\u0628\u0629 \u0635\u0648\u062a"))
	put(t, f.style, []byte("Conversational Arabic"))
	put(t, f.audio, fixtureWAV())
	return f
}
func request(t *testing.T, f fixture) VoiceRequest {
	t.Helper()
	r, e := RequestVoice(f.root, f.script, f.style)
	if e != nil {
		t.Fatal(e)
	}
	return r
}
func state(t *testing.T, f fixture, status string) State {
	t.Helper()
	s, e := LoadState(f.root)
	if e != nil || s.Status != status {
		t.Fatalf("state=%+v error=%v want %s", s, e, status)
	}
	return s
}
func TestDraftAndDuplicate(t *testing.T) {
	f := setup(t)
	state(t, f, "draft")
	if _, e := NewJob(f.workspace, "reel01", testChannel()); e == nil {
		t.Fatal("duplicate accepted")
	}
}
func TestHandoffResumeIdempotent(t *testing.T) {
	f := setup(t)
	r := request(t, f)
	state(t, f, "awaiting_voice")
	v, e := ImportVoice(f.root, f.audio, r.RequestID)
	if e != nil || v.DurationMS != 1000 || v.TranscriptVerified {
		t.Fatalf("voice=%+v err=%v", v, e)
	}
	if _, e = os.Stat(filepath.Join(f.root, v.Path)); e != nil {
		t.Fatal(e)
	}
	if request(t, f).RequestID != r.RequestID {
		t.Fatal("request changed")
	}
	if state(t, f, "voice_ready").Voice.SHA256 != v.SHA256 {
		t.Fatal("voice hash changed")
	}
}
func TestChangedScriptInvalidatesVoice(t *testing.T) {
	f := setup(t)
	r := request(t, f)
	if _, e := ImportVoice(f.root, f.audio, r.RequestID); e != nil {
		t.Fatal(e)
	}
	put(t, f.script, []byte("Changed script"))
	if request(t, f).RequestID == r.RequestID {
		t.Fatal("request unchanged")
	}
	if state(t, f, "awaiting_voice").Voice != nil {
		t.Fatal("stale voice")
	}
	if _, e := ImportVoice(f.root, f.audio, r.RequestID); e == nil {
		t.Fatal("stale audio accepted")
	}
}
func TestInvalidAudioDoesNotAdvance(t *testing.T) {
	f := setup(t)
	request(t, f)
	put(t, f.audio, []byte("not wave"))
	if _, e := ImportVoice(f.root, f.audio, ""); e == nil {
		t.Fatal("invalid WAV accepted")
	}
	state(t, f, "awaiting_voice")
}
func TestImportRequiresRequest(t *testing.T) {
	f := setup(t)
	if _, e := ImportVoice(f.root, f.audio, ""); e == nil {
		t.Fatal("accepted without request")
	}
}
func TestRejectTraversal(t *testing.T) {
	f := setup(t)
	for _, id := range []string{"../escape", "/absolute", "", ".", "a/b", "a\\b"} {
		if _, e := JobDir(f.workspace, id); e == nil {
			t.Fatalf("accepted %q", id)
		}
	}
}
func TestRejectTruncatedAudio(t *testing.T) {
	f := setup(t)
	request(t, f)
	data := fixtureWAV()
	put(t, f.audio, data[:len(data)-200])
	if _, e := ImportVoice(f.root, f.audio, ""); e == nil {
		t.Fatal("truncated WAV accepted")
	}
	state(t, f, "awaiting_voice")
}
func TestRejectRequestSymlink(t *testing.T) {
	f := setup(t)
	r := request(t, f)
	path := filepath.Join(f.root, "voice", r.RequestID, "request.json")
	other := filepath.Join(t.TempDir(), "other.json")
	if e := os.Rename(path, other); e != nil {
		t.Fatal(e)
	}
	if e := os.Symlink(other, path); e != nil {
		t.Fatal(e)
	}
	if _, e := ImportVoice(f.root, f.audio, ""); e == nil {
		t.Fatal("symlink accepted")
	}
}
func TestRejectInconsistentWAV(t *testing.T) {
	data := fixtureWAV()
	binary.LittleEndian.PutUint16(data[32:], 1)
	if _, e := InspectWAV(data); e == nil {
		t.Fatal("bad block alignment accepted")
	}
}
func TestRejectSymlinkJobDirectory(t *testing.T) {
	f := setup(t)
	if e := os.Symlink(t.TempDir(), filepath.Join(f.workspace, "jobs", "external")); e != nil {
		t.Fatal(e)
	}
	if _, e := JobDir(f.workspace, "external"); e == nil {
		t.Fatal("symlink job accepted")
	}
}
func TestRejectTamperedRequest(t *testing.T) {
	f := setup(t)
	r := request(t, f)
	r.Script = "tampered"
	if e := atomicJSON(filepath.Join(f.root, "voice", r.RequestID, "request.json"), r); e != nil {
		t.Fatal(e)
	}
	if _, e := ImportVoice(f.root, f.audio, ""); e == nil {
		t.Fatal("tampered script accepted")
	}
}
func TestChangedStyleInvalidatesVoice(t *testing.T) {
	f := setup(t)
	r := request(t, f)
	if _, e := ImportVoice(f.root, f.audio, r.RequestID); e != nil {
		t.Fatal(e)
	}
	put(t, f.style, []byte("New voice style"))
	if request(t, f).RequestID == r.RequestID {
		t.Fatal("request unchanged")
	}
	state(t, f, "awaiting_voice")
}
