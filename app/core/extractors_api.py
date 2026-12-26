"""解析重试和媒体信息整理。"""
import logging
import re
import time
import urllib.parse
from .. import explain, login_check, core


_NO_LOGIN_KEY = '_vd_no_login'          # 这一次不带哪些网站的登录信息（域名）
_YT_LOGIN = ('youtube.com', 'google.com')
_NO_PICTURE_RE = re.compile(r'Requested format is not available|Only images are available|No video formats found|'
                            r'page needs to be reloaded|player response', re.I)


def _site_cookies(ydl, domains):
    return [c for c in ydl.cookiejar if ('.' + c.domain.lstrip('.')).endswith(tuple('.' + d for d in domains))]


def _endless(ydl, info):
    """地址直接是 .flv 的（抖音这类直播间的网页里找到的就是这种）：服务器不说有多大的，是还在播的直播，不是文件"""
    from yt_dlp.networking import Request
    fs = info.get('formats') or []
    if info.get('is_live') or not info.get('direct') or len(fs) != 1 or fs[0].get('ext') != 'flv':
        return False
    try:
        with ydl.urlopen(Request(fs[0]['url'], headers={**(fs[0].get('http_headers') or {}), 'Range': 'bytes=0-1'})) as r:
            return r.status == 200 and not r.headers.get('Content-Length')
    except Exception as e:  # noqa: BLE001 - 问不到就当成普通文件
        ydl.write_debug(f'没问到这个 .flv 有多大：{e}')
        return False


def tidy_live(info, ydl=None):
    """正在直播的：yt-dlp 在标题后面加了现在的时间，开始录的时候还会再加一次（文件名里就有两个），这里先去掉。
    先录成 TS（随时断开都能放，MP4 没写完就打不开），录完再转成 MP4。"""
    if info.get('extractor_key') == 'HuyaLive' or ydl is not None and _endless(ydl, info):
        info['is_live'] = True          # 解析器没有标明（虎牙也是）：不按直播录的话会一直下、停了也存不下来
    if info.get('is_live'):
        info['title'] = info['vd_title'] = re.sub(r' \d{4}-\d\d-\d\d \d\d:\d\d$', '', info.get('title') or '')
        for f in info.get('formats') or []:
            if f.get('vcodec') != 'none' and f.get('ext') in ('flv', 'fmp4', 'mp4'):
                f['ext'] = 'ts'
    return info


def secure_covers(info):
    """B站给的封面地址有的是 http 开头：没加密的图在有的网络里会被换成网页、广告，下下来打不开。它的图片服务器都支持 https"""
    for x in (info, *(info.get('entries') or ())):
        for d, key in ((x, 'thumbnail'), *((t, 'url') for t in (x or {}).get('thumbnails') or ())):
            if d and re.match(r'http://[\w.-]+\.hdslb\.com/', d.get(key) or ''):
                d[key] = 'https' + d[key][4:]
    return info


def name_hls_audio(ydl, info):
    """HLS 把声音单独放时，yt-dlp 给的声音没写编码。有的网站放了好几条（普通的 AAC，加上杜比 AC-3、E-AC-3），选错了手机上合并不了。
    主播放列表里其实写着：每个清晰度配哪一组声音、那一组是什么编码（CODECS）。读出来补上（有写明编码的声音时不用多读这一次）"""
    from yt_dlp.networking import Request
    from yt_dlp.utils import parse_m3u8_attributes
    audios = [f for f in info.get('formats') or [] if core._is_audio(f)]
    if not audios or any(f.get('acodec') for f in audios):
        return info
    for url in {f['manifest_url']: 0 for f in audios if f.get('manifest_url') and (f.get('protocol') or '').startswith('m3u8')}:
        try:
            with_headers = Request(url, headers=audios[0].get('http_headers') or {})
            resp = ydl.urlopen(with_headers)
            base, text = getattr(resp, 'url', None) or url, resp.read().decode('utf-8', 'ignore')
        except Exception as e:  # noqa: BLE001 - 读不到就算了：当成最常见的 AAC
            ydl.write_debug(f'没读到主播放列表：{e}')
            continue
        codec, where = {}, {}
        for line in text.splitlines():
            a = parse_m3u8_attributes(line.partition(':')[2]) if line.startswith(('#EXT-X-STREAM-INF:', '#EXT-X-MEDIA:')) else {}
            if line.startswith('#EXT-X-MEDIA:') and a.get('TYPE') == 'AUDIO' and a.get('URI'):
                where[urllib.parse.urljoin(base, a['URI'])] = a.get('GROUP-ID')
            elif a.get('AUDIO'):
                c = next((c.strip() for c in a.get('CODECS', '').split(',') if c.strip().lower().startswith(_AUDIO_CODECS)), None)
                if c:
                    codec.setdefault(a['AUDIO'], c)
        for f in audios:
            c = codec.get(where.get(f.get('url')))
            if c:
                f['acodec'] = c
    return info


_AUDIO_CODECS = ('mp4a', 'aac', 'opus', 'ac-3', 'ec-3', 'ac-4', 'flac', 'alac', 'mp3', 'vorbis')


def one_list(info):
    """播放列表里套着播放列表（YouTube 频道主页：视频、Shorts、直播各是一个）：拆成一层，选集窗口里一起列出来。
    网页里只有一个视频时，yt-dlp 也给标题加上「(1)」：去掉"""
    if info.get('extractor_key') == 'HTML5MediaEmbed' and (info.get('title') or '').endswith(' (1)'):
        info['title'] = info['title'][:-4]
    if info.get('_type') == 'playlist' and any((e or {}).get('_type') == 'playlist' for e in info.get('entries') or []):
        out = []
        for e in info['entries']:
            if (e or {}).get('_type') == 'playlist':
                out += one_list(e).get('entries') or []
            elif e:
                out.append(e)
        info['entries'] = out
    return info


# YouTube 说「Sign in to confirm you're not a bot」：同一个代理节点、同一个视频，这一次拦、下一次又不拦。2026-12-12 量过两轮，
# 每次有一到四成被拦，过几秒重来多半就过了。所以自动再试两次（隔几秒），不用用户自己点「重试」
_BOT_RE = re.compile(r'not a bot', re.I)
_BOT_WAIT = (2, 4)
# 30 秒里接连被拦 8 次、一次都没过：这个节点现在就是不行。后面的先不多试了：一次粘贴很多条时不用每条都白等，也少打扰 YouTube
_BOT_HOPELESS, _BOT_FORGET = 8, 30
_bot_blocks = [0, 0.0]          # 接连被拦了几次，最后一次的时间


def past_bot_check(run, again=None, log=None):
    """run() 被 YouTube 当成机器人拦下时自动再试（见上面）。
    again(给用户看的话)：等着再试的时候每半秒叫一次，返回 False 就不试了（卡片移除了、点了暂停）"""
    total = len(_BOT_WAIT) + 1
    for n, wait in enumerate((*_BOT_WAIT, None), 2):
        try:
            result = run()
            core._bot_blocks[0] = 0
            return result
        except Exception as e:
            if not _BOT_RE.search(str(e)):
                raise
            now = time.monotonic()
            core._bot_blocks[0] = core._bot_blocks[0] + 1 if now - core._bot_blocks[1] < _BOT_FORGET else 1
            core._bot_blocks[1] = now
            if wait is None or core._bot_blocks[0] >= _BOT_HOPELESS:
                raise
            if log:
                log('info', f'YouTube 把这次请求当成了机器人，{wait} 秒后自动再试（第 {n} 次，共 {total} 次）')
            while time.monotonic() < now + wait:
                if again and again(f'YouTube 拦了一下，自动再试（{n}/{total}）…') is False:
                    raise
                time.sleep(0.5)


def extract(opts, url, cookies=(), log=None, again=None):
    """解析一个链接，返回 sanitize_info 过的结果。again 见 past_bot_check"""
    return past_bot_check(lambda: core._extract(opts, url, cookies, log), again, log)


def _extract(opts, url, cookies, log):
    """YouTube 登录以后只给网页那条路，要先算一道 JS 验证才有视频地址。验证算不出来时（YouTube 改版了、手机系统的 JS 引擎缺函数、
    电脑上的 Deno 没下载好）只剩封面图，报「Requested format is not available」。公开视频不登录也能看，
    走的是不用算验证的另一条路：所以这时不带登录信息再试一次。还不行（会员视频、年龄限制）就报原来的错。

    别的网站：保存的登录早就失效了，网站连公开的内容也不给看（X 说「Could not authenticate you」）。失败时问一下登录还认不认，
    不认就不带登录再试一次；还不行就报这一次的错：说的才是这个链接本身的问题。"""
    def run(o):
        with core.new_ydl(dict(o), cookies) as ydl:
            state['login'] = bool(_site_cookies(ydl, _YT_LOGIN))
            had = bool(login_check.login_cookies(login_check.key_of(url), ydl.cookiejar))
            # X 的个人主页、抖音首页……没有专门的解析器，通用的那个有时会在网页里随便抓到一个视频，看着像解析成功了。
            # 不去解析，直接说复制错了（explain.wrong_page）
            if explain.page_kind(url) and not any(ie.suitable(url) for key, ie in ydl._ies.items() if key != 'Generic'):
                raise core.yt().DownloadError(f'Unsupported URL: {url}')
            try:
                info = name_hls_audio(ydl, ydl.sanitize_info(ydl.extract_info(url, download=False)))
                return one_list(tidy_live(secure_covers(info), ydl))
            except Exception as e:
                if had and '抖音主页' not in str(e) and not core.friendly_error(e, url)[0].startswith('网络连接失败'):
                    state['dead'] = login_check.dead_login(url, ydl, had, str(e), log)
                raise

    state = {}
    try:
        return run(opts)
    except Exception as e:
        if state.get('login') and core._NEEDS_JS_RE.match(url) and _NO_PICTURE_RE.search(str(e)):
            if log:
                log('warning', f'YouTube 带着登录信息解析不出视频（{str(e)[:160]}），不带登录再试一次')
            try:
                return run({**opts, _NO_LOGIN_KEY: _YT_LOGIN})
            except Exception as fallback:  # noqa: BLE001
                logging.getLogger(__package__).info('不带登录重试失败：%s', type(fallback).__name__)
                raise e from None
        if not state.get('dead'):
            raise
        if log:
            log('warning', f'保存的登录信息已经失效（{str(e)[:160]}），不带登录再试一次')
    return run({**opts, _NO_LOGIN_KEY: state['dead']})
