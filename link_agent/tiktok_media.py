"""只接收作品页本次签发的播放标记。软件里保存的登录记录不能用作播放标记。"""
import re
import time

from .runtime import Problem
from .site_session import login_route, safe_value

NAME = 'tt_chain_token'
EXPIRED = '本次 TikTok 播放信息已过期或不匹配。请重新解析作品。'


def video_page(page):
    return (page.hostname == 'www.tiktok.com' and '/video/' in page.path
            and login_route('TikTok', page, 'GET'))


def video_file(u):
    return (u.scheme == 'https' and re.fullmatch(
        r'v[0-9]{1,3}-webapp(?:-prime)?(?:\.(?:us|eu))?\.tiktok\.com', u.netloc)
        and u.path.startswith('/video/') and '..' not in u.path and '%' not in u.path)


def valid_value(value):
    return isinstance(value, str) and re.fullmatch(r'[\x21-\x3a\x3c-\x7e]{8,4096}', value)


class PagePlayback:
    def __init__(self, network, agent):
        self.network, self.agent = network, agent
        self.record = None

    def receive(self, page, response, jar, request):
        if response.status != 200 or not video_page(page):
            return
        self.record = None
        # 只取此响应新发的、可用于同站子域的字段。即使原来的 jar 里有同名值也不读取。
        for cookie in jar.make_cookies(response, request):
            if (cookie.name != NAME or cookie.domain != '.tiktok.com' or cookie.path != '/'
                    or not cookie.domain_specified or not valid_value(cookie.value) or cookie.is_expired()):
                continue
            try:
                self.network.check_private(cookie.value)
            except Problem:
                continue
            self.network.protect(cookie.value)
            end = time.time() + 1800
            self.record = dict(page=page._replace(query='', fragment='').geturl(), value=cookie.value,
                               until=min(end, cookie.expires or end), agent=self.agent)

    def issue(self, url, ref):
        if self.record and self.record['page'] == ref:
            u = self.network.valid(url)
            if video_file(u):
                return Playback(dict(self.record, target=u.geturl()))


class Playback:
    def __init__(self, record):
        self.record = record

    def headers(self, u, page, method):
        data = self.record
        if (method != 'GET' or not page or not video_page(page) or not video_file(u)
                or page.geturl() != data['page'] or u.geturl() != data['target']
                or time.time() >= data['until'] or not valid_value(data['value'])
                or not safe_value(data['agent'])):
            raise Problem('expired', EXPIRED)
        return {'User-Agent': data['agent'], 'Cookie': NAME + '=' + data['value']}

    def pack(self):
        # 额外的单独密封让准备选项的 MCP 进程也不必读取标记。它随私有媒体计划一同过期。
        from .store import seal
        return seal(self.record).hex()

    @classmethod
    def restore(cls, network, payload):
        from .store import unseal
        record = unseal(bytes.fromhex(payload))
        network.protect(record['value'])
        return cls(record)
