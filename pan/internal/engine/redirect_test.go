package engine

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/url"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

type redirectTransport func(*http.Request) (*http.Response, error)

func (f redirectTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestMalformedRedirectCannotExposeAddress(t *testing.T) {
	client := &http.Client{Transport: redirectTransport(func(*http.Request) (*http.Response, error) {
		h := make(http.Header)
		h.Set("Location", "https://other.invalid/%zz?token=private")
		return &http.Response{StatusCode: 302, Header: h, Body: http.NoBody}, nil
	})}
	d := New(Options{Client: client}, nil, State{})
	src := &Source{NoRedirect: true, URL: "https://node.pds.uc.cn/source?token=private"}
	_, err := d.request(context.Background(), src, 0, 4, 4, true, true)
	if !errors.Is(err, errSourceRedirect) || strings.Contains(Friendly(err).Error(), "private") {
		t.Fatal("跳转地址解析失败时不应在错误中包含原地址或 Location")
	}
}

// 所有请求在内存中响应，避免测试依赖网络或真实的登录。
func TestRedirectPolicyStaysWithDownloadSource(t *testing.T) {
	const original = "https://node.xunlei.com/file"
	for _, tc := range []struct {
		name     string
		code     int
		location string
		size     int64
	}{
		{"different-host", 301, "https://other.invalid/download", 4},
		{"downgrade", 302, "http://node.xunlei.com/file", 4},
		{"same-host", 303, "/other", 4},
		{"subdomain", 307, "https://other.node.xunlei.com/file", 4},
		{"port", 308, "https://node.xunlei.com:8443/file", 4},
		{"unknown-size-probe", 302, "/probe", -1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var followed, redirects atomic.Int32
			var wrongCookies atomic.Bool
			jar, _ := cookiejar.New(nil)
			u, _ := url.Parse(original)
			jar.SetCookies(u, []*http.Cookie{{Name: "ambient", Value: "unrelated"}})
			client := &http.Client{Jar: jar, CheckRedirect: func(*http.Request, []*http.Request) error {
				redirects.Add(1)
				return nil
			}}
			client.Transport = redirectTransport(func(r *http.Request) (*http.Response, error) {
				if r.URL.String() == original {
					if r.Header.Get("Cookie") != "provider=test" {
						wrongCookies.Store(true)
					}
					h := make(http.Header)
					h.Set("Location", tc.location+"?token=private")
					return &http.Response{StatusCode: tc.code, Header: h, Body: http.NoBody}, nil
				}
				followed.Add(1)
				h := make(http.Header)
				h.Set("Content-Range", "bytes 0-3/4")
				return &http.Response{StatusCode: 206, Header: h, Body: io.NopCloser(strings.NewReader("test"))}, nil
			})
			run := func(noRedirect bool, size int64) error {
				src := &Source{URL: original, NoRedirect: noRedirect, Size: size, Header: http.Header{"Cookie": {"provider=test"}}}
				get := func(context.Context, bool) (*Source, error) { return src, nil }
				d := New(Options{Client: client, Path: filepath.Join(t.TempDir(), "test.part"), MaxRetries: 1}, get, State{})
				return d.Run(context.Background())
			}
			if err := run(true, tc.size); !errors.Is(err, errSourceRedirect) || !IsPermanent(err) || strings.Contains(err.Error(), "private") {
				t.Fatalf("未拒绝未经确认的跳转：%v", err)
			}
			if wrongCookies.Load() || followed.Load() != 0 || redirects.Load() != 0 {
				t.Fatal("额外发送了 Cookie 或访问了跳转地址")
			}
			// 网盘下载共用客户端。另一个允许跳转的来源仍应使用原有 Cookie Jar 和跟随策略。
			if err := run(false, 4); err != nil || !wrongCookies.Load() || followed.Load() != 1 || redirects.Load() != 1 || client.Jar != jar {
				t.Fatalf("影响了其他来源的默认下载行为：%v", err)
			}
		})
	}
}
