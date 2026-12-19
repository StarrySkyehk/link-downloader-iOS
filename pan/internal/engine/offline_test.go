package engine

import (
	"context"
	"io"
	"net"
	"path/filepath"
	"sync/atomic"
	"syscall"
	"testing"
)

func TestNoNetworkDoesNotSpendRetries(t *testing.T) {
	var count atomic.Int32
	src := &Source{Size: 4, Open: func(context.Context, int64, int64) (io.ReadCloser, error) {
		count.Add(1)
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: syscall.ENETUNREACH}
	}}
	d := New(Options{Path: filepath.Join(t.TempDir(), "x"), MaxRetries: 1}, func(context.Context, bool) (*Source, error) { return src, nil }, State{})
	err := d.Run(context.Background())
	if err == nil || count.Load() != 1 {
		t.Fatalf("应交给队列等待网络，实际连接 %d 次，%v", count.Load(), err)
	}
}

func TestRefusalIsNotOffline(t *testing.T) {
	for _, err := range []error{&HTTPError{Code: 403}, &HTTPError{Code: 503}, context.DeadlineExceeded, syscall.ECONNREFUSED, &net.DNSError{IsNotFound: true}, Permanent(syscall.ENETUNREACH), &net.OpError{Op: "proxyconnect", Err: syscall.EHOSTUNREACH}} {
		if Offline(err) {
			t.Errorf("不应挂起队列 %v", err)
		}
	}
	for _, err := range []error{syscall.ENETDOWN, &net.DNSError{IsTimeout: true}, syscall.EHOSTUNREACH} {
		if !Offline(err) {
			t.Errorf("未认出断网 %v", err)
		}
	}
}

func TestTimeoutClassification(t *testing.T) {
	for _, err := range []error{syscall.ECONNREFUSED, &HTTPError{Code: 429}, &HTTPError{Code: 403}, ErrCorrupted, Permanent(context.DeadlineExceeded), &RefreshError{Err: context.DeadlineExceeded}, &net.OpError{Op: "proxyconnect", Err: context.DeadlineExceeded}} {
		if NetworkTimeout(err) {
			t.Errorf("误判 %v", err)
		}
	}
	if !NetworkTimeout(context.DeadlineExceeded) || !NetworkTimeout(errStall) {
		t.Fatal("漏掉超时")
	}
}
