package uc

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"

	"pandl/internal/account"
	"pandl/internal/share"
)

type Provider struct {
	client   *http.Client
	accounts *account.Store
}

func New(c *http.Client, accounts *account.Store) *Provider {
	return &Provider{client: c, accounts: accounts}
}
func (*Provider) ID() string { return share.UC }

type session struct {
	p               *Provider
	id, pass, token string
	mu              sync.Mutex
	title           string
	entries         map[string]listed
}

type listed struct {
	share.Entry
	parent string
	page   int
}

// 任务只保留重新核对分享与文件所需的字段。分享令牌、文件令牌及登录信息都不能写入。
type task struct {
	ShareID  string `json:"share"`
	Pass     string `json:"pass,omitempty"`
	Parent   string `json:"parent"`
	Page     int    `json:"page"`
	ID       string `json:"id"`
	Name     string `json:"name"`
	Size     int64  `json:"size"`
	Modified int64  `json:"modified,omitempty"`
}

func token(ctx context.Context, c *http.Client, id, pass string, cookies map[string]string) (string, string, error) {
	body := map[string]string{"pwd_id": id, "passcode": pass}
	r, _, err := call(ctx, c, "share/sharepage/token", nil, body, cookies)
	if err != nil {
		if r.Code != nil && (r.Status == 404 || r.Status == 400) && (*r.Code == 41007 || *r.Code == 41008) {
			return "", "", &share.PasswordError{Label: "提取码", Wrong: pass != ""}
		}
		return "", "", err
	}
	var v struct {
		Token string `json:"stoken"`
		Title string `json:"title"`
	}
	if json.Unmarshal(r.Data, &v) != nil || v.Token == "" {
		return "", "", errors.New("UC 网盘没有返回分享令牌，请重新解析")
	}
	return v.Token, v.Title, nil
}

func (p *Provider) Open(ctx context.Context, link share.Link, pwd string) (share.Session, error) {
	if link.ID == "" {
		return nil, errors.New("UC 网盘分享链接不完整")
	}
	pass := strings.TrimSpace(pwd)
	t, title, err := token(ctx, p.client, link.ID, pass, nil)
	if err != nil {
		return nil, err
	}
	return &session{p: p, id: link.ID, pass: pass, token: t, title: title, entries: make(map[string]listed)}, nil
}
func (s *session) Title() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.title
}
func (s *session) DownloadNote() string {
	if s.p.accounts == nil {
		return needLogin
	}
	a, ok := s.p.accounts.Get(share.UC)
	if !ok || len(a.Cookies) == 0 {
		return needLogin
	}
	if s.p.accounts.Expired(share.UC) {
		return expiredLogin
	}
	return ""
}

var errChanged = errors.New("UC 网盘分享文件有变化或目录不完整，请重新解析")

const pageSize = 100

type item struct {
	ID        string `json:"fid"`
	Name      string `json:"file_name"`
	Dir       bool   `json:"dir"`
	Size      *int64 `json:"size"`
	Updated   int64  `json:"updated_at"`
	FileToken string `json:"share_fid_token"`
}

func (it item) valid() bool {
	return it.ID != "" && it.ID != "0" && it.Name != "" && it.Name != "." && it.Name != ".." &&
		!strings.ContainsAny(it.Name, "/\\\x00") && (it.Dir || it.Size != nil && *it.Size >= 0)
}

func readPage(ctx context.Context, c *http.Client, id, stoken, parent string, page int, cookies map[string]string) ([]item, int, int, error) {
	q := url.Values{"pwd_id": {id}, "stoken": {stoken}, "pdir_fid": {parent}, "force": {"0"},
		"_page": {strconv.Itoa(page)}, "_size": {strconv.Itoa(pageSize)}, "_fetch_share": {"0"},
		"_fetch_banner": {"0"}, "_fetch_total": {"1"}, "_sort": {"file_type:asc,file_name:asc"}}
	if parent == "0" && page == 1 {
		q.Set("_fetch_share", "1")
	}
	r, _, err := call(ctx, c, "share/sharepage/detail", q, nil, cookies)
	if err != nil {
		return nil, 0, 0, err
	}
	var data struct {
		List []item `json:"list"`
	}
	size := r.Meta.Size
	if size == 0 {
		size = pageSize
	}
	if json.Unmarshal(r.Data, &data) != nil || data.List == nil || size < 1 || size > pageSize || len(data.List) > size || r.Meta.Total < 0 ||
		r.Meta.Page != 0 && r.Meta.Page != page {
		return nil, 0, 0, errChanged
	}
	for _, f := range data.List {
		if !f.valid() {
			return nil, 0, 0, errChanged
		}
	}
	return data.List, r.Meta.Total, size, nil
}

func (s *session) List(ctx context.Context, dirID string) ([]share.Entry, error) {
	prefix := ""
	if dirID == "" {
		dirID = "0"
	}
	if dirID != "0" {
		s.mu.Lock()
		dir, ok := s.entries[dirID]
		s.mu.Unlock()
		if !ok || !dir.IsDir {
			return nil, errors.New("UC 网盘目录不存在，请重新解析")
		}
		prefix = dir.Path + "/"
	}
	files := make(map[string]listed)
	out := []share.Entry{}
	total := 0
	for n := 1; ; n++ {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		rows, count, limit, err := readPage(ctx, s.p.client, s.id, s.token, dirID, n, nil)
		if err != nil {
			return nil, err
		}
		if count > 0 {
			if total > 0 && total != count {
				return nil, errChanged
			}
			total = count
		} else if total == 0 && n > 1000 {
			return nil, errChanged
		}
		for _, f := range rows {
			if _, duplicate := files[f.ID]; duplicate || f.ID == dirID {
				return nil, errChanged
			}
			e := share.Entry{ID: f.ID, Name: f.Name, Path: prefix + f.Name, IsDir: f.Dir, Size: -1, ModTime: f.Updated / 1000}
			if !f.Dir {
				e.Size = *f.Size
			}
			files[f.ID] = listed{e, dirID, n}
			out = append(out, e)
		}
		if len(rows) < limit || total > 0 && len(out) >= total {
			break
		}
		share.ReportListProgress(ctx, len(out), total, nil)
	}
	if total > 0 && total != len(out) {
		return nil, errChanged
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	// 读完整个目录才公布任务数据，出错、取消和重复标识不能覆盖已经显示的文件。
	s.mu.Lock()
	defer s.mu.Unlock()
	for id, f := range files {
		if prev, ok := s.entries[id]; ok && prev.Entry != f.Entry {
			return nil, errChanged
		}
	}
	for id, f := range files {
		s.entries[id] = f
	}
	if dirID == "0" && s.title == "" && len(out) > 0 {
		s.title = out[0].Name
	}
	return out, nil
}

func (s *session) TaskSource(e share.Entry) (json.RawMessage, error) {
	s.mu.Lock()
	f, ok := s.entries[e.ID]
	s.mu.Unlock()
	if !ok || e.IsDir || f.Entry != e {
		return nil, errChanged
	}
	return json.Marshal(task{ShareID: s.id, Pass: s.pass, Parent: f.parent, Page: f.page, ID: e.ID, Name: e.Name, Size: e.Size, Modified: e.ModTime})
}
