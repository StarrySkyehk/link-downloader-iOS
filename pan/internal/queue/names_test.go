package queue

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"pandl/internal/engine"
	"path/filepath"
	"strings"
	"testing"
)

type namedContent struct{}

func (namedContent) Resolve(_ context.Context, raw json.RawMessage, _ bool) (*engine.Source, error) {
	var data string
	if err := json.Unmarshal(raw, &data); err != nil {
		return nil, err
	}
	return &engine.Source{Size: int64(len(data)), Open: func(_ context.Context, off, end int64) (io.ReadCloser, error) {
		return io.NopCloser(strings.NewReader(data[off:end])), nil
	}}, nil
}
func TestFallbackNamesKeepNeighbors(t *testing.T) {
	dir := t.TempDir()
	m := newManager(t, t.TempDir(), dir, newRecorder(), nil)
	defer m.Close()
	m.Register("fake", namedContent{})
	for _, file := range []string{"download", "download.pandl", "download (1).pandl", "keep.txt"} {
		if err := os.WriteFile(filepath.Join(dir, file), []byte(file), 0600); err != nil {
			t.Fatal(err)
		}
	}
	var ids []string
	for i, name := range []string{"." + strings.Repeat("a", 240), "..." + strings.Repeat("b", 230)} {
		data, _ := json.Marshal([]string{"red1", "blue"}[i])
		v, err := m.Add(AddRequest{Provider: "fake", Source: data, Size: 4, Name: name, NameFixed: true})
		if err != nil {
			t.Fatal(err)
		}
		if v.Name != "download" {
			t.Fatalf("empty fallback: %q", v.Name)
		}
		ids = append(ids, v.ID)
	}
	for _, id := range ids {
		waitFor(t, "save", func() bool { return status(m, id) == StatusCompleted })
	}
	a, _ := m.Get(ids[0])
	b, _ := m.Get(ids[1])
	if a.FilePath == b.FilePath {
		t.Fatal("same name")
	}
	sameFile(t, a.FilePath, []byte("red1"))
	if err := m.Remove(a.ID, true); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "remove", func() bool { _, err := os.Stat(a.FilePath); return os.IsNotExist(err) })
	sameFile(t, b.FilePath, []byte("blue"))
	for _, file := range []string{"download", "download.pandl", "download (1).pandl", "keep.txt"} {
		sameFile(t, filepath.Join(dir, file), []byte(file))
	}
}
