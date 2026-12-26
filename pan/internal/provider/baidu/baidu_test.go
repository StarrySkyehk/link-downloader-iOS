package baidu

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

// fakeBaidu 同时扮演百度通行证和百度网盘。
type fakeBaidu struct {
	srv     *httptest.Server
	content []byte
	mu      sync.Mutex
	polls   int
}

func hasCookie(r *http.Request, name, value string) bool {
	c, err := r.Cookie(name)
	return err == nil && c.Value == value
}

func newFakeBaidu(t *testing.T) *fakeBaidu {
	f := &fakeBaidu{content: make([]byte, 2<<20+31)}
	rand.Read(f.content)
	js := func(w http.ResponseWriter, v any) { json.NewEncoder(w).Encode(v) }
	mux := http.NewServeMux()

	// ---- 通行证：扫码登录 ----
	mux.HandleFunc("/v2/api/getqrcode", func(w http.ResponseWriter, r *http.Request) {
		js(w, map[string]any{"errno": 0, "sign": "S1", "imgurl": f.srv.URL + "/v2/api/qrcode?sign=S1"})
	})
	mux.HandleFunc("/v2/api/qrcode", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "image/png")
		w.Write([]byte("\x89PNG-fake"))
	})
	mux.HandleFunc("/channel/unicast", func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		n := f.polls
		f.polls++
		f.mu.Unlock()
		switch n {
		case 0:
			js(w, map[string]any{"errno": 1})
		case 1:
			js(w, map[string]any{"errno": 0, "channel_v": `{"status":1}`})
		default:
			js(w, map[string]any{"errno": 0, "channel_v": `{"status":0,"v":"TMP","u":"https%3A%2F%2Fpan.baidu.com"}`})
		}
	})
	mux.HandleFunc("/v3/login/main/qrbdusslogin", func(w http.ResponseWriter, r *http.Request) {
		// 和真实的百度一样：返回 JavaScript 对象写法（单引号、换行），不是标准 JSON
		if r.URL.Query().Get("bduss") != "TMP" {
			fmt.Fprintf(w, "%s({\n  'errInfo':{\n    'no': '110',\n    'msg': '登录失败'\n  }\n})", r.URL.Query().Get("callback"))
			return
		}
		http.SetCookie(w, &http.Cookie{Name: "BDUSS", Value: "REAL", Path: "/"})
		http.SetCookie(w, &http.Cookie{Name: "STOKEN", Value: "PASSPORT_STOKEN", Path: "/v3"})
		fmt.Fprintf(w, "%s({\n  'errInfo':{\n    'no': '0',\n    'msg': ''\n  },\n  'data': {\n    'u':'https:\\/\\/pan.baidu.com\\/disk\\/home'\n  }\n})", r.URL.Query().Get("callback"))
	})
	mux.HandleFunc("/v3/login/api/auth/", func(w http.ResponseWriter, r *http.Request) {
		http.SetCookie(w, &http.Cookie{Name: "STOKEN", Value: "PAN_STOKEN", Path: "/"})
		http.Redirect(w, r, f.srv.URL+"/disk/home", http.StatusFound)
	})
	mux.HandleFunc("/disk/home", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("home")) })
	mux.HandleFunc("/api/loginStatus", func(w http.ResponseWriter, r *http.Request) {
		if !hasCookie(r, "BDUSS", "REAL") {
			js(w, map[string]any{"errno": -6})
			return
		}
		// 和真实接口一致：SVIP 的 vip_type 是 21，不能靠它判断
		js(w, map[string]any{"errno": 0, "login_info": map[string]any{"username": "测试用户", "uk": 1100861949715, "vip_type": 21, "vip_level": 4, "bdstoken": "BDSTOKEN"}})
	})
	mux.HandleFunc("/rest/2.0/membership/user", func(w http.ResponseWriter, r *http.Request) {
		if !hasCookie(r, "BDUSS", "REAL") {
			js(w, map[string]any{"error_code": 36003})
			return
		}
		js(w, map[string]any{"error_code": 0,
			"current_product": map[string]any{"cluster": "vip", "detail_cluster": "svip"},
			"level_info":      map[string]any{"current_level": 4},
			"product_infos": []map[string]any{
				{"detail_cluster": "offlinedl", "end_time": 2147483648},
				{"detail_cluster": "svip", "end_time": 1803916799}, // 2027-03-01 23:59:59（北京时间）
			}})
	})

	// ---- 网盘：分享 ----
	mux.HandleFunc("/s/", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("share page")) })
	mux.HandleFunc("/share/verify", func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		if r.PostForm.Get("pwd") != "abcd" {
			js(w, map[string]any{"errno": -9})
			return
		}
		js(w, map[string]any{"errno": 0, "randsk": "RAND%3D"})
	})
	mux.HandleFunc("/share/list", func(w http.ResponseWriter, r *http.Request) {
		if !hasCookie(r, "BDCLND", "RAND%3D") {
			js(w, map[string]any{"errno": -9})
			return
		}
		js(w, map[string]any{"errno": 0, "title": "/a/测试.bin", "share_id": 111, "uk": 222, "list": []map[string]any{
			{"fs_id": "333", "isdir": "0", "size": fmt.Sprint(len(f.content)), "server_filename": "测试.bin", "path": "/a/测试.bin"},
		}})
	})
	mux.HandleFunc("/share/tplconfig", func(w http.ResponseWriter, r *http.Request) {
		if !hasCookie(r, "BDCLND", "RAND%3D") || !hasCookie(r, "BDUSS", "REAL") {
			js(w, map[string]any{"errno": -6})
			return
		}
		js(w, map[string]any{"errno": 0, "data": map[string]any{"sign": "SIGN", "timestamp": 1700000000}})
	})
	mux.HandleFunc("/api/sharedownload", func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		q := r.URL.Query()
		var extra map[string]string
		json.Unmarshal([]byte(r.PostForm.Get("extra")), &extra)
		switch {
		case !hasCookie(r, "BDUSS", "REAL"):
			js(w, map[string]any{"errno": -6})
		case q.Get("sign") != "SIGN" || q.Get("timestamp") != "1700000000":
			js(w, map[string]any{"errno": 113})
		case q.Get("clienttype") != "0" || q.Get("bdstoken") != "BDSTOKEN":
			// 和真实百度一致：不按网页版写法（clienttype=0 + bdstoken）请求时返回 need verify
			js(w, map[string]any{"errno": 9019, "show_msg": "need verify"})
		case extra["sekey"] != "RAND=" || r.PostForm.Get("fid_list") != "[333]" ||
			r.PostForm.Get("primaryid") != "111" || r.PostForm.Get("uk") != "222":
			js(w, map[string]any{"errno": 2})
		default:
			js(w, map[string]any{"errno": 0, "list": []map[string]any{{"dlink": f.srv.URL + "/dlink/333", "size": len(f.content)}}})
		}
	})
	mux.HandleFunc("/dlink/333", func(w http.ResponseWriter, r *http.Request) {
		if !hasCookie(r, "BDUSS", "REAL") || r.UserAgent() != downloadUAs[0] {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		http.Redirect(w, r, f.srv.URL+"/real/file", http.StatusFound)
	})
	mux.HandleFunc("/real/file", func(w http.ResponseWriter, r *http.Request) {
		if r.UserAgent() != downloadUAs[0] {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		http.ServeContent(w, r, "", time.Time{}, bytes.NewReader(f.content))
	})
	f.srv = httptest.NewServer(mux)
	baseURL, passportURL = f.srv.URL, f.srv.URL
	t.Cleanup(f.srv.Close)
	return f
}

func TestQRLogin(t *testing.T) {
	f := newFakeBaidu(t)
	l := NewLoginer(f.srv.Client())
	ctx := context.Background()
	qr, err := l.StartQR(ctx)
	if err != nil || qr.ID != "S1" || !bytes.HasPrefix(qr.Image, []byte("\x89PNG")) {
		t.Fatalf("二维码不对：%+v %v", qr, err)
	}
	for i, want := range []account.QRState{account.QRWaiting, account.QRScanned, account.QRConfirmed} {
		st, acc, err := l.PollQR(ctx, qr.ID)
		if err != nil || st != want {
			t.Fatalf("第 %d 次轮询：%v %v", i, st, err)
		}
		if st == account.QRConfirmed {
			if acc.Cookies["BDUSS"] != "REAL" || acc.Cookies["STOKEN"] != "PAN_STOKEN" {
				t.Fatalf("cookie 不对（STOKEN 必须是网盘域名下的）：%v", acc.Cookies)
			}
			if acc.Nickname != "测试用户" || !acc.IsVIP || acc.VIP != "超级会员 V4（2027-03-01 到期）" || acc.UID != "1100861949715" {
				t.Fatalf("账号信息不对：%+v", acc)
			}
		}
	}
	// 用过的二维码再查询视为过期
	if st, _, _ := l.PollQR(ctx, qr.ID); st != account.QRExpired {
		t.Fatalf("登录后的二维码应视为过期：%v", st)
	}
}

func TestCookieLogin(t *testing.T) {
	f := newFakeBaidu(t)
	l := NewLoginer(f.srv.Client())
	acc, err := l.LoginToken(context.Background(), " BDUSS=REAL; STOKEN=abc; other=1 ")
	if err != nil || acc.Cookies["BDUSS"] != "REAL" || acc.Cookies["STOKEN"] != "abc" || acc.Cookies["other"] != "" {
		t.Fatalf("粘贴 cookie 登录不对：%+v %v", acc, err)
	}
	if acc, err := l.LoginToken(context.Background(), "REAL"); err != nil || acc.Cookies["BDUSS"] != "REAL" {
		t.Fatalf("只粘贴 BDUSS 也应该能登录：%v", err)
	}
	if _, err := l.LoginToken(context.Background(), "BDUSS=wrong"); !errors.Is(err, account.ErrExpired) {
		t.Fatalf("无效 BDUSS 应提示失效：%v", err)
	}
}

func TestShareDownload(t *testing.T) {
	f := newFakeBaidu(t)
	ctx := context.Background()
	store, _ := account.Open(filepath.Join(t.TempDir(), "a.dat"), nil)
	p := New(f.srv.Client(), store)
	link := share.Link{Provider: share.Baidu, ID: "1xyz"}

	sess, err := p.Open(ctx, link, "abcd")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(sess.DownloadNote(), "登录") {
		t.Fatal("未登录时应提示登录")
	}
	entries, _ := sess.List(ctx, "")
	if len(entries) != 1 || entries[0].Name != "测试.bin" {
		t.Fatalf("列表不对：%+v", entries)
	}
	raw, err := sess.TaskSource(entries[0])
	if err != nil {
		t.Fatal(err)
	}
	r := NewResolver(f.srv.Client(), store)
	if _, err := r.Resolve(ctx, raw, false); err == nil || !engine.IsPermanent(err) {
		t.Fatalf("未登录应直接失败：%v", err)
	}

	store.Put(account.Account{Provider: share.Baidu, Cookies: map[string]string{"BDUSS": "REAL", "STOKEN": "PAN_STOKEN"}})
	if sess.DownloadNote() != "" {
		t.Fatal("登录后不应再提示")
	}
	src, err := r.Resolve(ctx, raw, false)
	if err != nil {
		t.Fatal(err)
	}
	if src.URL != f.srv.URL+"/real/file" || src.Header.Get("User-Agent") != downloadUAs[0] || src.Size != int64(len(f.content)) {
		t.Fatalf("下载信息不对：%+v", src)
	}
	dl, _ := engine.NewHTTPClient("")
	out := filepath.Join(t.TempDir(), "x.pandl")
	d := engine.New(engine.Options{Path: out, Conns: 4, MinSplit: 256 << 10, Client: dl},
		func(context.Context, bool) (*engine.Source, error) { return src, nil }, engine.State{})
	if err := d.Run(ctx); err != nil {
		t.Fatal(err)
	}
	got, _ := os.ReadFile(out)
	if !bytes.Equal(got, f.content) {
		t.Fatal("下载内容不一致")
	}

	// 登录失效
	store.Put(account.Account{Provider: share.Baidu, Cookies: map[string]string{"BDUSS": "OLD"}})
	if _, err := r.Resolve(ctx, raw, false); !errors.Is(err, account.ErrExpired) {
		t.Fatalf("登录失效应提示：%v", err)
	}
}

// 编号开头的 1、5 是分享的类型：校验提取码、列目录时去掉，打开网页和记在任务里的要留着。
func TestShareTypePrefix(t *testing.T) {
	for _, id := range []string{"1xyz", "5xyz", "xyz"} {
		f := newFakeBaidu(t)
		old := f.srv.Config.Handler
		var asked []string
		f.srv.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			switch q := r.URL.Query(); r.URL.Path {
			case "/share/verify":
				asked = append(asked, "校验 "+q.Get("surl"))
			case "/share/list":
				asked = append(asked, "列表 "+q.Get("shorturl"))
			case "/s/" + id:
				asked = append(asked, "网页")
			}
			old.ServeHTTP(w, r)
		})
		ctx := context.Background()
		store, _ := account.Open(filepath.Join(t.TempDir(), "a.dat"), nil)
		store.Put(account.Account{Provider: share.Baidu, Cookies: map[string]string{"BDUSS": "REAL", "STOKEN": "PAN_STOKEN"}})
		sess, err := New(f.srv.Client(), store).Open(ctx, share.Link{Provider: share.Baidu, ID: id}, "abcd")
		if err != nil {
			t.Fatalf("%s：%v", id, err)
		}
		entries, _ := sess.List(ctx, "")
		raw, err := sess.TaskSource(entries[0])
		if err != nil || temp(t, raw).Surl != id {
			t.Fatalf("%s：任务里记的不对：%s %v", id, raw, err)
		}
		if _, err := NewResolver(f.srv.Client(), store).Resolve(ctx, raw, false); err != nil {
			t.Fatalf("%s：%v", id, err)
		}
		if got := strings.Join(asked, "，"); got != "网页，校验 xyz，列表 xyz，网页，校验 xyz" {
			t.Errorf("%s：%s", id, got)
		}
	}
}

// pageShare 在假网盘上再加一个公开分享 5Example：根目录的列表接口回 140，网页里却列得出来。
type pageShare struct {
	*fakeDrive
	data  map[string]any // 网页里的数据，字段照真实网页（2026 年 12 月）
	old   bool           // 旧版网页的写法
	serve http.HandlerFunc
	roots []map[string]any // 根目录列表接口每一页怎么回，没给的回 140
	opens int              // 网页打开了几次
	lists int              // 根目录列表接口调了几次
}

func (p *pageShare) html() string {
	b, _ := json.Marshal(p.data)
	if p.old {
		return "<script>locals.set('servertime', 1700000000);\n        locals.mset(" + string(b) + ");\n</script>"
	}
	return "<script id=\"locals-data\" type=\"application/json\">\n" + string(b) + " </script>"
}

// redirect 让分享网页跳到同一个网站的另一页，那一页里也有数据。
func (p *pageShare) redirect(to string) {
	old := p.srv.Config.Handler
	p.srv.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.RequestURI == to {
			fmt.Fprint(w, p.html())
			return
		}
		old.ServeHTTP(w, r)
	})
	p.serve = func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, to, http.StatusFound) }
}

// someFiles 编出 n 个文件。
func someFiles(n int) []map[string]any {
	list := make([]map[string]any, n)
	for i := range list {
		list[i] = map[string]any{"fs_id": i + 1, "isdir": 0, "size": 1, "server_filename": fmt.Sprintf("%d.txt", i)}
	}
	return list
}

func newPageShare(t *testing.T) (*pageShare, func(context.Context) (share.Session, error), *Resolver) {
	d, resolver, store := newFakeDrive(t)
	p := &pageShare{fakeDrive: d, data: map[string]any{
		"uk": 0, "share_uk": "888", "shareid": 777, "public": 1, "access_list_flag": true, "errno": 0, "errortype": -1,
		"file_list": []map[string]any{{"fs_id": 444, "isdir": 1, "size": 0, "server_filename": "示例文件夹", "path": "/sharelink888-444/示例文件夹", "server_mtime": 1700000000, "category": 6}},
	}}
	old := d.srv.Config.Handler
	js := func(w http.ResponseWriter, v any) { json.NewEncoder(w).Encode(v) }
	d.srv.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		q, ok := r.URL.Query(), true
		switch r.URL.Path {
		case "/s/5Example":
			if p.opens++; p.serve != nil {
				p.serve(w, r)
				return
			}
			fmt.Fprint(w, p.html())
			return
		case "/share/list":
			switch {
			case q.Get("shorturl") == "Example" && q.Get("root") == "1":
				if p.lists++; p.lists <= len(p.roots) {
					js(w, p.roots[p.lists-1])
					return
				}
				js(w, map[string]any{"errno": 140})
			case q.Get("shareid") == "777" && q.Get("uk") == "888" && q.Get("dir") == "/sharelink888-444/示例文件夹":
				js(w, map[string]any{"errno": 0, "list": []map[string]any{{"fs_id": "333", "isdir": "0", "size": fmt.Sprint(d.size), "server_filename": "测试.bin"}}})
			default:
				js(w, map[string]any{"errno": 2})
			}
			return
		case "/share/tplconfig":
			ok = q.Get("surl") == "5Example"
		case "/api/sharedownload":
			ok = r.PostForm.Get("primaryid") == "777" && r.PostForm.Get("uk") == "888" && r.PostForm.Get("extra") == `{"sekey":""}`
			r.PostForm.Set("primaryid", "111")
			r.PostForm.Set("uk", "222")
			r.PostForm.Set("extra", `{"sekey":"RAND="}`)
		case "/share/transfer":
			ok = q.Get("shareid") == "777" && q.Get("from") == "888" && q.Get("sekey") == ""
			q.Set("shareid", "111")
			q.Set("from", "222")
			q.Set("sekey", "RAND=")
			r.URL.RawQuery = q.Encode()
		}
		if !ok {
			js(w, map[string]any{"errno": 2})
			return
		}
		// 编号核对过了，后面和原来那个假分享一样
		r.AddCookie(&http.Cookie{Name: "BDCLND", Value: "RAND%3D"})
		old.ServeHTTP(w, r)
	})
	return p, func(ctx context.Context) (share.Session, error) {
		return New(d.srv.Client(), store).Open(ctx, share.Link{Provider: share.Baidu, ID: "5Example"}, "")
	}, resolver
}

// 列表接口回 140、网页里列得出来的公开分享：根目录用网页里的，进文件夹、直接下载、转存都用网页给的编号。
func TestRootFromSharePage(t *testing.T) {
	for _, old := range []bool{false, true} {
		p, open, r := newPageShare(t)
		p.old = old
		ctx := context.Background()
		sess, err := open(ctx)
		if err != nil {
			t.Fatalf("旧版网页=%v：%v", old, err)
		}
		root, _ := sess.List(ctx, "")
		if len(root) != 1 || !root[0].IsDir || root[0].Name != "示例文件夹" || sess.Title() != "示例文件夹" || p.lists != 1 || p.opens != 2 {
			t.Fatalf("根目录不对：%+v，列表接口 %d 次，网页 %d 次", root, p.lists, p.opens)
		}
		files, err := sess.List(ctx, root[0].ID)
		if err != nil || len(files) != 1 || files[0].Path != "示例文件夹/测试.bin" {
			t.Fatalf("文件夹里不对：%+v %v", files, err)
		}
		raw, err := sess.TaskSource(files[0])
		if err != nil {
			t.Fatal(err)
		}
		if ts := temp(t, raw); ts.Surl != "5Example" || ts.ShareID != "777" || ts.UK != "888" {
			t.Fatalf("任务里的编号不对：%+v", ts)
		}
		if src, err := r.Resolve(ctx, raw, false); err != nil || src.URL != p.srv.URL+"/real/file" || src.Persist != nil {
			t.Fatalf("直接下载：%+v %v", src, err)
		}
		p.mode = "client"
		src, err := r.Resolve(ctx, raw, false)
		if err != nil || temp(t, src.Persist).TempPath != tempDir+"/测试.bin" {
			t.Fatalf("转存：%+v %v", src, err)
		}
	}
}

// 分享的就是一个文件：真实网页里它的 path 不是路径，不能因此不认。
func TestRootFromSharePageSingleFile(t *testing.T) {
	p, open, _ := newPageShare(t)
	p.data["public"], p.data["access_list_flag"] = "1", "1"
	p.data["file_list"] = []map[string]any{{"fs_id": 333, "isdir": 0, "size": 5, "server_filename": "测试.bin", "path": "测试"}}
	sess, err := open(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	root, _ := sess.List(context.Background(), "")
	if len(root) != 1 || root[0].IsDir || root[0].ID != "333" || root[0].Size != 5 || sess.Title() != "测试.bin" {
		t.Fatalf("根目录不对：%+v", root)
	}
}

// 网页里的根目录是全部，不管多少项都不再去要第二页（列表接口还是会回 140）。
func TestRootFromSharePageLong(t *testing.T) {
	p, open, _ := newPageShare(t)
	p.data["file_list"] = someFiles(pageSize)
	sess, err := open(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if root, _ := sess.List(context.Background(), ""); len(root) != pageSize || p.lists != 1 {
		t.Fatalf("%d 项，列表接口 %d 次", len(root), p.lists)
	}
}

// 网页没有明确说公开、可以列出，或者列表、分享信息不全：还是列表接口原来的报错。
func TestSharePageNotUsable(t *testing.T) {
	item := func(k string, v any) func(*pageShare) {
		return func(p *pageShare) { p.data["file_list"].([]map[string]any)[0][k] = v }
	}
	set := func(k string, v any) func(*pageShare) { return func(p *pageShare) { p.data[k] = v } }
	del := func(k string) func(*pageShare) { return func(p *pageShare) { delete(p.data, k) } }
	for name, change := range map[string]func(*pageShare){
		"不公开（要提取码）": set("public", 0),
		"没说公不公开":    del("public"),
		"不让列出":      set("access_list_flag", false),
		"没说能不能列出":   del("access_list_flag"),
		"列表是空的":     set("file_list", []any{}),
		"没有列表":      del("file_list"),
		"没有分享编号":    set("shareid", 0),
		"分享编号不是数字":  set("shareid", "abc"),
		"只有看网页的人":   func(p *pageShare) { delete(p.data, "share_uk"); p.data["uk"] = 888 },
		"网页也说出错":    set("errno", 140),
		"文件没有编号":    item("fs_id", 0),
		"文件没有名字":    item("server_filename", ""),
		"文件夹没有路径":   item("path", ""),
		"网页里没有数据": func(p *pageShare) {
			p.serve = func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, "share page") }
		},
		"网页里的数据不完整": func(p *pageShare) {
			p.serve = func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, p.html()[:200]) }
		},
		"网页打不开": func(p *pageShare) {
			p.serve = func(w http.ResponseWriter, _ *http.Request) {
				w.WriteHeader(http.StatusForbidden)
				fmt.Fprint(w, p.html())
			}
		},
		"跳去别的网页": func(p *pageShare) { p.redirect("/share/other?surl=Example") },
		"跳去别的网站": func(p *pageShare) {
			other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, p.html()) }))
			t.Cleanup(other.Close)
			p.serve = func(w http.ResponseWriter, r *http.Request) {
				http.Redirect(w, r, other.URL+r.URL.Path, http.StatusFound)
			}
		},
	} {
		p, open, _ := newPageShare(t)
		change(p)
		if _, err := open(context.Background()); !errors.Is(err, share.ErrNotFound) || !strings.Contains(err.Error(), "140") || p.opens != 2 {
			t.Errorf("%s：%v，网页打开 %d 次", name, err, p.opens)
		}
	}
}

// 网页跳去输提取码的那一页：说要提取码，不能说成分享没了。填的提取码已经核对过了，就还是原来的报错。
func TestSharePageWantsPassword(t *testing.T) {
	p, open, _ := newPageShare(t)
	p.redirect("/share/init?surl=Example")
	var need *share.PasswordError
	if _, err := open(context.Background()); !errors.As(err, &need) || need.Wrong {
		t.Fatalf("%v", err)
	}
	s := &session{c: p.srv.Client(), surl: "Example", surlFull: "5Example", pwd: "1234"}
	if err := s.loadRoot(context.Background(), true); !errors.Is(err, share.ErrNotFound) {
		t.Fatalf("%v", err)
	}
}

// 正在看网页时取消：报取消，不能说成分享没了。
func TestSharePageCanceled(t *testing.T) {
	p, open, _ := newPageShare(t)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	p.serve = func(_ http.ResponseWriter, r *http.Request) {
		if p.opens == 2 {
			cancel()
			<-r.Context().Done()
		}
	}
	if _, err := open(ctx); !errors.Is(err, context.Canceled) || p.opens != 2 {
		t.Fatalf("%v，网页打开 %d 次", err, p.opens)
	}
}

// 列表接口能用、回的是别的错误、或者后面几页才回 140：不去看网页（打开分享时本来就要打开一次）。
func TestSharePageNotAsked(t *testing.T) {
	ok := func(n int) map[string]any {
		return map[string]any{"errno": 0, "title": "/a", "share_id": 1, "uk": 2, "list": someFiles(n)}
	}
	for name, c := range map[string]struct {
		roots []map[string]any
		want  string // 报错里的字，空的是能列出来
	}{
		"能用":     {[]map[string]any{ok(2)}, ""},
		"要提取码":   {[]map[string]any{{"errno": -9}}, "需要提取码"},
		"分享没了":   {[]map[string]any{{"errno": 145}}, "145"},
		"不让看":    {[]map[string]any{{"errno": 105}}, "105"},
		"第二页才出错": {[]map[string]any{ok(pageSize), {"errno": 140}}, "140"},
	} {
		p, open, _ := newPageShare(t)
		p.roots = c.roots
		sess, err := open(context.Background())
		if c.want == "" {
			if err != nil {
				t.Errorf("%s：%v", name, err)
			} else if root, _ := sess.List(context.Background(), ""); len(root) != 2 {
				t.Errorf("%s：%+v", name, root)
			}
		} else if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s：%v", name, err)
		}
		if p.opens != 1 {
			t.Errorf("%s：网页打开了 %d 次", name, p.opens)
		}
	}
}

func TestErrInfo(t *testing.T) {
	cases := map[string][2]string{
		"cb({\n 'errInfo':{\n  'no': '0',\n  'msg': ''\n }\n})":       {"0", ""},
		`cb({"errInfo":{"no":"400031","msg":"需要验证"}})`:                {"400031", "需要验证"},
		"cb({'errInfo': {'msg': '失败', 'no': -1}, 'data': {'no': 5}})": {"-1", "失败"},
	}
	for body, want := range cases {
		no, msg := errInfo([]byte(body))
		if no != want[0] || msg != want[1] {
			t.Fatalf("%q => %q %q", body, no, msg)
		}
	}
}

func TestStripJSONP(t *testing.T) {
	if got := string(stripJSONP([]byte(`bd__cbs__x({"a":1});`))); got != `{"a":1}` {
		t.Fatalf("got %s", got)
	}
	if got := string(stripJSONP([]byte(`{"a":1}`))); got != `{"a":1}` {
		t.Fatalf("got %s", got)
	}
}
