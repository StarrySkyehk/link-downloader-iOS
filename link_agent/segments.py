"""仅处理有限、未加密的点播清单。地址逐一验证，远端清单本身永不交给 FFmpeg。"""
import hashlib
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin
from xml.etree import ElementTree

from .media import probe_bytes
from .network import TOO_LARGE, origin_referer
from .runtime import Problem

MAX_PARTS = 12000
MAX_VARIANTS = 12
MAX_MANIFEST = 2 * 1024 * 1024
PARTIAL = '部分清单档位无法核实或数量过多，只列出已经探测到的选项。'
UNSUPPORTED = '这份媒体清单不完整或超出了支持范围，请提供普通点播链接。'
LIVE = '这是直播或尚未结束的清单，本地助手只保存点播内容。'
PROTECTED = '检测到受保护或加密的媒体，已停止处理。'


def together(work, items, soft=()):
    """最多三个一起做，按原来的次序给出 [(结果, 错)]。每个请求都要重新连一次，网站离得远时一个一个问，一条推文要等二十多秒。
    错的种类在 soft 里，只算这一个不行。别的错一出，还没开始的就不再去问，直接报最前面的那个错。"""
    stop = threading.Event()

    def one(item):
        if stop.is_set():
            return None, None
        try:
            return work(item), None
        except Exception as exc:
            if getattr(exc, 'code', None) not in soft:
                stop.set()
            return None, exc

    with ThreadPoolExecutor(max_workers=3) as pool:
        done = list(pool.map(one, items))
    for _, exc in done:
        if exc and getattr(exc, 'code', None) not in soft:
            raise exc
    return done


def segment(net, base, uri, ref, byte_range=''):
    url = net.valid(urljoin(base, uri)).geturl()
    ref = origin_referer(ref) if ref else ''
    with net.budget_lock:
        net.plan_remaining -= len(url.encode()) + len(ref.encode()) + 48
        if net.plan_remaining < 0:
            raise Problem('too_large', TOO_LARGE)
    part = dict(url=url, referer=ref)
    if byte_range:
        if not re.fullmatch(r'\d{1,15}-\d{1,15}', byte_range):
            raise Problem('range', UNSUPPORTED)
        start, end = map(int, byte_range.split('-'))
        if not start <= end < 1 << 46:
            raise Problem('range', UNSUPPORTED)
        part.update(span='bytes=' + byte_range, filesize=end-start+1)
    return part


def sample(net, part, cap):
    start = int(part.get('span', 'bytes=0-').split('-')[0].split('=')[-1])
    count = min(cap, part.get('filesize', cap))
    with net.open(part['url'], referer=part['referer'], span=f'bytes={start}-{start + count - 1}') as (r, _):
        if start and (r.status != 206 or not r.getheader('Content-Range', '').startswith(f'bytes {start}-')):
            raise Problem('range', UNSUPPORTED)
        prefix = net.read(r, count, prefix=True)
        if not prefix:
            raise Problem('media', UNSUPPORTED)
        part.update(head_sha256=hashlib.sha256(prefix).hexdigest(), head_size=len(prefix))
        if r.getheader('ETag'):
            part['etag'] = r.getheader('ETag')
        return prefix


def track(runtime, net, parts, duration, has_init=False, protocol='m3u8_native'):
    if not int(has_init) < len(parts) <= MAX_PARTS or not (0 < duration <= 43200):
        raise Problem('manifest', UNSUPPORTED)
    prefix = sample(net, parts[0], 256 * 1024)
    if has_init:
        prefix += sample(net, parts[1], 192 * 1024)
    meta = probe_bytes(runtime, prefix)
    size = sum(p.get('filesize', 0) for p in parts) if all('filesize' in p for p in parts) else 0
    meta.update(duration=duration, protocol=protocol, parts=parts, filesize=size,
                ext='mp4' if meta['vcodec'] != 'none' else 'm4a')
    return meta


def hls_range(spec, offset):
    if not spec:
        return '', None
    match = re.fullmatch(r'(\d{1,12})(?:@(\d{1,14}))?', spec)
    if not match or not int(match[1]) or (not match[2] and offset is None):
        raise Problem('range', UNSUPPORTED)
    start = int(match[2]) if match[2] else offset
    end = start + int(match[1])
    return f'{start}-{end - 1}', end


def get_manifest(net, url, ref):
    with net.open(url, referer=ref, metadata_limit=MAX_MANIFEST) as (r, final):
        data = net.read(r, MAX_MANIFEST)
        return data.decode('utf-8-sig'), final


def hls(runtime, net, text, base, ref, warnings, nested=False):
    from app.sniffer import parse_m3u8
    from yt_dlp.utils import parse_m3u8_attributes

    if not text.strip().startswith('#EXTM3U'):
        raise Problem('manifest', UNSUPPORTED)
    parsed = parse_m3u8(text, base)
    if parsed['protected'] or re.search(r'#EXT-X-(?:SESSION-)?KEY:(?!METHOD=NONE\b)', text):       # METHOD=NONE 就是没加密
        raise Problem('protected', PROTECTED)
    if parsed['master']:
        if nested:
            raise Problem('manifest', UNSUPPORTED)
        return hls_master(runtime, net, text, base, ref, warnings)
    if parsed['live'] or '#EXT-X-ENDLIST' not in text:
        raise Problem('live', LIVE)
    if '#EXT-X-GAP' in text or '#EXT-X-DISCONTINUITY' in text:
        raise Problem('manifest', UNSUPPORTED)
    parts, has_init, spec, offset, count = [], False, '', None, 0
    for line in map(str.strip, text.splitlines()):
        if line.startswith('#EXT-X-MAP:'):
            attr = parse_m3u8_attributes(line)
            if parts or not attr.get('URI'):
                raise Problem('manifest', UNSUPPORTED)
            span, _ = hls_range(attr.get('BYTERANGE'), None)
            parts.append(segment(net, base, attr['URI'], ref, span))
            has_init = True
        elif line.startswith('#EXT-X-BYTERANGE:'):
            spec = line.partition(':')[2]
        elif line.startswith('#EXTINF:'):
            count += 1
        elif line and not line.startswith('#'):
            span, offset = hls_range(spec, offset)
            part = segment(net, base, line, ref, span)
            if spec and '@' not in spec and (not parts or parts[-1]['url'] != part['url']):
                raise Problem('range', UNSUPPORTED)
            parts.append(part)
            spec = ''
        if len(parts) > MAX_PARTS:
            raise Problem('manifest', UNSUPPORTED)
    if count != len(parts) - int(has_init):
        raise Problem('manifest', UNSUPPORTED)
    return [track(runtime, net, parts, parsed['duration'], has_init)]


def hls_master(runtime, net, text, base, ref, warnings):
    """主清单有外置音频时只配对应的默认音轨，不能从别的音频组随意补一条。"""
    from yt_dlp.utils import parse_m3u8_attributes

    groups = {}
    variants = []
    attrs = None
    for line in map(str.strip, text.splitlines()):
        if line.startswith('#EXT-X-MEDIA:'):
            data = parse_m3u8_attributes(line)
            if data.get('TYPE') == 'AUDIO' and data.get('URI') and data.get('GROUP-ID'):
                name = data['GROUP-ID']
                if name not in groups or data.get('DEFAULT') == 'YES':
                    groups[name] = data['URI']
        elif line.startswith('#EXT-X-STREAM-INF:'):
            attrs = parse_m3u8_attributes(line)
        elif line and not line.startswith('#') and attrs is not None:
            res = re.fullmatch(r'[0-9]{1,6}x([0-9]{1,6})', attrs.get('RESOLUTION', ''))
            variants.append((int(res[1]) if res else 0, attrs.get('AUDIO'), line))
            attrs = None
    sounds, locks = {}, {name: threading.Lock() for name in groups}

    def read_variant(variant):
        _, group, addr = variant
        media, final = get_manifest(net, urljoin(base, addr), ref)
        video, = hls(runtime, net, media, final, ref, warnings, True)
        if group and group not in groups and video['acodec'] == 'none':
            raise Problem('manifest', UNSUPPORTED)
        if video['acodec'] == 'none' and group in groups:
            with locks[group]:                  # 几档画面共用一条声音时只读一次
                if group not in sounds:
                    data, audio_url = get_manifest(net, urljoin(base, groups[group]), ref)
                    sound, = hls(runtime, net, data, audio_url, ref, warnings, True)
                    if sound['acodec'] == 'none' or sound['vcodec'] != 'none':
                        raise Problem('manifest', UNSUPPORTED)
                    sounds[group] = sound
            video['paired'] = sounds[group]
        elif video['acodec'] == 'none':
            video['silent'] = True
        return video

    # 清单的分辨率只用于安排检查顺序。真正给用户看的尺寸来自分片。
    if len(variants) > MAX_VARIANTS:
        variants.sort(key=lambda v: v[0], reverse=True)
    # 只在提供选项之前容忍单档不可达。保护、验证、危险地址和清单错误仍中止。
    done = together(read_variant, variants[:MAX_VARIANTS], ('http', 'network', 'timeout', 'encoding'))
    found = [video for video, _ in done if video]
    if not found:
        raise next((exc for _, exc in reversed(done) if exc), None) or Problem('manifest', UNSUPPORTED)
    if len(found) != len(variants) and PARTIAL not in warnings:
        warnings.append(PARTIAL)
    return found + [sounds[g] for g in dict.fromkeys(v[1] for v in variants) if g in sounds]


def template_value(text, rep, number, timestamp):
    values = dict(RepresentationID=rep.get('id', ''), Bandwidth=rep.get('bandwidth', ''),
                  Number=number, Time=timestamp)

    def sub(match):
        value = str(values[match[1]])
        if not re.fullmatch(r'[\w.-]{1,96}', value):
            raise Problem('manifest', UNSUPPORTED)
        return value.zfill(int(match[2] or 0))

    return re.sub(r'\$(RepresentationID|Bandwidth|Number|Time)(?:%0([1-9])d)?\$', sub, text)


def timeline(template, seconds):
    scale = int(template.get('timescale', '1'))
    seq = template.find('SegmentTimeline')
    if not 1 <= scale <= 10**9:
        raise Problem('manifest', UNSUPPORTED)
    limit = math.ceil(seconds * scale)
    if seq is None:
        step = int(template.get('duration', 0))
        if step <= 0 or not 1 <= math.ceil(limit / step) <= MAX_PARTS:
            raise Problem('manifest', UNSUPPORTED)
        return range(0, limit, step)
    points, current = [], 0
    for part in seq.findall('S'):
        start = int(part.get('t', current))
        step = int(part.get('d', 0))
        n = int(part.get('r', 0)) + 1
        if n == 0 and step > 0 and part is seq[-1]:
            n = math.ceil((limit-start) / step)
        if start < 0 or step <= 0 or n <= 0 or len(points) + n > MAX_PARTS:
            raise Problem('manifest', UNSUPPORTED)
        current = start + step * n
        points.extend(range(start, current, step))
    return points


def dash_representations(period, warnings):
    # 同一 Period 的音频组经常排在很多个画质后面。不能因探测数量上限把有声片标成静音。
    videos, sounds = [], []
    for group in period.findall('AdaptationSet'):
        for rep in group.findall('Representation'):
            kind = rep.get('mimeType') or rep.get('contentType') or group.get('mimeType') or group.get('contentType', '')
            if kind.startswith('video'):
                videos.append((group, rep))
            elif kind.startswith('audio'):
                sounds.append((group, rep))
    if len(videos) + len(sounds) > MAX_VARIANTS:
        if PARTIAL not in warnings:
            warnings.append(PARTIAL)

        def height(pair):
            value = pair[1].get('height', '')
            return int(value) if re.fullmatch(r'[0-9]{1,6}', value) else 0

        videos.sort(key=height, reverse=True)
        videos = videos[:MAX_VARIANTS - int(bool(sounds))]
        sounds = sounds[:MAX_VARIANTS - len(videos)]
    return videos + sounds


def dash(runtime, net, text, url, ref, warnings):
    from app.sniffer import parse_mpd

    if re.search(r'<!DOCTYPE|<!ENTITY|xlink:href', text, re.I):
        raise Problem('manifest', UNSUPPORTED)
    root = ElementTree.fromstring(text)
    for node in root.iter():
        node.tag = node.tag.split('}')[-1]
    if root.find('.//ContentProtection') is not None:
        raise Problem('protected', PROTECTED)
    if root.get('type', 'static') != 'static':
        raise Problem('live', LIVE)
    if root.tag != 'MPD' or len(root.findall('Period')) != 1:
        raise Problem('manifest', UNSUPPORTED)
    duration = parse_mpd(text)['duration']
    period = root.find('Period')

    def read(pair):
        group, rep = pair
        base = url
        for node in (root, period, group, rep):
            base = urljoin(base, node.findtext('BaseURL', '').strip())
        tmpl = rep.find('SegmentTemplate')
        if tmpl is None:
            tmpl = group.find('SegmentTemplate')
        if tmpl is None or not tmpl.get('initialization') or not tmpl.get('media'):
            raise Problem('manifest', UNSUPPORTED)
        init = template_value(tmpl.get('initialization'), rep, 0, 0)
        parts = [segment(net, base, init, ref)]
        for n, t in enumerate(timeline(tmpl, duration), int(tmpl.get('startNumber', 1))):
            parts.append(segment(net, base, template_value(tmpl.get('media'), rep, n, t), ref))
        return track(runtime, net, parts, duration, True, 'http_dash_segments')

    return [stream for stream, _ in together(read, dash_representations(period, warnings))]


def parse(runtime, net, url, ref, text, warnings):
    try:
        streams = (hls if text.lstrip().startswith('#EXTM3U') else dash)(runtime, net, text, url, ref, warnings)
    except (ValueError, TypeError, OverflowError, ElementTree.ParseError):
        raise Problem('manifest', UNSUPPORTED) from None
    if not streams:
        raise Problem('manifest', UNSUPPORTED)
    for i, content in enumerate(streams, 1):
        content['format_id'] = str(i)
    return streams
