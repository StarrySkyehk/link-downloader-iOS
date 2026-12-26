package queue

import (
	"bytes"
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"pandl/internal/engine"
	"pandl/internal/share"
)

// 只模拟传输层的回调。和真正的 HTTP 客户端一样让下载器拿到带地址的 *url.Error。
type failedQuarkHandshake struct{}

func (failedQuarkHandshake) RoundTrip(r *http.Request) (*http.Response, error) {
	if trace := httptrace.ContextClientTrace(r.Context()); trace != nil && trace.TLSHandshakeDone != nil {
		trace.TLSHandshakeDone(tls.ConnectionState{}, io.EOF)
	}
	return nil, io.EOF
}

func captureFailureLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var b bytes.Buffer
	original, flags, prefix := log.Writer(), log.Flags(), log.Prefix()
	log.SetOutput(&b)
	log.SetFlags(0)
	log.SetPrefix("")
	t.Cleanup(func() { log.SetOutput(original); log.SetFlags(flags); log.SetPrefix(prefix) })
	return &b
}

func TestQuarkHandshakeLogSurvivesRetry(t *testing.T) {
	output := captureFailureLog(t)
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	client := &http.Client{Transport: failedQuarkHandshake{}}
	d := engine.New(engine.Options{Client: client, Path: filepath.Join(t.TempDir(), "private.bin"), MaxRetries: 1}, func(context.Context, bool) (*engine.Source, error) {
		return &engine.Source{URL: "https://dl-test.drive.quark.cn/private/name.bin?token=secret&pwd=hidden", Size: 8}, nil
	}, engine.State{})
	err := d.Run(ctx)
	if !errors.Is(err, io.EOF) || engine.Friendly(err) != err {
		t.Fatal("未覆盖引擎已翻译的握手错误")
	}
	task := &Task{ID: "private-id", Provider: share.Quark, Name: "private.bin", Status: StatusRunning}
	m := &Manager{events: newRecorder(), tasks: map[string]*Task{task.ID: task}, timers: make(map[string]*time.Timer)}
	m.settings.MaxAutoRetries = 1
	var retry func()
	m.afterFunc = func(_ time.Duration, f func()) *time.Timer { retry = f; return &time.Timer{} }
	m.finishJob(ctx, task, nil, err)
	if task.Status != StatusFailed || !strings.Contains(task.Error, "分流") || task.AutoRetries != 1 || retry == nil {
		t.Fatal("不应改变界面提示和重试策略")
	}
	retry()
	if task.Status != StatusQueued {
		t.Fatal("未按原有策略重试")
	}
	m.finishJob(ctx, task, nil, nil)
	if task.Status != StatusCompleted || task.Error != "" {
		t.Fatal("完成后界面应清空报错")
	}
	if output.String() != "下载出错：夸克 TLS 握手中断\n" {
		t.Fatalf("重试成功后仍应留下一条安全的握手记录，得到 %q", output.String())
	}
}

func TestFailureLogNeverCopiesTaskOrErrorText(t *testing.T) {
	const private = "private-user/private-chat/file.bin?token=private-token&pwd=private-code"
	for _, tc := range []struct {
		name string
		err  error
		want string
	}{
		{"普通断流", &url.Error{Op: "Get", URL: "https://dl-test.drive.quark.cn/" + private, Err: io.EOF}, "下载出错：网络连接中断\n"},
		{"伪造握手提示", fmt.Errorf("%s: %w", private, &engine.NetError{Msg: "夸克 TLS 握手中断 " + private, Err: io.EOF}), "下载出错：网络连接中断\n"},
		{"网络失败", &url.Error{Op: "Get", URL: "https://private-host.invalid/" + private, Err: errors.New(private)}, "下载出错：网络连接失败\n"},
		{"路径错误", &os.PathError{Op: "write", Path: private, Err: errors.New(private)}, "下载出错：本地写入失败\n"},
		{"任意业务文本", errors.New(private), ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			output := captureFailureLog(t)
			task := &Task{ID: private, Provider: "unknown\n" + private, Name: private, FilePath: private}
			m := &Manager{events: newRecorder()}
			m.finishJob(context.Background(), task, nil, tc.err)
			if output.String() != tc.want {
				t.Fatalf("只允许记录固定分类，得到 %q", output.String())
			}
		})
	}
}
