package account

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

type testCipher struct{}

func (testCipher) Protect(b []byte) ([]byte, error)   { return b, nil }
func (testCipher) Unprotect(b []byte) ([]byte, error) { return b, nil }

func TestBrokenLoginPreserved(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "accounts.dat")
	old := map[string]string{path + ".broken": "older", filepath.Join(dir, "tasks.json"): "other task", filepath.Join(dir, "mine.txt"): "personal"}
	for name, data := range old {
		if err := os.WriteFile(name, []byte(data), 0600); err != nil {
			t.Fatal(err)
		}
	}
	for _, bad := range []string{"bad login", fileMagic + "!!!!", fileMagic + "bnVsbA=="} {
		if err := os.WriteFile(path, []byte(bad), 0600); err != nil {
			t.Fatal(err)
		}
		s, err := Open(path, testCipher{})
		if err == nil || s == nil || !strings.Contains(err.Error(), "备份") {
			t.Errorf("需要提示和空登录表，得到 %v", err)
		}
		if s == nil {
			continue
		}
		if err := s.Put(Account{Provider: "example"}); err != nil {
			t.Fatal(err)
		}
		names, _ := filepath.Glob(path + ".broken*")
		found := false
		for _, name := range names {
			b, _ := os.ReadFile(name)
			if string(b) == bad {
				old[name] = bad
				found = true
			}
		}
		if !found {
			t.Error("保存新登录覆盖了坏文件")
		}
		for name, data := range old {
			b, _ := os.ReadFile(name)
			if string(b) != data {
				t.Fatal("别的文件有变化", filepath.Base(name))
			}
		}
	}
}

func TestMissingLoginKey(t *testing.T) {
	if runtime.GOOS == "windows" {
		return
	}
	path := filepath.Join(t.TempDir(), "accounts.dat")
	s, err := Open(path, nil)
	if err == nil && s != nil {
		if err := s.Put(Account{Provider: "test", Token: "fake"}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("没密钥仍然保存了登录")
	}
	if err := os.WriteFile(path, []byte("existing"), 0600); err != nil {
		t.Fatal(err)
	}
	if s, _ := Open(path, nil); s != nil {
		t.Fatal("无密钥时打开了原件")
	}
	if b, _ := os.ReadFile(path); string(b) != "existing" {
		t.Fatal("无密钥也动了原件")
	}
}

func TestWrongKeyAndFailedBackup(t *testing.T) {
	path := filepath.Join(t.TempDir(), "accounts.dat")
	key := make([]byte, 32)
	p, _ := NewKeyProtector(key)
	s, err := Open(path, p)
	if err != nil {
		t.Fatal(err)
	}
	if err = s.Put(Account{Provider: "test", Token: "sample-only"}); err != nil {
		t.Fatal(err)
	}
	original, _ := os.ReadFile(path)
	key[2]++
	other, _ := NewKeyProtector(key)
	next, err := Open(path, other)
	if !errors.Is(err, ErrPreserved) || next == nil || len(next.List()) != 0 {
		t.Fatal("错误的密钥不应当能打开登录")
	}
	if b, _ := os.ReadFile(path + ".broken"); !bytes.Equal(b, original) {
		t.Fatal("备份与原件不同")
	}
	if err = next.Put(Account{Provider: "new"}); err != nil {
		t.Fatal(err)
	}
	prev, err := Open(path+".broken", p)
	if err != nil {
		t.Fatal(err)
	}
	if a, ok := prev.Get("test"); !ok || a.Token != "sample-only" {
		t.Fatal("原密钥无法打开旧登录")
	}

	// 文件名还允许原件，追加 .broken 已经超长。不能继续写入。
	long := filepath.Join(t.TempDir(), strings.Repeat("z", 254))
	if err = os.WriteFile(long, []byte("corrupt"), 0600); err != nil {
		t.Fatal(err)
	}
	if s, err = Open(long, p); s != nil || err == nil || errors.Is(err, ErrPreserved) {
		t.Fatal("备份失败仍然继续")
	}
	if b, _ := os.ReadFile(long); string(b) != "corrupt" {
		t.Fatal("原件丢失")
	}
}
