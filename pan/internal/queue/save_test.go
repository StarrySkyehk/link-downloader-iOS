package queue

import (
	"context"
	"encoding/json"
	"os"
	"pandl/internal/engine"
	"pandl/internal/fsutil"
	"path/filepath"
	"testing"
	"time"
)

type finishingDrive struct{ *blockedCleanup }

func (finishingDrive) Resolve(context.Context, json.RawMessage, bool) (*engine.Source, error) {
	return &engine.Source{Size: 3, Fetch: func(_ context.Context, path string, _ func(engine.FetchProgress)) error {
		return os.WriteFile(path, []byte("new"), 0600)
	}}, nil
}
func TestSaveBeforeFinish(t *testing.T) {
	dir := t.TempDir()
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(dir)})
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	r := finishingDrive{&blockedCleanup{started: make(chan struct{}), release: make(chan struct{}), swept: make(chan []json.RawMessage, 1)}}
	defer close(r.release)
	m.Register("xfer", r)
	m.Start()
	if err := os.WriteFile(filepath.Join(dir, "a.bin"), []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	v := addT(t, m, "a")
	select {
	case <-r.started:
	case <-time.After(5 * time.Second):
		t.Fatal("没有清理")
	}
	var saved struct {
		Tasks    []Task
		Cleanups []Cleanup
	}
	if err := fsutil.ReadJSON(m.tasksPath(), &saved); err != nil || len(saved.Tasks) != 1 || saved.Tasks[0].Status != StatusCompleted || saved.Tasks[0].ID != v.ID || len(saved.Cleanups) != 1 {
		t.Fatalf("清理时还没存好：%v %+v", err, saved)
	}
	if b, _ := os.ReadFile(filepath.Join(dir, "a.bin")); string(b) != "mine" {
		t.Fatal("用户文件被覆盖")
	}
	if b, _ := os.ReadFile(saved.Tasks[0].FilePath); string(b) != "new" {
		t.Fatal("成品丢失")
	}
}

func TestSaverRetries(t *testing.T) {
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	m.Start()
	defer m.Close()
	if err := os.Mkdir(m.tasksPath(), 0700); err != nil {
		t.Fatal(err)
	}
	m.mu.Lock()
	m.saveLocked()
	m.mu.Unlock()
	time.Sleep(100 * time.Millisecond)
	if err := os.Remove(m.tasksPath()); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if b, err := os.ReadFile(m.tasksPath()); err == nil && json.Valid(b) {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Error("恢复可写后仍没保存")
}

func TestRemoveManyRequiresSavedQueue(t *testing.T) {
	dir := t.TempDir()
	m := newManager(t, t.TempDir(), dir, newRecorder(), nil)
	defer m.Close()
	path := filepath.Join(dir, "mine")
	if err := os.WriteFile(path, []byte("user"), 0600); err != nil {
		t.Fatal(err)
	}
	m.mu.Lock()
	m.tasks["gone"] = &Task{ID: "gone", Status: StatusCompleted, FilePath: path}
	m.tasks["other"] = &Task{ID: "other", Status: StatusPaused}
	m.order = []string{"gone", "other"}
	m.mu.Unlock()
	if err := os.Mkdir(m.tasksPath(), 0700); err != nil {
		t.Fatal(err)
	}
	if err := m.RemoveMany(context.Background(), []string{"gone"}, false); err == nil {
		t.Error("保存失败却返回成功")
	}
	if err := os.Remove(m.tasksPath()); err != nil {
		t.Fatal(err)
	}
	if err := m.RemoveMany(context.Background(), []string{"gone"}, true); err != nil {
		t.Fatal(err)
	}
	var saved struct{ Tasks []Task }
	if err := fsutil.ReadJSON(m.tasksPath(), &saved); err != nil || len(saved.Tasks) != 1 || saved.Tasks[0].ID != "other" {
		t.Fatalf("重试没有保存剩余任务：%v %+v", err, saved.Tasks)
	}
	if b, err := os.ReadFile(path); err != nil || string(b) != "user" {
		t.Fatal("保留的文件被删除")
	}
}

func TestRemoveManyDoesNotConfirmBlockedJob(t *testing.T) {
	m := newManager(t, t.TempDir(), t.TempDir(), newRecorder(), nil)
	defer m.Close()
	_, cancel := context.WithCancelCause(context.Background())
	m.mu.Lock()
	m.tasks["busy"] = &Task{ID: "busy", Status: StatusRunning}
	m.jobs["busy"] = &job{cancel: cancel, done: make(chan struct{})}
	m.mu.Unlock()
	ctx, stop := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer stop()
	err := m.RemoveMany(ctx, []string{"busy"}, false)
	m.mu.Lock()
	delete(m.tasks, "busy")
	delete(m.jobs, "busy")
	m.mu.Unlock()
	if err == nil {
		t.Fatal("下载还没停止就回复移除成功")
	}
}
