// Package problem 为请求和队列提供相同的错误编号。提示文字只用于展示。
package problem

import (
	"context"
	"errors"
	"net"
	"os"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

const (
	Login        = "login_required"
	LoginExpired = "login_expired"
	API          = "api_required"
	Session      = "session_expired"
	Proxy        = "proxy"
)

type marked struct {
	code string
	error
}

func (e *marked) Unwrap() error         { return e.error }
func With(code string, err error) error { return &marked{code, err} }

func Code(err error) string {
	var tagged *marked
	var ne *engine.NetError
	var network net.Error
	var disk *engine.DiskWriteError
	var file *os.PathError
	var password *share.PasswordError
	var http *engine.HTTPError
	switch {
	case err == nil:
		return ""
	case errors.Is(err, context.Canceled):
		return "cancelled"
	case errors.As(err, &tagged):
		return tagged.code
	case errors.Is(err, account.ErrExpired):
		return LoginExpired
	case account.NeedsLogin(err):
		return Login
	case errors.Is(err, share.ErrNotFound):
		return "not_found"
	case errors.As(err, &password):
		return "password_required"
	case errors.Is(err, engine.ErrFull):
		return "cloud_full"
	case errors.As(err, &disk):
		if disk.Full {
			return "disk_full"
		}
		return "disk_write"
	case errors.As(err, &file):
		// syscall.Errno 也实现了 net.Error，文件错误必须先判断。
		return "file"
	case errors.As(err, &ne) && ne.Proxy:
		return Proxy
	case errors.As(err, &http):
		return "http"
	case errors.As(err, &network) || ne != nil:
		return "network"
	default:
		return "other"
	}
}
