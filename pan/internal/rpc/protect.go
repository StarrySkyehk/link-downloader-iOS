package rpc

import (
	"encoding/hex"
	"errors"
	"os"

	"pandl/internal/account"
)

// KeyProtectorFromEnv 没有设置密钥时只有 Windows 能用本机 DPAPI。
func KeyProtectorFromEnv() (account.Protector, error) {
	s := os.Getenv("PAN_ENGINE_KEY")
	if s == "" {
		if account.DefaultProtector() == nil {
			return nil, errors.New("未取得账号加密密钥")
		}
		return nil, nil
	}
	os.Unsetenv("PAN_ENGINE_KEY")
	return KeyProtectorFromHex(s)
}

// KeyProtectorFromHex 从 64 位十六进制密钥构造 AES-256-GCM 加密器；空字符串返回 nil。
func KeyProtectorFromHex(s string) (account.Protector, error) {
	if s == "" {
		return nil, nil
	}
	key, err := hex.DecodeString(s)
	if err != nil || len(key) != 32 {
		return nil, errors.New("PAN_ENGINE_KEY 格式不对")
	}
	return account.NewKeyProtector(key)
}
