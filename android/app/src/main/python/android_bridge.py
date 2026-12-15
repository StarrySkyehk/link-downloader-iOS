"""安卓端桥接层：复用电脑版的解析核心（app/core.py 等，打包时从电脑版源码同步过来）。

手机上没有 ffmpeg：音视频分离的格式（B站、YouTube 高清）由这里分别下载视频流和音频流，
再交给 Kotlin 端用系统 MediaMuxer 合并成 MP4。
"""
import errno
import glob
import itertools
import json
import os
import re
import threading
import time

_ready = False
_core_override = False
_core_override_error = ['']
_infos = {}          # key -> (info, options)
_cols = {}           # key -> 所属合集/播放列表（见 app/collection.py）
_lock = threading.Lock()
_core = None
_history = None


def init(files_dir, cache_dir, crypto=None):
    """App 启动时调用：把登录信息、下载历史等放到 App 私有目录。
    crypto：Kotlin 端的 SecureStore（encrypt / decrypt，收发都是 base64 字符串），密钥在 Android Keystore 里。"""
    global _ready, _core, _history
    if _ready:
        return
    os.environ['APPDATA'] = files_dir          # bilibili.py 把登录信息存在 %APPDATA%\\VideoDownloader
    os.environ.setdefault('HOME', files_dir)
    os.environ['TMPDIR'] = cache_dir
    # 在线更新过的解析内核（files/VideoDownloader/core_update）：必须在第一次导入 yt_dlp 之前装上
    global _core_override
    try:
        from app import core_update
        _core_override = core_update.install_override()
    except Exception as e:  # noqa: BLE001 - 更新包坏了也要能用内置版本启动
        _core_override = False
        _core_override_error[0] = str(e)
    if crypto is not None:
        # 登录信息（B站、导入的网站 cookies）加密保存：必须在第一次读取之前装上
        import base64
        from app import secure_store
        secure_store.set_backend(
            lambda data: base64.b64decode(str(crypto.encrypt(base64.b64encode(data).decode('ascii')))),
            lambda blob: base64.b64decode(str(crypto.decrypt(base64.b64encode(blob).decode('ascii')))))
    from app import core
    from app.history import History
    _core = core
    # 导入的登录信息（如 YouTube cookies）放在 App 私有目录，解析核心自动读取（和电脑版的 cookies 文件夹同一机制）
    core.COOKIE_DIR = os.path.join(files_dir, 'cookies')
    os.makedirs(core.COOKIE_DIR, exist_ok=True)
    _use_android_error_hints()
    _history = History(os.path.join(files_dir, 'history.db'))
    _ready = True


def preload():
    """App 启动、初始数据都显示出来以后，在后台先把 yt-dlp 和全部提取器加载好（1-14）：
    以前第一次解析时才加载，手机上要多等几秒（低端机更久）。返回用了多少秒（写日志用）"""
    t = time.monotonic()
    _core.yt()
    _core.new_ydl(_core.base_options(_settings(), _core._Logger()))     # 登记全部提取器（1700 多个）也要时间，一起做了
    return round(time.monotonic() - t, 2)


_plain_error = None         # 没换过说法的 friendly_error：explain.py 要靠它认出是哪一种错


def _use_android_error_hints():
    """电脑版的部分提示（「设置里」「cookies 文件夹」）在手机上找不到，换成手机版的入口。"""
    global _plain_error
    from app import explain
    explain.PHONE = True
    orig = _core.friendly_error
    if getattr(orig, '_android', False):
        return
    _plain_error = orig

    def friendly(exc, url=None):
        msg, raw = orig(exc, url)
        if msg == _core.NEED_PROXY:
            msg = '网络连接失败：这个网站在国内要开 VPN 才能连上，请确认 VPN 已打开、节点能用后重试'
        elif msg == _core.NETWORK_FAIL:
            msg = '网络连接失败：请检查网络；开着 VPN 的话换个节点再试'
        elif msg == _core.X_SENSITIVE:
            msg = ('这条推文的视频要登录 X 才能看（多半是要点「显示敏感内容」的推文）：在「设置 → 后台与网站登录 → '
                   '网站登录信息」里登录 X，并在 X 的「设置 → 隐私和安全 → 你看到的内容」里打开「显示可能含有敏感内容的媒体」，再重试')
        elif re.search(_core.YT_BLOCK, raw, re.I):
            if _yt_cookie_count():
                msg = ('YouTube 仍要求人机验证：导入的登录信息可能已失效，请重新导出后再导入'
                       '（「设置 → 后台与网站登录 → 网站登录信息」），或换一个 VPN 节点')
            else:
                msg = ('YouTube 暂时拦截了当前网络（多半是 VPN 节点被风控）：换一个节点后重试，'
                       '或在「设置 → 后台与网站登录 → 网站登录信息」里导入 YouTube 的登录信息')
        elif msg.startswith('该内容需要登录'):
            msg = '该内容需要登录：在「设置 → 后台与网站登录 → 网站登录信息」里登录这个网站（B站 在设置页顶部扫码登录）'
        elif msg == _core.NO_WRITE_ACCESS:        # 手机上不能换下载文件夹
            msg = '没有权限写入文件：在系统设置里检查本 App 的存储权限后重试'
        # 剩下的（403、私密视频…）写的是电脑版的位置
        return msg.replace('设置 → 网络与登录', '设置 → 后台与网站登录 → 网站登录信息'), raw

    friendly._android = True
    _core.friendly_error = friendly


def help_json():
    """新手帮助的文字（电脑版、手机版、使用文档/新手帮助.md 共用 app/help_guide.py）"""
    from app import help_guide
    return help_guide.as_json('phone')


def _settings():
    from app.config import Settings
    s = Settings()
    s.codec_preference = 'compat'
    return s


# ---------------------------------------------------------------- 手机能合并哪些格式
# 分开下载的视频流和音频流由系统 MediaMuxer 合并（没有 ffmpeg）：
#   MP4：H.264 / H.265 + AAC；AV1 + AAC（安卓 14 起）
#   WebM：VP9 + Opus
# YouTube 的 2K / 4K 只有 AV1 和 VP9：能不能用、装进哪种文件，由 Kotlin 端 MediaCaps 按这台手机实测
# （能不能合并 + 有没有能解这个分辨率帧率的解码器）。
_MUX_VIDEO = {'h264', 'h265', None, 'av1', 'vp9'}
_media_caps = None
_show_hdr = True                     # 列出 HDR / 杜比视界版本
_codec_pref = 'compat'               # 编码偏好：compat 兼容优先 / quality 体积优先 / best 画质优先 / 指定编码 h264…，和电脑版同名
_CONTAINER = '_vd_container'         # 写在格式信息里：这条视频流合并成 mp4 还是 webm
_connections = 8                     # 直链多连接下载：每个文件同时用几条连接（设置里改，和电脑版同一个意思）


def set_media_caps(caps):
    """App 启动时由 Kotlin 传入 MediaCaps（container_for(codec, w, h, fps) -> 'mp4' / 'webm' / ''）。"""
    global _media_caps
    _media_caps = caps


_page_watch = None                   # 后台打开网页、自动播放，看它去请求哪些视频地址：链接 -> {title, url, html, ua, drm, hits}


def set_page_fetcher(f):
    """App 启动时由 Kotlin 传入 PageFetcher：用隐藏的网页组件打开网页，拿源码（抖音实况图）、找视频地址（没有专门解析器的网站）"""
    global _page_watch
    from app import sniffer
    _core.page_fetch = lambda url, marks: f.fetch(url, '\n'.join(marks)) or None
    _page_watch = lambda url: json.loads(f.watch(url, sniffer.AUTOPLAY_JS))


def set_show_hdr(on):
    global _show_hdr
    _show_hdr = bool(on)


def set_connections(n):
    """设置里改了「每个文件的连接数」（1–32）"""
    global _connections
    try:
        _connections = min(max(int(n), 1), 32)
    except (TypeError, ValueError):
        _connections = 8


def set_codec_pref(pref):
    """设置里改了编码偏好（之后新解析的视频生效）。"""
    global _codec_pref
    _codec_pref = pref if pref in _core.CODEC_PREFS else 'compat'


def _only_audio(formats, ok):
    """合并用的音频只留 ok() 认可的（MP4 只能装 AAC、WebM 只能装 Opus）；一条都没有就不动。"""
    audios = [f for f in formats if _core._is_audio(f)]
    if not any(ok(a) for a in audios):
        return formats
    return [f for f in formats if not (f in audios and not ok(f))]


def _is_aac(a):
    """没写编码的（HLS 里单独放的声音）当成 AAC：绝大多数都是"""
    c = (a.get('acodec') or '').lower()
    return c.startswith('mp4a') or a.get('ext') == 'm4a' or (not c and _core._is_audio(a))


def _is_opus(a):
    return (a.get('acodec') or '').lower().startswith('opus')


def _phone_formats(info):
    """去掉这台手机合并不了 / 播放不了的 AV1、VP9 视频流，其余标上合并成哪种文件。
    VP9 只能合并成 WebM（配 Opus 音频），在 _phone_options 里另外列出。"""
    core = _core
    formats = info.get('formats') or []
    has_opus = any(_is_opus(f) and f.get('vcodec') == 'none' for f in formats)
    cache, keep = {}, []
    for f in formats:
        fam = core.codec_family(f.get('vcodec'))
        if fam in ('av1', 'vp9') and core._is_video(f) and not core._has_audio(f):
            w, h, fps = int(f.get('width') or 0), int(f.get('height') or 0), float(f.get('fps') or 0)
            hdr = (f.get('dynamic_range') or 'SDR').upper() != 'SDR'      # HDR 要解码器支持 10 位 HDR 规格
            k = (fam, w, h, round(fps), hdr)
            if k not in cache:
                try:
                    cache[k] = str(_media_caps.container_for(fam, w, h, fps, hdr)) if _media_caps else ''
                except Exception:  # noqa: BLE001
                    cache[k] = ''
            c = cache[k]
            if not c or (c == 'webm' and not has_opus):
                continue
            f[_CONTAINER] = c
        keep.append(f)

    return {**info, 'formats': keep}


def _vp9_first(main, vp9):
    """同一个清晰度既有 MP4 能装的格式 main，又有 VP9（只能存成 WebM）时，按编码偏好该不该选 VP9。"""
    if _codec_pref == 'best':
        return _core._fair_rate(vp9) > _core._fair_rate(main) > 0
    if _codec_pref == 'quality':         # 体积优先：VP9 比 H.264 小，和 H.265 / AV1 差不多
        return _core.codec_family(main.get('vcodec')) in ('h264', None)
    return _codec_pref == 'vp9'


def _phone_options(info):
    """手机版的清晰度列表：VP9（WebM）的选项把音频换成 Opus，其余和电脑版一样配 AAC。"""
    core = _core
    info = _phone_formats(info)
    formats = info.get('formats') or []
    # 主列表：MP4 能装的编码（H.264 / H.265 / AV1）
    main = [f for f in formats if f.get(_CONTAINER) != 'webm']
    # MP4 只能装 AAC：合并视频只用 AAC 音轨；没有 AAC 时不限制（如单文件视频的网站）
    aac_only = _is_aac if any(_is_aac(f) and f.get('vcodec') == 'none' for f in formats) else None
    options = core.build_options({**info, 'formats': main}, _codec_pref, merge_audio=aac_only, hdr=_show_hdr)
    # VP9（WebM）另列：2K / 4K 和 AV1 并列给用户选（VP9 码率更高、文件更大）；
    # 1080p 及以下已有 H.264，只在这一档没有别的选择、或者编码偏好该选 VP9 时才列
    vp9_formats = _only_audio([f for f in formats if f.get(_CONTAINER) == 'webm' or f.get('vcodec') == 'none'], _is_opus)
    vp9 = [o for o in core.build_options({**info, 'formats': vp9_formats}, _codec_pref, hdr=_show_hdr)
           if o.kind == 'video' and len(o.streams) == 2]
    fmts = {f.get('format_id'): f for f in formats}
    for o in vp9:
        same = [i for i, x in enumerate(options) if x.kind == 'video' and x.tag == o.tag]
        if same:
            if _vp9_first(fmts.get(options[same[0]].streams[0][0]) or {}, fmts.get(o.streams[0][0]) or {}):
                options.insert(same[0], o)
            elif o.res >= 1440:
                options.insert(same[-1] + 1, o)
        else:
            pos = next((i for i, x in enumerate(options) if x.kind != 'video' or (x.res or 0) < o.res), len(options))
            options.insert(pos, o)
    opus = [f for f in info.get('formats') or [] if _is_opus(f) and f.get('vcodec') == 'none']
    # 和电脑版选音频的规则一致：原声音轨优先，不要动态范围压缩（drc）的，码率高的优先
    best_opus = max(opus, key=lambda f: ((f.get('language_preference') or 0) > -1,
                                         'drc' not in (f.get('format_id') or ''),
                                         f.get('abr') or f.get('tbr') or 0)) if opus else None
    for o in options:
        v = fmts.get(o.streams[0][0]) if o.streams else None
        if not v or v.get(_CONTAINER) != 'webm' or len(o.streams) != 2 or not best_opus:
            continue
        a_size = core._size(best_opus, info.get('duration'))
        o.streams = [o.streams[0], (best_opus['format_id'], a_size)]
        o.format = f'{v["format_id"]}+{best_opus["format_id"]}'
        o.size = sum(s for _, s in o.streams)
        parts = o.label.split(' · ')
        rate = (v.get('tbr') or v.get('vbr') or 0) + (best_opus.get('abr') or best_opus.get('tbr') or 0)
        o.label = ' · '.join(parts[:2] + ([core.fmt_rate(rate)] if rate else [])
                             + [core.fmt_size(o.size) if o.size else '大小未知', 'WebM'])
    if options and options[0].format == 'gallery+live':     # 实况图：手机相册认得「动态照片」，多给一种存法
        imgs = info['vd_gallery']
        n = sum(1 for i in imgs if i.get('live'))
        if n:
            label = f'全部 {len(imgs)} 张图片 · 其中 {n} 张存成动态照片（相册里长按会动）' if len(imgs) > 1 else '存成动态照片（相册里长按会动）'
            options.insert(1, core.QualityOption(label=label, tag=core.GALLERY_TAG, format='gallery+motion', kind='gallery',
                                                 streams=[('gallery', 0)]))
    # 无损音轨：手机上没有 ffmpeg 转存 .flac，原样保存（MP4 容器里的 FLAC，存成 .m4a，播放器都能放）
    for o in options:
        if o.convert == 'flac':
            o.convert = ''
            o.label = o.label.replace(' · FLAC · ', ' · M4A · ')
    return info, [o for o in options if _usable(info, o)]


# 图文的几种存法（选图片的页面上也能换）
_GALLERY_SAVE = {'gallery+live': '图片 + 视频', 'gallery+motion': '动态照片', 'gallery': '只要图片'}


def _usable(info, opt):
    """手机端能处理的选项：不需要 ffmpeg 转换（转 GIF 由 Kotlin 的 GifMaker 做），且两条流都能被系统合并。"""
    if opt.convert:
        return opt.convert == 'gif'
    if len(opt.streams) == 1:
        return True
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(opt.streams[0][0]) or {}
    a = fmts.get(opt.streams[1][0]) or {}
    if _core.codec_family(v.get('vcodec')) not in _MUX_VIDEO:
        return False
    return _is_opus(a) if v.get(_CONTAINER) == 'webm' else _is_aac(a)


def _merged_ext(info, opt):
    """两条流合并后的文件类型"""
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(opt.streams[0][0]) or {}
    return 'webm' if v.get(_CONTAINER) == 'webm' else 'mp4'


def _col_summary(col):
    if not col:
        return None
    entries = col.get('entries')
    from app import collection
    return {'kind': col['kind'], 'title': col.get('title') or '', 'current': col.get('current', -1),
            'count': len(entries) if entries is not None else -1,
            'pos': collection.position(col)}


def needs_queue(url):
    return bool(_core.needs_queue(url))


def parse(url, probe=True, note=None):
    """解析链接，返回 JSON 字符串。note：Kotlin 的 ParseNote，要多等一会儿时在卡片上说一声；它返回 False 表示卡片已经移除了。

    单个视频：{key, title, platform, uploader, duration, thumbnail, options, subs, history, collection?}
    一个链接里有好几个视频（一条推文里的几个视频 / 动图等）：{videos: [单个视频, …]}，和电脑版一样一个视频一张卡片
    播放列表/收藏夹等：{playlist: {kind, title, entries}}（和 videos 可能同时有）
    出错：{error: 出了什么事, body: 怎么办, act: 卡片上给哪个按钮（见 explain.py）, site, dead}
    """
    from app import explain
    core = _core
    bili = _bili_list_result(url)
    if bili is not None:
        return json.dumps(bili, ensure_ascii=False)
    s = _settings()
    logger = core._Logger()
    opts = core.base_options(s, logger)
    opts['extract_flat'] = 'in_playlist'
    opts['writesubtitles'] = True              # 只取字幕列表，不下载
    again = None if note is None else lambda text: bool(note.show(text))
    try:
        try:
            raw_info = core.extract(opts, url, log=_print, again=again)
        except Exception as e:  # noqa: BLE001
            if not core.worth_retry(*_plain_error(e, url)):
                raise
            print(f'解析时网络出错，再试一次：{str(e)[:160]}')         # 偶发的超时、断连：和电脑版一样自动再试一次
            time.sleep(1.5)
            raw_info = core.extract(opts, url, log=_print, again=again)
    except Exception as e:  # noqa: BLE001
        msg, raw = _plain_error(e, url)
        why, raw_info = explain.explain(url, core.parse_message(msg, raw), raw, s, _login_saved, _print), None
        if why.act == explain.SNIFF:
            # 没有专门解析器的网站、不让软件直接读的网站：从网页里找视频地址（网页嗅探），找到了就当成这个链接的解析结果
            raw_info, drm, title = _sniff_page(url, opts) if url.startswith(('http://', 'https://')) else (None, False, '')
            if raw_info is None:
                why = (explain.nothing_found(url, s, _login_saved, _print, drm=drm, title=title) if msg.startswith('暂不支持') or title else
                       explain.explain(url, core.parse_message(msg, raw), raw, s, _login_saved, _print, looked=True))
        if raw_info is None:
            return json.dumps(_failed(why, raw, logger), ensure_ascii=False)
    if raw_info.get('_type') == 'playlist':
        # 注意：sanitize_info(…, True) 会删掉 entries，所以播放列表要在清理前处理
        res = _playlist_result(raw_info, url, s, logger)
    else:
        res = _video_result(core.yt().YoutubeDL.sanitize_info(raw_info, True), url, s, logger, probe)
    if 'error' in res:
        res = _failed(explain.explain(url, res['error'], '', s, _login_saved, _print), '', logger)
    return json.dumps(res, ensure_ascii=False)


def _failed(why, raw, logger):
    """没解析成功。outdated：报错像是解析内核过期了（界面据此马上查一次新内核）；
    latest_error：查到已经是最新内核时换上的话（不再叫人去更新内核）；log：写进日志，出问题时好查"""
    core = _core
    return {'error': why.head, 'body': why.body, 'act': why.act, 'site': why.site, 'dead': why.dead, 'help': why.help, 'raw': raw[:500],
            'outdated': core.looks_outdated(raw) and not why.dead, 'log': '\n'.join(w[:300] for w in logger.warnings),
            'latest_error': core.OUTDATED_LATEST_TEXT if why.head == core.OUTDATED_TEXT else ''}


def _bili_error(e):
    """bili_lists 的报错是按电脑版写的（「左下角头像菜单里扫码登录」）：换成手机版的入口"""
    return str(e).replace('左下角头像菜单里', '在「设置」页顶部')


def _bili_list_result(url):
    """B站 UP 主主页 / 收藏夹 / 合集 / 系列 / 稍后再看（同电脑版 core.Parser._bili_list）：自己读列表，
    返回 {playlist: …}（带 sources / source / key，选集面板里可以切换来源）或 {error}；不是这类链接返回 None"""
    if 'bilibili.com' not in url and 'b23.tv' not in url and 'bili2233.cn' not in url:
        return None
    from app import bili_lists
    proxy = _settings().proxy
    m = bili_lists.match(url)
    if m is None and bili_lists.is_short(url):
        try:
            m = bili_lists.match(bili_lists.resolve_short(url, proxy))
        except Exception:  # noqa: BLE001 - 短链跳转失败：交给 yt-dlp 照常解析
            m = None
    if m is None:
        return None
    try:
        col = bili_lists.collection(m, proxy)
    except Exception as e:  # noqa: BLE001
        return {'error': f'读取 B站 列表失败：{_bili_error(e)}'}
    if not col.get('entries') and len(col.get('sources') or []) <= 1:
        return {'error': '这个列表是空的（或者全是音频 / 课程，不是视频）'}
    _list_record(col, url)
    return {'playlist': _list_sheet(col)}


def _list_record(col, url):
    """列表（B站 主页 / 收藏夹 / 播放列表）也记一条解析记录（同电脑版）：历史记录里点一下就能重新打开"""
    from app import collection
    info = ' · '.join(x for x in (collection.kind_label(col), collection.summary(col)) if x)
    try:
        _history.add_parse('video', col.get('pkey') or f'list:{url}', col.get('title') or url, col.get('platform') or '',
                           col.get('uploader') or '', url, info, len(col.get('entries') or []))
    except Exception:  # noqa: BLE001 - 记不上历史不影响解析
        pass


def _list_sheet(col):
    """B站 列表 → 选集面板的内容；列表本身留在 _cols 里（切换来源时用）"""
    key = f'bililist:{id(col)}'
    with _lock:
        _cols[key] = col
    from app import collection
    return {'key': key, 'kind': col['kind'], 'title': col.get('title') or '', 'current': -1,
            'platform': col.get('platform') or '', 'uploader': col.get('uploader') or '',
            'label': collection.kind_label(col), 'summary': collection.summary(col),
            'entries': col.get('entries') or [], 'source': col.get('source') or '',
            'sources': [{'key': x['key'], 'label': x.get('label') or x.get('title') or '', 'count': x.get('count') or 0}
                        for x in col.get('sources') or []]}


def collection_switch(key, source):
    """选集面板里换了来源（投稿 / 某个收藏夹 / 合集…）：返回 {entries, source} 或 {error}"""
    with _lock:
        col = _cols.get(key)
    if not col:
        return json.dumps({'error': '列表已过期，请重新解析'}, ensure_ascii=False)
    from app import bili_lists
    try:
        entries = bili_lists.switch(col, source, _settings().proxy)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': _bili_error(e)}, ensure_ascii=False)
    return json.dumps({'entries': entries, 'source': source}, ensure_ascii=False)


def bili_favorites():
    """「我的 B站 收藏夹」：自己的全部收藏夹（含私密）、收藏的合集、稍后再看。返回 {playlist} 或 {error}"""
    from app import bili_lists
    try:
        col = bili_lists.my_collection(_settings().proxy)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': _bili_error(e)}, ensure_ascii=False)
    return json.dumps({'playlist': _list_sheet(col)}, ensure_ascii=False)


def _is_full_video(e):
    """播放列表里的这一项已经是完整的视频（带着格式，或者本身就是视频文件地址）：直接当成解析结果，不用再解析一次。
    和电脑版 core.Parser 的判断一样：一条推文里的多个视频 / 动图、抖音图集等是这样；YouTube 播放列表、频道里只有地址"""
    return bool(e.get('formats') or (e.get('url') and e.get('_type', 'video') == 'video'))


def _playlist_result(raw_info, url, s, logger):
    """yt-dlp 给的是一组视频时：完整的视频直接变成解析结果 {videos: […]}（以前这种会弹出一个点了也解析不出来的选集），
    只有地址的那些才弹选集 {playlist: …}"""
    from app import collection
    entries = [e for e in (raw_info.get('entries') or []) if e]
    full = [e for e in entries if _is_full_video(e)]
    refs = [e for e in entries if not _is_full_video(e)]
    videos, first_error = [], None
    for e in full:
        r = _video_result(_core.yt().YoutubeDL.sanitize_info(e, True), url, s, logger, probe=False)
        if 'error' in r:
            first_error = first_error or r
        else:
            videos.append(r)
    col = collection.from_playlist(dict(raw_info, entries=refs)) if refs else None
    if col:
        col['platform'] = _core.platform_name(raw_info)
        _list_record(col, url)
        col['label'], col['summary'] = collection.kind_label(col), collection.summary(col)
    out = {}
    if videos:
        out['videos'] = videos
    if col:
        out['playlist'] = col
    return out or first_error or {'error': '播放列表是空的'}


def _video_result(info, url, s, logger, probe=True):
    """一个视频（已经 sanitize 过的 info）→ 交给界面的解析结果（dict），并记一条解析记录"""
    core = _core
    if info.get('is_live'):         # 手机上没有 ffmpeg：录下来的直播流转不成能放的文件
        return {'error': '正在直播的在手机上录不了：等直播结束、有了回放再下载，或者用电脑版录（边播边录，存成 MP4）'}
    info, options = _phone_options(info)
    if not _show_hdr and not any(o.kind == 'video' for o in options) and core.hdr_only(info):
        return {'error': '这个视频只有 HDR / 杜比视界版本：在「下载选项」里打开「显示 HDR / 杜比视界版本」后可以下载'}
    if not options:
        return {'error': '这个视频的格式手机版暂时处理不了'}
    key = f'{info.get("extractor_key")}:{info.get("id")}'
    col = None
    if probe:
        from app import collection
        col = collection.probe(info, url, lambda u: core.Parser._flat(u, s))
    with _lock:
        _infos[key] = (info, options)
        if col:
            _cols[key] = col
    human, autos = core.pick_subtitles(info, 'zh_orig')
    subs = [core.sub_name(x) for x in human] + [core.sub_name(x, True) for x in autos]
    hist = []
    try:
        hist = [{'quality': h['quality'], 'uri': h['filepath'], 'ts': h['ts']} for h in _history.lookup(info)]
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.history import video_key
        dur = int(round(info.get('duration') or 0))
        length = (f'{dur // 3600}:{dur // 60 % 60:02d}:{dur % 60:02d}' if dur >= 3600 else f'{dur // 60:02d}:{dur % 60:02d}') \
            if dur else ''
        _history.add_parse('video', video_key(info), info.get('title') or url, core.platform_name(info),
                           info.get('uploader') or info.get('channel') or '', info.get('webpage_url') or url,
                           core.short_summary(info, options, length))
    except Exception:  # noqa: BLE001 - 记不上历史不影响解析
        pass
    return {
        'key': key,
        'url': info.get('webpage_url') or url,
        'title': info.get('title') or info.get('id') or url,
        'platform': core.platform_name(info),
        'uploader': info.get('uploader') or info.get('channel') or '',
        'duration': info.get('duration') or 0,
        'thumbnail': _cover_url(info),
        'locked': logger.locked_formats,
        'subs': subs,
        'danmaku': core.has_danmaku(info),
        'comment_count': info.get('comment_count') or 0,
        'history': hist,
        'collection': _col_summary(col),
        'gallery': core.gallery_summary(info) if core.is_gallery(info) else '',      # 图文帖：「17 张图片」
        # 图文帖的每张图：[第几张, 小图地址, 有没有实况, 原图地址]（卡片上的小缩略图、选图片的网格）
        'images': [[it['i'], it['thumb'], it['live'], it['url']] for it in core.gallery_items(info)]
        if core.is_gallery(info) else [],
        'options': [{'label': o.label, 'tag': o.tag, 'kind': o.kind, 'size': o.size, 'res': o.res,
                     'streams': len(o.streams), 'save': _GALLERY_SAVE.get(o.format, '')} for o in options],
    }


def _sniff_page(url, opts):
    """网页嗅探：先读网页源码，几秒就好；没有的话在后台打开网页播放一下，看播放器去请求哪些地址（见 page_sniff）。
    找到视频地址后带着这个网页的 Referer 再解析一次。
    返回 (解析结果, 是不是加了密的, 网页的标题)；找不到时解析结果是 None，网页打不开时标题是空的。"""
    from app import page_sniff
    title, locked = '', False
    for look in (lambda: (*page_sniff.sniff_static(url, log=_print), False),
                 lambda: page_sniff.from_browser(_page_watch(url), url, _print) if _page_watch else ('', [], False)):
        try:
            name, found, drm = look()
        except Exception as e:  # noqa: BLE001 - 网页打不开、不让读
            print(f'网页嗅探：{str(e)[:200]}')
            continue
        info = _first_video(found, name or title, opts)
        if info is not None:
            return info, False, name
        title, locked = name or title, drm or bool(found) and all(r.protected for r in found)
    return None, locked, title


def _first_video(found, title, opts):
    """网页里找到的几个地址，第一个真的能解析的。同一个视频有好几个版本时，优先 H.264（手机合并、播放都更稳），其次有清晰度信息的"""
    from app import page_sniff
    cands = [r for r in page_sniff.ordered(found) if not r.protected and not r.small]
    cands.sort(key=lambda r: r.codec == 'H.265')
    core = _core
    for res in cands[:3]:
        o = dict(opts, http_headers=dict(res.headers))
        o.pop('extract_flat', None)
        try:
            with core.new_ydl(o) as ydl:
                info = core.tidy_live(core.name_hls_audio(ydl, ydl.sanitize_info(ydl.extract_info(res.url, download=False))), ydl)
        except Exception:  # noqa: BLE001
            continue
        if info.get('_type') == 'playlist':
            continue
        info = dict(info, title=title or res.host, id=res.stable_id(), webpage_url=res.page_url,
                    extractor_key='Generic')
        core._apply_sniff_hint(info, {'codec': res.codec, 'height': res.heights[0] if len(res.heights) == 1 else 0})
        return info
    return None


def collection_entries(key):
    """选集窗口用：返回 {kind, title, current, entries:[{url,title,duration}]}（频道视频这类会在这时才去获取）。"""
    with _lock:
        col = _cols.get(key)
    if not col:
        return json.dumps({'error': '没有找到这个合集'}, ensure_ascii=False)
    if col.get('entries') is None:
        from app import collection
        try:
            collection.load_lazy(col, lambda u: _core.Parser._flat(u, _settings()))
        except Exception as e:  # noqa: BLE001
            return json.dumps({'error': _core.friendly_error(e)[0]}, ensure_ascii=False)
    return json.dumps({'kind': col['kind'], 'title': col.get('title') or '', 'current': col.get('current', -1),
                       'entries': col['entries'], 'episodes': col.get('episodes') or 0}, ensure_ascii=False)


# 下到一半停下来的（暂停、流量保护、一直连不上）：临时文件夹 → (在下第几个候选, 跳过了哪几片)。接着下时从这里继续
_halfway = {}


def download(key, index, out_dir, callback, want_subs=True, pick=''):
    """下载第 index 个选项的各条流到 out_dir（需要时再下字幕）。
    pick：图文帖只下这几张（「1,3,7」，第几张从 1 起；空 = 全部）

    callback（Kotlin 对象）需要有：
      on_progress(done_bytes: long, total_bytes: long, speed: long, stage: str)
      is_cancelled() -> bool
    选中的格式下载失败时，自动换同一视频的其他格式再试（同清晰度的其他下载方式优先，再降一档）。
    返回 JSON：{files, subs, title, tag, index, fallback, ext, nodes, note} 或 {error}
      tag / index：实际下载的格式；fallback：换了格式时，原来选的清晰度；note：要告诉用户的话（「服务器上缺了 2 小段视频…」）
    """
    core = _core
    callback = _SafeCallback(callback)
    with _lock:
        info, options = _infos[key]
    opt = options[index]
    os.makedirs(out_dir, exist_ok=True)
    if opt.kind == 'gallery':
        chosen = tuple(int(x) for x in str(pick or '').split(',') if x.strip().isdigit()) or None
        try:
            files = _download_gallery(info, opt, out_dir, callback, chosen)
        except _Cancelled:
            return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            return json.dumps({'error': core.friendly_error(e)[0]}, ensure_ascii=False)
        return json.dumps({'files': files, 'gallery': True, 'subs': [], 'title': info.get('title') or info.get('id'),
                           'tag': opt.tag, 'index': index, 'fallback': '', 'nodes': [],
                           'ext': os.path.splitext(files[0])[1].lstrip('.') or 'jpg',
                           'count': len(info.get('vd_gallery') or []),     # 帖子里一共几张
                           'images': len(chosen) if chosen else len(info.get('vd_gallery') or [])},
                          ensure_ascii=False)
    cands = [opt] + _fallback_options(options, opt)
    left = _halfway.pop(out_dir, None)
    i, frag = left if left and _half_done(out_dir) else (0, core.fragfix.FragState())       # 分片下载里哪几片下不下来，见 app/fragfix.py
    first_error = None          # 换了别的清晰度也都不行时，告诉用户的是最先选的那个为什么不行
    reparsed = 0
    got = -1                    # 一共下到过多少。又下到了新的数据，下面这几个就重新算：
    idle = tries = stuck = since = 0        # 重新解析过几次；连不上、等了几次；其中网络是好的有几次；从什么时候开始的
    while i < len(cands):
        cand = cands[i]
        frag.next_round()
        try:
            if callback.is_cancelled():
                raise _Cancelled()
            files, nodes = _download_option(info, cand, out_dir, callback, frag, plain=stuck > 1)
        except _Cancelled:
            _halfway[out_dir] = i, frag
            return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            now = time.monotonic()
            if callback.top > got:
                idle = 0 if callback.top else idle
                got, tries, stuck, since = callback.top, 0, 0, now
            why = None                      # 地址过期了，重新解析又没成功：为什么
            if _EXPIRED_RE.search(str(e)) and not idle and reparsed < 20:
                callback.say('下载地址过期，重新解析')
                try:
                    new = _refresh_info(key, cand, callback, True)
                except _Cancelled:
                    _halfway[out_dir] = i, frag
                    return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
                except Exception as x:  # noqa: BLE001
                    why = x
                else:
                    idle, reparsed = 1, reparsed + 1
                    with _lock:
                        info = _infos.get(key, (info,))[0]      # 这个清晰度没有了的话，换别的清晰度也要用新地址
                    if new is not None:
                        continue            # 同一个格式用新地址再下：已经下了的部分留着，接着下
            if frag.can_skip():
                continue                    # 就差几片一直下不下来：再来一轮，还是不行就跳过它们（和电脑版一样）
            half = _half_done(out_dir)
            # 换网络时地址失效，重新解析的这一下又没连上：别的清晰度的地址多半也失效了，等网络好了再来
            lost = why is not None and _try_later(why, half)
            if lost or frag.offline or not frag.dead and _try_later(e, half):
                # 断网、换了网络（连回 Wi-Fi 时 VPN 往往还没连好）、服务器一时忙不过来：等一会儿接着下，已经下好的不重下。
                # 马上换别的清晰度也一样连不上，还会把已经下好的清掉（2026-12-12 在一加上碰到过：连回 Wi-Fi 后从头下）。
                # 网络是好的、就是这个清晰度的文件给不出来（下一个候选的服务器有回应）：连着几次都这样才换
                e = why if lost else e
                # （重新解析没连上时，已经下了一半的不换：HLS / DASH 问到的只是列表，列表给、分片不给的也有）
                stuck = stuck + 1 if not (lost and half) and _answers(info, cands[min(i + 1, len(cands) - 1)], callback, not lost) else 0
                if stuck < (5 if half else 3):
                    if now - since > _NET_WAIT:
                        _halfway[out_dir] = i, frag         # 已经下好的留着，点「重试」接着下
                        first_error = e
                        break
                    callback.say(f'{core.retry_reason(str(e))}，等一会儿接着下' if 'HTTP Error' in str(e) else '网络没有反应，正在重新连接')
                    end = time.monotonic() + core._retry_sleep(tries)
                    while time.monotonic() < end and not callback.is_cancelled():
                        time.sleep(0.2)
                    tries += 1
                    continue
            elif why is not None and half:
                # 网站不肯再给地址（YouTube 要验证「不是机器人」、登录失效了）：换清晰度也一样，已经下好的留着，处理好了点「重试」接着下
                _halfway[out_dir] = i, frag
                first_error = why
                break
            if half and i + 1 < len(cands) and not _answers(info, cands[i + 1], callback, False):
                _halfway[out_dir] = i, frag         # 下一档也给不出来：换了也是白换，已经下好的留着
                first_error = first_error or why or e
                break
            idle = 1 if why is not None else idle       # 别的清晰度不用再去解析一遍
            first_error = first_error or why or e
            if len(cands) == 1:
                _halfway[out_dir] = i, frag
            i += 1
            if i < len(cands):
                _clear_dir(out_dir)
                callback.restart(f'换成 {cands[i].tag} 重试')
                frag, got, tries, stuck = core.fragfix.FragState(), -1, 0, 0
            continue
        if info.get('extractor_key') == 'Twitter':
            from app import extractors
            for f in files:
                if f.lower().endswith('.mp4'):
                    extractors.fix_mp4_ctts(f)          # X 的文件有一处格式错误，安卓系统整个文件都不认
        subs = _download_subs(info, cand, out_dir, callback, sum(os.path.getsize(f) for f in files)) if want_subs and cand.kind == 'video' else []
        ext = os.path.splitext(files[0])[1].lstrip('.') if len(files) == 1 else _merged_ext(info, cand)
        return json.dumps({'files': files, 'subs': subs, 'title': info.get('title') or info.get('id'),
                           'tag': cand.tag, 'index': options.index(cand),
                           'fallback': opt.tag if cand is not opt else '', 'note': frag.note(info.get('duration')),
                           'ext': ext or 'mp4', 'nodes': nodes,
                           **({'gif': cand.limit} if cand.convert == 'gif' else {})}, ensure_ascii=False)
    return json.dumps({'error': core.friendly_error(first_error, info.get('webpage_url'))[0]}, ensure_ascii=False)


class _Cancelled(Exception):
    pass


_NET_WAIT = 180         # 连不上最多等几秒（隔 1、2、4、8、10、10… 秒试一次）。坐电梯、过隧道、切换 Wi-Fi 一般都够


def _try_later(e, half=True):
    """等一会儿可能就好的：断网、连不上、传到一半断开、服务器一时忙不过来（5xx、429）。服务器明确拒绝的、不支持分段的不算。
    half：已经下了一部分（这时候证书不对，多半是连上了要登录的公共 Wi-Fi）"""
    from app import fastdl
    from yt_dlp.networking.exceptions import CertificateVerifyError, HTTPError, TransportError
    for _ in range(12):         # 从外往里看，第一个说得清的为准：再里面的可能是之前的另一个错（在处理 403 的时候又断网了）
        if e is None or isinstance(e, fastdl.RangeUnsupported):
            return False
        code = e.status if isinstance(e, HTTPError) else int((re.search(r'HTTP Error (\d{3})', str(e)) or (0, 0))[1])
        if code:
            return code >= 500 or code == 429
        if isinstance(e, CertificateVerifyError):
            return half
        # yt-dlp 自己重试完了报的错里没有原来的异常，只有一句「Giving up after 10 retries」
        if isinstance(e, (TransportError, fastdl.DownloadFailed, ConnectionError, TimeoutError)) or 'Giving up after' in str(e):
            return True
        inner = getattr(e, 'exc_info', None)        # yt-dlp 的 DownloadError：真正的原因在这里面
        e = e.__cause__ or (inner[1] if isinstance(inner, tuple) and len(inner) > 1 else None) or e.__context__
    return False


def _answers(info, opt, callback, refused=True):
    """网络是不是通的：问一下这个格式的地址，服务器有回应就算；公共 Wi-Fi 的登录网页、服务器出错（5xx）不算。
    refused：明确拒绝的（403 之类）算不算有回应"""
    from app import fastdl
    from yt_dlp.networking.exceptions import HTTPError
    core = _core
    f = next((f for f in info.get('formats') or [] if opt.streams and f.get('format_id') == opt.streams[0][0]), {})
    url = f.get('url') or f.get('manifest_url')
    if not url:
        return False
    try:
        with core.new_ydl(dict(core.base_options(_settings(), core._Logger()), socket_timeout=10)) as ydl:
            # 不写 Range：有的服务器看到它就断开，那样的要换成单连接才下得动（plain）
            r = fastdl.connect(core.ydl_opener(ydl), url, _headers(info, f), callback.is_cancelled)
            try:
                return not fastdl.got_page(r)
            finally:
                r.close()
    except HTTPError as e:
        return refused and e.status < 500 and e.status != 429
    except Exception:  # noqa: BLE001 - 连不上；点了取消的，回到上面马上就停
        return False


def _half_done(out_dir):
    """临时文件夹里有没有已经下好的数据（多连接下载的文件一开始就是完整大小，要看进度文件）"""
    from app import fastdl
    names = os.listdir(out_dir) if os.path.isdir(out_dir) else []
    for n in names:
        p = os.path.join(out_dir, n)
        if n + '.vdstate' in names:
            if fastdl.saved_progress(p, p + '.vdstate')[0] > 0:
                return True
        elif not n.endswith(('.vdstate', '.tmp', '.ytdl')) and os.path.isfile(p) and os.path.getsize(p) > 0:
            return True
    return False


def _on_disk(fid, out_dir):
    """这一路已经下好了多少字节：接着下时，还没连上之前也要照原来的进度显示"""
    from app import fastdl
    names = os.listdir(out_dir) if os.path.isdir(out_dir) else []
    size = 0
    for n in names:
        p = os.path.join(out_dir, n)
        if any(f'.{x}.' in n for x in {str(fid), _safe_fid(fid)}) and not n.endswith(('.vdstate', '.tmp', '.ytdl')):
            size += fastdl.saved_progress(p, p + '.vdstate')[0] if n + '.vdstate' in names else os.path.getsize(p)
    return size


# 下载地址过期（403 / 404 / 410 / expired，有的网站改成给一个网页）：暂停后隔很久（比如等连上 Wi-Fi）再继续时最常见
_EXPIRED_RE = re.compile(r'HTTP Error 4(?:03|04|10)|(?<!certificate has )expired|收到的是一个网页|分片和上次的对不上', re.I)


def _refresh_info(key, opt, callback, strict=False):
    """下载地址过期：用原网址重新解析，换上新的下载地址（和电脑版 core 的 _reparse 一样），存回 _infos。
    标题、ID 这些沿用原来的，文件名不变，才能接着已经下了一半的文件下；格式列表也沿用原来的（格式 ID 是网站给的，不会变），
    界面上记着的选项序号照样能用。这个格式在新的解析结果里还在就返回新 info，没有了、解析不了返回 None。
    strict：没解析成时抛出原因（断网，还是网站不给），点了取消抛 _Cancelled"""
    core = _core
    from app import fastdl
    with _lock:
        old, options = _infos.get(key, (None, None))
    url = old and (old.get('webpage_url') or old.get('original_url'))
    if not url:
        return None
    try:
        o = core.base_options(_settings(), core._Logger())
        o['writesubtitles'] = True          # 和解析时一样把字幕列表也取回来（不会下载）
        new = core.yt().YoutubeDL.sanitize_info(fastdl.cancellable(
            lambda: core.extract(o, url, again=lambda _text: not callback.is_cancelled()), callback.is_cancelled), True)
        if new.get('_type') == 'playlist' or not new.get('formats'):
            return None
        new.update({k: old[k] for k in core._IDENTITY_KEYS if k in old})
        new, _ = _phone_options(new)
    except fastdl.Cancelled:
        if strict:
            raise _Cancelled() from None
        return None
    except Exception:  # noqa: BLE001
        if strict:
            raise
        return None
    have = {f.get('format_id') for f in new['formats']}
    # 新的里没有的格式留着旧的：界面上的选项还能点，再过期时再解析一次，说不定又有了
    new['formats'] += [f for f in old.get('formats') or [] if f.get('format_id') not in have]
    with _lock:
        _infos[key] = (new, options)
    return new if all(fid in have for fid, _ in opt.streams) else None


def _download_gallery(info, opt, out_dir, callback, pick=None):
    """图文：几张图同时下到 out_dir（「标题_01.jpg」…，实况视频和它那张图同名；帖子只有一张图时就叫「标题.jpg」）。
    pick：只下这几张（保留原来的序号）。
    扩展名按文件真实格式纠正（core.fetch_file）。返回文件列表；取消抛 _Cancelled，有文件下载失败抛第一个错误。"""
    from concurrent.futures import ThreadPoolExecutor

    from yt_dlp.utils import sanitize_filename
    core = _core
    jobs = core.gallery_files(info, opt.format in ('gallery+live', 'gallery+motion'), pick, _codec_pref)
    if not jobs:
        raise RuntimeError('这个图文里没有找到图片')
    title = info.get('title') or info.get('id') or 'image'
    short = sanitize_filename(title)[:40].strip(' .') or 'image'
    total = len(info.get('vd_gallery') or []) or len(jobs)
    width = max(2, len(str(total)))
    paths = [os.path.join(out_dir, f'{short}.{ext}' if len(jobs) == 1 and total == 1 else f'{short}_{i:0{width}d}.{ext}')
             for i, _u, _h, ext, _live in jobs]
    n = len(jobs)
    lock = threading.Lock()
    got = {'bytes': 0, 'done': 0, 'last': 0.0}
    results, errors = [None] * n, []
    t0 = time.monotonic()

    def report(force=False):
        now = time.monotonic()
        if not force and now - got['last'] < 0.3:
            return
        got['last'] = now
        total = got['bytes'] * n // got['done'] if got['done'] else 0      # 按已下好的平均大小估算
        callback.on_progress(got['bytes'], total, got['bytes'] / max(now - t0, 0.5), f'{got["done"]}/{n} 个文件')

    def on_bytes(k):
        with lock:
            got['bytes'] += k
        report()

    with core.new_ydl(core.base_options(_settings(), core._Logger())) as ydl:
        def one(i):
            _idx, urls, headers, _ext, _live = jobs[i]
            _size, final = core.fetch_file(ydl, urls, headers, paths[i], on_bytes, callback.is_cancelled)
            with lock:
                got['done'] += 1
                results[i] = final
            report(force=True)

        report(force=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for fut in [pool.submit(one, i) for i in range(n)]:
                try:
                    fut.result()
                except core._Stopped:
                    pass
                except Exception as e:  # noqa: BLE001 - 一张失败不影响别的，最后报第一个错误
                    errors.append(e)
    if callback.is_cancelled():
        raise _Cancelled()
    if errors:
        raise errors[0]
    if opt.format == 'gallery+motion':
        results = _join_motion(jobs, results)
    return [p for p in results if p]


def _phone_brand():
    """手机品牌：各家相册认的动态照片标记不一样"""
    try:
        from android.os import Build
        return Build.MANUFACTURER or Build.BRAND or ''
    except ImportError:         # 在电脑上跑测试
        return ''


def _as_jpeg(path):
    """动态照片里的照片必须是 JPEG。网站给的是 WebP / HEIC，或者 JPEG 的地址刚好没连上、用了备用的 WebP 地址（抖音，2026-12 在一加上碰到过）：
    用系统自带的解码另存一份 JPEG。返回 JPEG 的路径；转不了就原样返回"""
    try:
        with open(path, 'rb') as f:
            if f.read(3) == b'\xff\xd8\xff':
                return path
        from android.graphics import BitmapFactory
        from java import jclass
        from java.io import FileOutputStream
    except (OSError, ImportError):      # 读不了；在电脑上跑测试
        return path
    dest = path + '.jpg'
    try:
        bmp = BitmapFactory.decodeFile(path)
        if bmp is not None:
            out = FileOutputStream(dest)
            try:
                done = bmp.compress(jclass('android.graphics.Bitmap$CompressFormat').JPEG, 95, out)
            finally:
                out.close()
                bmp.recycle()
            if done:
                return dest
    except Exception as e:  # noqa: BLE001 - 图太大、系统解不开
        print(f'图片没有转成 JPEG：{e}')
    if os.path.exists(dest):
        os.remove(dest)
    return path


def _join_motion(jobs, files):
    """实况图的照片和视频合成动态照片（motion_photo.py）。实在合不成的还是两个文件，都留着"""
    from app import motion_photo
    photo, out = {}, []
    for job, path in zip(jobs, files):
        if not job[4]:
            photo[job[0]] = len(out)
        elif job[0] in photo:
            k = photo[job[0]]
            dest = os.path.splitext(out[k])[0] + motion_photo.SUFFIX
            jpg = _as_jpeg(out[k])
            try:
                motion_photo.join(jpg, path, dest, style=motion_photo.style_for(_phone_brand()))
            except (ValueError, OSError) as e:
                print(f'没有合成动态照片：{e}')
                if jpg != out[k]:
                    os.remove(jpg)
            else:
                for p in {jpg, out[k], path}:
                    os.remove(p)
                out[k] = dest
                continue
        out.append(path)
    return out


def _fallback_options(options, opt, limit=2):
    """备选格式：同类型（视频/音频）；同清晰度的其他下载方式优先，其次比它低的清晰度从高到低。"""
    same = [o for o in options if o is not opt and o.kind == opt.kind and o.res == opt.res]
    lower = sorted((o for o in options if o is not opt and o.kind == opt.kind and 0 < o.res < (opt.res or 1 << 30)),
                   key=lambda o: -o.res)
    seen, out = set(), []
    for o in same + lower:
        if tuple(o.streams) not in seen and tuple(o.streams) != tuple(opt.streams):
            seen.add(tuple(o.streams))
            out.append(o)
    return out[:limit]


def _clear_dir(path):
    import shutil
    for name in os.listdir(path):
        full = os.path.join(path, name)
        try:
            shutil.rmtree(full) if os.path.isdir(full) else os.remove(full)
        except OSError:
            pass


def _download_option(info, opt, out_dir, callback, frag=None, plain=True):
    """下载一个格式选项的各条流。返回 (文件列表, 节点列表)；取消抛 _Cancelled，失败抛原始异常。
    frag：分片下载（HLS / DASH）里哪几片下不下来（core.fragfix.FragState）
    plain：多连接一点都下不到时，要不要换 yt-dlp 的单连接（很慢）从头下。只是断网的话不换：等网络好了还用多连接"""
    core = _core
    from app import fastdl
    s = _settings()
    files, nodes = [], []
    streams = opt.streams
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    # 没写大小的声音（HLS 里单独放的）先按 128 kbps 估：不然画面下完显示 100%，声音一开始又退回去
    totals = {fid: est or (int(16000 * (info.get('duration') or 0)) if (fmts.get(fid) or {}).get('vcodec') == 'none' else 0)
              for fid, est in streams}
    done = {fid: _on_disk(fid, out_dir) for fid, _ in streams}
    last = [0.0]
    data_at = [0.0]         # 上次收到数据的时间
    nodes_known = {}        # B站 各个节点测出来的速度：画面和声音在同一批节点上，测一遍就行

    def stage_of(fid):
        ids = [f for f, _ in streams]
        idx = ids.index(fid) + 1 if fid in ids else 1
        return f'{"视频" if idx == 1 else "音频"} {idx}/{len(streams)}' if len(streams) > 1 else ''

    def hook(d):
        if callback.is_cancelled():
            raise core.yt().DownloadCancelled()
        fid = (d.get('info_dict') or {}).get('format_id')
        if d.get('status') == 'downloading':
            now = time.monotonic()
            if (d.get('downloaded_bytes') or 0) > done.get(fid, 0):
                data_at[0] = now
            done[fid] = d.get('downloaded_bytes') or 0
            totals[fid] = d.get('total_bytes') or d.get('total_bytes_estimate') or totals.get(fid) or 0
            if now - last[0] < 0.3:
                return
            last[0] = now
        elif d.get('status') == 'finished':
            done[fid] = totals[fid] = d.get('total_bytes') or d.get('downloaded_bytes') or done.get(fid, 0)
        else:
            return
        callback.on_progress(sum(done.values()), sum(totals.values()), d.get('speed') or 0, stage_of(fid))

    for fid, _ in streams:
        # 直链（绝大多数网站）：多连接分段 + 测速看门狗；B站 先测速挑官方节点
        f = fmts.get(fid) or {}
        if _is_direct(f):
            def on_prog(d_, t_, sp, fid=fid):
                done[fid] = d_
                if t_:
                    totals[fid] = t_
                callback.on_progress(sum(done.values()), sum(totals.values()), sp, stage_of(fid))
            try:
                path, node = _fast_download(info, f, fid, out_dir, callback, on_prog, nodes_known,
                                            lambda text: callback.on_progress(sum(done.values()), sum(totals.values()), 0, text))
                files.append(path)
                nodes.append(node)
                continue
            except fastdl.Cancelled:
                raise _Cancelled() from None
            except Exception as e:  # noqa: BLE001 - 加速下载失败：交给 yt-dlp 再试一次
                part = _fast_path(info, f, fid, out_dir) + '.part'
                if (_EXPIRED_RE.search(str(e)) and os.path.exists(part + '.vdstate')
                        or (_on_disk(fid, out_dir) or not plain) and _try_later(e, _half_done(out_dir))):
                    raise           # 地址过期、断网、服务器忙：交给 download() 换新地址 / 等一会儿，接着下，不从头下
                # yt-dlp 从头下，也用 .part：留着加速下载的半截文件（已经补成完整大小），它会当成快下完了
                for p in (part, part + '.vdstate', part + '.vdstate.tmp'):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                done[fid] = 0
        if not any(done.values()):
            callback.on_progress(0, 0, 0, '正在连接')
        logger = core._Logger()

        def on_retry(text, n, total):
            if callback.is_cancelled():         # 一直收不到数据时没有进度回调，暂停 / 取消靠这里停下来
                raise core.yt().DownloadCancelled
            if time.monotonic() - data_at[0] > 2:       # 别的分片还在下的时候不显示（一闪而过）
                callback.on_progress(sum(done.values()), sum(totals.values()), 0,
                                     f'{core.retry_reason(text)}，正在重试（{n}/{total}）')
        logger.on_retry = on_retry
        o = core.base_options(s, logger)
        o.update({'format': fid, 'outtmpl': {'default': os.path.join(out_dir, f'%(id)s.{fid}.%(ext)s')},
                  'progress_hooks': [hook], 'continuedl': True, 'concurrent_fragment_downloads': min(_connections, 16), 'vd_frag': frag})
        try:
            with core.new_ydl(o) as ydl:
                r = ydl.process_ie_result(dict(info), download=True)
        except core.yt().DownloadCancelled:
            raise _Cancelled() from None
        path = (r.get('requested_downloads') or [{}])[0].get('filepath') or r.get('filepath')
        if not path or not os.path.exists(path):
            raise RuntimeError('下载结束但没有找到文件')
        with open(path, 'rb') as fh:
            page = fastdl.is_page(fh.read(512))
        if page:
            os.remove(path)         # yt-dlp 的单连接不看内容，登录网页也当成视频存下来
            raise fastdl.DownloadFailed(fastdl.PAGE_TEXT)
        core.fragfix.strip_id3(path)
        files.append(path)
    return files, nodes


class _SafeCallback:
    """Python → Kotlin 的进度回调做类型保护。

    Kotlin 端是 on_progress(Long, Long, Long, String)，Chaquopy 不会把小数自动转成整数；
    yt-dlp 不同下载方式汇报的数值类型不统一（如 HLS 的 total_bytes_estimate 是小数），
    这里统一转成整数。进度回调本身出错也不影响下载，只有「用户取消」会让下载停下。
    """

    def __init__(self, cb):
        self._cb = cb
        self.top = 0            # 下到过多少字节
        self._now = (0, 0)

    @staticmethod
    def _int(x):
        try:
            return max(0, int(x or 0))
        except (TypeError, ValueError, OverflowError):
            return 0

    def on_progress(self, done, total, speed, stage=''):
        self._now = self._int(done), self._int(total)
        self.top = max(self.top, self._now[0])
        try:
            self._cb.on_progress(*self._now, self._int(speed), str(stage or ''))
        except Exception:  # noqa: BLE001 - 进度显示失败不能拖垮下载
            pass

    def say(self, text):
        """进度不变，只说一句话"""
        self.on_progress(*self._now, 0, text)

    def restart(self, text):
        """换了一个清晰度，从头下"""
        self.top = 0
        self.on_progress(0, 0, 0, text)

    def on_retry(self, text):
        """只下载一段时连不上、正在重试（进度由 Kotlin 那边算，这里只给一句话）"""
        try:
            self._cb.on_retry(str(text))
        except Exception:  # noqa: BLE001
            pass

    def is_cancelled(self):
        try:
            return bool(self._cb.is_cancelled())
        except Exception:  # noqa: BLE001
            return False


def _is_direct(f):
    """单个文件的直链（不是 HLS/DASH 分片），可以用多连接分段下载。"""
    return bool(f.get('url')) and (f.get('protocol') or 'https') in ('http', 'https') and not f.get('fragments')


def _headers(info, f=None):
    h = (f or {}).get('http_headers') or info.get('http_headers') or {}
    return {k: v for k, v in h.items() if k.lower() not in ('cookie', 'range')}


def _safe_fid(fid):
    return re.sub(r'[^\w.-]+', '_', str(fid))


def _fast_path(info, f, fid, out_dir):
    return os.path.join(out_dir, f'{info.get("id") or "video"}.{_safe_fid(fid)}.{f.get("ext") or "mp4"}')


def _fast_download(info, f, fid, out_dir, callback, on_prog, known, say):
    """known：各个下载节点的速度（测过的记在里面）；say(话)：还没有数据的时候在卡片上说一声。
    先下到「文件名.part」，下完再改成正式文件名：暂停（等 Wi-Fi）后再继续时，正式文件在就说明这条流下完了，
    只有 .part 和进度文件（.part.vdstate，和电脑版 fastfd 一样）就只补没下完的部分。"""
    from urllib.parse import urlparse

    from app import fastdl
    core = _core
    path = _fast_path(info, f, fid, out_dir)
    if os.path.exists(path):
        size = os.path.getsize(path)
        on_prog(size, size, 0)
        return path, ''
    part = path + '.part'
    had, total = fastdl.saved_progress(part, part + '.vdstate')
    if had:
        on_prog(had, total, 0)          # 接着下：还没连上之前，进度也从原来的地方开始显示
    with core.new_ydl(core.base_options(_settings(), core._Logger())) as ydl:
        opener = core.ydl_opener(ydl)
        headers = dict(_headers(info, f), **{'Accept-Encoding': 'identity'})
        urls = f.get('url_candidates') or [f['url']]
        if len(urls) > 1 and not known:
            say('挑选最快的下载节点')
        urls = fastdl.rank_urls(urls, headers, opener, is_cancelled=callback.is_cancelled, known=known)
        if not known:
            say('正在连接')
        # YouTube 一次要太大一段会被限速：yt-dlp 给的分块大小（http_chunk_size，10MB）就是每次请求最多要多少
        chunk = (f.get('downloader_options') or {}).get('http_chunk_size') or 0
        fastdl.FastDownloader(urls, headers, part, opener, on_progress=on_prog, is_cancelled=callback.is_cancelled,
                              connections=_connections, max_request=chunk, state_path=part + '.vdstate', adopt_partial=True,
                              on_stall=lambda: say('网络没有反应，正在重新连接'),
                              total_hint=f.get('filesize') or f.get('filesize_approx') or 0).run()
    os.replace(part, path)
    return path, urlparse(urls[0]).hostname or ''


# ---------------------------------------------------------------- 只下载其中一段（2-2，Kotlin 那边见 Clip.kt）

_clips = {}             # 正在按需读取的网上文件：编号 → clip.RangeReader
_clip_no = itertools.count(1)       # 编号不重复用：几个任务可能同时在准备


def clip_prepare(key, index, start, end, out_dir, callback):
    """只下载 [start, end) 秒这一段的准备工作。

    返回 {title, tag, index, ext, note, streams}，streams 每条流一项（视频在前）：
      {kind, id, size}      单个文件的直链：Kotlin 用 clip_read 要哪一块读哪一块
      {kind, path, offset}  HLS / DASH：只下了用得到的分片，文件开头是整个视频的第 offset 秒
      kind：video / audio / both（音视频在一个文件里）
    或 {error, cancelled?, whole}；whole = 这个视频没法只下一段，要下完整个再剪
    """
    core = _core
    from app import clip, fastdl
    callback = _SafeCallback(callback)
    start, end = float(start), float(end)
    with _lock:
        info, options = _infos[key]
    opt = options[index]
    os.makedirs(out_dir, exist_ok=True)
    kinds = ('video', 'audio') if len(opt.streams) == 2 else ('audio' if opt.kind == 'audio' else 'both',)
    frag = core.fragfix.FragState()
    for attempt in (0, 1):
        frag.next_round()
        fmts = {f.get('format_id'): f for f in info.get('formats') or []}
        streams, ids = [], []
        try:
            for (fid, _est), kind in zip(opt.streams, kinds):
                f = fmts.get(fid) or {}
                if _is_direct(f):
                    r = _clip_reader(key, opt, info, f, callback)
                    n = next(_clip_no)
                    _clips[n] = r
                    ids.append(n)
                    streams.append({'kind': kind, 'id': n, 'size': r.total})
                else:
                    path, offset = _clip_fragments(info, f, fid, start, end, out_dir, callback, frag)
                    streams.append({'kind': kind, 'path': path, 'offset': offset})
        except Exception as e:  # noqa: BLE001
            for n in ids:
                _clips.pop(n, None)
            if isinstance(e, (_Cancelled, fastdl.Cancelled)) or callback.is_cancelled():
                return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
            new = _refresh_info(key, opt, callback) if attempt == 0 and _EXPIRED_RE.search(str(e)) else None
            if callback.is_cancelled():
                return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
            if new is None:
                return _clip_failed(e, info)
            info = new          # 下载地址过期：重新解析，用新地址再来
            continue
        f = fmts.get(opt.streams[0][0]) or {}
        ext = _merged_ext(info, opt) if len(opt.streams) == 2 else \
            f.get('ext') if f.get('ext') in ('webm', 'mp3') else 'm4a' if opt.kind == 'audio' else 'mp4'
        return json.dumps({'title': info.get('title') or info.get('id'), 'index': index, 'ext': ext,
                           'tag': f'{opt.tag}] [片段 {clip.label((start, end))}', 'note': frag.note(end - start),
                           'streams': streams}, ensure_ascii=False)


class _NoClip(Exception):
    """没法只下载一段（直播回放没有分片时长、分片列表看不懂…）"""


def _clip_failed(e, info):
    """whole：服务器不让只读一段（或者看不懂分片列表），下整个再剪还有希望。
    断网、超时不算：这时改成下整个视频，网一恢复就白白多用流量——报错，用户点「重试」接着下"""
    from app import fastdl
    whole = isinstance(e, (fastdl.RangeUnsupported, _NoClip)) or fastdl._http_code(e) is not None
    return json.dumps({'error': _core.friendly_error(e, info.get('webpage_url'))[0], 'whole': whole}, ensure_ascii=False)


_clip_renew_lock = threading.Lock()


def _clip_reader(key, opt, info, f, callback):
    from app import clip
    core = _core
    ydl = core.new_ydl(core.base_options(_settings(), core._Logger()))

    def urls(x):
        return (x.get('url_candidates') or [x['url']]) if x else []

    def renew():
        """读到一半地址过期（暂停了很久）：重新解析。画面和声音分开时两条流一起过期，后来的直接用先解析好的"""
        with _clip_renew_lock:
            with _lock:
                now = _infos[key][0]
            if now is info:
                now = _refresh_info(key, opt, callback)
            return urls(next((x for x in (now or {}).get('formats') or [] if x.get('format_id') == f['format_id']), None))

    def on_retry(e, n, total):
        callback.on_retry(f'{core.retry_reason(str(e))}，正在重试（{n}/{total}）')

    r = clip.RangeReader(urls(f), _headers(info, f), core.ydl_opener(ydl), renew, on_retry, callback.is_cancelled)
    r.info = info
    r.open()
    return r


def _clip_fragments(info, f, fid, start, end, out_dir, callback, frag):
    """HLS / DASH：只下载用得到的分片。返回 (文件, 文件开头是整个视频的第几秒)"""
    from app import clip
    from yt_dlp.networking import Request
    core = _core
    f = dict(f)
    if f.get('fragments'):
        cut = clip.trim_fragments(f['fragments'], start, end)
        if cut:
            f['fragments'] = cut[0]
    elif (f.get('protocol') or '').startswith('m3u8'):
        with core.new_ydl(core.base_options(_settings(), core._Logger())) as ydl:
            resp = ydl.urlopen(Request(f['url'], headers=_headers(info, f)))
            cut = clip.trim_m3u8(resp.read().decode('utf-8', 'ignore'), start, end)
            if cut:
                f.update(url=resp.url, hls_media_playlist_data=cut[0], protocol='m3u8_native')
    else:
        cut = None
    if not cut:
        raise _NoClip('这个视频没法只下载一段')
    one = _core.QualityOption('', '', fid, 'video', streams=[(fid, 0)])
    files, _ = _download_option({**info, 'formats': [f]}, one, out_dir, callback, frag)
    exact = clip.mp4_start(files[0])         # 播放列表里的时长是约数：文件里写着准确时间时用准确的
    return files[0], exact if exact is not None and abs(exact - cut[1]) < 3 else cut[1]


def clip_read(n, start, end):
    """Kotlin 要网上文件的 [start, end) 这一块"""
    return _clips[int(n)].read(int(start), int(end))


def clip_error(n):
    """clip_read 出的错：{error, whole}（和 clip_prepare 一样）。没出错返回空字符串"""
    r = _clips.get(int(n))
    return _clip_failed(r.error, r.info) if r and r.error else ''


def clip_close(n):
    """不要了：正在读的、等着重试的马上停下"""
    r = _clips.pop(int(n), None)
    if r:
        r.closed = True


# ---------------------------------------------------------------- 封面

def cover(key, out_dir):
    """下载封面原图到 out_dir。返回 {path, ext} 或 {error}（格式转换交给安卓端）。"""
    with _lock:
        info, _ = _infos.get(key, (None, None))
    if not info:
        return json.dumps({'error': '请重新解析这个视频'}, ensure_ascii=False)
    url = _cover_url(info)
    if not url:
        return json.dumps({'error': '这个视频没有封面'}, ensure_ascii=False)
    core = _core
    from yt_dlp.networking import Request
    try:
        with core.new_ydl(core.base_options(_settings(), core._Logger())) as ydl:
            resp = ydl.urlopen(Request(url, headers=_headers(info)))
            data = resp.read()
            ctype = (resp.headers.get('Content-Type') or '').lower()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'下载封面失败：{core.friendly_error(e)[0]}'}, ensure_ascii=False)
    ext = 'webp' if 'webp' in ctype else 'png' if 'png' in ctype else 'jpg'
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f'cover.{ext}')
    with open(path, 'wb') as fp:
        fp.write(data)
    return json.dumps({'path': path, 'ext': ext}, ensure_ascii=False)


# ---------------------------------------------------------------- 弹幕版

def danmaku_prepare(key, index, out_dir, start=0.0, end=0.0, area=75):
    """下载 B站 弹幕并排好位置，供安卓端烧录进视频。
    start、end：只下载了其中一段时，只留这段时间里的弹幕，时间改成从 0 开始。area：弹幕显示范围（画面高度的百分之几）。

    返回 {xml, layout, count}：xml 原始弹幕文件（存档用），layout 排好位置的 JSON 文件；或 {error}
    """
    with _lock:
        info, options = _infos.get(key, (None, None))
    if not info:
        return json.dumps({'error': '请重新解析这个视频'}, ensure_ascii=False)
    if not _core.has_danmaku(info):
        return json.dumps({'error': '这个视频没有弹幕'}, ensure_ascii=False)
    core = _core
    from app import danmaku
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, 'dm')
    o = core.base_options(_settings(), core._Logger())
    o.update({'skip_download': True, 'writesubtitles': True, 'subtitleslangs': ['danmaku'],
              'outtmpl': {'default': base + '.%(ext)s'}})
    try:
        with core.new_ydl(o) as ydl:
            ydl.process_ie_result(dict(info), download=True)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'获取弹幕失败：{core.friendly_error(e)[0]}'}, ensure_ascii=False)
    xml = next(iter(glob.glob(glob.escape(base) + '.danmaku.*')), None)
    if not xml:
        return json.dumps({'error': '获取弹幕失败'}, ensure_ascii=False)
    if end > start:
        part = base + '.part.xml'
        danmaku.write_xml_section(xml, part, (float(start), float(end)))
        xml = part
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(options[index].streams[0][0]) or {}
    with open(xml, 'rb') as fp:
        lay = danmaku.layout(fp.read(), v.get('width') or 1920, v.get('height') or 1080, int(area))
    path = os.path.join(out_dir, 'danmaku_layout.json')
    with open(path, 'w', encoding='utf-8') as fp:
        json.dump(lay, fp, ensure_ascii=False)
    return json.dumps({'xml': xml, 'layout': path, 'count': len(lay['items'])}, ensure_ascii=False)


def _download_subs(info, opt, out_dir, callback, size=0):
    """字幕单独下载（SRT）：失败不影响视频。返回 [{path, lang, name}]"""
    core = _core
    human, autos = core.pick_subtitles(info, 'zh_orig')
    if not (human or autos):
        return []
    callback.on_progress(size, size, 0, '下载字幕')
    base = os.path.join(out_dir, 'subs')
    o = core.base_options(_settings(), core._Logger())
    o.update({'skip_download': True, 'writesubtitles': True, 'writeautomaticsub': bool(autos),
              'subtitleslangs': human + autos, 'subtitlesformat': 'srt/best', 'ignoreerrors': True,
              'outtmpl': {'default': base + '.%(ext)s'}})
    try:
        with core.new_ydl(o) as ydl:
            ydl.process_ie_result(dict(core.fix_hls_subs(ydl, info, human, opt)), download=True)
    except Exception:  # noqa: BLE001
        pass
    out = []
    for lang in human + autos:
        for p in glob.glob(glob.escape(f'{base}.{lang}.') + '*'):
            out.append({'path': p, 'lang': lang, 'name': core.sub_name(lang, lang in autos),
                        'ext': os.path.splitext(p)[1].lstrip('.')})
    return out


# ---------------------------------------------------------------- 下载历史

def history_add(key, index, uri, size, suffix=''):
    with _lock:
        info, options = _infos.get(key, (None, None))
    if not info:
        return
    v_title = info.get('title') or info.get('id')
    from app.history import video_key
    count = len(info.get('vd_gallery') or []) if options[index].kind == 'gallery' else 0     # 图文：几张图
    from app import details
    _history.add_record(video_key(info), v_title, _core.platform_name(info), info.get('uploader') or '',
                        info.get('webpage_url') or '', options[index].tag + suffix, uri, int(size or 0), count=count,
                        meta=details.collect(info, options[index]))


def history_details(row_id, media_json, where):
    """一条下载记录的详细信息：[[名称, 内容, 种类]]。media：手机从文件里读出来的；where：文件在哪（给人看的）"""
    from app import details
    rec = _history.record(row_id)
    if not rec:
        return '[]'
    return json.dumps(details.rows({**rec, 'filepath': ''}, _history.details([row_id]).get(int(row_id)),
                                   json.loads(media_json or '{}'), where), ensure_ascii=False)


def history_list(search='', section=-1):
    """下载好的视频。section：-1 = 全部，其它 = 某个视频分区的 id"""
    sec = None if int(section) < 0 else int(section)
    return json.dumps(_history.recent(search, section=sec, kind='video'), ensure_ascii=False)


# ---------------------------------------------------------------- 分区（和电脑版共用 app/history.py）

def history_sections():
    """全部分区（视频分区 + 网盘分区），每个带 kind。"""
    return json.dumps(_history.sections(), ensure_ascii=False)


def section_create(name, icon, kind='video'):
    return int(_history.create_section(name, icon, kind or 'video'))


# ---------------------------------------------------------------- 解析记录（历史记录页、网盘分区）

def parse_add(kind, pkey, title, platform, uploader, url, info, count=0, size=0):
    return int(_history.add_parse(kind, pkey, title, platform, uploader, url, info, int(count), int(size)))


def parse_list(search='', kind='', section=-1, limit=500):
    """kind：'' = 全部，'video' / 'pan'；section：-1 = 不限，其它 = 某个网盘分区"""
    sec = None if int(section) < 0 else int(section)
    return json.dumps(_history.parses(search, limit=int(limit), kind=kind or None, section=sec), ensure_ascii=False)


def parse_counts():
    h = _history
    return json.dumps({'all': h.parse_count(), 'video': h.parse_count(kind='video'), 'pan': h.parse_count(kind='pan'),
                       'downloads': h.count(kind='video')})


def parse_rename(row_id, title):
    _history.rename_parse(int(row_id), title)


def parse_move(row_id, section_id):
    sid = int(section_id)
    _history.move_parses([int(row_id)], None if sid < 0 else sid)


def parse_delete(row_id):
    _history.delete_parse(int(row_id))


def parse_clear(kind=''):
    _history.clear_parses(kind or None)


def section_update(section_id, name, icon):
    _history.update_section(int(section_id), name or None, icon or None)


def section_hidden(section_id, hidden):
    """从侧边栏移除 / 放回一个分区（内置分区不能删，可以不显示）"""
    _history.set_section_hidden(int(section_id), bool(hidden))


def section_delete(section_id):
    return bool(_history.delete_section(int(section_id)))


def history_move(row_id, section_id):
    """section_id < 0 = 移出分区"""
    sid = int(section_id)
    _history.move([int(row_id)], None if sid < 0 else sid)


def history_rename(row_id, title):
    _history.rename(int(row_id), title)


def history_delete(row_id):
    _history.delete(int(row_id))


def history_clear():
    _history.clear()


def _cover_url(info):
    url = info.get('thumbnail') or ''
    if not url:
        thumbs = [t for t in info.get('thumbnails') or [] if t.get('url')]
        url = thumbs[-1]['url'] if thumbs else ''
    if url.startswith('//'):
        url = 'https:' + url
    elif url.startswith('http://'):
        url = 'https://' + url[7:]
    return url


# 磁力链接交给网盘引擎（BT 种子）。它里面常带着没编码的 Tracker / 网页源地址（&tr=http://…），找视频链接前先去掉
_MAGNET_RE = re.compile(r'magnet:\?[^\s"\'<>，。；！？、（）【】《》「」]+', re.I)


def extract_urls(text):
    return json.dumps(_core.extract_urls(_MAGNET_RE.sub(' ', text or '')))


def unwrap_links(text):
    """迅雷链接、只有特征码的磁力先还原成普通链接（见 core.unwrap_links）"""
    return _core.unwrap_links(text)


def no_link_reason(text):
    return _core.no_link_reason(text)


# ---------------------------------------------------------------- B站登录（App 内网页登录后，把 cookies 交给这里）

def save_bilibili_cookies(cookie_header):
    """cookie_header：WebView 里 CookieManager.getCookie() 得到的 'a=1; b=2' 字符串。返回 bili_status()。"""
    from app import bilibili
    pairs = [p.split('=', 1) for p in cookie_header.split(';') if '=' in p]
    if not any(k.strip() == 'SESSDATA' for k, _ in pairs):
        return json.dumps({'logged_in': False, 'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400       # WebView 不提供过期时间：按半年记，真正失效时会提示重新登录
    bilibili.save_cookies([bilibili._make_cookie(k.strip(), v.strip(), expires) for k, v in pairs])
    bilibili._save_meta({'login_type': 'webview', 'login_time': time.time()})
    return bili_status()


def bili_status():
    """{logged_in, name, vip, vip_label} 或 {logged_in: false, expired?}"""
    from app import bilibili
    if not bilibili.is_logged_in():
        return json.dumps({'logged_in': False}, ensure_ascii=False)
    try:
        info = bilibili.account_info()
    except Exception as e:  # noqa: BLE001 - 网络问题时先当作已登录
        return json.dumps({'logged_in': True, 'offline': True, 'error': str(e)[:100]}, ensure_ascii=False)
    if not info:
        return json.dumps({'logged_in': False, 'expired': True}, ensure_ascii=False)
    return json.dumps({'logged_in': True, **info}, ensure_ascii=False)


def bili_logout():
    from app import bilibili
    bilibili.logout()
    return bili_status()


# ---------------------------------------------------------------- B站扫码登录（长效登录：电视端扫码，约 180 天）
# 手机无法扫自己屏幕上的码：二维码可以保存到相册，再用 B站 App「扫一扫 → 相册」识别。

_qr_login = None


def qr_start(out_png):
    """生成新的登录二维码，图片写到 out_png。"""
    global _qr_login
    import segno
    from app import bilibili
    _qr_login = bilibili.TvQrLogin()
    try:
        url = _qr_login.generate()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'获取二维码失败：{e}'}, ensure_ascii=False)
    segno.make(url, error='m').save(out_png, scale=12, border=4, dark='#1e1b4b')
    return json.dumps({'ok': True}, ensure_ascii=False)


def qr_poll():
    """{status: waiting / scanned / expired / success / error, ...账号信息}"""
    if _qr_login is None:
        return json.dumps({'status': 'error', 'msg': '还没有生成二维码'}, ensure_ascii=False)
    try:
        status, msg = _qr_login.poll()
    except Exception as e:  # noqa: BLE001 - 网络抖动：下次再查
        return json.dumps({'status': 'error', 'msg': str(e)[:100]}, ensure_ascii=False)
    res = {'status': status, 'msg': msg}
    if status == 'success':
        res.update(json.loads(bili_status()))
    return json.dumps(res, ensure_ascii=False)


# ---------------------------------------------------------------- 网站登录信息（导入电脑浏览器导出的 cookies.txt）
# 很多网站在 App 里没法直接登录（谷歌禁止内嵌网页登录，TikTok 等需要验证码），
# 所以在电脑浏览器登录后用扩展导出 cookies，再导入到手机。每个网站存一个文件：cookies/<网站>.txt，
# 解析核心会自动读取 cookies 文件夹里的所有文件（和电脑版同一机制）。

_YT_DOMAINS = ('youtube.com', 'google.com')
_YT_LOGIN_NAMES = {'SID', 'SAPISID', 'LOGIN_INFO', '__Secure-1PSID', '__Secure-3PSID', '__Secure-1PAPISID',
                   '__Secure-3PAPISID'}
# 这些域名只是登录的「附属」（YouTube 的登录 cookie 在 google.com 上），不单独算一个网站
_AUX_DOMAINS = {'google.com', 'gstatic.com', 'googleusercontent.com'}
_SITE_NAMES = {'youtube.com': 'YouTube', 'tiktok.com': 'TikTok', 'x.com': 'X', 'twitter.com': 'X',
               'instagram.com': 'Instagram', 'facebook.com': 'Facebook', 'vimeo.com': 'Vimeo',
               'bilibili.com': 'B站', 'douyin.com': '抖音', 'kuaishou.com': '快手', 'twitch.tv': 'Twitch',
               'reddit.com': 'Reddit', 'nicovideo.jp': 'niconico', 'weibo.com': '微博', 'xiaohongshu.com': '小红书',
               'tencent.com': '腾讯元宝'}


def _site_of(domain):
    """cookie 的域名 → 网站（取最后两段，如 .m.youtube.com → youtube.com）"""
    parts = domain.lstrip('.').lower().split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else domain.lstrip('.').lower()


def _site_label(site):
    return _SITE_NAMES.get(site, site)


def _cookie_files():
    """已保存登录信息的网站（cookies/<网站>.bin，加密保存）。旧版本留下的明文 .txt 在这里顺便加密掉。"""
    _core._encrypt_plain_cookies()
    return _core.cookie_file_names()


def _cookie_path(name):
    return os.path.join(_core.COOKIE_DIR, name + '.bin')


def _yt_cookie_count():
    """有没有导入过 YouTube 登录信息（报错提示用）"""
    names = _cookie_files()
    return 1 if 'youtube.com' in names or 'youtube' in names else 0


def _login_saved(key):
    return _core.login_saved(key) or key == 'youtube.com' and bool(_yt_cookie_count())


def _print(_level, text):
    print(text)             # 进系统日志（只在手机本地）


def logins_check(force=False):
    """每个保存过登录信息的网站，登录还有没有效（带着登录信息去问网站，见 login_check.py）→ {文件名: {state, text}}"""
    from app import login_check
    key_of = {n: login_check.key_of(f'https://{"youtube.com" if n == "youtube" else n}/') for n in _cookie_files()}
    if not key_of:
        return '{}'
    res = {r.key: r for r in login_check.check_all(list(dict.fromkeys(key_of.values())), _settings(), _login_saved, bool(force), _print)}
    return json.dumps({n: {'state': res[k].state, 'text': res[k].text} for n, k in key_of.items() if k in res}, ensure_ascii=False)


def login_test(site):
    """刚登录完 / 刚导入一个网站：登录成功没有 → {state, text, offline}"""
    from app import login_check
    r = login_check.check(login_check.key_of(f'https://{site}/'), _settings(), True, True, _print)
    return json.dumps({'state': r.state, 'text': r.text, 'offline': r.offline}, ensure_ascii=False)


def cookies_import(src_path):
    """导入用户选的 cookies 文件（任意网站）。返回 cookies_status()（含 imported：这次导入的网站）或 {error}"""
    import collections
    from app import secure_store
    try:
        with open(src_path, 'rb') as fp:
            cookies = secure_store.parse_cookies(fp.read().decode('utf-8-sig', 'replace'))
    except Exception:  # noqa: BLE001
        return json.dumps({'error': '这不是有效的 cookies 文件：请用浏览器扩展「Get cookies.txt LOCALLY」导出'},
                          ensure_ascii=False)
    if not cookies:
        return json.dumps({'error': '文件里没有 cookies：请在要下载的网站页面上点扩展导出'}, ensure_ascii=False)
    by_site = collections.defaultdict(list)
    for c in cookies:
        by_site[_site_of(c.domain)].append(c)
    # 附属域名（google.com）归到 YouTube；文件里只有附属域名时也按 YouTube 处理
    aux = [c for site in list(by_site) if site in _AUX_DOMAINS for c in by_site.pop(site)]
    if aux:
        by_site['youtube.com'].extend(aux)
    # 认得的网站、却没有「已登录」的那条 Cookie：是没登录就导出的，存下来没有用，还会盖掉原来好的登录信息
    from app import login_check
    logins = [k for k, _ in login_check.sites_in(cookies)]
    key_of = {site: login_check.key_of(f'https://{site}/') for site in by_site}
    empty = [site for site in by_site if key_of[site] in login_check.SITES and key_of[site] not in logins]
    for site in empty:
        by_site.pop(site)
    if not by_site:
        name = '、'.join(dict.fromkeys(login_check.name_of(key_of[s]) for s in empty))
        return json.dumps({'error': f'没有导入：文件里没有 {name} 的登录信息，多半是没登录就导出了。先在电脑浏览器里登录 {name}，再导出一次'},
                          ensure_ascii=False)
    for site, items in by_site.items():
        secure_store.save_cookies(_cookie_path(site), items)       # 加密保存，手机上不留明文
    if 'youtube.com' in by_site:                                   # 旧版本只存 YouTube 的文件名
        secure_store.remove(_cookie_path('youtube'))
        secure_store.forget(_cookie_path('youtube'))
    res = json.loads(cookies_status())
    res['imported'] = [_site_label(s) for s in sorted(by_site, key=lambda x: -len(by_site[x]))]
    return json.dumps(res, ensure_ascii=False)


def site_cookies_save(site, cookies_json):
    """App 里网页登录后保存这个网站的 Cookie。site：主域名（如 tiktok.com）；
    cookies_json：{域名: {名字: 值}}（WebView 的 CookieManager 只给名字和值）。返回 cookies_status() 或 {error}。"""
    import http.cookiejar
    from app import secure_store
    try:
        by_domain = json.loads(cookies_json)
    except ValueError:
        return json.dumps({'error': '登录信息格式不对'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400        # 不知道真正的过期时间：按半年记，失效时解析会提示重新登录
    cookies = []
    for domain, pairs in by_domain.items():
        d = '.' + domain.lstrip('.')
        for name, value in (pairs or {}).items():
            cookies.append(http.cookiejar.Cookie(0, name, value, None, False, d, True, True, '/', True, True, expires,
                                                 False, None, None, {}))
    if not cookies:
        return json.dumps({'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    site = re.sub(r'[^\w.-]+', '_', site)[:80] or 'site'
    secure_store.save_cookies(_cookie_path(site), cookies)        # 加密保存，和导入的 cookies.txt 同一个位置
    return cookies_status()


def _login_expires(site, jar):
    """这个登录什么时候过期（秒，0 = 看不出来）。只看表示「已登录」的那几个 Cookie：网站还会放半小时就过期的统计、防刷 Cookie，
    以前按最早过期的那个算，登录明明有效，设置里也写「已过期」（小红书，用户 2026-12-12 发现）。
    不认识的网站不知道看哪个（登录可能存在没写期限的 Cookie 里）：别的全部过期一个月了才算"""
    from app import login_check
    key = login_check.key_of(f'https://{site}/')            # twitter.com 就是 x.com
    names = _YT_LOGIN_NAMES if key == 'youtube.com' else login_check.SITES[key][2] if key in login_check.SITES else None
    pick = min if key == 'youtube.com' else max
    end = pick((c.expires for c in jar if (c.expires or 0) > 0 and (names is None or c.name in names)), default=0)
    return end + 30 * 86400 if end and names is None else end


def cookies_status():
    """{sites: [{site, name, count, age_days, expires}]}；expires：登录什么时候过期（秒，0 表示看不出来）"""
    from app import secure_store
    sites = []
    for name in _cookie_files():
        path = _cookie_path(name)
        site = 'youtube.com' if name == 'youtube' else name
        jar = secure_store.load_cookies(path)
        if not jar:
            continue
        try:
            age = int((time.time() - os.path.getmtime(path)) // 86400)
        except OSError:
            age = 0
        sites.append({'site': name, 'name': _site_label(site), 'count': len(jar), 'age_days': age,
                      'expires': _login_expires(site, jar)})
    return json.dumps({'sites': sites}, ensure_ascii=False)


def cookies_clear(site=''):
    """清除某个网站的登录信息（site 为空：全部清除）"""
    from app import secure_store
    for name in _cookie_files():
        if site and name != site:
            continue
        secure_store.remove(_cookie_path(name))
        secure_store.forget(_cookie_path(name))
    return cookies_status()


# ---------------------------------------------------------------- YouTube 的 JS 验证（用手机系统自带的 V8 引擎）
# 电脑版靠 Node.js 解 YouTube 的 JS 验证；手机上没有 Node.js，改用系统 WebView 的 V8（Kotlin 端 JsEngine）。
# 没有它时，YouTube 登录后会「找不到视频格式」，不登录时部分格式也会缺失。

_js_engine = None

# 系统的 JS 引擎里只有语言本身，没有浏览器 / Node 提供的函数，验证脚本用到的要自己补：
# console.log 用来输出结果；structuredClone（复制一个对象）是 yt-dlp-ejs 0.9.0（2026-12）开始用的。
_V8_HEAD = '''var __vd_out = null;
globalThis.console = {log: function (s) { __vd_out = String(s); }, error: function () {}, warn: function () {},
  info: function () {}, debug: function () {}};
if (typeof structuredClone === "undefined") globalThis.structuredClone = function (value) {
  const seen = new Map();
  const copy = function (x) {
    if (typeof x === "function" || typeof x === "symbol") throw new Error("DataCloneError");
    if (x === null || typeof x !== "object") return x;
    if (seen.has(x)) return seen.get(x);
    let out;
    const keep = function (o) { seen.set(x, o); return o; };
    if (Array.isArray(x)) { out = keep(new Array(x.length)); for (const k of Object.keys(x)) out[k] = copy(x[k]); return out; }
    if (x instanceof Date) return keep(new Date(x.getTime()));
    if (x instanceof RegExp) return keep(new RegExp(x.source, x.flags));
    if (x instanceof Map) { out = keep(new Map()); x.forEach(function (v, k) { out.set(copy(k), copy(v)); }); return out; }
    if (x instanceof Set) { out = keep(new Set()); x.forEach(function (v) { out.add(copy(v)); }); return out; }
    if (x instanceof ArrayBuffer) return keep(x.slice(0));
    if (ArrayBuffer.isView(x)) return keep(new x.constructor(x.buffer.slice(x.byteOffset, x.byteOffset + x.byteLength)));
    out = keep({});
    for (const k of Object.keys(x)) out[k] = copy(x[k]);
    return out;
  };
  return copy(value);
};
'''


def v8_script(stdin):
    """给系统 JS 引擎执行的完整脚本：补上缺的函数 + yt-dlp 的验证脚本 + 把 console.log 的内容当结果返回"""
    return _V8_HEAD + stdin + '\n;__vd_out;'


def set_js_engine(engine):
    """App 启动时由 Kotlin 传入 JsEngine（需要有 evaluate(code) -> str 和 available() -> bool）。"""
    global _js_engine
    _js_engine = engine
    _register_v8_provider()


def _register_v8_provider():
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
    from yt_dlp.extractor.youtube.jsc.provider import (
        JsChallengeProviderError,
        register_preference,
        register_provider,
    )
    if globals().get('_V8_REGISTERED'):
        return

    class _RuntimeInfo:
        name, path, version, version_tuple, supported = 'android-v8', '', '1', (1,), True

    @register_provider
    class AndroidV8JCP(EJSBaseJCP):
        PROVIDER_NAME = 'android-v8'
        JS_RUNTIME_NAME = 'android-v8'
        PROVIDER_VERSION = '1.0'
        BUG_REPORT_LOCATION = '链接解析下载器'

        @property
        def runtime_info(self):
            return _RuntimeInfo()

        def is_available(self):
            try:
                return self._available and _js_engine is not None and bool(_js_engine.available())
            except Exception:  # noqa: BLE001
                return False

        def _run_js_runtime(self, stdin, /):
            try:
                out = _js_engine.evaluate(v8_script(stdin))
            except Exception as e:  # noqa: BLE001
                raise JsChallengeProviderError(f'手机 JS 引擎执行失败：{e}') from e
            if not out:
                raise JsChallengeProviderError('手机 JS 引擎没有返回结果')
            return str(out)

    @register_preference(AndroidV8JCP)
    def _preference(provider, requests):
        return 1000

    globals()['_V8_REGISTERED'] = True


# ---------------------------------------------------------------- 解析内核在线更新 / 软件新版本
# 和电脑版共用 app/core_update.py：从 PyPI 下载新版 yt-dlp（和配套的 yt-dlp-ejs），核对 sha256 后
# 放进 App 私有目录；下次启动 App 时优先使用。网站改版导致解析失败时，不用等新的 APK。

def core_info():
    from app import core_update as cu
    return json.dumps({
        'version': cu.current_version(block=False),
        'bundled': cu.bundled_version() or '',
        'downloaded': cu.override_version() or '',      # 已下载的新内核（可能还没生效，要重启 App）
        'active': bool(_core_override),                  # 这次启动用的是在线更新的版本
        'error': _core_override_error[0],
    })


def core_latest(channel='stable'):
    """只查 PyPI 上的最新版本号，不下载。channel：stable 稳定版 / nightly 预览版。"""
    from app import core_update as cu
    try:
        new, _ = cu.latest_version(channel=channel)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'ok': False, 'error': _net_error(e)})
    have = cu.pending_version() or cu.current_version(block=False)
    known = have not in ('未知', '（加载中）')
    newer = known and cu._norm(new) > cu._norm(have)
    # uptodate：确实已经是最新的（当前版本查不出来时不算）
    return json.dumps({'ok': True, 'latest': new, 'newer': newer, 'uptodate': known and not newer})


def core_update(callback, channel='stable'):
    """下载最新内核（重启 App 后生效）。callback.on_progress(0~1)。返回 {ok, old, new, updated, pending, error}。"""
    from app import core_update as cu
    try:
        old, new, updated = cu.update_frozen(lambda p: callback.on_progress(float(p)), channel)
    except cu.NeedsNewApp as e:
        return json.dumps({'ok': False, 'error': str(e)}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'ok': False, 'error': _net_error(e)})
    return json.dumps({'ok': True, 'old': old, 'new': new, 'updated': updated, 'pending': updated})


def core_reset():
    from app import core_update as cu
    cu.reset_frozen()
    return json.dumps({'ok': True})


def app_check(current):
    """GitHub 上有没有比 current 新的安卓版。返回 {ok, version, page, download, notes, sections, published, size…}
    （见 app_update.parse_release）；没有新版时 version 为空。"""
    from app import app_update
    try:
        rel = app_update.check('android', current)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'ok': False, 'error': _net_error(e)})
    return json.dumps({'ok': True, **(rel or {'version': ''})})


def app_download(rel, folder, callback, mirror=True):
    """应用内更新：下载新版安装包到 folder 并核对（见 app_update.download_package）。rel：app_check 返回的 JSON；
    mirror=False：只从 GitHub 下（上次核对没通过）。返回 {path} 或 {error, cancelled?, bad?}，bad = 核对没通过"""
    from app import app_update, fastdl
    cb = _SafeCallback(callback)
    last = ['']

    def progress(done, total, speed):
        if speed:
            last[0] = ''                # 有数据了：不再显示「正在连接」
        cb.on_progress(done, total, speed, last[0])

    def note(text):
        last[0] = text
        cb.say(text)
    try:
        return json.dumps({'path': app_update.download_package(json.loads(rel), folder, progress, callback.is_cancelled, note, mirror)})
    except InterruptedError:
        return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
    except app_update.BadPackage as e:
        return json.dumps({'error': str(e), 'bad': True}, ensure_ascii=False)
    except fastdl.DownloadFailed as e:
        page = str(e) == fastdl.PAGE_TEXT
        return json.dumps({'error': '收到的是一个网页，不是安装包。公共 Wi-Fi 要先在浏览器里登录，登录好再点「重试」' if page else str(e)}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        if getattr(e, 'errno', None) == errno.ENOSPC:
            return json.dumps({'error': '手机的存储空间不够，安装包存不下。清理一些空间再试'}, ensure_ascii=False)
        if getattr(e, 'code', None):            # urllib 的 HTTPError
            return json.dumps({'error': f'下载地址打不开（HTTP {e.code}）。过一会儿再试，或者用浏览器下载'}, ensure_ascii=False)
        return json.dumps({'error': _net_error(e)}, ensure_ascii=False)


def comments_fetch(url, opts_json, out_root, callback, yt_key=''):
    """抓评论区并导出到 out_root（App 缓存目录）；Kotlin 端再把文件存进「下载/链接解析下载器/评论」。
    网页把图片、头像、表情嵌在里面（只有一个文件，手机上打开、发给别人都能看到图）。
    callback（Kotlin 对象）：on_progress(json 字符串)、is_cancelled()。
    yt_key：YouTube Data API v3 密钥（可选；空 = 用 yt-dlp 抓）。
    返回 {ok, key, folder, out_dir, files: {html/xlsx/csv: 文件名}, pics: [图片的相对路径], title, n_main, n_sub, n_pics,
         stopped, notes} 或 {error}"""
    from app import comments
    try:
        o = comments.Options.from_dict(json.loads(opts_json or '{}'))
    except ValueError:
        o = comments.Options()
    o.out_root = out_root
    o.embed = True
    os.makedirs(out_root, exist_ok=True)
    cancel, done = threading.Event(), threading.Event()

    def watch():                     # 「停止」：Kotlin 端点了以后最多 0.3 秒就停下
        while not done.wait(0.3):
            try:
                if callback.is_cancelled():
                    cancel.set()
                    return
            except Exception:  # noqa: BLE001
                return

    def progress(d):
        try:
            callback.on_progress(json.dumps(d, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - 进度显示失败不影响抓取
            pass

    threading.Thread(target=watch, daemon=True).start()
    try:
        r = comments.Fetcher(o, '', progress, cancel, settings=_settings(), yt_key=yt_key or '').fetch(url)
    except comments.CommentError as e:
        return json.dumps({'error': str(e)}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': _net_error(e)}, ensure_ascii=False)
    finally:
        done.set()
    return json.dumps({
        'ok': True, 'key': comments.video_key(r.meta.get('url') or url), 'out_dir': r.out_dir,
        'folder': os.path.basename(r.out_dir),
        'files': {k: os.path.basename(v) for k, v in r.files.items()},
        'pics': sorted({rel for rel in r.media.values() if rel.startswith('图片/')}),
        'title': r.meta.get('title') or '', 'n_main': r.n_main, 'n_sub': r.n_sub, 'n_pics': r.n_pics,
        'stopped': r.stopped, 'notes': [n for n in r.notes if not n.startswith('没有登录')],
    }, ensure_ascii=False)


def _net_error(e):
    msg = str(e) or type(e).__name__
    if any(k in msg for k in ('timed out', 'Timeout', 'URLError', 'getaddrinfo', 'Connection', 'SSL', 'Errno')):
        return '网络连接失败，请检查网络后重试（' + msg[:120] + '）'
    return msg[:300]
