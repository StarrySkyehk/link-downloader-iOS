package fsutil

import (
	"os"
	"path/filepath"
	"testing"
)

func TestAtomicNeighbor(t *testing.T) {
	p := filepath.Join(t.TempDir(), "a")
	if err := os.WriteFile(p+".tmp", []byte("user"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := WriteFileAtomic(p, []byte("new")); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(p + ".tmp"); string(b) != "user" {
		t.Fatal("同名文件被改")
	}
	if b, _ := os.ReadFile(p); string(b) != "new" {
		t.Fatal("保存失败")
	}
}
