package core

import (
	"testing"
	"time"
)

func TestCloseDeadline(t *testing.T) {
	c, _ := newTestCore(t)
	if !c.begin() {
		t.Fatal("cannot begin")
	}
	done := make(chan struct{})
	go func() { c.Close(); close(done) }()
	defer func() { c.asks.Done(); <-done }()
	select {
	case <-done:
	case <-time.After(7 * time.Second):
		t.Fatal("等待卡住的请求超过 7 秒")
	}
}
