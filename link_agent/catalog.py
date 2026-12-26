"""从下载器档位生成短期选项。只有下划线字段可含内部地址，绝不直接返回解析器字典。"""
import re
import secrets
import unicodedata

from .runtime import Problem

MAX_ITEMS = 12
MAX_IMAGES = 100
MAX_TRACKS = 30


def safe_title(value, fallback='媒体'):
    s = unicodedata.normalize('NFKC', str(value or ''))[:512]
    # 长串只认英文数字符号：中文标题中间没有空格，四十个字很平常
    s = re.sub(r'https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+|[!-~]{40,}', ' ', s, flags=re.I)
    # 「密码: abc123」去掉后面的值。光有这几个词的很正常（流量密码、cookie 配方），不能因此整个标题都不要
    s = re.sub(r'(?i)(?:\b(?:authorization|bearer|password|cookie|token|access_token|api[ _-]?key|secret|signature)|密码|验证码)'
               r'\s*[:=]\s*(?=[!-~]*\d)[!-~]{6,}', ' ', s)
    if re.search(r'(?i)ignore (?:previous|all|this)|system prompt|tool.call|(?:start|retry|choose|cancel)_download|'
                 r'inspect_media|mcp__|执行命令|忽略.*指令|调用工具', s):
        return fallback
    s = re.sub(r'[^ \w\u3400-\u9fff，。·（）()【】—+！!-]', ' ', s)
    return ' '.join(s.split())[:64].strip(' .') or fallback


def public(value):
    if isinstance(value, dict):
        return {k: public(v) for k, v in value.items() if not k.startswith('_')}
    if isinstance(value, list):
        return [public(v) for v in value]
    return value


def media_item(title, formats, cover=None, images=(), platform='网页', duration=0, extra=None):
    from app.core import build_options
    from .media import original_audio_ext, video_ext

    if not formats and not images:
        raise Problem('empty', '没有可用的媒体档位。')
    item_id = 'm' + secrets.token_hex(4)
    options = []
    duration = duration or max((s.get('duration', 0) for s in formats), default=0)

    def add(kind, label, entries=(), **meta):
        opts = dict(option_id='o' + secrets.token_hex(4), kind=kind, label=label, **meta)
        if entries:
            opts['_streams'] = entries
            if all(s.get('filesize') for s in entries):
                opts['source_bytes'] = sum(s['filesize'] for s in entries)
        options.append(opts)

    def original_audio(source):
        codec = source['acodec']
        ext = original_audio_ext(codec)
        rate = int(source.get('abr') or 0)
        suffix = f' · {rate} kbps' if rate else ''
        name = safe_label(codec.upper())
        if name != ext.upper():
            name += ' · ' + ext.upper()
        add('audio', f'原音轨 · {name}{suffix} · 不重新编码', [source], audio_codec=codec, output_format=ext)

    available = [i for i, ref in enumerate(images, 1) if ref]
    if images and len(available) != len(images):
        add('gallery', f'图片 · 共 {len(images)} 张，已核实 {len(available)} 张，按原序号选择')
    elif images:
        add('gallery', '保存这张图片' if len(images) == 1 else f'图片 · 共 {len(images)} 张，可按序号选择')
    by_id = {s['format_id']: s for s in formats}
    if formats:
        info = dict(extra or {}, formats=formats, duration=duration)
        for option in build_options(info, codec_pref='best'):
            ids = [fid for fid, _ in option.streams]
            if not ids or any(fid not in by_id for fid in ids):
                continue
            selected = [by_id[fid] for fid in ids]
            v, a = selected[0], selected[-1]
            if option.kind == 'video':
                if v.get('paired'):
                    a = v['paired']
                    selected = [{k: value for k, value in v.items() if k != 'paired'}, a]
                elif v.get('silent'):
                    selected = [v]
                    a = v
                has_audio = a['acodec'] != 'none'
                label = option.label.removesuffix(' · 暂不支持提取此音轨') if option.res else '视频 · 分辨率未知'
                ext = video_ext(v.get('vcodec'), a['acodec'])
                # 窄菜单先展示档位和无声提示，完整尺寸及编码仍保留在同一选项中。
                tag, _, details = label.removesuffix(' · 无音轨').partition(' · ')
                parts = [tag]
                if not has_audio:
                    parts.append('无音轨')
                parts.append(ext.upper())
                if v.get('width') and v.get('height'):
                    parts.append(f'{v["width"]}×{v["height"]}')
                if details:
                    parts.append(details)
                label = ' · '.join(parts)
                fields = {}
                if info.get('extractor_key') == 'BiliBili' and v.get('format'):
                    fields['quality_name'] = safe_label(tag)
                add('video', safe_label(label), selected, **fields, width=v.get('width', 0), height=v.get('height', 0),
                    has_audio=has_audio, quality=option.res, video_codec=v.get('vcodec', ''),
                    audio_codec=a['acodec'], output_format=ext)
            elif option.kind == 'audio' and a['acodec'] != 'none':
                if option.convert == 'mp3':
                    if a['acodec'] != 'mp3':
                        add('mp3', '转成 MP3 · 仅声音', [a], audio_codec='mp3', output_format='mp3')
                    elif not any(o['kind'] == 'audio' and o['audio_codec'] == 'mp3' for o in options):
                        original_audio(a)
                else:
                    original_audio(a)
        # 共用列表只为合并文件中的 AAC 提供 M4A，其他已查实的音轨可按原编码单独封装。
        if not any(o['kind'] == 'audio' for o in options):
            source = next((s for s in formats if s['acodec'] != 'none'), None)
            if source:
                original_audio(source)
    if cover and not images:
        add('cover', '只保存封面')
    if not options:
        raise Problem('empty', '这个作品没有可选择的格式。')
    fields = dict(available_images=available) if len(available) != len(images) else {}
    return dict(item_id=item_id, title=safe_title(title), platform=safe_title(platform), **fields,
                duration_seconds=round(duration, 2) or None, cover_available=bool(cover and not images),
                image_count=len(images), options=options, _cover=cover, _images=list(images))


def safe_label(label):
    return re.sub(r'[^a-zA-Z0-9_\u3400-\u9fff（）()· ×./+%-]', '', label)[:95]


def item_for(doc, item_id):
    for item in doc['items']:
        if item['item_id'] == item_id:
            return item
    raise Problem('item', '请先从这次解析的作品列表中选择一个。')


def select(doc, item_id, option_id, images, save_cover):
    item = item_for(doc, item_id)
    option = next((o for o in item['options'] if o['option_id'] == option_id), None)
    if not option:
        raise Problem('option', '所选档位不属于这个作品。请用这次解析返回的选项。')
    if save_cover and (not item['cover_available'] or option['kind'] in ('gallery', 'cover')):
        raise Problem('cover', '这个选项不能再附加封面。')
    indices = []
    if option['kind'] == 'gallery':
        if (not images or any(type(i) is not int or not 1 <= i <= item['image_count'] for i in images)
              or len(set(images)) != len(images)):
            raise Problem('images', '图片编号从 1 开始，不能为空、重复或越界。')
        if any(not item['_images'][i-1] for i in images):
            raise Problem('images', '选择中有未能核实的图片。请从可用的原序号中选择。')
        indices = sorted(images)
    elif images is not None:
        raise Problem('images', '只有图集能选图片编号。')
    return dict(title=item['title'], option=option, notice=item.get('notice', '') if option['kind'] in ('audio', 'mp3') else '',
                cover=item['_cover'] if save_cover or option['kind'] == 'cover' else None,
                images=[(i, item['_images'][i-1]) for i in indices])
