package fsutil

import (
	"path/filepath"
	"strings"
	"testing"
	"unicode/utf8"
)

func TestSanitizeStableAfterCropping(t *testing.T) {
	long := strings.Repeat("扩", 75)
	for name, expected := range map[string]string{
		"": "download", "... ": "download", "." + long: "download", "..." + long: "download", "a." + long: "a", "a. ." + long: "a",
		"CON" + strings.Repeat(" ", 197) + "x":     "_CON",
		"AUX" + strings.Repeat(" ", 193) + "x.mp4": "_AUX" + strings.Repeat(" ", 192) + ".mp4",
		"CON": "_CON", "NuL.MP4": "_NuL.MP4", "COM1.part.txt": "_COM1.part.txt", "NUL .txt": "_NUL .txt",
		"文件　.　.": "文件", "视频.mp4": "视频.mp4", strings.Repeat("a", 196) + ".mp4": strings.Repeat("a", 196) + ".mp4",
		long + ".mp4": strings.Repeat("扩", 65) + ".mp4", strings.Repeat("a", 199) + ". .mp4": strings.Repeat("a", 196) + ".mp4",
		strings.Repeat("a", 199) + ".." + long: strings.Repeat("a", 199),
	} {
		got := SanitizeName(name)
		if got != expected || !utf8.ValidString(got) || len(got) > 200 || got == "" || filepath.Base(got) != got || SanitizeName(got) != got {
			t.Errorf("清理 %.15q 得 %.18q，预期 %.18q", name, got, expected)
		}
	}
}
