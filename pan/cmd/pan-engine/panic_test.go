package main

import (
	"bufio"
	"bytes"
	"context"
	"pandl/internal/core"
	"strings"
	"testing"
)

func TestRequestPanic(t *testing.T) {
	var b bytes.Buffer
	s := &server{core: &core.Core{}, out: &writer{w: bufio.NewWriter(&b)}, base: context.Background(), inflight: map[int64]context.CancelFunc{}}
	s.handle(request{ID: 1, Method: "listTasks"})
	s.handle(request{ID: 2, Method: "ping"})
	if len(s.inflight) != 0 || !strings.Contains(b.String(), `"error"`) || !strings.Contains(b.String(), `"result"`) {
		t.Fatal(b.String())
	}
}
