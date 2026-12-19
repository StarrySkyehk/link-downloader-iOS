//go:build !windows

package queue

import (
	"fmt"
	"os"
	"syscall"
)

func fileID(_ *os.File, st os.FileInfo) string {
	data, ok := st.Sys().(*syscall.Stat_t)
	if !ok || data.Ino == 0 {
		return ""
	}
	return fmt.Sprintf("%x:%x", data.Dev, data.Ino)
}
