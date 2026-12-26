"""解析和下载共用的出站策略。手工跳转，每一跳直连核对过的地址。"""
import contextlib
import copy
import http.client
import io
import ipaddress
import itertools
import re
import socket
import ssl
import threading
import time
import zlib
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from .proxy import AUTH, Route
from .runtime import Problem

MAX_URL = 8192
REDIRECTS = (301, 302, 303, 307, 308)
LOGIN = '网站要求登录或人工验证。请在本机确认访问权限，不要把登录资料发到聊天中。'
ACCESS_DENIED = {
    401: '站点要求身份验证（HTTP 401）。请在本机检查登录状态。',
    403: '站点拒绝访问这项资源（HTTP 403）。请核对是否允许公开下载。',
    407: AUTH,
    412: '站点拒绝了当前请求（HTTP 412）。请稍后重试，不能据此判定未登录。',
    429: '站点限制了请求频率（HTTP 429）。已停止，请稍后再试。',
    451: '服务器报告该内容受到访问限制（HTTP 451）。已停止。',
}
UNSAFE = '只支持公开的 HTTP(S) 媒体，已拒绝不安全的地址或跳转。'
NETWORK = ('连不上这个网站或媒体服务器，请检查网络后重试。要用代理才能打开的网站，请确认代理软件开着、线路可用。'
           '这里用的代理和软件「设置 → 网络与登录」里填的一样，没填就跟随系统代理。')
NO_MEDIA = '没有找到可验证的音视频或图片。动态网页可能需要登录或在网页中操作。'
TOO_LARGE = '页面或媒体清单过大，请提供更具体的链接。'
BAD_ENCODING = '网站发回来的内容，AI 助手读不出来。请在软件里解析这条链接。'
PACKED = ('gzip', 'deflate', 'br', 'zstd', 'compress')


def check_response_range(response, span):
    if response.status != 206:
        return
    match = re.fullmatch(r'bytes (\d{1,15})-(\d{1,15})/(\d{1,15}|\*)',
                         response.getheader('Content-Range', ''), re.I)
    if span and match:
        start, end, total = int(match[1]), int(match[2]), match[3]
        left, right = span[6:].split('-')
        length = response.getheader('Content-Length')
        if (start == int(left) and start <= end and (not right or end <= int(right))
                and (total == '*' or end < int(total)) and length in (None, str(end - start + 1))):
            return
    raise Problem('range', '服务器返回的媒体区间与请求不符，已停止读取。')


class Document(io.BytesIO):
    """压缩网页和清单专用，永不把解压得到的字节数当作远端媒体大小。"""
    def __init__(self, response, data):
        super().__init__(data)
        self.status, self.reason = response.status, response.reason
        self.headers = copy.copy(response.headers)
        for name in ('Content-Length', 'Content-Encoding', 'Content-Range', 'Transfer-Encoding'):
            del self.headers[name]
        self.headers['Content-Length'] = str(len(data))

    def getheaders(self):
        return self.headers.items()

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class TransferReader(io.RawIOBase):
    """在套接字层处理短超时，不让已超时的 SocketIO 缓冲区继续参与 HTTP 解析。"""
    def __init__(self, sock, original, check, timeout):
        self.sock = sock
        # http.client 收到 Connection: close 的响应头后会先放掉连接。
        # 保留原文件对象的引用直到正文读完，确保套接字的生命周期不变。
        self.original = original
        self.check = check
        self.timeout = timeout
        self.sock.settimeout(min(.3, timeout))

    def readable(self):
        return True

    def readinto(self, buffer):
        deadline = time.monotonic() + self.timeout
        while True:
            self.check()
            try:
                return self.sock.recv_into(buffer)
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise

    def close(self):
        try:
            self.original.close()
        finally:
            super().close()


# 代理软件的「假地址」：域名先解析到这几段保留地址，连上去时再由代理软件换回真正的网站。
FAKE = [ipaddress.ip_network(n) for n in ('198.18.0.0/15', 'fc00::/18', 'fdfe:dcba:9876::/48')]


def address_kind(value):
    """域名解析结果分四种：public、fake（代理软件的假地址）、private（内网和本机）、unusable（过渡或被污染的地址）"""
    address = ipaddress.ip_address(value)
    if address.version == 6 and address.ipv4_mapped:
        return address_kind(str(address.ipv4_mapped))
    if any(address in net for net in FAKE if net.version == address.version):
        return 'fake'
    if public_ip(value):
        return 'public'
    return 'unusable' if address.version == 6 and (address.sixtofour or address.teredo) else 'private'


def public_ip(value):
    address = ipaddress.ip_address(value)
    if address.version == 6:
        if address.ipv4_mapped:
            return public_ip(str(address.ipv4_mapped))
        # 不接受过渡、隧道及本地范围地址。
        if (address.sixtofour or address.teredo or address.is_site_local
                or address in ipaddress.ip_network('64:ff9b::/96')
                or address in ipaddress.ip_network('64:ff9b:1::/48')):
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def validate(url, sample_origin=''):
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_URL or re.search(r'[\x00-\x20\x7f\\]', url):
        raise Problem('blocked_url', UNSAFE)
    try:
        u = urlsplit(url)
        host = (u.hostname or '').encode('idna').decode('ascii').lower().rstrip('.')
        port = u.port
    except (ValueError, UnicodeError):
        raise Problem('blocked_url', UNSAFE) from None
    if u.scheme not in ('http', 'https') or not host or '@' in u.netloc or '%' in u.netloc:
        raise Problem('blocked_url', UNSAFE)
    if sample_origin and f'{u.scheme}://{u.netloc}' == sample_origin:
        return u
    if port is not None and port != (443 if u.scheme == 'https' else 80):
        raise Problem('blocked_url', UNSAFE)
    if host in ('localhost', 'localhost.localdomain') or host.endswith(('.localhost', '.local', '.internal', '.lan')):
        raise Problem('blocked_url', UNSAFE)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if ('.' not in host or not re.fullmatch(r'[a-z0-9.-]+', host)
                or re.fullmatch(r'(?:0x[a-f0-9]+|[0-9]+)(?:\.(?:0x[a-f0-9]+|[0-9]+))*', host)):
            raise Problem('blocked_url', UNSAFE) from None
    else:
        if not public_ip(str(ip)):
            raise Problem('blocked_url', UNSAFE)
    return u._replace(netloc=f'[{host}]' if ':' in host else host)


def origin_referer(url):
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, '/', '', ''))


class Network:
    def __init__(self, runtime, *, check=None, timeout=12, limit=100, read_budget=32 * 1024**2):
        self.sample_origin = runtime.sample_origin
        self.route = Route(runtime.desktop)
        self.check = check or (lambda: None)
        self.timeout = timeout
        self.limit = limit
        self.budget_lock = threading.Lock()
        self.read_remaining = read_budget
        self.plan_remaining = 8 * 1024**2
        self.ssl = None
        self.ipv6_failed = False
        self.interruptible = check is not None
        self._private = set()
        self._media_ids = {}

    def protect(self, value, site='', name=''):
        # 防止服务端把登录值回显到跳转、媒体 URL、文件名或结果。
        value = value or ''
        device = site == '哔哩哔哩' and name.lower() in ('buvid3', 'buvid4')
        if len(value) < (8 if device or value.isdecimal() else 16) or re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,}', value):
            # 短的偏好值和域名不能当特征：机房地区（useast2a）、图床（i0.hdslb.com）也存在 Cookie 里，
            # 本来就会出现在媒体地址中，拦下来就什么都下不了。纯数字的是账号编号，八位起就算。
            return
        # B 站播放地址由站点生成，可能附带账号和设备标识。它们不具备登录能力，
        # 仅允许在对应 CDN 的同名查询字段内使用。凭据本身不适用这项规则。
        if site == '哔哩哔哩' and name == 'DedeUserID' and value.isdecimal():
            self._media_ids[value] = 'mid'
        elif device and re.fullmatch(r'[a-zA-Z0-9_.-]{8,128}', value):
            self._media_ids[value] = 'buvid'
        else:
            self._private.add(value)
            if '%' in value:
                self._private.add(unquote(value))

    def check_private(self, text, *, secrets_only=False):
        if not (self._private or self._media_ids) or not isinstance(text, str):
            return
        for _ in range(3):
            if any(value in text for value in tuple(self._private)):
                raise Problem('privacy', '资源中包含敏感登录数据，已停止处理。')
            if not secrets_only and any(value in text for value in tuple(self._media_ids)):
                # 拒绝当前地址。其他独立、已核验的官方来源仍可用。
                raise Problem('media_identity', '此来源包含不应转发的标识，已拒绝该地址。')
            if '%' not in text:
                break
            text = unquote(text)

    def valid(self, url):
        u = validate(url, self.sample_origin)
        if self._media_ids and self.bili_cdn(u):
            # 只对核对用的副本去掉精确匹配的 ID。原 URL 不改写、不回传，不把登录头传到 CDN。
            self.check_private(url, secrets_only=True)
            parts = []
            for part in u.query.split('&'):
                key, _, raw = part.partition('=')
                if self._media_ids.get(unquote(raw)) != key:
                    parts.append(part)
            self.check_private(u._replace(query='&'.join(parts)).geturl())
        else:
            self.check_private(url)
        return u

    @staticmethod
    def bili_cdn(u):
        return u.scheme == 'https' and u.hostname.endswith(('.bilivideo.com', '.bilivideo.cn'))

    @staticmethod
    def resolve(host, port, sample=False):
        """返回能连的数字地址。只要有一个指向内网或本机就整个拒绝，防止域名改绑。"""
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        kinds = ['public' if sample and a[4][0] == '127.0.0.1' else address_kind(a[4][0]) for a in found]
        if 'private' in kinds:
            raise Problem('blocked_url', UNSAFE)
        return [a for a, kind in zip(found, kinds) if kind != 'unusable']

    @staticmethod
    def check_name(host, port):
        """域名交给代理解析之前，先看本机知不知道它是内网的。解析失败、被污染都不算，对端由证书核对。"""
        with contextlib.suppress(OSError):
            for found in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
                address = ipaddress.ip_address(found[4][0])
                if address_kind(found[4][0]) == 'private' and not (address.is_loopback or address.is_unspecified):
                    raise Problem('blocked_url', UNSAFE)

    def ordered(self, targets):
        """最多试四个：IPv4 和 IPv6 交替着来，免得四个全是连不上的 IPv6。IPv6 失败过一次，后面就先试 IPv4"""
        six = [t for t in targets if t[0] == socket.AF_INET6]
        four = [t for t in targets if t[0] != socket.AF_INET6]
        first = (six, four) if targets and targets[0] in six and not self.ipv6_failed else (four, six)
        return [t for pair in itertools.zip_longest(*first) for t in pair if t][:4]

    def connection(self, u):
        port = u.port or (443 if u.scheme == 'https' else 80)
        host = u.hostname
        sample = f'{u.scheme}://{u.netloc}' == self.sample_origin
        proxy = None if sample else self.route.proxy(u.scheme, host)
        if proxy and u.scheme == 'https':
            self.check_name(host, port)
            targets = [(host, port)]
        else:
            # 保留 HTTP Host 和 TLS SNI。连接使用数字地址，不二次按域名解析。明文连接走代理时也一样。
            targets = self.resolve(host, port, sample)
            if u.scheme == 'http' and any(address_kind(t[4][0]) == 'fake' for t in targets):
                # 假地址看不出代理软件最后连到哪里。明文没有证书可核对，可能被引到内网，改走 HTTPS。
                return self.connection(u._replace(scheme='https'))
        for target in self.ordered(targets):
            self.check()
            sock = None
            try:
                if proxy:
                    sock = proxy.dial(*(target if len(target) == 2 else target[4][:2]), self.timeout)
                else:
                    sock = socket.socket(*target[:3])
                    sock.settimeout(self.timeout)
                    sock.connect(target[4])
                if u.scheme == 'https':
                    if self.ssl is None:
                        context = ssl.create_default_context()
                        # 和软件下载时一样，也认自带的那份根证书：有的电脑 Windows 的清单不全，会把正常网站当成连不上
                        with contextlib.suppress(ImportError, OSError):
                            import certifi
                            context.load_verify_locations(certifi.where())
                        # 与标准 HTTPSConnection 一致，明确本机只解析 HTTP/1.1。
                        context.set_alpn_protocols(['http/1.1'])
                        self.ssl = context
                    sock = self.ssl.wrap_socket(sock, server_hostname=host)
                    # socket 已经直连并完成 TLS。使用正确的默认端口生成 Host，避免额外的 :443。
                    conn = http.client.HTTPSConnection(host, port=port, timeout=self.timeout, context=self.ssl)
                else:
                    conn = http.client.HTTPConnection(host, port=port, timeout=self.timeout)
                if self.interruptible:
                    conn.response_class = self.transfer_response
                conn.sock = sock
                return conn
            except (OSError, EOFError, http.client.HTTPException):
                self.ipv6_failed |= target[0] == socket.AF_INET6
                if sock:
                    sock.close()
        raise Problem('network', NETWORK)

    def transfer_response(self, sock, *args, **kwargs):
        response = http.client.HTTPResponse(sock, *args, **kwargs)
        response.fp = io.BufferedReader(TransferReader(sock, response.fp, self.check, self.timeout))
        return response

    @contextlib.contextmanager
    def open(self, url, *, referer='', span='', method='GET', data=None, headers=None, raw_status=False,
             metadata_limit=0, site_session=None, playback=None, first_location=False):
        if method not in ('GET', 'HEAD', 'POST') or (method == 'POST' and not isinstance(data, bytes)):
            raise Problem('method', '不支持这个站点的请求方式。')
        sent = {'User-Agent': 'LinkDownloader/1.0', 'Accept': '*/*', 'Accept-Encoding': 'identity',
                'Connection': 'close'}
        for key, value in (headers or {}).items():
            name = key.title()
            if name in ('Accept', 'Content-Type', 'Accept-Language') and isinstance(value, str):
                sent[name] = value
        page = self.valid(referer) if referer else None
        if page:
            sent['Referer'] = origin_referer(page.geturl())
            if not site_session:
                from .site_session import media_headers, media_referer
                sent.update(media_headers(sent['Referer']))
                # 独立下载进程不读登录。也从站点原始资源地址识别这两个字段，阻止跨域重定向回显。
                if sent['Referer'] == 'https://www.bilibili.com/':
                    initial = self.valid(url)
                    if self.bili_cdn(initial):
                        for pair in initial.query.split('&'):
                            field, _, value = pair.partition('=')
                            if field in ('mid', 'buvid'):
                                self.protect(unquote(value), '哔哩哔哩', 'DedeUserID' if field == 'mid' else 'buvid3')
        if span:
            if not re.fullmatch(r'bytes=[0-9]{1,15}-[0-9]{0,15}', span):
                raise Problem('range', '不支持这个媒体区间。')
            sent['Range'] = span
        for hop in range(6):
            self.check()
            with self.budget_lock:
                self.limit -= 1
                if self.limit < 0:
                    raise Problem('too_many', '页面请求过多，请提供具体作品或媒体链接。')
            u = self.valid(url)
            target = quote(urlunsplit(('', '', u.path or '/', u.query, '')), safe='/%:@?&=,+;!$()~*[]-._')
            conn = None
            try:
                conn = self.connection(u)
                extra = site_session.headers(u, headers, hop == 0, method) if site_session else {}
                if playback and not hop and not site_session:
                    extra.update(playback.headers(u, page, method))
                elif page and not site_session and (ref := media_referer(u, page)):
                    extra['Referer'] = ref
                if site_session and metadata_limit and not span and method != 'HEAD':
                    extra['Accept-Encoding'] = 'gzip, deflate'
                conn.request(method, target, body=data, headers={**sent, **extra})
                response = conn.getresponse()
            except Problem:
                if conn:
                    conn.close()
                raise
            except (OSError, http.client.HTTPException, ValueError, UnicodeError):
                if conn:
                    conn.close()
                raise Problem('network', NETWORK) from None
            with contextlib.closing(conn), response:
                if site_session:
                    site_session.receive(u, response, hop == 0, method)
                if response.status in REDIRECTS:
                    location = response.getheader('Location', '')
                    if not location or (method == 'POST' and response.status in (307, 308)):
                        raise Problem('redirect', '重定向无效或不受支持。')
                    url = urljoin(url, location)
                    if first_location:
                        # 调用方只从官方短链首跳取得作品编号，不继承跳转参数、登录或响应体。
                        # 这个地址没有打开过，也没查里面有没有登录资料：要用它，由调用方自己查。
                        yield response, validate(url, self.sample_origin).geturl()
                        return
                    if u.scheme == 'https' and urlsplit(url).scheme != 'https':
                        raise Problem('blocked_url', UNSAFE)
                    if method == 'POST':
                        method, data = 'GET', None
                        sent.pop('Content-Type', None)
                    continue
                if response.status in ACCESS_DENIED:
                    # 即使拒绝页内容过长或用了不支持的编码，也只报告明确状态，不读取或回显拒绝页。
                    if raw_status:
                        yield response, u.geturl()
                        return
                    raise Problem('access', ACCESS_DENIED[response.status])
                if not raw_status:
                    if response.status not in (200, 206):
                        raise Problem('http', f'媒体服务器返回 HTTP {int(response.status)}，请尝试重新解析。')
                if first_location:
                    yield response, u.geturl()
                    return
                check_response_range(response, span)
                # 有的存储服务在这里写 aws-chunked、utf-8 之类，内容并没有压缩
                labels = [x.removeprefix('x-') for x in re.findall(r'[\w-]+', response.getheader('Content-Encoding', '').lower())]
                encoding = ','.join(x for x in labels if x in PACKED)
                if encoding and method != 'HEAD':
                    mime = response.headers.get_content_type().lower()
                    if not metadata_limit or encoding not in ('gzip', 'deflate') or not (
                            mime.startswith('text/') or mime.endswith(('json', 'xml', 'mpegurl', 'javascript'))):
                        raise Problem('encoding', BAD_ENCODING)
                    if response.status == 206:
                        # 区间指压缩后的表示，不能直接当成网页片段或音视频索引。
                        if method != 'GET' or not span:
                            raise Problem('encoding', BAD_ENCODING)
                        span = ''
                        sent.pop('Range', None)
                        continue
                    with self.decode(response, encoding, metadata_limit) as document:
                        yield document, u.geturl()
                    return
                yield response, u.geturl()
                return
        raise Problem('redirect', '链接跳转次数过多。')

    def decode(self, response, encoding, limit):
        content = self.read(response, limit)
        try:
            decoder = zlib.decompressobj(31 if encoding == 'gzip' else 15)
            data = decoder.decompress(content, limit + 1)
        except zlib.error:
            raise Problem('encoding', BAD_ENCODING) from None
        if len(data) > limit or decoder.unconsumed_tail:
            raise Problem('too_large', TOO_LARGE)
        if not decoder.eof or decoder.unused_data:
            raise Problem('encoding', BAD_ENCODING)
        return Document(response, data)

    def read(self, response, limit, *, prefix=False):
        chunks = bytearray()
        deadline = time.monotonic() + self.timeout * 2
        while len(chunks) < limit + (not prefix):
            self.check()
            if time.monotonic() > deadline:
                raise Problem('timeout', '读取媒体信息超时。')
            with self.budget_lock:
                size = min(65536, limit + (not prefix) - len(chunks), max(0, self.read_remaining) + 1)
            try:
                block = response.read(size)
            except (OSError, http.client.HTTPException):
                raise Problem('network', NETWORK) from None
            if not block:
                break
            with self.budget_lock:
                self.read_remaining -= len(block)
                if self.read_remaining < 0:
                    raise Problem('too_large', TOO_LARGE)
            chunks.extend(block)
        if len(chunks) > limit:
            raise Problem('too_large', TOO_LARGE)
        if getattr(response, 'length', 0) and (not prefix or len(chunks) < limit):
            raise Problem('network', NETWORK)
        return bytes(chunks)
