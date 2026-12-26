package uc

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"pandl/internal/account"
	"pandl/internal/share"
)

type testTransport func(*http.Request) (*http.Response, error)

func (f testTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

// 仅在内存里应答，测试不连接 UC，不使用真实账号。
func clientFor(t *testing.T, handle func(*http.Request) (int, any, []string)) *http.Client {
	t.Helper()
	return &http.Client{Transport: testTransport(func(r *http.Request) (*http.Response, error) {
		if r.URL.Scheme != "https" {
			t.Fatal("非 HTTPS 请求")
		}
		status, body, cookies := handle(r)
		if status == 0 {
			t.Fatalf("不应访问 %s %s", r.Method, r.URL.Path)
		}
		b, err := json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
		h := http.Header{}
		for _, cookie := range cookies {
			h.Add("Set-Cookie", cookie)
		}
		return &http.Response{StatusCode: status, Header: h, Body: io.NopCloser(strings.NewReader(string(b))), Request: r}, nil
	})}
}

func storeFor(t *testing.T) *account.Store {
	t.Helper()
	s, err := account.Open(filepath.Join(t.TempDir(), "accounts.dat"), nil)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

type obj = map[string]any

func ok(data any) obj { return obj{"status": 200, "code": 0, "data": data} }

func TestScanLogin(t *testing.T) {
	poll := 0
	c := clientFor(t, func(r *http.Request) (int, any, []string) {
		switch r.URL.Host + r.URL.Path {
		case "api.open.uc.cn/cas/ajax/getTokenForQrcodeLogin", "api.open.uc.cn/cas/ajax/getServiceTicketByQrcodeToken":
			if r.Method != "POST" || r.FormValue("client_id") != "381" || r.FormValue("request_id") == "" || r.Header.Get("Cookie") != "" {
				t.Fatal("UC 扫码参数异常")
			}
			if strings.HasSuffix(r.URL.Path, "getTokenForQrcodeLogin") {
				return 200, obj{"status": 2000000, "data": obj{"members": obj{"token": "test-token"}}}, nil
			}
			if r.FormValue("token") != "test-token" {
				t.Fatal("轮询二维码不匹配")
			}
			poll++
			if poll == 1 {
				return 200, obj{"status": 50004001}, nil
			}
			return 200, obj{"status": 2000000, "data": obj{"members": obj{"service_ticket": "ticket&fragment"}}}, nil
		case "drive.uc.cn/account/info":
			if r.URL.Query().Get("st") != "ticket&fragment" {
				t.Fatal("票据未正确编码")
			}
			return 200, obj{"success": true, "data": obj{"nickname": "测试", "uid": "12345"}}, []string{"__pus=login; Secure; Domain=.uc.cn", "junk=tracking"}
		case "pc-api.uc.cn/1/clouddrive/member":
			if !strings.Contains(r.Header.Get("Cookie"), "__pus=login") {
				t.Fatal("缺少账号")
			}
			return 200, ok(obj{"member_type": "SUPER_VIP", "total_capacity": 100}), []string{"__puus=new; Secure"}
		}
		return 0, nil, nil
	})
	l := NewLoginer(c)
	ctx := context.Background()
	qr, err := l.StartQR(ctx)
	if err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(qr.Content)
	if err != nil || u.Host != "su.uc.cn" || u.Query().Get("client_id") != "381" || u.Query().Get("token") != "test-token" || qr.ID == "" || qr.ID == "test-token" {
		t.Fatal("扫码入口或本机轮询号不对")
	}
	if st, a, e := l.PollQR(ctx, qr.ID); e != nil || st != account.QRWaiting || a != nil {
		t.Fatalf("等待确认：%v %v", st, e)
	}
	st, a, err := l.PollQR(ctx, qr.ID)
	if err != nil || st != account.QRConfirmed || a == nil || a.Provider != share.UC || a.Nickname != "测试" || !a.IsVIP || a.Cookies["__puus"] != "new" || len(a.Cookies) != 2 {
		t.Fatalf("确认登录：%v %v", st, err)
	}
	if st, a, e := l.PollQR(ctx, qr.ID); e != nil || st != account.QRExpired || a != nil {
		t.Fatal("已用二维码重复提交")
	}
}

func TestCheckAndToken(t *testing.T) {
	for _, tc := range []struct {
		name               string
		http, status, code int
		expired, valid     bool
	}{
		{"游客", 401, 401, 31001, true, false},
		{"登录失效", 200, 401, 31001, true, false},
		{"服务故障", 503, 503, 31001, false, false},
		{"网关与回包不一致", 500, 200, 0, false, false},
		{"正常", 200, 200, 0, false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				if r.Header.Get("Cookie") != "__pus=abc" {
					t.Fatal("带上了其他 Cookie")
				}
				switch r.URL.Path {
				case "/account/info":
					return 200, obj{"success": true, "data": obj{}}, nil
				case "/1/clouddrive/member":
					return tc.http, obj{"status": tc.status, "code": tc.code, "message": "private", "data": obj{"member_type": "NORMAL", "total_capacity": 200}}, nil
				}
				return 0, nil, nil
			})
			a, e := NewLoginer(c).LoginToken(context.Background(), "__pus=abc; unrelated=private")
			if (e == nil) != tc.valid || (a != nil) != tc.valid || errors.Is(e, account.ErrExpired) != tc.expired || strings.Contains(fmt.Sprint(e), "private") {
				t.Fatalf("登录判断错误 %v", e)
			}
		})
	}
}

func TestLoginTokenRejectsAmbiguousInput(t *testing.T) {
	c := clientFor(t, func(*http.Request) (int, any, []string) {
		t.Fatal("登录信息不完整或有冲突时，不应发送请求")
		return 0, nil, nil
	})
	for _, token := range []string{"", "unrelated=abc", "__puus=only", "__pus=one; __pus=two", "__pus=abc; __puus=one; __puus=two"} {
		if a, err := NewLoginer(c).LoginToken(context.Background(), token); a != nil || err == nil {
			t.Fatal("不应接受不完整或有歧义的登录结果")
		}
	}
}

func TestQRNotConfirmed(t *testing.T) {
	for _, tc := range []struct {
		name   string
		status int
		want   account.QRState
	}{
		{"本地过期", 0, account.QRExpired},
		{"平台过期", 50004002, account.QRExpired},
		{"缺少登录票据", 2000000, account.QRRejected},
		{"用户未确认", 50004003, account.QRRejected},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				if tc.status == 0 || r.URL.Path != "/cas/ajax/getServiceTicketByQrcodeToken" {
					t.Fatal("未确认的扫码不能换取登录结果")
				}
				return 200, obj{"status": tc.status}, nil
			})
			l := NewLoginer(c)
			created := time.Now()
			if tc.status == 0 {
				created = created.Add(-2 * qrTTL)
			}
			l.codes["id"] = scan{"pending", created}
			state, a, err := l.PollQR(context.Background(), "id")
			if state != tc.want || a != nil || (err != nil) != (tc.want == account.QRRejected) || len(l.codes) != 0 {
				t.Fatalf("扫码结果或清理异常 %v %v", state, err)
			}
		})
	}
}

func TestNoRedirectOrSecretInError(t *testing.T) {
	calls := 0
	c := &http.Client{Transport: testTransport(func(r *http.Request) (*http.Response, error) {
		calls++
		if calls > 1 {
			t.Fatal("不应跟随登录跳转")
		}
		return &http.Response{StatusCode: 302, Header: http.Header{"Location": []string{"https://other.invalid/"}}, Body: http.NoBody, Request: r}, nil
	})}
	if _, e := NewLoginer(c).StartQR(context.Background()); e == nil || strings.Contains(e.Error(), "other.invalid") {
		t.Fatal("未安全拒绝重定向")
	}
	c.Transport = testTransport(func(*http.Request) (*http.Response, error) { return nil, errors.New("secret data") })
	_, err := NewLoginer(c).StartQR(context.Background())
	if err == nil || strings.Contains(err.Error(), "secret data") {
		t.Fatal("网络错误含敏感信息")
	}
}
