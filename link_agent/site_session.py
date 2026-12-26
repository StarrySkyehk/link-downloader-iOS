"""一次提取、一个平台的 HTTP 会话。普通网页、下载、FFmpeg 都没有此能力。"""
import http.cookiejar
import re
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

# 登录域和访客域分开。第三方短链、图片及媒体 CDN 不在登录目标中。
PORTALS = {
    '哔哩哔哩': ('bilibili.com', 'www.bilibili.com', 'api.bilibili.com'),
    'YouTube': ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'),
    'X': ('x.com', 'api.x.com', 'twitter.com', 'api.twitter.com'),
    '抖音': ('douyin.com', 'www.douyin.com', 'm.douyin.com', 'v.douyin.com'),
    '小红书': ('xiaohongshu.com', 'www.xiaohongshu.com'),
    '快手': ('kuaishou.com', 'www.kuaishou.com'),
    'TikTok': ('tiktok.com', 'www.tiktok.com'),
    'Instagram': ('instagram.com', 'www.instagram.com', 'i.instagram.com'),
    'Reddit': ('reddit.com', 'www.reddit.com', 'old.reddit.com'),
    'Vimeo': ('vimeo.com', 'www.vimeo.com'),
}
VISITORS = {
    '抖音': ('iesdouyin.com', 'www.iesdouyin.com', 'm.iesdouyin.com'),
    '快手': ('gifshow.com', 'm.gifshow.com'),
}
MEDIA_ORIGINS = {
    '哔哩哔哩': 'https://www.bilibili.com/',
    '抖音': 'https://www.douyin.com/',
    '小红书': 'https://www.xiaohongshu.com/',
    '快手': 'https://www.kuaishou.com/',
    'YouTube': 'https://www.youtube.com/',
    'TikTok': 'https://www.tiktok.com/',
    'X': 'https://x.com/',
    '汽水音乐': 'https://music.douyin.com/',
}


def media_headers(origin):
    """探测和正式读取使用相同的内置参数，禁用用户登录和页面自带请求头。"""
    if origin not in MEDIA_ORIGINS.values():
        return {}
    from app.extractors import DESKTOP_UA, MOBILE_UA

    return {'User-Agent': MOBILE_UA if origin == MEDIA_ORIGINS['抖音'] else DESKTOP_UA}


def media_referer(target, page):
    """遵循 TikTok 提取器对公开作品页的引用要求。绝不转发分享参数或登录。"""
    if (target.scheme == 'https' and target.hostname.endswith(('.tiktok.com', '.tiktokcdn.com',
                                                               '.tiktokcdn-us.com', '.tiktokcdn-eu.com'))
            and page.hostname == 'www.tiktok.com' and login_route('TikTok', page, 'GET')):
        return page._replace(query='', fragment='').geturl()
    return ''


def x_query(u):
    return ((u.hostname in ('api.x.com', 'api.twitter.com') and u.path == '/1.1/guest/activate.json')
            or (u.hostname in ('x.com', 'twitter.com') and
                re.fullmatch(r'/i/api/graphql/[\w-]{1,128}/TweetResultByRestId', u.path)))


def youtube_query(u):
    return (u.hostname in PORTALS['YouTube']
            and u.path in ('/youtubei/v1/player', '/youtubei/v1/next'))


def login_route(site, u, method):
    """仅允许已知提取器读取作品。即使是同站域名也不能附带登录去访问账户或随意写接口。"""
    if (u.scheme != 'https' or u.hostname not in PORTALS.get(site, ())
            or not re.fullmatch(r'/[\w./@-]*', u.path, re.ASCII) or '..' in u.path or '//' in u.path):
        return False
    if method == 'POST':
        return site == 'YouTube' and youtube_query(u)
    if method not in ('GET', 'HEAD'):
        return False
    if site == 'X':
        return bool(x_query(u) and '/graphql/' in u.path)
    if site == '抖音' and u.hostname == 'v.douyin.com':
        # 软件在官方分享入口提交同域记录。后续 iesdouyin.com 是另一个域，只使用访客会话。
        return method == 'GET' and not u.query and bool(re.fullmatch(r'/[\w-]{5,32}/?', u.path))
    if site == 'YouTube':
        return bool((u.path == '/watch' and re.fullmatch(r'[\w-]{11}', parse_qs(u.query).get('v', [''])[0]))
                    or re.fullmatch(r'/(?:shorts|embed|live)/[\w-]{11}/?', u.path))
    if site == '哔哩哔哩':
        if u.hostname == 'api.bilibili.com':
            return u.path in ('/x/web-interface/nav', '/x/web-interface/wbi/view/detail',
                              '/x/player/wbi/playurl', '/x/player/wbi/v2', '/x/player/v2',
                              '/x/player/pagelist', '/x/web-interface/view')
        return bool(re.fullmatch(r'/(?:video/(?:[Bb][Vv]\w+|[Aa][Vv]\d+)|opus/\d+|audio/au\d+)/?', u.path))
    patterns = {
        '小红书': r'/(?:explore|discovery/item|user/profile/[\da-f]+)/[\da-f]{24}/?',
        '抖音': r'/(?:share/)?(?:video|note|slides)/\d+/?',
        '快手': r'/short-video/[\w-]+/?',
        'TikTok': r'/@[\w.-]+/(?:video|photo)/\d+/?',
        'Instagram': r'/(?:p|reel|tv)/[\w-]+/?|/api/v1/media/\d+/info/?',
        'Reddit': r'/(?:r/[\w-]+/)?comments/[\w-]+(?:/[\w-]*)?/?(?:\.json)?',
        'Vimeo': r'/\d+/?',
    }
    return bool(site in patterns and re.fullmatch(patterns[site], u.path))


def direct_site(site, url):
    u = urlsplit(url)
    # 只允许由固定入口选中的解析器使用相应站点的只读请求。目标仍由 login_route 逐跳限制。
    return u.scheme == 'https' and u.hostname in PORTALS.get(site, ()) + {
        '小红书': ('xhslink.com', 'xhslink.cn', 'www.xhslink.com', 'www.xhslink.cn'),
        'YouTube': ('youtu.be',), 'X': ('www.x.com', 'www.twitter.com', 'mobile.twitter.com'),
        'TikTok': ('vm.tiktok.com', 'vt.tiktok.com'),
    }.get(site, ())


class Policy(http.cookiejar.DefaultCookiePolicy):
    def __init__(self, hosts):
        super().__init__(strict_ns_domain=self.DomainStrictNonDomain)
        self.hosts = hosts

    def set_ok(self, cookie, request):
        return (cookie.domain.lstrip('.') in self.hosts and len(cookie.name) <= 256
                and len(cookie.value or '') <= 8192 and super().set_ok(cookie, request))


def safe_value(value):
    return isinstance(value, str) and re.fullmatch(r'[\x20-\x7e]{1,8192}', value)


class SiteSession:
    def __init__(self, site, jar):
        self.site = site
        self.hosts = PORTALS.get(site, ()) + VISITORS.get(site, ())
        self.jar = jar
        jar.set_policy(Policy(self.hosts))
        self.local = False
        self.protect = None
        self.playback = None

    def authorize(self, network, cookies):
        if cookies:
            self.local = True
            self.protect = network.protect
            for cookie in cookies:
                self.jar.set_cookie(cookie)
                network.protect(cookie.value, self.site, cookie.name)

    def scoped(self, u):
        return u.scheme == 'https' and u.hostname in self.hosts

    def use_jar(self, u, first, method):
        # 读取和写入必须使用同一边界。短链跳转的访客响应可能签发同名设备记录，
        # 不能覆盖独立请求已授权作品页时所用的登录配套记录。专用访客域保持独立。
        return self.scoped(u) and (not self.local or u.hostname not in PORTALS[self.site]
                                   or first and login_route(self.site, u, method))

    def receive(self, u, response, first, method):
        # 先接收再处理重定向。不能把响应头复制给提取结果或 MCP。
        if self.use_jar(u, first, method) and len(self.jar) < 256 and response.getheader('Set-Cookie'):
            request = Request(u.geturl())
            if self.playback:
                self.playback.receive(u, response, self.jar, request)
            self.jar.extract_cookies(response, request)
            if self.protect:
                for cookie in self.jar:
                    self.protect(cookie.value, self.site, cookie.name)

    def headers(self, u, source, first, method):
        result = {}
        if safe_value(source.get('User-Agent')):
            result['User-Agent'] = source['User-Agent']
        if source.get('Sec-Fetch-Mode') == 'navigate':
            result['Sec-Fetch-Mode'] = 'navigate'
        if not self.use_jar(u, first, method):
            return result
        # 每跳重新按 HTTPS、域、路径、过期时间选择。绝不沿用上一跳的请求头。
        value = self.jar.get_cookie_header(u.geturl())
        if value and re.fullmatch(r'[\x20-\x7e]{1,32768}', value):
            result['Cookie'] = value
        if not first:
            return result
        allowed = ()
        if self.site == 'X' and x_query(u):
            allowed = ('Authorization', 'X-Csrf-Token', 'X-Guest-Token', 'X-Twitter-Auth-Type',
                       'X-Twitter-Client-Language', 'X-Twitter-Active-User')
        elif self.site == '哔哩哔哩' and source.get('Origin') == 'https://www.bilibili.com':
            result['Origin'] = source['Origin']
        elif self.site == 'YouTube' and youtube_query(u):
            allowed = ('X-Youtube-Client-Name', 'X-Youtube-Client-Version', 'X-Goog-Visitor-Id',
                       'X-Youtube-Bootstrap-Logged-In', 'X-Goog-AuthUser', 'X-Goog-PageId', 'Authorization')
            for key in ('Origin', 'X-Origin'):
                if source.get(key) == 'https://' + u.hostname:
                    result[key] = source[key]
        for key in allowed:
            if safe_value(source.get(key)):
                result[key] = source[key]
                if self.protect and key in ('Authorization', 'X-Csrf-Token', 'X-Guest-Token'):
                    self.protect(source[key])
        return result
