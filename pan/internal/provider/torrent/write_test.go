package torrent

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/anacrolix/torrent"
	"pandl/internal/engine"
)

func TestWriteFailureStopsFetch(t *testing.T) {
	mi, seeder := seed(t, t.TempDir(), "film.mkv", map[string][]byte{"": random(512 << 10)}, 0)
	m := testManager(t, seeder)
	s := open(t, m, mi)
	root, err := s.List(context.Background(), "")
	if err != nil {
		t.Fatal(err)
	}
	_, _, raw, err := s.Bundle(root)
	if err != nil {
		t.Fatal(err)
	}
	src, err := NewResolver(m).Resolve(context.Background(), raw, false)
	if err != nil {
		t.Fatal(err)
	}
	dest := filepath.Join(t.TempDir(), "film.mkv.pandl")
	mine := filepath.Join(dest+".part", "mine")
	m.testAdded = func(tt *torrent.Torrent) {
		if err := os.MkdirAll(dest+".part", 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(mine, []byte("keep"), 0600); err != nil {
			t.Fatal(err)
		}
		tt.AddClientPeer(seeder)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	err = src.Fetch(ctx, dest, func(engine.FetchProgress) {})
	if b, _ := os.ReadFile(mine); string(b) != "keep" {
		t.Fatal("不应动旁边的文件")
	}
	if errors.Is(err, context.DeadlineExceeded) || !engine.IsPermanent(err) || !strings.Contains(err.Error(), "写入") {
		t.Fatalf("写不进去应停止并提示写入错误，实际 %v", err)
	}
}
