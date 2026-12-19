package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"syscall"
	"testing"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/provider/telegram"
	"pandl/internal/share"
)

func TestReplyCode(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{context.Canceled, "cancelled"},
		{fmt.Errorf("wrapped: %w", telegram.ErrSessionExpired), "session_expired"},
		{telegram.ErrNotLoggedIn, "login_required"},
		{telegram.ErrNoAPI, "api_required"},
		{account.ErrExpired, "login_expired"},
		{share.ErrNotFound, "not_found"},
		{&engine.FullError{}, "cloud_full"},
		{engine.WriteError(&os.PathError{Op: "write", Err: syscall.ENOSPC}), "disk_full"},
		{engine.WriteError(syscall.EIO), "disk_write"},
		{&os.PathError{Op: "open", Err: syscall.EACCES}, "file"},
		{&url.Error{Op: "Get", URL: "https://mega.nz/f", Err: errors.New("down")}, "proxy"},
		{errors.New("请先登录，过期，代理"), "other"},
		{nil, ""},
	} {
		var buf bytes.Buffer
		s := server{out: &writer{w: bufio.NewWriter(&buf)}}
		s.reply(1, true, tc.err)
		var msg map[string]any
		if err := json.Unmarshal(buf.Bytes(), &msg); err != nil {
			t.Fatal(err)
		}
		if tc.err == nil {
			if msg["code"] != nil || msg["error"] != nil || msg["result"] != true {
				t.Error(msg)
			}
		} else if msg["code"] != tc.want || msg["error"] == nil || msg["error"] == "" {
			t.Errorf("%s: %v", tc.want, msg)
		}
	}
}
