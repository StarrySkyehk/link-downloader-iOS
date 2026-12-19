"""只在用户点复制后，匿名核对当前清晰度的单文件。地址不进历史和日志。"""
import http.client
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit


_BLOCK = ('has_drm', 'is_live', 'is_private', 'requires_login', 'cookies', 'http_cookies', 'fragments',
          'manifest_url', 'fragment_base_url', 'requested_fragments', 'extra_param_to_segment_url', 'http_post_data')
_HEADERS = {'accept', 'accept-encoding', 'accept-language', 'user-agent', 'sec-fetch-mode', 'connection'}
_PRIVATE = re.compile(r'(?:^|[-_/.])(?:auth|secret|expires?|signed?|sig|signature|token|private|key|access|session|'
                      r'policy|secure|hmac|jwt|part|segment|fragment|chunk)(?:$|[-_/.0-9])|[a-f0-9]{24}|[a-z0-9_-]{36}', re.I)


def _format(info, opt):
    if not opt or opt.kind not in ('video', 'audio') or opt.convert or len(opt.streams) != 1:
        return
    fid = opt.streams[0][0]
    if not fid or fid != opt.format:
        return
    matches = [f for f in info.get('formats') or [info] if f.get('format_id') == fid]
    if len(matches) != 1:
        return
    f = matches[0]
    for source in (info, f):
        if any(source.get(k) for k in _BLOCK) or source.get('availability') not in (None, 'public'):
            return
        if any(k.lower() not in _HEADERS for k in (source.get('http_headers') or {})):
            return
    if f.get('protocol') not in (None, 'http', 'https') or f.get('acodec') == 'none':
        return
    if (f.get('vcodec') == 'none') != (opt.kind == 'audio'):
        return
    url = f.get('url') or ''
    if not re.fullmatch(r'https?://[a-zA-Z0-9.-]+/[a-zA-Z0-9._/-]+', url):
        return
    u = urlsplit(url)
    host = u.hostname or ''
    if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,24}', host) or host.endswith(('.local', '.internal', '.localhost')):
        return
    if _PRIVATE.search(u.path) or '..' in u.path:
        return
    ext = u.path.rsplit('.', 1)[-1].lower()
    if ext not in (('m4a', 'mp3') if opt.kind == 'audio' else ('mp4', 'webm')) or f.get('ext') != ext:
        return
    return f


def candidate(info, opt):
    """可在菜单中提供检查入口。这里不发请求。"""
    return bool(_format(info, opt))


def _connection(u):
    # 只连接本次核对过的公网地址。保留原主机名用于 HTTPS 证书检查。
    cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
    conn = cls(u.hostname, timeout=4)
    addresses = socket.getaddrinfo(u.hostname, conn.port, type=socket.SOCK_STREAM)
    ip = ipaddress.ip_address(addresses[0][4][0])
    if not ip.is_global or ip.is_multicast:
        raise ValueError()
    sock = socket.create_connection((str(ip), conn.port), timeout=4)
    try:
        if u.scheme == 'https':
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
        conn.sock = sock
        return conn
    except Exception:
        sock.close()
        raise


def _boxes(data):
    pos = 0
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], 'big')
        header = 8
        if length == 1:
            length = int.from_bytes(data[pos + 8:pos + 16], 'big')
            header = 16
        elif length == 0:
            length = len(data) - pos
        if length < header or pos + length > len(data):
            break
        yield data[pos + 4:pos + 8], data[pos + header:pos + length]
        pos += length


def _tracks(data, path=(b'moov', b'trak', b'mdia', b'hdlr')):
    for key, body in _boxes(data):
        if key != path[0]:
            continue
        if len(path) == 1:
            yield body[8:12]
        else:
            yield from _tracks(body, path[1:])


def _mp3_frame(data):
    # ID3 是歌曲信息，单独的标签也可能有几十 KiB。跳过标签后至少要有一帧完整的 Layer III。
    pos = 0
    if data.startswith(b'ID3'):
        if len(data) < 10 or data[3] not in (2, 3, 4) or any(n >= 128 for n in data[6:10]):
            return False
        pos = 10 + sum(n << (21 - 7 * i) for i, n in enumerate(data[6:10]))
        if data[3] == 4 and data[5] & 16:
            pos += 10  # 带尾标的 ID3v2.4
    if pos + 4 > len(data) or data[pos] != 0xff or data[pos + 1] & 0xe6 != 0xe2:
        return False
    version = data[pos + 1] >> 3 & 3
    rate, sample, pad = data[pos + 2] >> 4, data[pos + 2] >> 2 & 3, data[pos + 2] >> 1 & 1
    if version == 1 or rate in (0, 15) or sample == 3:
        return False
    rates = ((32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320) if version == 3 else
             (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))
    hz = (44100, 48000, 32000)[sample] // {3: 1, 2: 2, 0: 4}[version]
    length = (144000 if version == 3 else 72000) * rates[rate - 1] // hz + pad
    return pos + length <= len(data)


def _webm_tracks(data):
    # 只在核验范围内能看到音画两种轨道及后面的数据块时提供复制。
    if not data.startswith(b'\x1a\x45\xdf\xa3'):
        return False
    tracks = data.find(b'\x16\x54\xae\x6b')
    cluster = data.find(b'\x1f\x43\xb6\x75', tracks + 4)
    if tracks < 0 or cluster < 0:
        return False
    header = data[tracks:cluster]
    return (b'\x83\x81\x01' in header and b'\x83\x81\x02' in header
            and b'V_' in header and b'A_' in header and re.search(b'[\xa1\xa3].{6}', data[cluster + 4:], re.S) is not None)


def _matches(f, mime, data, complete):
    ext = f['ext']
    if ext == 'mp3':
        return mime == 'audio/mpeg' and _mp3_frame(data)
    known = f.get('vcodec') not in ('none', 'unknown', None, '') and f.get('acodec') not in ('none', 'unknown', None, '')
    if ext == 'webm':
        return mime == 'video/webm' and known and _webm_tracks(data)
    if data[4:8] != b'ftyp':
        return False
    # 已经读完的小文件必须包含实际数据，不能把分段播放的初始化文件当成整片。
    if complete and not any(key == b'mdat' and body for key, body in _boxes(data)):
        return False
    tracks = set(_tracks(data))
    if ext == 'm4a':
        return mime in ('audio/mp4', 'audio/x-m4a') and b'soun' in tracks and b'vide' not in tracks
    return mime == 'video/mp4' and ({b'soun', b'vide'} <= tracks or not complete and not tracks and known and b'mdat' in data)


def verify(info, opt):
    """不跟跳转，不带浏览器状态。失败只返回空串，异常原文可能含地址。"""
    try:
        f = _format(info, opt)
        if not f:
            return ''
        u = urlsplit(f['url'])
        conn = _connection(u)
        try:
            conn.request('GET', u.path)
            with conn.getresponse() as r:
                if r.status != 200 or r.getheader('Set-Cookie') or r.getheader('Content-Range'):
                    return ''
                if re.search('private|no-store', r.getheader('Cache-Control', ''), re.I):
                    return ''
                size = int(r.getheader('Content-Length', '0'))
                if size < 64 or f.get('filesize') and f['filesize'] != size:
                    return ''
                end = time.monotonic() + 4
                data = bytearray()
                count = min(size, 65536)
                while len(data) < count:
                    part = r.read1(count - len(data))
                    if not part or time.monotonic() > end:
                        return ''
                    data.extend(part)
                if _matches(f, r.headers.get_content_type(), bytes(data), size == len(data)):
                    return f['url']
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        pass
    return ''
