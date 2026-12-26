package engine

import (
	"context"
	"crypto/sha1"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"strings"
)

// VerifyGCID 返回按 GCID 校验下载文件的函数，want 是 40 位十六进制，不区分大小写。
func VerifyGCID(want string) func(ctx context.Context, path string) error {
	want = strings.TrimSpace(want)
	return func(ctx context.Context, path string) error {
		f, err := os.Open(path)
		if err != nil {
			return err
		}
		defer f.Close()
		st, err := f.Stat()
		if err != nil {
			return err
		}
		got, err := gcid(ctx, f, st.Size())
		if err != nil {
			return err
		}
		if !strings.EqualFold(got, want) {
			return errors.New("文件校验失败（GCID 不一致）")
		}
		return nil
	}
}

// GCID 先分块计算 SHA1，再把各块的摘要拼起来计算一次 SHA1。
func gcid(ctx context.Context, r io.Reader, size int64) (string, error) {
	block := int64(256 << 10)
	for float64(size)/float64(block) > 512 && block < 2<<20 {
		block <<= 1
	}
	all := sha1.New()
	buf := make([]byte, block)
	for {
		if err := ctx.Err(); err != nil {
			return "", err
		}
		n, err := io.ReadFull(r, buf)
		if n > 0 {
			sum := sha1.Sum(buf[:n])
			all.Write(sum[:])
		}
		if err == io.EOF || err == io.ErrUnexpectedEOF {
			return hex.EncodeToString(all.Sum(nil)), nil
		}
		if err != nil {
			return "", err
		}
	}
}
