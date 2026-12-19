package queue

import (
	"os"
	"pandl/internal/config"
	"path/filepath"
	"testing"
)

func TestMixedTasks(t *testing.T) {
	d := t.TempDir()
	path := filepath.Join(d, "tasks.json")
	raw := []byte(`{"tasks":[{"id":"a","status":"paused","name":"keep","future":1},null,{"id":"b","status":"what"},{"id":"a","status":"running"},{"id":"bad","size":"?"},{"id":"c","status":"running"}]}`)
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path+".broken", []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(d, "settings.json"), []byte(`{"maxConcurrent":6,"proxy":[],"speedLimitKB":null}`), 0600); err != nil {
		t.Fatal(err)
	}
	m, err := New(Options{DataDir: d, Defaults: config.Defaults(d)})
	if err != nil {
		t.Fatal(err)
	}
	got := m.List()
	m.Close()
	if len(got) != 2 || got[0].Name != "keep" || got[0].Status != StatusPaused || got[1].ID != "c" || got[1].Status != StatusQueued {
		t.Errorf("tasks: %+v", got)
	}
	if m.Settings().MaxConcurrent != 6 {
		t.Error("lost valid setting")
	}
	if b, _ := os.ReadFile(path + ".broken"); string(b) != "mine" {
		t.Error("replaced other file")
	}
	backups, _ := filepath.Glob(path + ".broken*")
	for _, p := range backups {
		if b, _ := os.ReadFile(p); string(b) == string(raw) {
			return
		}
	}
	t.Error("no backup")
}

func TestLegacyTaskKeys(t *testing.T) {
	for _, test := range []struct {
		name, raw       string
		tasks, cleanups int
		backup          bool
	}{
		{"legacy", `{"Tasks":[{"id":"a","status":"paused"}],"Cleanups":[{"provider":"fake","source":1}]}`, 1, 1, false},
		{"unknown", `{"other":[{"id":"keep"}]}`, 0, 0, true},
		{"duplicate", `{"tasks":[{"id":"a","status":"paused"}],"Tasks":[]}`, 1, 0, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			d := t.TempDir()
			p := filepath.Join(d, "tasks.json")
			if err := os.WriteFile(p, []byte(test.raw), 0600); err != nil {
				t.Fatal(err)
			}
			m, err := New(Options{DataDir: d, Defaults: config.Defaults(d)})
			if err != nil {
				t.Fatal(err)
			}
			got, pending := m.List(), m.PendingCleanups()
			m.Close()
			if len(got) != test.tasks || pending != test.cleanups || (len(got) > 0 && got[0].ID != "a") {
				t.Errorf("恢复任务 %+v，待清理 %d", got, pending)
			}
			backups, _ := filepath.Glob(p + ".broken*")
			if test.backup != (len(backups) > 0) {
				t.Fatalf("备份不符 %v", backups)
			}
			for _, path := range backups {
				if b, _ := os.ReadFile(path); string(b) != test.raw {
					t.Fatal("原件变动")
				}
			}
		})
	}
}
