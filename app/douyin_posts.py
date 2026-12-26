"""抖音作者主页。只读网页自己显示的作品，每次用户要下一页才滚动一次。"""
import datetime
import json
import logging
import re
import threading
import time
import uuid

# 安卓启动时交给系统 WebView。电脑由独立的浏览器标签页读取。
phone = None
_lock = threading.RLock()
_pages = {}
_IDLE = 300
_MESSAGES = {
    'login': '抖音主页需要登录才能查看更多，请在「网站登录」里登录抖音后重新解析',
    'verify': '抖音主页要求人机验证，已停止读取，请在抖音完成验证后再试',
    'limit': '抖音主页访问过于频繁，已停止读取，请稍后再试',
    'blank': '抖音主页返回空白或异常数据，可能触发了访问限制，已停止读取，请稍后再试',
    'private': '抖音主页是私密账号或作品不可见',
    'empty': '抖音主页没有公开作品',
    'timeout': '抖音主页没有返回更多作品，已停止读取，请稍后重新解析',
    'expired': '抖音主页已关闭，请重新解析主页链接',
    'failed': '抖音主页暂时无法读取，请稍后重试',
}


def glide():
    """怎么往下滚：手机上没有显示出来的网页组件，慢慢滚（smooth）是不会动的，要直接跳过去"""
    return 'smooth' if phone is None else 'instant'


def login_lines(cookies):
    """软件里存的抖音登录 → 手机的网页组件认的写法（和网站发的 Set-Cookie 一样），一行一条，表示登录的那条排在最前。没登录就是空的"""
    from .login_check import SITES
    names, now = SITES['douyin.com'][2], time.time()
    # __ac_…、msToken 网站随时换新的，存下来的早就过时了
    rows = sorted((c for c in cookies or () if c.domain.lstrip('.') in ('douyin.com', 'www.douyin.com') and c.name and c.value
                   and not c.name.startswith(('__ac_', 'msToken'))), key=lambda c: c.name not in names)
    if not rows or rows[0].name not in names:
        return ''
    return '\n'.join(f'{c.name}={c.value}; Path={c.path or "/"}' + (f'; Domain={c.domain}' if c.domain_specified else '') +
                     (f'; Max-Age={int(c.expires - now)}' if c.expires else '') + ('; Secure' if c.secure else '') +
                     ('; HttpOnly' if c.has_nonstandard_attr('HttpOnly') else '') for c in rows)


def _close(key):
    with _lock:
        page = _pages.pop(key, None)
    if page:
        page.close()


class _Page:
    """停止读取时界面丢弃迟到的结果。保留最近一页，再点继续不会跳页或重复滚动。"""
    def __init__(self, key, uid, cookies):
        self.key, self.uid = key, uid
        self.lock = threading.Lock()
        self.last, self.data = 0, {}
        url = 'https://www.douyin.com/user/' + uid
        if phone is None:
            from . import webpage
            self.tab = webpage.PostsTab(url, cookies, OBSERVE)
        else:
            self.tab = phone
            if not phone.openPosts(key, url, OBSERVE, login_lines(cookies)):
                raise RuntimeError('抖音主页需要能正常打开网页的系统 WebView，请更新后重试')
        self.timer = None

    def close(self):
        if self.timer:
            self.timer.cancel()
        self.release()

    def release(self):
        tab, self.tab = self.tab, None
        if tab:
            tab.closePosts(self.key)

    def read(self, number):
        with self.lock:
            if number == self.last:
                return self.data
            if number != self.last + 1 or not self.tab:
                return {'block': 'expired'}
            if self.timer:
                self.timer.cancel()
            if number > 1:
                from .extractors import _douyin_pace
                _douyin_pace.wait()
            js = POLL.replace('__PAGE__', str(number)).replace('__GLIDE__', glide())
            left, data = 22, {'block': 'timeout'}
            while left > 0:
                start = time.monotonic()
                raw = self.tab.readPosts(self.key, js)
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        break
                time.sleep(0.2 if number > 1 else 0.4)
                left -= min(time.monotonic() - start, 4)        # 手机切到后台，网页和这里会一起停住：停住的那段不算
            self.last, self.data = number, data
            self.timer = threading.Timer(_IDLE, _close, args=(self.key,))
            self.timer.daemon = True
            self.timer.start()
            return data


def read(uid, key, number, cookies=None):
    try:
        if number == 1:
            page = _Page(key, uid, cookies)
            with _lock:
                if len(_pages) >= 3:
                    _close(next(iter(_pages)))
                _pages[key] = page
        else:
            with _lock:
                page = _pages.get(key)
        if not page or page.uid != uid:
            return {'block': 'expired'}
        return page.read(number)
    except Exception as exc:  # noqa: BLE001 - 不把地址、网页回包和浏览器底层错误传给界面
        logging.getLogger(__name__).warning('抖音主页读取失败：%s', type(exc).__name__)
        _close(key)
        return {'block': 'failed'}


def _rows(uid, data, seen):
    ids = {url.rstrip('/').rsplit('/', 1)[-1] for url in seen}
    out = []
    for row in data.get('items') or []:
        if not isinstance(row, dict) or row.get('author') != uid:
            continue
        aid = str(row.get('id') or '')
        if not re.fullmatch('[0-9]{1,24}', aid) or aid in ids:
            continue
        ids.add(aid)
        image = bool(row.get('image'))
        url = 'https://www.douyin.com/' + ('note/' if image else 'video/') + aid
        title = ' '.join(str(row.get('title') or '').split()) or ('图文' if image else '视频') + ' ' + aid
        cover = str(row.get('cover') or '')
        stamp, duration = row.get('time'), row.get('duration')
        date = ''
        if type(stamp) is int and 0 < stamp < 10**10:
            cn = datetime.timezone(datetime.timedelta(hours=8))
            date = datetime.datetime.fromtimestamp(stamp, cn).date().isoformat()
        out.append(dict(id=aid, title=title, url=url, image=image, date=date,
                        thumbnail=cover if cover.startswith('https://') else '',
                        duration=duration / 1000 if not image and type(duration) is int and duration > 0 else None))
    return out


def _parse(uid, key, pn, data, seen, total=0):
    rows = _rows(uid, data, seen)
    if type(data.get('total')) is int and data['total'] > 0:
        total = data['total']
    block = data.get('block')
    note = _MESSAGES.get(block, _MESSAGES['failed'] if block else '')
    if block in ('verify', 'limit', 'blank'):
        from .extractors import _douyin_pace
        _douyin_pace.blocked = time.monotonic() + _douyin_pace.REST
    count = len(seen) + len(rows)
    more = bool(data.get('more') and rows and not note)
    if not note and not rows:
        note = '这一页没有新作品，已停止读取' if pn > 1 else _MESSAGES['empty']
    if not note and not more and total > count:
        note = '只列出网页返回的公开作品，重复、隐藏或已删除的作品可能让数量对不上'
    if not more:
        if pn == 1:
            _close(key)
        else:
            # 「停止」和最后一页同时到达时，关闭网页但暂存这一页，允许再点继续。
            with _lock:
                page = _pages.get(key)
            if page:
                page.release()
    return rows, dict(session=key, next=pn + 1 if more else 0, total=total, note=note)


def first(uid, cookies):
    from .extractors import _douyin_pace
    _douyin_pace.wait()
    key = uuid.uuid4().hex
    data = read(uid, key, 1, cookies)
    rows, state = _parse(uid, key, 1, data, set())
    if not rows:
        raise RuntimeError(state['note'])
    state['name'] = str(data.get('name') or '')[:100]
    return rows, state


def more(uid, cursor, seen):
    pn, key = cursor['next'], cursor['session']
    if not pn:
        return [], cursor
    return _parse(uid, key, pn, read(uid, key, pn), seen, cursor['total'])


# 只观察网页自己加载的作者和作品，只带回摘要，不自行调用接口或生成请求参数。
OBSERVE = r"""
(() => {
  if (top !== self || location.hostname !== 'www.douyin.com') return;
  const uid = location.pathname.match(/^\/user\/([\w-]+)/)?.[1];
  if (!uid) return;
  const state = window.__ldPosts = {pages: [], name: '', total: 0, moved: 1};
  state.accept = data => {
    const items = data.aweme_list.filter(a => a?.author?.sec_uid === uid && !a.status?.is_delete &&
      !a.status?.is_prohibited && !a.status?.private_status && !a.is_ads).map(a => ({
        author: uid, id: a.aweme_id, title: a.desc, time: a.create_time,
        image: !!a.images?.length, duration: a.video?.duration || a.duration,
        cover: a.video?.cover?.url_list?.[0] || a.images?.[0]?.url_list?.[0]
      }));
    if (!state.name) state.name = data.aweme_list.find(a => a?.author?.sec_uid === uid)?.author?.nickname;
    state.pages.push({items, more: !!data.has_more, at: Date.now(),
      login: !!data.not_login_module?.guide_login_tip_exist});
  };
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(...args) {
    this.addEventListener('load', function() {
      try {
        const url = new URL(this.responseURL);
        // 第一页来自 www.douyin.com，往后翻的来自 www-hj.douyin.com：只认同一个域名的话，永远没有第二页
        if (!/(^|\.)douyin\.com$/.test(url.hostname)) return;
        const post = url.pathname === '/aweme/v1/web/aweme/post/';
        if (!post && url.pathname !== '/aweme/v1/web/user/profile/other/') return;
        if (this.status === 429) { state.block = 'limit'; return; }
        if (this.status === 401) { state.block = 'login'; return; }
        if (this.status === 403) { state.block = 'verify'; return; }
        let data;
        try {
          data = this.responseType === 'json' ? this.response : JSON.parse(this.responseText);
        } catch (_) {}
        if (!data || typeof data !== 'object') {
          if (post) state.block = 'blank';
          return;
        }
        if (!post) {
          if (data.user?.sec_uid === uid) {
            state.name = data.user.nickname;
            state.total = data.user.aweme_count;
          }
          return;
        }
        if (url.searchParams.get('sec_user_id') && url.searchParams.get('sec_user_id') !== uid) return;
        if (data.status_code || !Array.isArray(data.aweme_list)) {
          const msg = data.status_msg || '';
          state.block = /登录/.test(msg) ? 'login' : /频繁/.test(msg) ? 'limit' : /验证/.test(msg) ? 'verify' : 'failed';
          return;
        }
        state.accept(data);
      } catch (_) {}
    }, {once:true});
    return send.apply(this, args);
  };
})();
"""

POLL = r"""
(() => {
  if (location.hostname !== 'www.douyin.com') return '';
  const path = location.pathname.match(/^\/user\/([\w-]+)/);
  if (!path) return '';
  const n = __PAGE__, state = window.__ldPosts, t = document.body?.innerText || '';
  const root = document.querySelector('[data-e2e=user-post-list], .user-post-list, .user-video-list');
  let page = state?.pages[n - 1];
  const visible = node => node && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden';
  let block = state?.block || '';
  if (/安全验证|验证码中间页/.test(document.title) || /请完成下列验证|拖动滑块完成|请完成人机验证/.test(t) ||
      visible(document.querySelector('#captcha_container iframe,iframe[src*="captcha"]'))) block = 'verify';
  else if (/访问过于频繁|操作太频繁/.test(t)) block = 'limit';
  else if (/私密账号|作品仅自己可见/.test(t) && !page?.items.length) block = 'private';
  else if (/登录后查看更多|登录后才能查看作品|登录后可查看更多作品/.test(t) || page?.login) block = 'login';
  else if (/暂时没有作品|还没有发布作品|暂无作品/.test(t) && !page) block = 'empty';
  // 某些 WebView 只提供已经排版的列表。只看作品栏里的链接，不能混进推荐区。
  if (!block && !page && !state?.pages.length && root && (performance.now() > 6000 || n > 1)) {
    const dom = window.__ldRows ||= {seen:new Set(), moved:1};
    const items = [];
    for (const a of root.querySelectorAll('a[href]')) {
      const u = new URL(a.href, location.href);
      const m = u.pathname.match(/^\/(?:share\/)?(video|note|slides)\/(\d+)/);
      if (u.origin !== location.origin || !m || dom.seen.has(m[2])) continue;
      const img = a.querySelector('img'), text = a.innerText || '';
      const duration = text.match(/(?:^|\s)(\d{1,2}):(\d{2})(?=\s|$)/);
      items.push({id:m[2], author:path[1], image:m[1]!=='video', title:img?.alt || a.title || text,
        cover:img?.src, duration:duration ? (Number(duration[1])*60 + Number(duration[2]))*1000 : 0});
    }
    if (items.length) page = {items, more: !/没有更多|到底了/.test(root.innerText)};
  }
  if (page && Date.now() - page.at < 700 && !block) return '';
  if (block === 'login' && !page && n === 1 && performance.now() < 9000) return '';
  if (block || page) {
    const dom = window.__ldRows ||= {seen:new Set(), moved:1};
    for (const item of page?.items || []) dom.seen.add(item.id);
    return JSON.stringify({items:page?.items || [], more:page?.more, total:state?.total,
      name:state?.name || document.querySelector('[data-e2e=user-info] h1')?.innerText, block});
  }
  const pager = state || window.__ldRows;
  if (pager && n > pager.moved && root && root.lastElementChild) {
    pager.moved = n;
    // 作品栏下方还有页脚，滚到最后一条作品不一定到达网页的加载位置。
    let area = root;
    while (area && !(area.scrollHeight > area.clientHeight + 1 &&
        /auto|scroll/.test(getComputedStyle(area).overflowY))) area = area.parentElement;
    area = area || document.scrollingElement;
    area.scrollTo({top:area.scrollHeight, behavior:'__GLIDE__'});
  }
  return '';
})()
"""
