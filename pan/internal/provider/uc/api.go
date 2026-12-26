// Package uc 通过 UC 网盘网页版的分享、扫码和下载接口处理分享。
// 匿名列目录。只有在用户选择下载后才使用 UC 自己的登录。
package uc

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

const (
	site     = "https://drive.uc.cn"
	apiBase  = "https://pc-api.uc.cn/1/clouddrive/"
	scanBase = "https://api.open.uc.cn/cas/ajax/"
)

// 接口只访问固定的 UC 地址。禁止自动跳转和共用 Cookie Jar，分享令牌和登录票据不进入错误提示。
func request(ctx context.Context, client *http.Client, endpoint string, body any, cookies map[string]string, out any) (int, []*http.Cookie, error) {
	method, typ := http.MethodGet, ""
	var data io.Reader
	switch v := body.(type) {
	case nil:
	case url.Values:
		method, typ, data = http.MethodPost, "application/x-www-form-urlencoded", strings.NewReader(v.Encode())
	default:
		b, err := json.Marshal(v)
		if err != nil {
			return 0, nil, err
		}
		method, typ, data = http.MethodPost, "application/json", bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, endpoint, data)
	if err != nil {
		return 0, nil, errors.New("UC 网盘请求地址有误")
	}
	req.Header.Set("Referer", site+"/")
	req.Header.Set("Origin", site)
	if typ != "" {
		req.Header.Set("Content-Type", typ)
	}
	setLogin(req, cookies)
	c := *client
	c.Jar = nil
	c.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	res, err := c.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return 0, nil, ctx.Err()
		}
		return 0, nil, &engine.NetError{Msg: "连接 UC 网盘失败，请检查网络后重试", Err: err}
	}
	defer res.Body.Close()
	status := res.StatusCode
	if status == http.StatusTooManyRequests {
		return status, nil, &engine.HTTPError{Code: status, Status: "429，UC 网盘请求过于频繁，请稍后重试"}
	}
	if status >= 300 && status < 400 || status >= 500 {
		return status, nil, fmt.Errorf("UC 网盘暂时无法处理请求（HTTP %d），请稍后重试", status)
	}
	const limit = 8 << 20
	b, err := io.ReadAll(io.LimitReader(res.Body, limit+1))
	if err != nil {
		if ctx.Err() != nil {
			return status, nil, ctx.Err()
		}
		return status, nil, &engine.NetError{Msg: "读取 UC 网盘信息时连接中断，请重试", Err: err}
	}
	if len(b) > limit || json.Unmarshal(b, out) != nil {
		return status, nil, fmt.Errorf("UC 网盘返回的信息无法识别（HTTP %d）", status)
	}
	return status, res.Cookies(), nil
}

type response struct {
	Status int             `json:"status"`
	Code   *int            `json:"code"`
	Data   json.RawMessage `json:"data"`
	Meta   struct {
		Total int `json:"_total"`
		Size  int `json:"_size"`
		Page  int `json:"_page"`
	} `json:"metadata"`
}

// call 区分传输状态与业务状态。UC 在 HTTP 200 的回包中也会报告提取码错误或过期。
func call(ctx context.Context, c *http.Client, path string, params url.Values, body any, login map[string]string) (response, []*http.Cookie, error) {
	if params == nil {
		params = url.Values{}
	}
	params.Set("pr", "UCBrowser")
	params.Set("fr", "pc")
	params.Set("uc_param_str", "")
	var r response
	status, set, err := request(ctx, c, apiBase+path+"?"+params.Encode(), body, login, &r)
	if err != nil {
		return response{}, nil, err
	}
	if r.Code == nil || r.Status == 0 || (status != http.StatusOK && status != r.Status) {
		return response{}, nil, fmt.Errorf("UC 网盘未确认操作成功（HTTP %d），请稍后重试", status)
	}
	code := *r.Code
	switch {
	case r.Status == http.StatusOK && code == 0:
		return r, set, nil
	case code == 31001 && (r.Status == 401 || r.Status == 200):
		if len(login) == 0 {
			return r, nil, engine.Permanent(account.NeedLogin(errors.New(needLogin)))
		}
		return r, nil, engine.Permanent(fmt.Errorf("UC 网盘%w", account.ErrExpired))
	case code == 41006 && strings.HasPrefix(path, "share/"):
		return r, nil, share.ErrNotFound
	case r.Status == 429:
		return r, nil, &engine.HTTPError{Code: 429, Status: "429，UC 网盘请求过于频繁，请稍后重试"}
	case r.Status == 403:
		return r, nil, engine.Permanent(fmt.Errorf("UC 网盘拒绝了请求，请到官网检查下载权限或完成验证（%d）", code))
	default:
		return r, nil, fmt.Errorf("UC 网盘未能处理这次请求（状态 %d，错误码 %d）", r.Status, code)
	}
}
