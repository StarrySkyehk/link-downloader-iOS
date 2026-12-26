package uc

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/url"
	"strconv"
	"strings"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

type Resolver struct {
	client   *http.Client
	accounts *account.Store
}

func NewResolver(c *http.Client, accounts *account.Store) *Resolver {
	return &Resolver{client: c, accounts: accounts}
}

func (r *Resolver) sameAccount(a account.Account) bool {
	current, ok := r.accounts.Get(share.UC)
	if !ok || r.accounts.Expired(share.UC) {
		return false
	}
	// __puus 会在请求会员信息时刷新，不能用它来判断是否换了账号。
	if key := a.Cookies["__pus"]; key != "" {
		return current.Cookies["__pus"] == key
	}
	return maps.Equal(current.Cookies, a.Cookies)
}

var errLoginChanged = engine.Permanent(errors.New("UC 网盘登录已变更，请核对账号后重试"))

func (r *Resolver) Resolve(ctx context.Context, raw json.RawMessage, _ bool) (*engine.Source, error) {
	var t task
	if json.Unmarshal(raw, &t) != nil || t.ShareID == "" || t.Parent == "" || t.Page < 1 || t.ID == "" || t.Name == "" || t.Size < 0 {
		return nil, engine.Permanent(errors.New("UC 网盘任务信息不完整，请重新解析"))
	}
	acc, ok := r.accounts.Get(share.UC)
	if !ok || len(acc.Cookies) == 0 {
		return nil, engine.Permanent(account.NeedLogin(errors.New(needLogin)))
	}
	if r.accounts.Expired(share.UC) {
		return nil, engine.Permanent(account.NeedLogin(errors.New(expiredLogin)))
	}
	engine.ReportPhase(ctx, "正在核对 UC 网盘分享文件")
	_, cookies, err := member(ctx, r.client, acc.Cookies)
	if err != nil {
		return nil, err
	}
	if !maps.Equal(acc.Cookies, cookies) {
		updated := acc
		updated.Cookies = cookies
		if err := r.accounts.Refresh(acc, updated); err != nil {
			return nil, errors.New("UC 网盘登录信息保存失败，请检查存储空间")
		}
		acc = updated
	}
	if !r.sameAccount(acc) {
		return nil, errLoginChanged
	}
	stoken, _, err := token(ctx, r.client, t.ShareID, t.Pass, cookies)
	if err != nil {
		var pe *share.PasswordError
		if errors.As(err, &pe) || errors.Is(err, share.ErrNotFound) {
			return nil, engine.Permanent(err)
		}
		return nil, err
	}
	fidToken, err := r.fileToken(ctx, t, stoken, cookies)
	if err != nil {
		return nil, err
	}
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if !r.sameAccount(acc) {
		return nil, errLoginChanged
	}
	engine.ReportPhase(ctx, "正在获取 UC 网盘下载地址")
	body := map[string]any{"pwd_id": t.ShareID, "stoken": stoken, "fids": []string{t.ID}, "fids_token": []string{fidToken}}
	resp, _, err := call(ctx, r.client, "file/download", nil, body, cookies)
	if err != nil {
		if resp.Code != nil {
			switch *resp.Code {
			case 41011:
				return nil, engine.Permanent(errors.New("UC 网盘不允许直接下载这个分享，请在 UC 网盘中核对文件和下载权限"))
			case 23018:
				return nil, engine.Permanent(errors.New("UC 网盘限制了该文件的网页下载，请用 UC 客户端下载"))
			}
		}
		return nil, err
	}
	link, err := checkedLink(t, resp.Data)
	if err != nil {
		return nil, err
	}
	if !r.sameAccount(acc) {
		return nil, errLoginChanged
	}
	src, err := r.source(ctx, t, link, cookies)
	if err != nil {
		return nil, err
	}
	// 读取校验头期间用户可能退出或改登其他账号，不能将旧 Cookie 交给分段下载。
	if !r.sameAccount(acc) {
		return nil, errLoginChanged
	}
	return src, nil
}

// 页码只作提示。分享顺序有变化时重新按文件编号找，不能用同名文件、旧分享令牌代替。
func (r *Resolver) fileToken(ctx context.Context, t task, stoken string, cookies map[string]string) (string, error) {
	seen := make(map[string]bool)
	// 先找上次的页。没找到才从头查，已经读过的页不再请求。
	lastPage := 0
	for n := 0; lastPage == 0 || n <= lastPage; n++ {
		if n == t.Page {
			continue
		}
		index := n
		if n == 0 {
			index = t.Page
		}
		items, total, limit, err := readPage(ctx, r.client, t.ShareID, stoken, t.Parent, index, cookies)
		if err != nil {
			return "", err
		}
		var found string
		for _, v := range items {
			if seen[v.ID] {
				return "", engine.Permanent(errChanged)
			}
			seen[v.ID] = true
			if v.ID != t.ID {
				continue
			}
			if v.Dir || *v.Size != t.Size || v.Name != t.Name || t.Modified != 0 && v.Updated/1000 != t.Modified {
				return "", engine.Permanent(errChanged)
			}
			if v.FileToken == "" {
				return "", errors.New("UC 网盘没有返回文件令牌，请重新解析")
			}
			found = v.FileToken
		}
		if found != "" {
			return found, nil
		}
		if len(items) < limit || total > 0 && index >= 1+(total-1)/limit || total == 0 && index >= 1000 {
			lastPage = index
		}
	}
	return "", engine.Permanent(errChanged)
}

func checkedLink(t task, raw json.RawMessage) (string, error) {
	var rows []struct {
		ID   string `json:"fid"`
		Name string `json:"file_name"`
		Size *int64 `json:"size"`
		Link string `json:"download_url"`
	}
	if json.Unmarshal(raw, &rows) != nil || len(rows) != 1 || rows[0].Link == "" {
		return "", errors.New("UC 网盘没有返回可核对的下载信息")
	}
	row := rows[0]
	if row.ID != t.ID || row.Name != t.Name || row.Size == nil || *row.Size != t.Size {
		return "", engine.Permanent(errChanged)
	}
	u, err := url.Parse(row.Link)
	if err != nil || u.Scheme != "https" || u.User != nil || u.Host != u.Hostname() || u.Fragment != "" || !trustedHost(strings.ToLower(u.Host)) {
		return "", engine.Permanent(errors.New("UC 网盘下载地址无法核实，请重新解析"))
	}
	return row.Link, nil
}

func trustedHost(host string) bool {
	// 探测和下载都要携带登录信息，只接受官网取链实际使用的 PDS 下载节点。
	node, suffix, ok := strings.Cut(host, ".")
	return ok && node != "" && suffix == "pds.uc.cn"
}

func (r *Resolver) source(ctx context.Context, t task, link string, cookies map[string]string) (*engine.Source, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, link, nil)
	if err != nil {
		return nil, engine.Permanent(errors.New("UC 网盘下载地址有误，请重新解析"))
	}
	setLogin(req, cookies)
	req.Header.Set("Referer", site+"/")
	src := &engine.Source{URL: link, Header: req.Header, FileName: t.Name, Size: t.Size, NoRedirect: true}
	h, err := engine.ProbeHeaders(ctx, src.HTTPClient(r.client), link, req.Header)
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	// 没有校验值仍可下载，但已明确发生重定向或大小变化时，不能把原登录和地址交给下载器。
	var hErr *engine.HTTPError
	if errors.As(err, &hErr) && hErr.Code >= 300 && hErr.Code < 400 {
		return nil, engine.Permanent(errors.New("UC 网盘下载地址发生跳转，无法核实，请重新解析"))
	}
	if err == nil {
		if _, size, ok := strings.Cut(h.Get("Content-Range"), "/"); ok && size != "*" {
			if n, e := strconv.ParseInt(strings.TrimSpace(size), 10, 64); e != nil || n != t.Size {
				return nil, engine.Permanent(errChanged)
			}
		}
		if n, ok := engine.ParseUint(h.Get("X-Oss-Hash-Crc64ecma"), 64); ok {
			src.Verify, src.VerifyName = engine.VerifyCRC64(n), "CRC64"
		}
	}
	return src, nil
}
