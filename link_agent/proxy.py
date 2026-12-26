"""网络代理。和桌面版用同一个：软件里填了就用填的，没填就跟随 Windows 系统代理。"""
import base64
import http.client
import re
import socket
import urllib.request
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import unquote, urlsplit

from .desktop import saved_proxy
from .runtime import Problem

BAD = ('软件里填的代理地址用不了。请在软件「设置 → 网络与登录」里写成 http://地址:端口 或 socks5://地址:端口，'
       '也可以留空，跟随系统代理。')
AUTH = ('代理要求账号和密码（HTTP 407）。请在软件「设置 → 网络与登录」的代理里写成 http://账号:密码@地址:端口，'
        '不要发到聊天里。')
KINDS = {'http': 'http', 'socks': 'socks4', 'socks4': 'socks4', 'socks4a': 'socks4',
         'socks5': 'socks5', 'socks5h': 'socks5'}


@dataclass(frozen=True)
class Proxy:
    kind: str
    host: str
    port: int
    user: str = field(default='', repr=False)
    password: str = field(default='', repr=False)

    def dial(self, host, port, timeout):
        """请代理接通目标，返回可直接收发的套接字。host 是域名时由代理解析。"""
        if self.kind == 'http':
            headers = {}
            if self.user or self.password:
                account = base64.b64encode(f'{self.user}:{self.password}'.encode()).decode()
                headers['Proxy-Authorization'] = 'Basic ' + account
            conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
            conn.set_tunnel(host, port, headers)
            try:
                conn.connect()
            except OSError as exc:
                conn.close()
                if re.search(r'failed: 407\b', str(exc)):
                    raise Problem('proxy', AUTH) from None
                raise
            return conn.sock
        from yt_dlp.socks import ProxyType, sockssocket
        family = socket.AF_INET6 if ':' in self.host else socket.AF_INET
        sock = sockssocket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.setproxy(ProxyType.SOCKS5 if self.kind == 'socks5' else ProxyType.SOCKS4A,
                          self.host, self.port, True, self.user, self.password)
            sock.connect((host, port))
        except BaseException:
            sock.close()
            raise
        return sock


def parse(text):
    try:
        u = urlsplit(text if '://' in text else 'http://' + text.removeprefix('//'))
        if not u.hostname or not u.port:
            raise ValueError
        return Proxy(KINDS[u.scheme.lower()], u.hostname, u.port, unquote(u.username or ''), unquote(u.password or ''))
    except (ValueError, KeyError):
        raise Problem('proxy', BAD) from None


class Route:
    """为每个主机决定直连还是走代理。没有给出软件目录（自制素材测试）时一律直连。"""

    def __init__(self, folder):
        self.folder = folder

    @cached_property
    def own(self):
        text = saved_proxy(self.folder)
        return parse(text) if text else None

    @cached_property
    def system(self):
        return urllib.request.getproxies_registry() if self.folder else {}

    def proxy(self, scheme, host):
        if self.own:
            return self.own
        text = self.system.get(scheme)
        return parse(text) if text and not urllib.request.proxy_bypass_registry(host) else None
