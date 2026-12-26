package uc

import (
	"context"
	"encoding/json"
	"errors"
	"hash/crc64"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

func TestDownloadThroughEngine(t *testing.T) {
	// 走真实的分享识别、任务序列化、取链、分段写入和校验。网络由内存中的响应代替。
	const content = "synthetic UC share\n"
	const link = "https://dl-test.pds.uc.cn/share/file"
	checksum := crc64.Checksum([]byte(content), crc64.MakeTable(crc64.ECMA))
	ctx := context.Background()
	accounts := storeFor(t)
	if err := accounts.Put(account.Account{Provider: share.UC, Cookies: map[string]string{"__pus": "user"}}); err != nil {
		t.Fatal(err)
	}
	api := clientFor(t, func(r *http.Request) (int, any, []string) {
		switch r.URL.Path {
		case "/1/clouddrive/member":
			return 200, ok(obj{"member_type": "NORMAL"}), []string{"__puus=refreshed"}
		case "/1/clouddrive/share/sharepage/token":
			return 200, ok(obj{"stoken": "test-token"}), nil
		case "/1/clouddrive/share/sharepage/detail":
			return 200, page(1, 100, 1, file("f", "demo.txt", int64(len(content)))), nil
		case "/1/clouddrive/file/download":
			return 200, ok([]obj{{"fid": "f", "file_name": "demo.txt", "size": len(content), "download_url": link}}), nil
		}
		return 0, nil, nil
	})
	c := &http.Client{Transport: testTransport(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != link {
			return api.Transport.RoundTrip(r)
		}
		if r.Header.Get("Range") == "" || r.Referer() != site+"/" || !strings.Contains(r.Header.Get("Cookie"), "__puus=refreshed") {
			return nil, errors.New("缺少范围、来源或已刷新的登录信息")
		}
		w := httptest.NewRecorder()
		w.Header().Set("X-Oss-Hash-Crc64ecma", strconv.FormatUint(checksum, 10))
		http.ServeContent(w, r, "demo.txt", time.Time{}, strings.NewReader(content))
		return w.Result(), nil
	})}
	d := share.Detect("https://drive.uc.cn/s/abc0123456789 提取码：aBcD")
	if len(d.Shares) != 1 || d.Shares[0].Provider != share.UC || d.Shares[0].Pwd != "aBcD" {
		t.Fatal("未识别分享")
	}
	s, err := New(c, accounts).Open(ctx, d.Shares[0], d.Shares[0].Pwd)
	if err != nil {
		t.Fatal(err)
	}
	items, err := s.List(ctx, "")
	if err != nil || len(items) != 1 {
		t.Fatal("文件列表有误", err)
	}
	payload, err := s.TaskSource(items[0])
	if err != nil {
		t.Fatal(err)
	}
	src, err := NewResolver(c, accounts).Resolve(ctx, payload, false)
	if err != nil || src.Verify == nil || src.VerifyName != "CRC64" {
		t.Fatal("没有取得校验信息", err)
	}
	path := filepath.Join(t.TempDir(), "demo.txt")
	download := engine.New(engine.Options{Client: c, Path: path, MaxRetries: 1}, func(context.Context, bool) (*engine.Source, error) { return src, nil }, engine.State{})
	if err := download.Run(ctx); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(path)
	if err != nil || string(b) != content || src.Verify(ctx, path) != nil {
		t.Fatal("实际写入和校验不一致", err)
	}
	// 探测成功后，真正的分段请求仍可能被重定向。不能让旧 Cookie 跟到其他地址。
	var redirected atomic.Bool
	client := &http.Client{Transport: testTransport(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != link {
			redirected.Store(true)
			return &http.Response{StatusCode: 400, Header: make(http.Header), Body: http.NoBody}, nil
		}
		h := make(http.Header)
		h.Set("Location", "http://dl-test.pds.uc.cn/unverified?key=private")
		return &http.Response{StatusCode: 302, Header: h, Body: http.NoBody}, nil
	})}
	blocked := engine.New(engine.Options{Client: client, Path: filepath.Join(t.TempDir(), "blocked.part"), MaxRetries: 1},
		func(context.Context, bool) (*engine.Source, error) { return src, nil }, engine.State{})
	err = blocked.Run(ctx)
	if redirected.Load() || !engine.IsPermanent(err) || strings.Contains(err.Error(), "private") {
		t.Fatal("实际下载不能跟随跳转或泄露跳转地址")
	}
}

func TestOnlyKnownUCDownloadHosts(t *testing.T) {
	for _, host := range []string{"pds.uc.cn", ".pds.uc.cn", "dl.pds.uc.cn.invalid", "dl-pds.uc.cn",
		"other.dl.pds.uc.cn", "dl..pds.uc.cn", "dl-test.drive.uc.cn", "other.clouddrive.uc.cn", "drive.uc.cn", "evil.uc.cn"} {
		if trustedHost(host) {
			t.Errorf("不应向这个域名发送登录信息：%s", host)
		}
	}
	if !trustedHost("dl-test.pds.uc.cn") {
		t.Fatal("未接受网盘的文件下载节点")
	}
}

func TestProbeDoesNotAcceptRedirectOrDifferentSize(t *testing.T) {
	for _, status := range []int{302, 206} {
		c := &http.Client{Transport: testTransport(func(r *http.Request) (*http.Response, error) {
			if r.URL.Host != "dl-test.pds.uc.cn" {
				t.Fatal("不应跟随重定向")
			}
			h := make(http.Header)
			h.Set("Location", "https://outside.invalid/")
			h.Set("Content-Range", "bytes 0-0/8")
			return &http.Response{StatusCode: status, Header: h, Body: http.NoBody, Request: r}, nil
		})}
		r := NewResolver(c, nil)
		src, err := r.source(context.Background(), task{Name: "file", Size: 7}, "https://dl-test.pds.uc.cn/file", nil)
		if src != nil || !engine.IsPermanent(err) {
			t.Errorf("探测结果与下载目标不一致，HTTP %d", status)
		}
	}
}

func TestRefetchMissingFile(t *testing.T) {
	for _, tc := range []string{"missing", "repeated-page", "duplicate-fid"} {
		t.Run(tc, func(t *testing.T) {
			seen := make(map[int]bool)
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				n, _ := strconv.Atoi(r.URL.Query().Get("_page"))
				if n <= 0 || n > 3 || seen[n] {
					t.Fatal("分页异常或重复读取提示页")
				}
				seen[n] = true
				if tc == "repeated-page" {
					return 200, page(1000000, 1, n, file("same", "same", 1)), nil
				}
				f := file("a", "a", 1)
				if tc == "duplicate-fid" {
					return 200, page(2, 2, n, f, f), nil
				}
				x := strconv.Itoa(n)
				return 200, page(3, 1, n, file(x, x, 1)), nil
			})
			s := task{ID: "a", Name: "a", Size: 1, Parent: "0", Page: 2}
			_, err := NewResolver(c, nil).fileToken(context.Background(), s, "stoken", nil)
			if err == nil || tc == "missing" && len(seen) != 3 {
				t.Fatalf("文件不存在、标识重复或分页重复时应停止 %v", err)
			}
		})
	}
}

func TestResolveCurrentFile(t *testing.T) {
	for _, tc := range []string{"download", "refresh", "nologin", "expired", "account-changed", "probe-change", "probe-logout", "wrong-file", "changed-size", "rename", "missing-fid", "no-token", "no-identity", "foreign-link", "credentials", "http-url", "port", "error", "no-direct", "cancel"} {
		t.Run(tc, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			s := storeFor(t)
			acc := account.Account{Provider: share.UC, Cookies: map[string]string{"__pus": "test"}}
			if tc != "nologin" {
				if e := s.Put(acc); e != nil {
					t.Fatal(e)
				}
			}
			const dl = "https://dl-test.pds.uc.cn/path/name.bin"
			probe, lookups := 0, 0
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				if r.URL.Host == "dl-test.pds.uc.cn" {
					if r.Header.Get("Range") != "bytes=0-0" {
						t.Fatal("校验只需请求一个字节")
					}
					probe++
					switch tc {
					case "probe-change":
						if err := s.Put(account.Account{Provider: share.UC, Cookies: map[string]string{"__pus": "other"}}); err != nil {
							t.Fatal(err)
						}
					case "probe-logout":
						if err := s.Delete(share.UC); err != nil {
							t.Fatal(err)
						}
					}
					return 206, "", nil
				}
				if r.Header.Get("Cookie") == "" || r.URL.Host != "pc-api.uc.cn" {
					t.Fatal("缺少当前登录或发往其他网站")
				}
				switch r.URL.Path {
				case "/1/clouddrive/member":
					if tc == "expired" {
						return 401, obj{"status": 401, "code": 31001}, nil
					}
					if tc == "account-changed" {
						_ = s.Put(account.Account{Provider: share.UC, Cookies: map[string]string{"__pus": "different"}})
					}
					return 200, ok(obj{"member_type": "NORMAL", "total_capacity": 1000}), []string{"__puus=new"}
				case "/1/clouddrive/share/sharepage/token":
					var params map[string]string
					if json.NewDecoder(r.Body).Decode(&params) != nil || params["passcode"] != "aBcD" || params["pwd_id"] != "TestShare" || !strings.Contains(r.Header.Get("Cookie"), "__puus=new") {
						t.Fatal("未使用当前登录重新核对分享")
					}
					return 200, ok(obj{"stoken": "current-share-token"}), nil
				case "/1/clouddrive/share/sharepage/detail":
					q := r.URL.Query()
					if q.Get("stoken") != "current-share-token" || q.Get("pdir_fid") != "folder" {
						t.Fatal("请求了其他目录或令牌过期")
					}
					if q.Get("_page") == "2" {
						return 200, page(2, 1, 2, file("other", "name.bin", 10)), nil
					}
					f := file("file", "name.bin", 10)
					if tc == "wrong-file" {
						f["fid"] = "wrong"
					}
					if tc == "no-token" {
						delete(f, "share_fid_token")
					}
					if tc == "cancel" {
						cancel()
					}
					return 200, page(2, 1, 1, f), nil
				case "/1/clouddrive/file/download":
					lookups++
					var req struct {
						ID     string   `json:"pwd_id"`
						Token  string   `json:"stoken"`
						IDs    []string `json:"fids"`
						Tokens []string `json:"fids_token"`
					}
					if json.NewDecoder(r.Body).Decode(&req) != nil || req.ID != "TestShare" || req.Token != "current-share-token" || len(req.IDs) != 1 || req.IDs[0] != "file" || len(req.Tokens) != 1 || req.Tokens[0] != "file-token-file" {
						t.Fatal("下载不是当前分享的目标文件")
					}
					out := obj{"fid": "file", "size": 10, "file_name": "name.bin", "download_url": dl}
					switch tc {
					case "changed-size":
						out["size"] = 12
					case "rename":
						out["file_name"] = "other"
					case "missing-fid":
						delete(out, "fid")
					case "no-identity":
						out = obj{"download_url": dl}
					case "foreign-link":
						out["download_url"] = "https://dl-test.pds.uc.cn.example.invalid/file"
					case "credentials":
						out["download_url"] = "https://user@dl-test.pds.uc.cn/file"
					case "http-url":
						out["download_url"] = "http://dl-test.pds.uc.cn/file"
					case "port":
						out["download_url"] = "https://dl-test.pds.uc.cn:8123/file"
					case "error":
						return 503, obj{"status": 200, "code": 0, "data": []obj{out}}, nil
					case "no-direct":
						return 200, obj{"status": 404, "code": 41011}, nil
					}
					return 200, ok([]obj{out}), nil
				}
				return 0, nil, nil
			})
			src, _ := json.Marshal(task{ShareID: testLink.ID, Pass: "aBcD", Parent: "folder", Page: 2, ID: "file", Name: "name.bin", Size: 10, Modified: 1735732800})
			out, err := NewResolver(c, s).Resolve(ctx, src, tc == "refresh")
			if tc == "download" || tc == "refresh" {
				if err != nil || out == nil || out.URL != dl || out.Size != 10 || out.FileName != "name.bin" || lookups != 1 || probe != 1 {
					t.Fatalf("未得到有效地址 %v", err)
				}
			} else if tc == "probe-change" || tc == "probe-logout" {
				if out != nil || !errors.Is(err, errLoginChanged) || probe != 1 {
					t.Fatalf("读取校验信息期间账号已变化，不能返回旧账号的下载地址：%v", err)
				}
			} else if err == nil || out != nil || probe > 0 {
				t.Fatalf("不应该发起下载 %v", err)
			}
			if (tc == "expired" || tc == "nologin") && (!account.NeedsLogin(err) || !engine.IsPermanent(err)) {
				t.Fatalf("未提示登录 %v", err)
			}
			if tc == "cancel" && !errors.Is(err, context.Canceled) {
				t.Fatalf("取消后不应继续 %v", err)
			}
			if tc == "account-changed" {
				a, _ := s.Get(share.UC)
				if a.Cookies["__pus"] != "different" || lookups != 0 {
					t.Fatal("下载使用了错误的账号")
				}
			}
		})
	}
}
