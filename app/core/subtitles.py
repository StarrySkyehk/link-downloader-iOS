"""字幕"""
import html
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor


# 语言代码各网站写法不一样（zh-CN / zh-cn / zh_CN，TED 全是小写）：一律按小写、用「-」连接来认
SUB_ZH = ('zh-hans', 'zh-cn', 'zh-hans-cn', 'cmn-hans', 'chs', 'zh', 'zh-sg', 'zho', 'chi', 'cmn', 'ai-zh',
          'zh-hant', 'zh-tw', 'zh-hk', 'zh-hant-tw', 'zh-hant-hk', 'cmn-hant', 'cht')
SUB_NAMES = {'zh-hans': '简中', 'zh-cn': '简中', 'zh-hans-cn': '简中', 'cmn-hans': '简中', 'chs': '简中', 'zh': '中文', 'zh-sg': '简中',
             'zho': '中文', 'chi': '中文', 'cmn': '中文', 'ai-zh': 'AI中文', 'zh-hant': '繁中', 'zh-tw': '繁中', 'zh-hk': '繁中',
             'zh-hant-tw': '繁中', 'zh-hant-hk': '繁中', 'cmn-hant': '繁中', 'cht': '繁中',
             'en': '英文', 'ja': '日文', 'ko': '韩文', 'fr': '法文', 'de': '德文', 'es': '西文', 'ru': '俄文', 'pt': '葡文', 'it': '意文',
             'ar': '阿拉伯文', 'th': '泰文', 'vi': '越南文', 'id': '印尼文', 'ms': '马来文', 'tr': '土耳其文', 'hi': '印地文',
             'pl': '波兰文', 'nl': '荷兰文', 'uk': '乌克兰文'}
_ALL_SUBS = 20              # 「全部」最多下几种（TED 一个视频有 60 多种）
LYRICS = '歌词'             # 歌曲的歌词（.lrc）当成一种「语言」放在字幕里：开关、重试、交付都和字幕一样，只有名字和说法不同


def _lang_key(lang):
    return lang.lower().replace('_', '-')


def _zh_sub(langs):
    """这些语言里最合适的中文（简体优先），没有返回 None"""
    by_key = {_lang_key(k): k for k in langs}
    return next((by_key[z] for z in SUB_ZH if z in by_key), None)


def sub_name(lang, auto=False):
    base = _lang_key(lang[:-5] if lang.endswith('-orig') else lang)
    name = SUB_NAMES.get(base) or SUB_NAMES.get(base.split('-')[0]) or lang
    return name + ('(自动)' if auto else '')


def subs_label(names):
    """「字幕 简中/英文」；歌曲的歌词就写「歌词」"""
    return LYRICS if names == [LYRICS] else '字幕 ' + '/'.join(names)


def _orig_lang(info):
    """视频原来说的是什么语言（en、ja…），不知道返回空的。有的网站只写在声音那条格式上，选中的格式不是它时 info 里就没有"""
    lang = info.get('language')
    if not lang:
        marked = [f for f in info.get('formats') or [] if f.get('language')]
        top = max((f.get('language_preference') or -1 for f in marked), default=-1)
        langs = {_lang_key(f['language']).split('-')[0] for f in marked if (f.get('language_preference') or -1) == top}
        lang = langs.pop() if len(langs) == 1 else ''           # 好几种语言的配音、没说哪个是原声：不猜
    return _lang_key(lang).split('-')[0]


def pick_subtitles(info, mode='zh_orig'):
    """按设置挑选要下载的字幕：返回 (人工字幕语言, 自动/机翻字幕语言)。"""
    subs = {k: v for k, v in (info.get('subtitles') or {}).items() if k not in ('danmaku', 'live_chat')}
    auto = info.get('automatic_captions') or {}
    zh = _zh_sub(subs)
    orig = _orig_lang(info)
    if mode == 'all':           # 太多的时候先保证有中文和原语言
        first = [zh, next((x for x in subs if _lang_key(x).split('-')[0] == orig), None),
                 next((x for x in subs if _lang_key(x).split('-')[0] == 'en'), None)]
        return list(dict.fromkeys([x for x in first if x] + list(subs)))[:_ALL_SUBS], []
    human, autos = [], []
    if zh:
        human.append(zh)
    else:
        a = next((lang for lang in ('zh-Hans', 'zh-CN', 'zh-Hant') if lang in auto), None)
        if a:
            autos.append(a)
    if (mode == 'zh_orig' or not (human or autos)) and orig and orig != 'zh':
        o = next((lang for lang in subs if _lang_key(lang) == orig), None) \
            or next((lang for lang in subs if _lang_key(lang).split('-')[0] == orig), None)
        if o:
            human.append(o)
        else:
            a = next((lang for lang in (f'{orig}-orig', orig) if lang in auto), None)
            if a:
                autos.append(a)
    if not (human or autos) and subs:
        human.append(next(iter(subs)))
    return human, autos


_CUE_RE = re.compile(r'((?:\d+:)?\d{2}:\d{2}[.,]\d{3})[ \t]+-->[ \t]+((?:\d+:)?\d{2}:\d{2}[.,]\d{3})[^\n]*\n(.*?)(?=\n\s*\n|\Z)', re.S)


def _hls_srt(playlist, fetch, offset):
    """一段一段的 HLS 字幕拼成 SRT。offset：每个断点后面的字幕时间要不要加上断点的位置。
    不是这种情况（没有断点、自己写了时间对照）返回 None，交给 yt-dlp"""
    if '#EXT-X-DISCONTINUITY' not in playlist.replace('#EXT-X-DISCONTINUITY-SEQUENCE', '') or '#EXT-X-STREAM-INF' in playlist:
        return None
    t = base = dur = 0.0
    segs = []                           # (地址, 这一段的时间从哪算起)
    for line in playlist.splitlines():
        line = line.strip()
        if line.startswith('#EXTINF:'):
            dur = float(re.match(r'#EXTINF:\s*([\d.]+)', line).group(1))
        elif line == '#EXT-X-DISCONTINUITY':
            base = t
        elif line.startswith('#EXT-X-KEY') and 'METHOD=NONE' not in line:
            return None
        elif line and not line.startswith('#'):
            segs.append((line, base))
            t += dur

    def sec(x):
        h, m, s = ('0:' + x if x.count(':') == 1 else x).replace(',', '.').split(':')
        return int(h) * 3600 + int(m) * 60 + float(s)

    def stamp(x):
        ms = round(x * 1000)
        return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'

    with ThreadPoolExecutor(6) as pool:
        texts = list(pool.map(lambda s: fetch(s[0]), segs))
    if any('X-TIMESTAMP-MAP' in x for x in texts):
        return None
    cues = {}                           # 跨两段的字幕两段里都有，只留一条
    for text, (_, base) in zip(texts, segs):
        for a, b, body in _CUE_RE.findall(text.replace('\r\n', '\n').replace('\r', '\n')):
            body = html.unescape(re.sub(r'</?(?!/?[ibu]>)[^>\n]*>', '', body)).replace('\xa0', ' ').strip()
            a, b = sec(a), sec(b)
            if body and b - a > 0.01:
                cues[(a + (base if offset else 0), b + (base if offset else 0), body)] = None
    return ''.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n{body}\n\n' for i, (a, b, body) in enumerate(sorted(cues), 1)) or None


def fix_hls_subs(ydl, info, langs, option):
    """片头和正片分开做、拼在一起放的网站（TED 全站都是）：正片的字幕从正片开头算时间，yt-dlp 照原样拼起来，
    结果片头多长、字幕就早多久，第一句还会和占位的空字幕粘在一起。这种字幕自己拼好，换成现成的内容。
    TED 的 MP4 直链没有片头：下的是直链时不往后挪。返回 info（要改时是新的一份）"""
    from yt_dlp.networking import Request
    subs = info.get('subtitles') or {}
    fmt = next((f for f in info.get('formats') or [] if option.streams and f.get('format_id') == option.streams[0][0]), {})
    hls = (fmt.get('protocol') or '').startswith('m3u8')
    fixed = {}
    for lang in langs:
        e = (subs.get(lang) or [{}])[-1]
        if not (e.get('protocol') or '').startswith('m3u8') or e.get('ext') != 'vtt' or any(x.get('ext') == 'srt' for x in subs[lang]):
            continue
        try:
            def fetch(url):
                return ydl.urlopen(Request(url, headers=e.get('http_headers') or {})).read().decode('utf-8-sig', 'replace')
            text = _hls_srt(fetch(e['url']), lambda u, e=e, fetch=fetch: fetch(urllib.parse.urljoin(e['url'], u)), hls)
        except Exception as ex:  # noqa: BLE001 - 拼不成就还是交给 yt-dlp
            ydl.write_debug(f'字幕 {lang} 没拼成：{ex}')
            continue
        if text:
            fixed[lang] = [{'ext': 'srt', 'data': text}]
    return {**info, 'subtitles': {**subs, **fixed}} if fixed else info


BURNED_MARK = ' [弹幕版]'          # 弹幕版的文件名最后加的


def has_danmaku(info):
    return 'danmaku' in (info.get('subtitles') or {})
