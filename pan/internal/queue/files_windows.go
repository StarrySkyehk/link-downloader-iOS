package queue

import (
	"fmt"
	"os"
	"syscall"
)

func fileID(f *os.File, _ os.FileInfo) string {
	var data syscall.ByHandleFileInformation
	if syscall.GetFileInformationByHandle(syscall.Handle(f.Fd()), &data) != nil {
		return ""
	}
	return fmt.Sprintf("%x:%x", data.VolumeSerialNumber, uint64(data.FileIndexHigh)<<32|uint64(data.FileIndexLow))
}
