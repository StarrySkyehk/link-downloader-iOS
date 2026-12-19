package telegram

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestBrokenTelegram(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "telegram.dat")
	other := filepath.Join(dir, "accounts.dat")
	if err := os.WriteFile(other, []byte("another login"), 0600); err != nil {
		t.Fatal(err)
	}
	// JSON 的前半段能读，后半段报错，不能把前面的字段带到新账号里。
	corrupt := storeMagic + "eyJhcGlJZCI6NDIsInBlZXJzIjoxfQ=="
	if err := os.WriteFile(path, []byte(corrupt), 0600); err != nil {
		t.Fatal(err)
	}
	s, err := openStore(path, plain{})
	if err == nil || s == nil || !strings.Contains(err.Error(), "备份") {
		t.Errorf("没提示备份：%v", err)
	}
	if s == nil {
		return
	}
	if s.st.APIID != 0 {
		t.Error("坏登录被部分恢复")
	}
	if err := s.StoreSession(context.Background(), []byte("synthetic")); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(path + ".broken"); string(b) != corrupt {
		t.Error("原件被覆盖")
	}
	if b, _ := os.ReadFile(other); string(b) != "another login" {
		t.Error("动了别的登录")
	}
	if err := os.Mkdir(path+"-dir", 0700); err != nil {
		t.Fatal(err)
	}
	if s, err := openStore(path+"-dir", plain{}); s != nil || err == nil {
		t.Error("读取失败仍放行了写入")
	}
}
