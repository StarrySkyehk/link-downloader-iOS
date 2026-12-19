package account

import (
	"bytes"
	"encoding/base64"
	"errors"
	"fmt"
	"os"
	"strings"
)

// ErrPreserved 表示原件已另存，现在可以从空表开始。读盘或备份失败则不能再写。
var ErrPreserved = errors.New("无法读取，已备份原件，请重新登录")

// ReadLogin 只接受完整的密文和记录。decode 在临时变量里解码，成功才换到正式存储里。
func ReadLogin(path, magic, label string, prot Protector, decode func([]byte) bool) error {
	info, err := os.Lstat(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil || !info.Mode().IsRegular() || prot == nil {
		return fmt.Errorf("%s暂时无法读取，已停止写入", label)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("%s暂时无法读取，已停止写入", label)
	}
	if encoded, ok := strings.CutPrefix(strings.TrimSpace(string(data)), magic); ok {
		if raw, e := base64.StdEncoding.DecodeString(encoded); e == nil {
			if plain, e := prot.Unprotect(raw); e == nil && decode(plain) {
				return nil
			}
		}
	}
	if err := preserveLogin(path, info, data); err != nil {
		return fmt.Errorf("%s无法备份，已停止写入", label)
	}
	return fmt.Errorf("%s%w", label, ErrPreserved)
}

// 先给原文件加一个不会覆盖旧备份的名字，再去掉原名。引擎已经独占数据目录。
func preserveLogin(path string, info os.FileInfo, data []byte) error {
	for i := 0; i < 1000; i++ {
		dst := path + ".broken"
		if i > 0 {
			dst = fmt.Sprintf("%s.broken.%d", path, i)
		}
		err := os.Link(path, dst)
		if errors.Is(err, os.ErrExist) {
			continue
		}
		if err != nil {
			return err
		}
		backup, err := os.Lstat(dst)
		if err != nil || !os.SameFile(info, backup) {
			return errors.New("原件已变动")
		}
		b, err := os.ReadFile(dst)
		current, statErr := os.Lstat(path)
		if err != nil || statErr != nil || !os.SameFile(current, backup) || !bytes.Equal(b, data) {
			return errors.New("原件已变动")
		}
		return os.Remove(path)
	}
	return os.ErrExist
}
