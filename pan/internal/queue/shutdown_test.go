package queue

import (
	"encoding/json"
	"os"
	"pandl/internal/config"
	"path/filepath"
	"testing"
	"time"
)

func TestCloseSavesBeforeWaiting(t *testing.T) {
	d := t.TempDir()
	m, err := New(Options{DataDir: d, Defaults: config.Defaults(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	mine := filepath.Join(d, "mine.txt")
	if err = os.WriteFile(mine, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	m.cleanups = []Cleanup{{Provider: "fake", Source: json.RawMessage(`{}`)}}
	m.wg.Add(1)
	done := make(chan struct{})
	go func() { m.Close(); close(done) }()
	defer func() { m.wg.Done(); <-done }()
	until := time.Now().Add(2 * time.Second)
	for {
		b, err := os.ReadFile(filepath.Join(d, "tasks.json"))
		var state struct {
			Cleanups []Cleanup `json:"cleanups"`
		}
		if err == nil && json.Unmarshal(b, &state) == nil && len(state.Cleanups) == 1 {
			break
		}
		if time.Now().After(until) {
			t.Fatal("还在等下载，没先保存清理记录")
		}
		time.Sleep(15 * time.Millisecond)
	}
	select {
	case <-done:
	case <-time.After(6 * time.Second):
		t.Fatal("队列未限时退出")
	}
	if b, _ := os.ReadFile(mine); string(b) != "keep" {
		t.Fatal("无关文件被改")
	}
}
