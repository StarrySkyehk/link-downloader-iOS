package queue

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// 2.8.1 的代码审计（2026-12-13）里引擎的那一条（G1），别的 15 条在 tools/test_audit_281.py。

// 下完以后，用户在当初的临时路径（文件名.pandl）上放了自己的文件夹：只移除记录、不删文件时，不能动它。
func TestAuditCompletedRemoval(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), nil)
	defer m.Close()
	srv := httptest.NewServer(&fileServer{data: randBytes(32 << 10), name: "movie.bin"})
	defer srv.Close()

	v := addURL(t, m, srv.URL+"/first")
	waitFor(t, "下载完成", func() bool { return status(m, v.ID) == StatusCompleted })
	v, err := m.Get(v.ID)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(v.FilePath) != dl {
		t.Fatalf("没有下到指定的文件夹：%s", v.FilePath)
	}
	folder := v.FilePath + partialExt
	if err := os.Mkdir(folder, 0o700); err != nil {
		t.Fatal(err)
	}
	note := filepath.Join(folder, "user-note.txt")
	if err := os.WriteFile(note, []byte("test"), 0o600); err != nil {
		t.Fatal(err)
	}

	if err := m.Remove(v.ID, false); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(v.FilePath); err != nil {
		t.Fatalf("只移除记录，下好的文件应该还在：%v", err)
	}
	content, err := os.ReadFile(note)
	if err != nil || string(content) != "test" {
		t.Fatalf("用户自己放的文件被删了：%v", err)
	}
}

func TestAuditTorrentSelectedOnly(t *testing.T) {
	dl, data := t.TempDir(), t.TempDir()
	m := newManager(t, data, dl, newRecorder(), nil)
	defer m.Close()
	m.Register("folder", &folderResolver{files: map[string][]byte{"sub/a.bin": []byte("a"), "old/b.bin": []byte("b")}})
	v, err := m.Add(AddRequest{Provider: "folder", Source: json.RawMessage(`{}`), Name: "test", Size: 2})
	if err != nil {
		t.Fatal(err)
	}
	waitFor(t, "下载完成", func() bool { return status(m, v.ID) == StatusCompleted })
	g, _ := m.Get(v.ID)
	m.Close()
	mine := filepath.Join(g.FilePath, "old", "b.bin")
	note := filepath.Join(g.FilePath, "sub", "other.txt")
	for _, p := range []string{mine, note, g.FilePath + partialExt} {
		if err := os.WriteFile(p, []byte("user"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	again := newManager(t, data, dl, newRecorder(), nil)
	defer again.Close()
	if err := again.Remove(v.ID, true); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{mine, note, g.FilePath + partialExt} {
		sameFile(t, p, []byte("user"))
	}
	if _, err := os.Stat(filepath.Join(g.FilePath, "sub", "a.bin")); !os.IsNotExist(err) {
		t.Fatal("未删除原来下载的文件")
	}
}

func TestAuditReplacedSingleFile(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), nil)
	defer m.Close()
	srv := httptest.NewServer(&fileServer{data: randBytes(1024), name: "v.bin"})
	defer srv.Close()
	v := addURL(t, m, srv.URL+"/v.bin")
	waitFor(t, "下载完成", func() bool { return status(m, v.ID) == StatusCompleted })
	g, _ := m.Get(v.ID)
	backup := g.FilePath + ".moved"
	info, err := os.Stat(g.FilePath)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(g.FilePath, backup); err != nil {
		t.Fatal(err)
	}
	b := randBytes(1024)
	if err := os.WriteFile(g.FilePath, b, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(g.FilePath, info.ModTime(), info.ModTime()); err != nil {
		t.Fatal(err)
	}
	if err := m.Remove(v.ID, true); err != nil {
		t.Fatal(err)
	}
	sameFile(t, g.FilePath, b)
}

func TestAuditUnknownTaskHasNoOwnership(t *testing.T) {
	base := t.TempDir()
	m := newManager(t, t.TempDir(), base, newRecorder(), nil)
	defer m.Close()
	name := filepath.Join(base, "note")
	for _, p := range []string{name, name + partialExt} {
		if err := os.WriteFile(p, []byte("keep"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	for _, done := range []bool{true, false} {
		m.mu.Lock()
		m.removeLocked(&Task{ID: "old", Provider: "direct", FilePath: name}, done, true)
		m.mu.Unlock()
	}
	sameFile(t, name, []byte("keep"))
	sameFile(t, name+partialExt, []byte("keep"))
}

func TestAuditReplacedPartialOnResume(t *testing.T) {
	fs := &fileServer{data: randBytes(16 << 20), slow: 10 * time.Millisecond}
	srv := httptest.NewServer(fs)
	defer srv.Close()
	data, dl := t.TempDir(), t.TempDir()
	m := newManager(t, data, dl, newRecorder(), nil)
	defer m.Close()
	v := addURL(t, m, srv.URL+"/file.bin")
	waitFor(t, "开始有进度", func() bool { g, _ := m.Get(v.ID); return g.Downloaded > 256<<10 })
	if err := m.Pause(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "暂停", func() bool { return status(m, v.ID) == StatusPaused })
	g, _ := m.Get(v.ID)
	m.Close()
	partial := g.FilePath + partialExt
	original, err := os.ReadFile(partial)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(partial, partial+".moved"); err != nil {
		t.Fatal(err)
	}
	user := randBytes(len(original))
	if err := os.WriteFile(partial, user, 0600); err != nil {
		t.Fatal(err)
	}
	fs.setSlow(0)
	again := newManager(t, data, dl, newRecorder(), nil)
	defer again.Close()
	if err := again.Resume(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "变动后停止", func() bool {
		s := status(again, v.ID)
		return s == StatusFailed || s == StatusCompleted
	})
	g, _ = again.Get(v.ID)
	if g.Status != StatusFailed || !strings.Contains(g.Error, "已变动") {
		t.Errorf("应停止并说明文件已变动，实际 %s %s", g.Status, g.Error)
	}
	if err := again.Remove(v.ID, true); err != nil {
		t.Fatal(err)
	}
	sameFile(t, partial, user)
	sameFile(t, partial+".moved", original)
}
