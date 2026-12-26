package core

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"pandl/internal/provider/xunlei"
	"pandl/internal/share"
)

type fakeXunleiWeb func(xunlei.Request)

func (f fakeXunleiWeb) XunleiWeb(q xunlei.Request) { f(q) }

// 新的网页登录验证失败、用户中途取消，或更换账号后，只清理不用的独立目录。
func TestXunleiLoginLifetime(t *testing.T) {
	c, _ := newTestCore(t)
	first, second, bad, slow := strings.Repeat("a", 32), strings.Repeat("b", 32), strings.Repeat("c", 32), strings.Repeat("d", 32)
	forgot := make(chan string, 8)
	started := make(chan struct{}, 1)
	blockForget := make(chan struct{}, 1)
	var p *xunlei.Provider
	p = xunlei.New(c.accounts, fakeXunleiWeb(func(q xunlei.Request) {
		switch q.Op {
		case "account":
			switch q.Profile {
			case slow:
				started <- struct{}{}
			case bad:
				p.Reply(q.ID, xunlei.Result{Error: "login"})
			default:
				p.Reply(q.ID, xunlei.Result{UID: "user"})
			}
		case "forget":
			select {
			case <-blockForget:
				started <- struct{}{}
			default:
				forgot <- q.Profile
				p.Reply(q.ID, xunlei.Result{Status: "OK"})
			}
		}
	}), nil)
	c.Xunlei = p
	c.loginers[share.Xunlei] = p
	ctx := context.Background()
	login := func(profile string) error {
		_, err := c.LoginWithToken(ctx, share.Xunlei, profile)
		return err
	}
	wait := func(want string) {
		t.Helper()
		select {
		case got := <-forgot:
			if got != want {
				t.Fatal("清理了错误的目录")
			}
		case <-time.After(3 * time.Second):
			t.Fatal("没有收到清理请求")
		}
	}
	check := func(profile string) {
		t.Helper()
		if a, ok := c.accounts.Get(share.Xunlei); !ok || a.Token != profile {
			t.Fatal("不应更换或清除已生效的登录")
		}
	}
	if err := login(first); err != nil {
		t.Fatal(err)
	}
	if err := login(bad); err == nil {
		t.Fatal("验证失败仍保存账号")
	}
	wait(bad)
	check(first)

	cancelWhileBusy := func(action func(context.Context) error) error {
		t.Helper()
		cancellable, cancel := context.WithCancel(ctx)
		defer cancel()
		finished := make(chan error, 1)
		go func() { finished <- action(cancellable) }()
		select {
		case <-started:
			cancel()
		case <-time.After(3 * time.Second):
			t.Fatal("没有收到网页请求")
		}
		select {
		case err := <-finished:
			return err
		case <-time.After(3 * time.Second):
			t.Fatal("取消请求仍在阻塞")
		}
		return nil
	}
	if err := cancelWhileBusy(func(ctx context.Context) error {
		_, err := c.LoginWithToken(ctx, share.Xunlei, slow)
		return err
	}); !errors.Is(err, context.Canceled) {
		t.Fatal("未正确取消登录", err)
	}
	wait(slow)
	check(first)
	if err := login(second); err != nil {
		t.Fatal(err)
	}
	wait(first)
	check(second)
	blockForget <- struct{}{}
	if err := cancelWhileBusy(func(ctx context.Context) error { return c.Logout(ctx, share.Xunlei) }); err == nil {
		t.Fatal("退出未完成时不能假报成功")
	}
	check(second)
	if err := c.Logout(ctx, share.Xunlei); err != nil {
		t.Fatal(err)
	}
	wait(second)
	if c.view(share.Xunlei).LoggedIn {
		t.Fatal("没有退出")
	}
}
