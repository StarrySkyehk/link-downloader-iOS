"""只读取网页和有限的样本、索引及清单。普通网页保留 <video> 与各自 source 的对应关系。"""
import hashlib
import html
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote, urldefrag, urljoin, urlsplit

from .catalog import MAX_IMAGES, MAX_ITEMS, media_item
from .media import IMAGE_TYPES, MAX_IMAGE, demux, probe_bytes
from .network import LOGIN, NO_MEDIA, Network
from .runtime import Problem

HEADER = 96 * 1024
MAX_PAGE = 3 * 1024 * 1024
SHARE_URL = re.compile(r'https?://[^\s"<>“”‘’【】（）。，；、！？：]+', re.I)
LIMITED = '部分来源无法核实，只列出已查到的选项。'


def share_urls(text):
    from app.core import extract_urls
    from .sites import site_name

    def encode_url(match):
        url, words = match[0], ''
        if '\\' in url or any(ord(c) < 32 for c in url):
            raise Problem('blocked_url', '分享链接含有不安全的字符。')
        if url.isascii():
            return url
        try:
            if site_name(url):
                # 这些网站的网址里一般没有汉字，后面紧跟着的是用户自己说的话，extract_urls 会在那里切断。
                # 抖音搜索页的作品编号写在搜索词后面，所以到最后一个「?名字=」为止都算网址
                known = re.match(r'[^:]*:[^:]*[?&][A-Za-z_]\w*=[!-~]*', url)
                if not known:
                    return url
                url, words = known[0], url[known.end():]
            parts = urlsplit(url)
            host = parts.netloc.encode('idna').decode('ascii')
            return quote(parts._replace(netloc=host).geturl(), safe="/%:@?&=,+;!$()~*[]-._'#") + words
        except (ValueError, UnicodeError):
            raise Problem('input', '链接字符无效，请复制完整的公开链接。') from None

    return extract_urls(SHARE_URL.sub(encode_url, text))


def strings(value):
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str) and v.strip()]


class Page(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.title = ''
        self.poster = ''
        self.groups = []
        self.metadata = []
        self.jsonld = False
        self.images = []
        self.current = None
        self.embeds = []
        self.in_title = False
        self.article = 0

    def handle_starttag(self, tag, pairs):
        a = dict(pairs)
        src = a.get('data-src') or a.get('src')
        if tag == 'script':
            self.jsonld = (a.get('type') or '').lower().strip() == 'application/ld+json'
        if tag == 'title':
            self.in_title = True
        if tag in ('article', 'figure', 'main'):
            self.article += 1
        if tag in ('video', 'audio'):
            self.current = dict(label=a.get('title') or a.get('aria-label'), cover=a.get('poster'), urls=[])
            self.groups.append(self.current)
        if src and tag in ('source', 'video', 'audio') and self.current is not None:
            self.current['urls'].append(src)
        if tag == 'img' and src and (self.article or 'gallery' in (a.get('class') or '')):
            self.images.append(src)
        if tag in ('iframe', 'embed') and src:
            self.embeds.append(src)
        if tag == 'meta' and a.get('content'):
            prop, value = a.get('property') or a.get('name'), a['content']
            if prop == 'og:title' and not self.title:
                self.title = value
            if prop in ('og:image', 'twitter:image'):
                self.poster = value
            if prop in ('og:video', 'og:video:url', 'og:video:secure_url', 'twitter:player:stream'):
                self.metadata.append(dict(label=None, cover=None, urls=[value]))
            if a.get('itemprop') in ('contentUrl', 'contentURL'):
                self.metadata.append(dict(label=None, cover=None, urls=[value]))

    def handle_endtag(self, tag):
        if tag == 'script':
            self.jsonld = False
        if tag == 'title':
            self.in_title = False
        if tag in ('article', 'figure', 'main'):
            self.article = max(0, self.article - 1)
        if tag in ('video', 'audio'):
            self.current = None

    def handle_data(self, data):
        if self.in_title and len(self.title) < 512:
            self.title += data
        if self.jsonld and len(data) <= 512 * 1024:
            try:
                self.structured(json.loads(data))
            except (ValueError, RecursionError):
                pass

    def structured(self, block, depth=0):
        if depth > 5 or len(self.metadata) >= MAX_ITEMS:
            return
        if isinstance(block, list):
            for node in block[:MAX_ITEMS]:
                self.structured(node, depth+1)
        elif isinstance(block, dict):
            kinds = strings(block.get('@type'))
            if 'VideoObject' in kinds or 'AudioObject' in kinds:
                urls = strings(block.get('contentUrl') or block.get('contentURL'))
                if urls:
                    title = next(iter(strings(block.get('name'))), None)
                    cover = next(iter(strings(block.get('thumbnailUrl'))), None)
                    self.metadata.append(dict(label=title, cover=cover, urls=urls))
                else:
                    self.embeds.extend(strings(block.get('embedUrl'))[:1])
            for key in ('@graph', 'video', 'audio', 'mainEntity', 'itemListElement', 'item'):
                if key in block:
                    self.structured(block[key], depth+1)

    def candidates(self, text):
        from app.page_sniff import find_in_html

        seen = set()
        groups = [g for g in self.groups + self.metadata if g['urls']][:MAX_ITEMS]
        if not any(g['urls'] for g in groups):
            groups = [dict(label=None, cover=None, urls=[u]) for u, *_ in find_in_html(text, self.url)[:MAX_ITEMS]]
        unique = []
        for group in groups:
            urls = []
            for raw in group['urls'][:12]:
                try:
                    u = urldefrag(urljoin(self.url, raw)).url
                except ValueError:
                    continue
                if u not in seen:
                    seen.add(u)
                    urls.append(u)
            if urls:
                unique.append((group['label'] or self.title or '网页媒体', urls, group['cover'] or self.poster))
        for index, (title, urls, cover) in enumerate(unique, 1):
            yield f'{title} · {index}' if len(unique) > 1 else title, urls, cover


def content_size(response):
    value = response.getheader('Content-Range', '').split('/')[-1] if response.status == 206 else response.getheader('Content-Length')
    return int(value) if value and value.isdecimal() and len(value) < 16 else 0


def image_ref(net, url, base):
    if not url or not isinstance(url, str):
        return None
    try:
        return {'url': net.valid(urljoin(base, html.unescape(url))).geturl(), 'referer': base}
    except (Problem, ValueError):
        return None


def verified_image(url, ref, head, size, etag):
    from app.core import sniff_ext

    if sniff_ext(head[:32]) not in IMAGE_TYPES:
        raise Problem('image', '站点返回的不是支持的图片。')
    if size > MAX_IMAGE:
        raise Problem('image', '图片超过单张允许的大小。')
    return dict(url=url, referer=ref, filesize=size, etag=etag or '', head_size=len(head),
                head_sha256=hashlib.sha256(head).hexdigest())


def image_header(net, ref):
    with net.open(ref['url'], span='bytes=0-511', referer=ref['referer']) as (r, final):
        prefix = net.read(r, 512, prefix=True)
        return verified_image(final, ref['referer'], prefix, content_size(r), r.getheader('ETag'))


def cover_ref(net, url, base):
    ref = image_ref(net, url, base)
    if ref:
        try:
            return image_header(net, ref)
        except (Problem, OSError):
            return None
    return None


def direct(runtime, net, url, ref, head, size, etag, playback=None):
    from app.extractors import mp4_info_range

    prefix = head
    if head[4:8] in (b'ftyp', b'mdat', b'free'):
        extra = mp4_info_range(head, size)
        if extra and extra[1] >= extra[0]:
            start, end = extra
            with net.open(url, referer=ref, span=f'bytes={start}-{end}', playback=playback) as (r, _):
                if r.status == 206 and r.getheader('Content-Range', '').startswith(f'bytes {start}-'):
                    tail = net.read(r, end - start + 1, prefix=True)
                    head = (head if start == len(head) else head[:int.from_bytes(head[:4])]) + tail
    meta = probe_bytes(runtime, head)
    return {**meta, 'url': url, 'referer': ref, 'protocol': urlsplit(url).scheme,
            'format_id': 'direct', 'filesize': size, 'etag': etag or '',
            'head_sha256': hashlib.sha256(prefix).hexdigest(), 'head_size': len(prefix),
            'ext': 'mp4' if meta['vcodec'] != 'none' else 'm4a'}


class Inspector:
    def __init__(self, runtime):
        self.runtime = runtime
        self.net = Network(runtime, timeout=7, limit=MAX_IMAGES + 25)
        self.warnings = []

    def gallery(self, urls, base):
        if len(urls) > MAX_IMAGES:
            raise Problem('gallery', '图集超过本地助手一次支持的数量。')
        refs = [image_ref(self.net, raw, base) for raw in urls]
        if not all(refs):
            raise Problem('gallery', '图集中包含不受支持的地址，已停止解析。')
        by_url = {}
        for ref in refs:
            if ref['url'] in by_url:
                continue
            try:
                by_url[ref['url']] = image_header(self.net, ref)
            except Problem as exc:
                if exc.code not in ('image', 'http', 'network', 'range', 'encoding', 'timeout'):
                    raise
                by_url[ref['url']] = None
        # 同一张图可能在不同位置出现。只复用检查结果，不折叠或重排图集序号。
        checked = [by_url[ref['url']] for ref in refs]
        if refs and not any(checked):
            raise Problem('gallery', '没有找到能核实的图片。请检查页面或重新解析。')
        if not all(checked):
            self.warnings.append('有图片无法核实。仅能选择列出的原序号，不能直接保存全部。')
        return checked

    def read(self, url, ref='', *, page=False, playback=None):
        with self.net.open(url, span=f'bytes=0-{HEADER-1}', referer=ref, metadata_limit=MAX_PAGE,
                           playback=playback) as (r, final):
            if playback and final != url:
                playback = None
            mime = r.getheader('Content-Type', '').split(';')[0].strip().lower()
            head = self.net.read(r, HEADER, prefix=True)
            etag, size = r.getheader('ETag'), content_size(r)
            if not head:
                raise Problem('empty', NO_MEDIA)
            if (head.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'#EXTM3U') or 'dash+xml' in mime
                    or re.search(rb'<MPD[\s>]', head[:2048])):
                from . import segments
                try:
                    if r.status == 206 and (not size or size > len(head)):
                        text, final = segments.get_manifest(self.net, final, ref)
                    else:
                        if r.status == 200:
                            head += self.net.read(r, segments.MAX_MANIFEST - len(head))
                        text = head.decode('utf-8-sig')
                except UnicodeError:
                    raise Problem('manifest', segments.UNSUPPORTED) from None
                return segments.parse(self.runtime, self.net, final, ref, text, self.warnings)
            if page:
                from app.core import sniff_ext
                if sniff_ext(head[:32]) in IMAGE_TYPES:
                    return [media_item('图片', [], images=[verified_image(final, ref, head, size, etag)])]
            try:
                media = demux(head)
            except Problem:
                media = None
            if not media and (mime.startswith(('text/', 'application/xhtml')) or head.lstrip().startswith(b'<')):
                if not page:
                    raise Problem('media', NO_MEDIA)
                if r.status == 206 and (not size or size > len(head)):
                    with self.net.open(final, referer=ref, metadata_limit=MAX_PAGE) as (full, _):
                        head = self.net.read(full, MAX_PAGE)
                elif r.status == 200:
                    head += self.net.read(r, MAX_PAGE - len(head))
                try:
                    text = head.decode(r.headers.get_content_charset() or 'utf-8', errors='replace')
                except (LookupError, UnicodeError):
                    text = head.decode('utf-8', errors='replace')
                return self.html(final, text, nested=bool(ref))
            if page and not media and mime.startswith('image/'):
                raise Problem('image', '站点返回的不是支持的图片。')
        stream = direct(self.runtime, self.net, final, ref, head, size, etag, playback)
        if playback:
            stream['_playback'] = playback.pack()
        return [stream]

    def html(self, url, text, nested):
        from .sites import site_name

        page = Page(url)
        page.feed(text)
        if re.search(r'请先登录|安全验证|人机验证|captcha|sign in to (?:continue|view)|^log.?in\b',
                     page.title.strip(), re.I):
            raise Problem('access', LOGIN)
        items = []
        last = None
        for title, sources, poster in page.candidates(text):
            formats = []
            for src in sources:
                try:
                    parts = self.read(src, url)
                    for source in parts:
                        if 'parts' not in source and source['vcodec'] != 'none' and source['acodec'] == 'none':
                            source['silent'] = True
                        formats.append(dict(source, format_id=str(len(formats) + 1)))
                except Problem as exc:
                    last = exc
            if formats:
                cover = cover_ref(self.net, poster, url)
                items.append(media_item(title, formats, cover))
        if not nested:
            for raw in list(dict.fromkeys(page.embeds))[:3]:
                try:
                    inner = urldefrag(urljoin(url, raw)).url
                    embedded = site_name(inner) in ('YouTube', 'Vimeo', '哔哩哔哩')
                    if (urlsplit(inner).hostname == urlsplit(url).hostname or embedded) and inner != url:
                        items.extend(self.link(inner, url))
                except Problem as exc:
                    last = exc
                except ValueError:
                    continue
                if len(items) >= MAX_ITEMS:
                    break
        if not items and page.images and not page.groups and not page.metadata:
            refs = self.gallery(page.images, url)
            items.append(media_item(page.title or '网页图集', [], images=refs))
        if not items:
            if last:
                raise last
            if re.search(r'请先登录|安全验证|人机验证|captcha|sign in to (?:continue|view)', text[:20000], re.I):
                raise Problem('access', LOGIN)
            raise Problem('empty', NO_MEDIA)
        if last and LIMITED not in self.warnings:
            self.warnings.append(LIMITED)
        return items

    def link(self, url, ref=''):
        from .sites import extract

        self.net.valid(url)
        site_items = extract(self, url, allow_login=not ref)
        if site_items is not None:
            return site_items
        values = self.read(url, ref, page=True)
        if values and 'options' not in values[0]:
            return [media_item('直链媒体', values, platform='直链')]
        return values

    def inspect(self, text):
        from .sites import desktop_url, site_name

        if not isinstance(text, str) or len(text) > 16000:
            raise Problem('input', '分享内容过长，请只发送需要解析的链接。')
        if re.search(r'(?im)^(?:[ \t]*(?:cookie|set-cookie|authorization|proxy-authorization)\s*[:：]'
                     r'|#(?: Netscape HTTP Cookie File|HttpOnly_)|\S+\t(?:TRUE|FALSE)\t/[^\n]*\t)'
                     r'|\b(?:SESSDATA|SAPISID|auth_token|sid_tt|web_session|sessionid)=\S{8,}', text):
            raise Problem('privacy', '输入可能包含登录资料，已停止。请只提供公开作品链接，在本机单独管理登录。')
        urls = share_urls(text)
        if not 1 <= len(urls) <= 5:
            raise Problem('input', '请提供 1 到 5 个公开媒体链接或包含链接的分享文案。')
        for url in urls:
            self.net.valid(url)
        urls = [desktop_url(url) for url in urls]
        items = []
        failures = []
        paused = set()
        last = None
        for number, url in enumerate(urls, 1):
            start = len(self.warnings)
            site = site_name(url)
            try:
                if site in paused:
                    raise Problem('skipped', f'{site}前一条链接遇到访问限制，本次未再请求同站链接。')
                batch = self.link(url)
                items.extend(dict(item, link_index=number, position=i) for i, item in enumerate(batch, 1))
            except Problem as exc:
                if site and (exc.code == 'browser_check' or
                             exc.code == 'access' and re.search('HTTP 4(?:12|29)|验证', str(exc))):
                    paused.add(site)
                last = exc
                failures.append(dict(link_index=number, code=exc.code, message=str(exc)))
                self.warnings.append(str(exc))
            if len(urls) > 1:
                self.warnings[start:] = [f'第 {number} 个链接，{message}' for message in self.warnings[start:]]
            if len(items) >= MAX_ITEMS:
                self.warnings.append(f'最多列出前 {MAX_ITEMS} 个作品。')
                break
        if not items:
            if len(failures) > 1:
                raise Problem('batch', '\n'.join(self.warnings))
            raise last or Problem('empty', NO_MEDIA)
        return dict(items=items[:MAX_ITEMS], warnings=self.warnings, **({'link_errors': failures} if failures else {}))
