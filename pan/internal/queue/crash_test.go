package queue

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"pandl/internal/engine"
)

type panickingDrive struct{}

func (panickingDrive) Resolve(context.Context, json.RawMessage, bool) (*engine.Source, error) {
	panic("resolver")
}
func TestTaskPanic(t *testing.T) {
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	m.Register("xfer", panickingDrive{})
	m.Start()
	for _, name := range []string{"a", "b"} {
		v := addT(t, m, name)
		waitFor(t, "任务失败并交还名额", func() bool { return status(m, v.ID) == StatusFailed })
	}
}

func TestTwoCrashes(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "tasks.json"), []byte(`{"tasks":[{"id":"a","status":"running","crashes":1},{"id":"b","status":"running"},{"id":"c","status":"queued"}]}`), 0600); err != nil {
		t.Fatal(err)
	}
	m, err := New(Options{DataDir: dir, Defaults: defaultsFor(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	if status(m, "a") != StatusPaused || status(m, "b") != StatusQueued || status(m, "c") != StatusQueued {
		t.Fatal(m.List())
	}
	if err := m.Resume("a"); err != nil || status(m, "a") != StatusQueued {
		t.Fatal("不能继续")
	}
}

// 测试进程在刚拿到任务时直接退出，不会经过 Close。
type crashAtStart struct{}

func (crashAtStart) Resolve(context.Context, json.RawMessage, bool) (*engine.Source, error) {
	os.Exit(27)
	return nil, nil
}
func TestCrashAtStart(t *testing.T) {
	if dir := os.Getenv("PANDL_TEST_START_CRASH"); dir != "" {
		m, err := New(Options{DataDir: dir, Defaults: defaultsFor(dir)})
		if err != nil {
			t.Fatal(err)
		}
		m.Register("xfer", crashAtStart{})
		m.Start()
		time.Sleep(3 * time.Second)
		t.Fatal("未启动")
	}
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "tasks.json"), []byte(`{"tasks":[{"id":"crash","provider":"xfer","status":"queued"},{"id":"other","status":"paused"}]}`), 0600); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		cmd := exec.Command(os.Args[0], "-test.run=^TestCrashAtStart$")
		cmd.Env = append(os.Environ(), "PANDL_TEST_START_CRASH="+dir)
		if err := cmd.Run(); err == nil || cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != 27 {
			t.Fatal(err)
		}
	}
	m, err := New(Options{DataDir: dir, Defaults: defaultsFor(dir)})
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	if status(m, "crash") != StatusPaused || status(m, "other") != StatusPaused {
		t.Fatal(m.List())
	}
}
