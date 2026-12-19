package engine

import (
	"errors"
	"os"
	"strings"
	"syscall"
	"testing"
)

func TestDiskMessages(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{{syscall.ENOSPC, "磁盘空间不足"}, {syscall.EFBIG, "文件太大"}, {syscall.EIO, "写入"}} {
		cause := &os.PathError{Op: "truncate", Path: "test.bin", Err: tc.err}
		err := Friendly(Permanent(cause))
		if !strings.Contains(err.Error(), tc.want) || !errors.Is(err, tc.err) || !IsPermanent(err) {
			t.Errorf("%s 误报为 %v", tc.want, err)
		}
	}
}
