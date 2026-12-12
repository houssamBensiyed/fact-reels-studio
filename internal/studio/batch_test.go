package studio

import (
	"path/filepath"
	"testing"
)

func TestLargeBatchAndResume(t *testing.T) {
	w := filepath.Join(t.TempDir(), "workspace")
	ch := testChannel()
	b, e := NewBatch(w, "large", 270, ch, "Unusual traditions")
	if e != nil || b.Count != 270 {
		t.Fatalf("batch=%+v err=%v", b, e)
	}
	for _, i := range []int{1, 270, 1} {
		s, e := EnsureBatchJob(w, "large", i)
		if e != nil || s.BatchIndex != i || s.Channel != ch {
			t.Fatalf("slot=%+v err=%v", s, e)
		}
	}
	p, e := GetBatchProgress(w, "large")
	if e != nil || p.Counts["not_started"] != 268 || p.Counts["draft"] != 2 || p.NextUncreated != 2 || p.Exported != 0 {
		t.Fatalf("progress=%+v err=%v", p, e)
	}
}

func TestBatchBoundsAndDuplicate(t *testing.T) {
	w := t.TempDir()
	ch := testChannel()
	for _, n := range []int{0, -1, MaxBatchCount + 1} {
		if _, e := NewBatch(w, "bad", n, ch, ""); e == nil {
			t.Fatal("invalid count accepted", n)
		}
	}
	if _, e := NewBatch(w, "../bad", 20, ch, ""); e == nil {
		t.Fatal("unsafe ID accepted")
	}
	if _, e := NewBatch(w, "small", 20, ch, ""); e != nil {
		t.Fatal(e)
	}
	if _, e := NewBatch(w, "small", 270, ch, ""); e == nil {
		t.Fatal("overwrote batch")
	}
	for _, i := range []int{0, 21} {
		if _, e := EnsureBatchJob(w, "small", i); e == nil {
			t.Fatal("invalid slot accepted", i)
		}
	}
}

func TestBatchCannotAdoptStandaloneJob(t *testing.T) {
	w := t.TempDir()
	ch := testChannel()
	if _, e := NewBatch(w, "collide", 20, ch, ""); e != nil {
		t.Fatal(e)
	}
	if _, e := NewJob(w, batchJobID("collide", 1), ch); e != nil {
		t.Fatal(e)
	}
	if _, e := EnsureBatchJob(w, "collide", 1); e == nil {
		t.Fatal("adopted unrelated job")
	}
	if _, e := GetBatchProgress(w, "collide"); e == nil {
		t.Fatal("ignored collision")
	}
}

func TestBatchVoiceProgressIsNotExported(t *testing.T) {
	w := filepath.Join(t.TempDir(), "workspace")
	ch := testChannel()
	if _, e := NewBatch(w, "voice", 20, ch, ""); e != nil {
		t.Fatal(e)
	}
	s, e := EnsureBatchJob(w, "voice", 1)
	if e != nil {
		t.Fatal(e)
	}
	root, e := JobDir(w, s.JobID)
	if e != nil {
		t.Fatal(e)
	}
	script := filepath.Join(t.TempDir(), "script.txt")
	put(t, script, []byte("Test narration"))
	r, e := RequestVoice(root, script, "")
	if e != nil {
		t.Fatal(e)
	}
	p, e := GetBatchProgress(w, "voice")
	if e != nil || p.Counts["awaiting_voice"] != 1 {
		t.Fatalf("%+v %v", p, e)
	}
	audio := filepath.Join(t.TempDir(), "voice.wav")
	put(t, audio, fixtureWAV())
	if _, e = ImportVoice(root, audio, r.RequestID); e != nil {
		t.Fatal(e)
	}
	p, e = GetBatchProgress(w, "voice")
	if e != nil || p.Counts["voice_ready"] != 1 || p.Exported != 0 {
		t.Fatalf("%+v %v", p, e)
	}
}

func TestAll270SlotsAndProfileSnapshot(t *testing.T) {
	w := filepath.Join(t.TempDir(), "workspace")
	ch := testChannel()
	b, e := NewBatch(w, "full270", 270, ch, "Fixture topics")
	if e != nil {
		t.Fatal(e)
	}
	// A subsequent profile edit does not mutate the serialized batch snapshot.
	ch.VoiceStyle = "Changed future profile"
	seen := map[string]bool{}
	for i := 1; i <= 270; i++ {
		s, e := EnsureBatchJob(w, b.ID, i)
		if e != nil || s.Channel != b.Channel || s.BatchIndex != i || seen[s.JobID] {
			t.Fatalf("slot %d: %+v %v", i, s, e)
		}
		seen[s.JobID] = true
	}
	p, e := GetBatchProgress(w, b.ID)
	if e != nil || p.Counts["draft"] != 270 || p.Counts["not_started"] != 0 || p.NextUncreated != 0 || p.Exported != 0 {
		t.Fatalf("%+v %v", p, e)
	}
}
