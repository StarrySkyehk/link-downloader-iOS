package uc

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"

	"pandl/internal/account"
	"pandl/internal/provider/staging"
	"pandl/internal/share"
)

const (
	needLogin    = "下载前请先登录 UC 网盘"
	expiredLogin = "UC 网盘登录已失效，请重新登录"
	qrTTL        = 5 * time.Minute
)

type Loginer struct {
	client *http.Client
	mu     sync.Mutex
	codes  map[string]scan
}

type scan struct {
	token   string
	created time.Time
}

func NewLoginer(client *http.Client) *Loginer {
	return &Loginer{client: client, codes: make(map[string]scan)}
}
func (*Loginer) Provider() string { return share.UC }

type scanReply struct {
	Status int `json:"status"`
	Data   struct {
		Members struct {
			Token  string `json:"token"`
			Ticket string `json:"service_ticket"`
		} `json:"members"`
	} `json:"data"`
}

func (l *Loginer) scan(ctx context.Context, method, token string) (scanReply, error) {
	params := url.Values{"client_id": {"381"}, "v": {"1.2"}, "request_id": {strconv.FormatInt(time.Now().UnixMilli(), 10)}}
	if token != "" {
		params.Set("token", token)
	}
	var r scanReply
	status, _, err := request(ctx, l.client, scanBase+method, params, nil, &r)
	if err == nil && status != http.StatusOK {
		err = fmt.Errorf("UC 扫码服务暂时不可用（HTTP %d）", status)
	}
	return r, err
}

func (l *Loginer) StartQR(ctx context.Context) (account.QRCode, error) {
	r, err := l.scan(ctx, "getTokenForQrcodeLogin", "")
	if err != nil {
		return account.QRCode{}, err
	}
	token := r.Data.Members.Token
	if r.Status != 2000000 || token == "" {
		return account.QRCode{}, fmt.Errorf("UC 网盘生成二维码失败（%d），请刷新重试", r.Status)
	}
	// UC 官网「UC 扫码」使用的确认页，手机扫码时由用户本人确认。
	params := url.Values{"uc_param_str": {"dsdnfrpfbivesscpgimibtbmnijblauputogpintnwktprchmt"}, "token": {token}, "client_id": {"381"}, "uc_biz_str": {"S:custom|C:titlebar_fix"}, "ssb": {"weblogin"}}
	id := rand.Text()
	l.mu.Lock()
	defer l.mu.Unlock()
	for key, s := range l.codes {
		if time.Since(s.created) > qrTTL {
			delete(l.codes, key)
		}
	}
	l.codes[id] = scan{token, time.Now()}
	return account.QRCode{ID: id, Content: "https://su.uc.cn/1_n0ZCv?" + params.Encode(), Hint: "请用手机 UC 浏览器扫一扫，在手机上确认登录"}, nil
}

func (l *Loginer) PollQR(ctx context.Context, id string) (account.QRState, *account.Account, error) {
	l.mu.Lock()
	qr, ok := l.codes[id]
	if !ok || time.Since(qr.created) > qrTTL {
		delete(l.codes, id)
		l.mu.Unlock()
		return account.QRExpired, nil, nil
	}
	l.mu.Unlock()
	r, err := l.scan(ctx, "getServiceTicketByQrcodeToken", qr.token)
	if err != nil {
		return "", nil, err
	}
	if r.Status == 50004001 {
		return account.QRWaiting, nil, nil
	}
	l.mu.Lock()
	_, ok = l.codes[id]
	delete(l.codes, id)
	l.mu.Unlock()
	if !ok || r.Status == 50004002 {
		return account.QRExpired, nil, nil
	}
	if r.Status != 2000000 || r.Data.Members.Ticket == "" {
		return account.QRRejected, nil, fmt.Errorf("UC 网盘未确认本次登录（%d），请刷新二维码", r.Status)
	}
	acc, err := l.verify(ctx, account.Account{Provider: share.UC}, r.Data.Members.Ticket)
	if err != nil {
		return account.QRRejected, nil, err
	}
	return account.QRConfirmed, &acc, nil
}

// 只把网盘实际使用的登录项交给 UC，丢弃第三方统计等无关信息。
var loginKeys = []string{"__pus", "__puus"}

func setLogin(req *http.Request, cookies map[string]string) {
	for _, name := range loginKeys {
		if v := cookies[name]; v != "" {
			req.AddCookie(&http.Cookie{Name: name, Value: v})
		}
	}
}

func mergeCookies(old map[string]string, set []*http.Cookie) map[string]string {
	merged := maps.Clone(old)
	if merged == nil {
		merged = make(map[string]string)
	}
	for _, ck := range set {
		for _, name := range loginKeys {
			if ck.Name == name && ck.Value != "" && ck.MaxAge >= 0 && ck.Valid() == nil {
				merged[name] = ck.Value
			}
		}
	}
	return merged
}

func (l *Loginer) LoginToken(ctx context.Context, token string) (*account.Account, error) {
	cookies, err := http.ParseCookie(strings.Trim(strings.TrimSpace(token), `"'`))
	m := mergeCookies(nil, cookies)
	if err != nil || m["__pus"] == "" {
		return nil, errors.New("UC 网页登录信息不完整，请重新登录或选择 UC 扫码")
	}
	for _, ck := range cookies {
		if value, ok := m[ck.Name]; ok && ck.Value != value {
			return nil, errors.New("UC 网页返回了不同的登录信息，请重新登录")
		}
	}
	acc, err := l.Check(ctx, account.Account{Provider: share.UC, Cookies: m})
	if err != nil {
		return nil, err
	}
	return &acc, nil
}

func (l *Loginer) Check(ctx context.Context, acc account.Account) (account.Account, error) {
	return l.verify(ctx, acc, "")
}

type memberInfo struct {
	MemberType string `json:"member_type"`
	Total      int64  `json:"total_capacity"`
}

func member(ctx context.Context, c *http.Client, cookies map[string]string) (memberInfo, map[string]string, error) {
	params := url.Values{"fetch_subscribe": {"true"}, "fetch_identity": {"true"}, "_ch": {"home"}}
	r, set, err := call(ctx, c, "member", params, nil, cookies)
	var m memberInfo
	if err != nil {
		return m, cookies, err
	}
	if json.Unmarshal(r.Data, &m) != nil || (m.Total <= 0 && strings.TrimSpace(m.MemberType) == "") {
		return m, cookies, errors.New("UC 网盘没有返回可核对的会员信息，请稍后再试")
	}
	return m, mergeCookies(cookies, set), nil
}

func (l *Loginer) verify(ctx context.Context, acc account.Account, ticket string) (account.Account, error) {
	// 官网 /account/info 对游客也返回 success 和空 data。再用会员接口确认登录并取得下载 Cookie。
	addr := site + "/account/info"
	if ticket != "" {
		addr += "?st=" + url.QueryEscape(ticket)
	}
	var user struct {
		Success bool `json:"success"`
		Data    struct {
			Nickname string          `json:"nickname"`
			UID      json.RawMessage `json:"uid"`
		} `json:"data"`
	}
	status, set, err := request(ctx, l.client, addr, nil, acc.Cookies, &user)
	if err != nil {
		return acc, err
	}
	if status != http.StatusOK || !user.Success {
		return acc, errors.New("UC 网盘暂时没有确认登录，请重新扫码或稍后再试")
	}
	cookies := mergeCookies(acc.Cookies, set)
	if len(cookies) == 0 {
		return acc, errors.New("UC 网盘没有返回登录信息，请重新扫码")
	}
	m, cookies, err := member(ctx, l.client, cookies)
	if err != nil {
		return acc, err
	}
	acc.Provider = share.UC
	acc.Cookies = cookies
	if name := strings.TrimSpace(user.Data.Nickname); name != "" {
		acc.Nickname = name
	}
	var uid string
	if json.Unmarshal(user.Data.UID, &uid) != nil {
		var n int64
		if json.Unmarshal(user.Data.UID, &n) == nil && n > 0 {
			uid = strconv.FormatInt(n, 10)
		}
	}
	if uid != "" {
		acc.UID = uid
	}
	if acc.UID == "" {
		acc.UID = staging.Owner(cookies["__pus"])
	}
	acc.IsVIP, acc.VIP = false, ""
	switch m.MemberType {
	case "SUPER_VIP", "SVIP", "EXP_SVIP":
		acc.IsVIP, acc.VIP = true, "超级会员"
	case "VIP", "EXP_VIP":
		acc.IsVIP, acc.VIP = true, "会员"
	}
	return acc, nil
}
