//go:build !windows

package account

// 非 Windows 平台必须由外壳提供密钥。单独调用存储库时没有密钥只放内存。
func DefaultProtector() Protector { return nil }
