package queue

import (
	"testing"
	"time"
)

func TestSlowDiskDoesNotBlockList(t *testing.T) {
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	m.Start()
	defer m.Close()
	m.saveMu.Lock()
	defer m.saveMu.Unlock()
	m.mu.Lock()
	m.saveLocked()
	m.mu.Unlock()
	time.Sleep(100 * time.Millisecond)
	done := make(chan struct{})
	go func() { m.List(); close(done) }()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("磁盘慢时列表查询也被阻塞")
	}
}
