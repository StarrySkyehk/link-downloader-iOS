"""只把 yt-dlp 用作指定站点的元数据解析器。由本机策略执行所有请求。"""
import io
import re
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.networking import Request, Response
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError, ExtractorError

from app import bilibili

from .desktop import NO_DENO, js_runtimes
from .network import ACCESS_DENIED, LOGIN
from .runtime import Problem
from .site_session import SiteSession, login_route

NO_INFO = '站点没有返回可核实的作品。请提供单个公开作品的完整分享链接。'
VERIFY = '网站要求人工验证，已停止。请本人在网站确认能否播放，勿向聊天发送验证码或登录文件。'
AUTH = '网站不认现在的登录。请在软件「设置 → 网络与登录」里重新登录这个网站，不要把登录资料发到聊天里。'
WEB_ONLY = ('抖音分享页只返回浏览器加载检查，未返回作品数据，已停止。'
            '普通浏览器可能正常播放，不用反复重新登录。')
NO_FORMATS = 'YouTube 没有返回可核实的音视频格式。请检查链接及播放条件。'
MAX_PAGE = 5 * 1024 * 1024


class Quiet:
    def debug(self, *args, **kwargs):
        pass

    warning = error = info = debug


class Reader(YoutubeDL):
    def __init__(self, inspector, site):
        js = js_runtimes(inspector.runtime) if site == 'YouTube' else {}
        if site == 'YouTube' and not js:
            inspector.warnings.append(NO_DENO)
        self.network = inspector.net
        self.last_issue = self.offline = None
        self.rejected = set()
        super().__init__({
            'quiet': True, 'logger': Quiet(), 'no_warnings': True, 'noprogress': True,
            'simulate': True, 'skip_download': True, 'noplaylist': True, 'playlistend': 12,
            'cachedir': False, 'proxy': '', 'extract_flat': 'in_playlist', 'extractor_retries': 0,
            'socket_timeout': 7, 'ignore_no_formats_error': False,
            'js_runtimes': js, 'remote_components': set(),
            'ffmpeg_location': str(inspector.runtime.home / '.disabled'),
        }, auto_init=False)
        self.session = SiteSession(site, self.cookiejar)
        if site == 'TikTok':
            from .tiktok_media import PagePlayback
            self.session.playback = PagePlayback(self.network, self.params['http_headers']['User-Agent'])

    def urlopen(self, req):
        try:
            return self.fetch(req)
        except Problem as exc:
            if exc.code != 'network' or self.session.site != '快手':
                raise
            self.offline = exc                  # 开着代理时快手的电脑网页常常连不上：让解析器接着去手机分享页
            raise TransportError('timed out') from None

    def fetch(self, req):
        if isinstance(req, str):
            req = Request(req)
        if not isinstance(req, Request):
            raise Problem('request', NO_INFO)
        host = self.network.valid(req.url).hostname
        if req.method == 'POST':
            # 只有内置提取器对已知站点读公开数据时需要提交查询。
            if (not isinstance(req.data, bytes) or len(req.data) > 256 * 1024
                    or host not in ('www.youtube.com', 'youtubei.googleapis.com', 'music.youtube.com',
                                    'www.instagram.com', 'i.instagram.com', 'api.x.com',
                                    'api.twitter.com', 'www.tiktok.com')):
                raise Problem('method', NO_INFO)
            if self.session.local and not login_route(self.session.site, self.network.valid(req.url), 'POST'):
                raise Problem('method', NO_INFO)
        elif req.data is not None:
            raise Problem('method', NO_INFO)
        span = req.headers.get('Range', '')
        if req.url in self.rejected:
            raise HTTPError(Response(io.BytesIO(), req.url, {}, 403, 'Forbidden'))
        # 合并内置默认头和提取器自己的请求头，网络层再逐跳按白名单选择。
        headers = self.params['http_headers'].copy()
        headers.update(req.headers)
        bilibili.use_own_name(req.url, headers)
        with self.network.open(req.url, referer=req.headers.get('Referer', ''), span=span,
                               method=req.method, data=req.data, headers=headers, site_session=self.session,
                               raw_status=True, metadata_limit=MAX_PAGE) as (r, final):
            if bilibili.ask_again(final, r.status, headers):            # B站 当成假浏览器拦下来的：报自己的名字再问一次
                req.headers['User-Agent'] = headers['User-Agent']
                return self.fetch(req)
            if r.status in ACCESS_DENIED:
                self.last_issue = Problem('access', ACCESS_DENIED[r.status])
                if (r.status == 403 and self.session.site == '抖音' and span and req.method == 'GET'
                        and host == 'aweme.snssdk.com' and urlsplit(req.url).path == '/aweme/v1/play/'):
                    # 原提取器用 fatal=False 逐档探测。跳过被拒的可选档，重复调用就地失败。
                    # 作品页拒绝、登录、验证、限流等仍立即停止。
                    self.rejected.add(req.url)
                    raise HTTPError(Response(io.BytesIO(), req.url, {}, 403, 'Forbidden'))
                raise self.last_issue
            cap = 256 * 1024 if r.status >= 400 else MAX_PAGE
            data = b'' if req.method == 'HEAD' else self.network.read(r, cap, prefix=bool(span) or r.status >= 400)
            headers = {name: value for name, value in r.getheaders()
                       if name.lower() in ('content-type', 'content-length', 'content-range',
                                           'last-modified', 'accept-ranges', 'etag')}
            response = Response(io.BytesIO(data), final, headers, r.status, r.reason)
            if not 200 <= r.status < 300:
                raise HTTPError(response)
            if (r.getheader('Content-Type', '').startswith('text/html') and re.search(
                    r'验证码中间页|请先登录|人机验证|<title>[^<]*(?:安全验证|sign in|login|captcha)',
                    data[:8192].decode('utf-8', errors='ignore'), re.I)):
                self.last_issue = Problem('access', LOGIN)
                raise self.last_issue
            if (self.session.site == '抖音' and req.method == 'GET' and not span
                    and urlsplit(final).hostname in ('iesdouyin.com', 'www.iesdouyin.com', 'm.iesdouyin.com')
                    and len(data) < 65536 and b'_ROUTER_DATA' not in data and b'<script' in data.lower()
                    and b'challenge' in data.lower() and b'location.reload' in data):
                self.last_issue = Problem('browser_check', WEB_ONLY)
                raise self.last_issue
            return response

    def get_info_extractor(self, ie_key):
        if ie_key not in self._ies:
            raise Problem('unsupported', NO_INFO)
        return super().get_info_extractor(ie_key)

    def read(self, url, cls):
        self.last_issue = None
        instance = cls()
        self.add_info_extractor(instance)
        try:
            return instance.extract(url)
        except Problem:
            raise
        except (ExtractorError, DownloadError) as exc:
            if self.offline and isinstance(getattr(exc, 'cause', None), TransportError):
                raise self.offline from None
            if self.last_issue:
                raise self.last_issue
            if re.search(r'captcha|not a bot|unusual traffic|人机验证|安全验证|验证码', str(exc), re.I):
                raise Problem('access', VERIFY) from None
            if re.search(r'could not authenticate|invalid credentials|not authenticated|expired cookies', str(exc), re.I):
                raise Problem('access', AUTH) from None
            if self.session.site == '汽水音乐' and not getattr(exc, 'cause', None):
                raise Problem('site', exc.orig_msg) from None         # 软件自己写的原因，不含地址
            if self.session.site == 'TikTok':
                if re.search(r'blocked from accessing|permission to view|private', str(exc), re.I):
                    raise Problem('access', 'TikTok 没有允许访问此作品，请在网站确认可见性。') from None
                if re.search(r'video not available|not available in your', str(exc), re.I):
                    raise Problem('unavailable', 'TikTok 提示此作品当前不可用，无法核实视频和图片。') from None
            if re.search(r'\bdrm\b|protected|加密', str(exc), re.I):
                raise Problem('protected', '站点提供的媒体受保护，已停止处理。') from None
            if re.search('may be deleted or geo-restricted', str(exc)):           # B站：删了的和看不了的是同一句话
                raise Problem('unavailable', '视频可能已经删除，也可能这个地区看不了。在浏览器里打开这个链接，看看还在不在。') from None
            if re.search(r'not available in your (?:country|region)|geo.restrict|地区限制|所在地区', str(exc), re.I):
                raise Problem('unavailable', '网站提示当前地区不可用，已停止。') from None
            if re.search(r'HTTP Error (?:404|410)\b|video unavailable|has been removed|作品已删除',
                         str(exc), re.I):
                raise Problem('unavailable', '站点提示作品不存在或当前不可用，请核对原链接。') from None
            if re.search(r'premium.only|members.only|only available to (?:subscribers|members)|仅大会员',
                         str(exc), re.I):
                raise Problem('access', '网站要求相应订阅或会员权限，请在本机确认能否播放该作品。') from None
            if '编号与链接不符' in str(exc):
                raise Problem('mismatch', '网站返回的作品编号与链接不符，已停止。') from None
            if re.search(r'log.?in|sign.?in|cookies?|private|登录|验证|私密', str(exc), re.I):
                raise Problem('access', LOGIN) from None
            if '抖音' in str(exc):
                raise Problem('site', '抖音分享页没有返回对应作品。请核对作品能否打开，或重新复制分享链接。') from None
            if 'youtu' in (urlsplit(url).hostname or ''):
                raise Problem('site', NO_FORMATS) from None
            if self.session.site in ('哔哩哔哩', 'X', '小红书', '快手', 'TikTok'):
                raise Problem('site', self.session.site + ' 暂未返回可核实的作品。请核对单条作品链接和网页播放情况，'
                              '仅凭这次结果无法判断登录是否有效。') from None
            raise Problem('site', NO_INFO) from None
