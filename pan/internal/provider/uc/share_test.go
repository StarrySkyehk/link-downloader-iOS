package uc

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"pandl/internal/account"
	"pandl/internal/share"
	"strings"
	"testing"
)

var testLink = share.Link{Provider: share.UC, ID: "TestShare"}

func TestPasswordAndGone(t *testing.T) {
	for _, tc := range []struct {
		name, pass           string
		code                 int
		need, wrong, missing bool
	}{
		{"公开分享", "", 0, false, false, false},
		{"等待提取码", "", 41008, true, false, false},
		{"提取码错误", "bADC", 41007, true, true, false},
		{"提取码正确", "aBCD", 0, false, false, false},
		{"分享已取消", "aBCD", 41006, false, false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				var body map[string]string
				if r.URL.Host != "pc-api.uc.cn" || r.URL.Query().Get("pr") != "UCBrowser" || r.URL.Path != "/1/clouddrive/share/sharepage/token" || r.Method != "POST" || r.Header.Get("Cookie") != "" || json.NewDecoder(r.Body).Decode(&body) != nil || body["pwd_id"] != testLink.ID || body["passcode"] != tc.pass {
					t.Fatal("分享参数错误")
				}
				if tc.code != 0 {
					return 200, obj{"status": 404, "code": tc.code, "message": "private"}, nil
				}
				return 200, ok(obj{"stoken": "new-token", "title": "我的分享"}), nil
			})
			s, err := New(c, storeFor(t)).Open(context.Background(), testLink, " "+tc.pass+" ")
			var pe *share.PasswordError
			if errors.As(err, &pe) != tc.need || tc.need && (pe.Wrong != tc.wrong || pe.Label != "提取码") || errors.Is(err, share.ErrNotFound) != tc.missing || strings.Contains(fmt.Sprint(err), "private") {
				t.Fatal(err)
			}
			if tc.code == 0 && (err != nil || s.Title() != "我的分享" || s.DownloadNote() == "") {
				t.Fatalf("打开公开分享和下载前提示：%v", err)
			}
		})
	}
}

func TestGatewayErrorIsNotAPasswordPrompt(t *testing.T) {
	c := clientFor(t, func(*http.Request) (int, any, []string) {
		return 403, obj{"status": 404, "code": 41007}, nil
	})
	_, err := New(c, nil).Open(context.Background(), testLink, "aBCd")
	var pe *share.PasswordError
	if err == nil || errors.As(err, &pe) {
		t.Fatal("HTTP 状态与回包不一致时不能要求用户改提取码")
	}
}

func file(id, name string, size int64) obj {
	return obj{"fid": id, "file_name": name, "size": size, "dir": false, "updated_at": 1735732800000, "share_fid_token": "file-token-" + id}
}

func page(total, size, num int, files ...obj) obj {
	result := ok(obj{"list": files})
	result["metadata"] = obj{"_total": total, "_size": size, "_page": num}
	return result
}

func TestFilesAndFolders(t *testing.T) {
	c := clientFor(t, func(r *http.Request) (int, any, []string) {
		if r.Header.Get("Cookie") != "" {
			t.Fatal("只看列表不应使用登录")
		}
		switch r.URL.Path {
		case "/1/clouddrive/share/sharepage/token":
			return 200, ok(obj{"stoken": "share-token"}), nil
		case "/1/clouddrive/share/sharepage/detail":
			q := r.URL.Query()
			if q.Get("stoken") != "share-token" || q.Get("pwd_id") != testLink.ID {
				t.Fatal("分享令牌不对")
			}
			switch q.Get("pdir_fid") + ":" + q.Get("_page") {
			case "0:1":
				return 200, page(3, 2, 1, obj{"fid": "f1", "file_name": "目录", "dir": true}, file("a", "示例.zip", 27)), nil
			case "0:2":
				return 200, page(3, 2, 2, file("b", "示例.zip", 32)), nil
			case "f1:1":
				return 200, page(1, 2, 1, file("c", "资料.txt", 0)), nil
			}
		}
		return 0, nil, nil
	})
	ctx := context.Background()
	accounts := storeFor(t)
	if err := accounts.Put(account.Account{Provider: share.UC, Cookies: map[string]string{"__pus": "secret"}}); err != nil {
		t.Fatal(err)
	}
	s, err := New(c, accounts).Open(ctx, testLink, "aBCD")
	if err != nil {
		t.Fatal(err)
	}
	roots, err := s.List(ctx, "")
	if err != nil || len(roots) != 3 || roots[0].Size != -1 || roots[2].ID != "b" || s.Title() != "目录" || s.DownloadNote() != "" {
		t.Fatalf("列目录失败 %v %+v", err, roots)
	}
	sub, err := s.List(ctx, "f1")
	if err != nil || len(sub) != 1 || sub[0].Path != "目录/资料.txt" || sub[0].ModTime != 1735732800 {
		t.Fatalf("子目录错误 %v %+v", err, sub)
	}
	src, err := s.TaskSource(sub[0])
	if err != nil || strings.Contains(string(src), "token") || strings.Contains(string(src), "secret") {
		t.Fatal("不应持久化登录和临时令牌")
	}
	if _, err = s.TaskSource(roots[0]); err == nil {
		t.Fatal("不能提交目录")
	}
	sub[0].Size++
	if _, err = s.TaskSource(sub[0]); err == nil {
		t.Fatal("不能冒用同编号文件")
	}
	if _, err = s.List(ctx, "unknown"); err == nil {
		t.Fatal("不能列出未知目录")
	}
	a, _ := accounts.Get(share.UC)
	accounts.SetExpired(a)
	if !strings.Contains(s.DownloadNote(), "失效") {
		t.Fatal("登录失效没有提示")
	}
}

func TestRejectBadListings(t *testing.T) {
	for _, tc := range []string{"duplicate", "empty-id", "path", "missing-size", "short", "missing", "changed-total", "wrong-page"} {
		t.Run(tc, func(t *testing.T) {
			count := 0
			c := clientFor(t, func(r *http.Request) (int, any, []string) {
				if strings.HasSuffix(r.URL.Path, "/token") {
					return 200, ok(obj{"stoken": "s"}), nil
				}
				count++
				if count > 2 {
					t.Fatal("无效分页不能循环读取")
				}
				row := file("a", "a.txt", 23)
				switch tc {
				case "duplicate":
					return 200, page(2, 1, count, row), nil
				case "empty-id":
					row["fid"] = ""
				case "path":
					row["file_name"] = "../evil"
				case "missing-size":
					delete(row, "size")
				case "short":
					return 200, page(3, 100, 1, row), nil
				case "missing":
					return 200, ok(obj{}), nil
				case "changed-total":
					if count == 1 {
						return 200, page(2, 1, 1, row), nil
					}
					return 200, page(1, 1, 2, file("b", "b", 1)), nil
				case "wrong-page":
					return 200, page(1, 100, 2, row), nil
				}
				return 200, page(1, 100, 1, row), nil
			})
			ctx := context.Background()
			s, e := New(c, storeFor(t)).Open(ctx, testLink, "")
			if e != nil {
				t.Fatal(e)
			}
			if rows, e := s.List(ctx, ""); e == nil || len(rows) != 0 {
				t.Fatalf("不应公布半份目录 %v", rows)
			}
		})
	}
}
