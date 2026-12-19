package main

import (
	"runtime"
	"strings"
	"testing"
)

func TestRequireLoginKey(t *testing.T) {
	t.Setenv("PAN_ENGINE_KEY", "")
	if _, err := keyProtectorFromEnv(); (err == nil) != (runtime.GOOS == "windows") {
		t.Fatal("只有 Windows 用系统密钥")
	}
	t.Setenv("PAN_ENGINE_KEY", "invalid")
	if _, err := keyProtectorFromEnv(); err == nil {
		t.Fatal("放过了无效密钥")
	}
	t.Setenv("PAN_ENGINE_KEY", strings.Repeat("ab", 32))
	p, err := keyProtectorFromEnv()
	if err != nil || p == nil {
		t.Fatal("拒绝了有效密钥")
	}
	b, err := p.Protect([]byte("fixture"))
	if err != nil || strings.Contains(string(b), "fixture") {
		t.Fatal("没有加密")
	}
	if a, err := p.Unprotect(b); err != nil || string(a) != "fixture" {
		t.Fatal("不能解密")
	}
}
