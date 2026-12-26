package xunlei

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"testing"

	"pandl/internal/account"
	"pandl/internal/share"
)

type sink func(Request)

func (f sink) XunleiWeb(q Request) { f(q) }

func testProvider(t *testing.T, respond func(Request) Result) *Provider {
	t.Helper()
	key, err := account.NewKeyProtector(make([]byte, 32))
	if err != nil {
		t.Fatal(err)
	}
	store, err := account.Open(filepath.Join(t.TempDir(), "accounts.dat"), key)
	if err != nil {
		t.Fatal(err)
	}
	var p *Provider
	p = New(store, sink(func(q Request) { p.Reply(q.ID, respond(q)) }), key)
	return p
}

func TestShareAndDownload(t *testing.T) {
	file := File{ID: "file1", Kind: "drive#file", Name: "sample.bin", Size: "3796725642"}
	profile := strings.Repeat("a", 32)
	answer := Result{Status: "OK", File: file, URL: "https://dl.xunlei.com/path?auth=temporary"}
	p := testProvider(t, func(q Request) Result {
		switch q.Op {
		case "list":
			if q.Folder == "" {
				return Result{Status: "OK", Files: []File{{ID: "dir1", Kind: "drive#folder", Name: "folder"}}}
			}
			return Result{Status: "OK", Files: []File{file}}
		case "account":
			return Result{UID: "111"}
		case "link":
			if q.Owner != "111" || q.Profile != profile || q.FileID != file.ID || q.Folder != "dir1" {
				t.Fatal("错误文件或用户")
			}
			return answer
		}
		t.Fatal("多余的请求")
		return Result{}
	})
	ctx := context.Background()
	s, err := p.Open(ctx, share.Link{ID: "SharedDoc"}, "abcd")
	if err != nil || s.DownloadNote() == "" {
		t.Fatal(err)
	}
	if _, err = s.List(ctx, "other"); err == nil {
		t.Fatal("未知文件夹")
	}
	list, err := s.List(ctx, "dir1")
	if err != nil || len(list) != 1 || list[0].Size != 3796725642 {
		t.Fatal(list, err)
	}
	src, err := s.TaskSource(list[0])
	if err != nil {
		t.Fatal(err)
	}
	if _, err = p.Resolve(ctx, src, false); !account.NeedsLogin(err) {
		t.Fatal("未登录", err)
	}
	a, err := p.LoginToken(ctx, profile)
	if err != nil || p.accounts.Put(*a) != nil {
		t.Fatal(err)
	}
	src, err = s.TaskSource(list[0])
	if err != nil || strings.Contains(string(src), profile) || strings.Contains(string(src), "temporary") {
		t.Fatal("任务含有网页登录数据", err)
	}
	got, err := p.Resolve(ctx, src, false)
	if err != nil || got.Size != list[0].Size || got.URL != answer.URL {
		t.Fatal(err)
	}
	answer.File.Size = "8"
	if _, err = p.Resolve(ctx, src, false); err == nil {
		t.Fatal("不允许替换文件")
	}
	answer.File = file
	for _, href := range []string{"https://xunlei.com.example.org/f", "https://user@dl.xunlei.com/f", "http://127.0.0.1/f", ""} {
		answer.URL = href
		if _, err = p.Resolve(ctx, src, false); err == nil {
			t.Fatal("错误下载地址", href)
		}
	}
}

func TestPasswordPagesAndCancellation(t *testing.T) {
	var status string
	p := testProvider(t, func(q Request) Result {
		return Result{Status: status, Next: "stuck", Files: []File{}}
	})
	link := share.Link{ID: "TestFile"}
	for _, code := range []string{"", "abcd"} {
		status = "PASS_CODE_EMPTY"
		if code != "" {
			status = "PASS_CODE_ERROR"
		}
		_, err := p.Open(context.Background(), link, code)
		var pe *share.PasswordError
		if !errors.As(err, &pe) || pe.Wrong != (code != "") {
			t.Fatal(err)
		}
	}
	for _, status = range []string{"EXPIRED", "OK", "UNKNOWN"} {
		if _, err := p.Open(context.Background(), link, ""); err == nil {
			t.Fatal(status)
		}
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := p.Open(ctx, link, ""); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	if _, err := p.Resolve(ctx, json.RawMessage("{}"), false); err == nil {
		t.Fatal("无效任务")
	}
}
