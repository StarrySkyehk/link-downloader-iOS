package fsutil

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"unicode/utf8"
)

func TestSanitizeBounds(t *testing.T) {
	for name, want := range map[string]string{"con.mp4": "_con.mp4", "A:B/?. ": "A_B__", " ... ": "download", "音\n乐": "音_乐"} {
		if got := SanitizeName(name); got != want {
			t.Errorf("SanitizeName(%q) = %q，期望 %q", name, got, want)
		}
	}
	got := SanitizeName(strings.Repeat("音乐", 80) + ".flac")
	if !utf8.ValidString(got) || len(got) > 200 || !strings.HasSuffix(got, ".flac") {
		t.Fatalf("长中文文件名丢失扩展名、超长或截断了字符：%q", got)
	}
}

func checkNeighbor(t *testing.T, p string) {
	t.Helper()
	if b, err := os.ReadFile(p); err != nil || string(b) != "original" {
		t.Fatalf("不应改动 %s：%q，%v", p, b, err)
	}
}

func TestJSONReplacement(t *testing.T) {
	dir := t.TempDir()
	target := filepath.Join(dir, "a.json")
	other := filepath.Join(dir, "b.json")
	mine := target + ".tmp-personal"
	var values []string
	if !errors.Is(ReadJSON(target, &values), os.ErrNotExist) {
		t.Fatal("文件不存在应和文件损坏区分开")
	}
	for _, p := range []string{target, other, mine} {
		if err := os.WriteFile(p, []byte("original"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if ReadJSON(target, &values) == nil || WriteJSON(target, make(chan int)) == nil {
		t.Fatal("损坏的数据或无法编码的值应报错")
	}
	checkNeighbor(t, target)
	if err := WriteJSON(target, []string{"中文"}); err != nil {
		t.Fatal(err)
	}
	if err := ReadJSON(target, &values); err != nil || len(values) != 1 || values[0] != "中文" {
		t.Fatalf("改写后读回内容不符：%v %v", values, err)
	}
	checkNeighbor(t, other)
	checkNeighbor(t, mine)
}

func TestFailedRenameCleansOwnTemp(t *testing.T) {
	dir := t.TempDir()
	dest := filepath.Join(dir, "existing")
	if err := os.Mkdir(dest, 0700); err != nil {
		t.Fatal(err)
	}
	other := filepath.Join(dest, "task")
	mine := dest + ".tmp-personal"
	for _, p := range []string{other, mine} {
		if err := os.WriteFile(p, []byte("original"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if WriteFileAtomic(dest, []byte("new")) == nil {
		t.Fatal("不能把文件覆盖到已有目录")
	}
	checkNeighbor(t, other)
	checkNeighbor(t, mine)
	if entries, err := os.ReadDir(dir); err != nil || len(entries) != 2 {
		t.Fatalf("写入失败留下了临时文件：%v %v", entries, err)
	}
}
