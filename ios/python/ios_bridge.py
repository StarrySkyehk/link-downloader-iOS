"""iOS 端桥接层：复用电脑版的解析核心（app/core.py 等，构建时从 app/ 同步过来）。

手机上没有 ffmpeg：音视频分离的格式（B站、YouTube 高清）由这里分别下载视频流和音频流，
再交给 Swift 端用系统 AVFoundation 合并成 MP4。
"""
import base64
import errno
import glob
import itertools
import json
import os
import re
import sys
import threading
import time

try:
    import _ios_native
except ImportError:
    _ios_native = None

_ready = False
_core_override = False
_core_override_error = ['']
_infos = {}          # key -> (info, options)
_cols = {}           # key -> 所属合集/播放列表（见 app/collection.py）
_lock = threading.Lock()
_core = None
_history = None
_page_watch = None
_plain_error = None


def _wire_page_fetcher():
    global _page_watch
    if _ios_native is None or _core is None:
        return
    from app import sniffer
    _core.page_fetch = lambda url, marks: _ios_native.page_fetch(url, '\n'.join(marks or ())) or None
    _page_watch = lambda url: json.loads(_ios_native.page_watch(url, sniffer.AUTOPLAY_JS) or '{}')


def init(files_dir, cache_dir):
    """App 启动时调用：把登录信息、下载历史等放到 App 私有目录，并配置 certifi / Keychain 加密 / JS 引擎。"""
    global _ready, _core, _history
    if _ready:
        return json.dumps({'ok': True, 'already_ready': True}, ensure_ascii=False)
    os.environ['APPDATA'] = files_dir          # bilibili.py / config.py 把数据存在 %APPDATA%/VideoDownloader
    os.environ['HOME'] = files_dir
    os.environ['TMPDIR'] = cache_dir
    os.makedirs(files_dir, exist_ok=True)
    os.makedirs(cache_dir, exist_ok=True)

    # iOS 沙盒没有系统 CA 证书环境变量：使用 certifi 随附的 CA 证书，避免 HTTPS 报 CERTIFICATE_VERIFY_FAILED
    try:
        import certifi
        ca = certifi.where()
        if ca and os.path.isfile(ca):
            os.environ.setdefault('SSL_CERT_FILE', ca)
            os.environ.setdefault('REQUESTS_CA_BUNDLE', ca)
    except Exception:  # noqa: BLE001
        pass

    # 在线更新过的解析内核（VideoDownloader/core_update）：必须在第一次导入 yt_dlp 之前装上
    global _core_override
    try:
        from app import core_update
        _core_override = core_update.install_override()
    except Exception as e:  # noqa: BLE001 - 更新包坏了也要能用内置版本启动
        _core_override = False
        _core_override_error[0] = str(e)

    # 登录信息（B站、导入的网站 cookies）加密保存：密钥由 iOS Keychain 保管
    if _ios_native is not None:
        from app import secure_store
        secure_store.set_backend(
            lambda data: base64.b64decode(str(_ios_native.encrypt(base64.b64encode(data).decode('ascii')))),
            lambda blob: base64.b64decode(str(_ios_native.decrypt(base64.b64encode(blob).decode('ascii')))))

    from app import core
    from app.history import History
    _core = core
    # 导入的登录信息（如 YouTube cookies）放在 App 私有目录，解析核心自动读取
    core.COOKIE_DIR = os.path.join(files_dir, 'cookies')
    os.makedirs(core.COOKIE_DIR, exist_ok=True)
    _use_ios_error_hints()
    _wire_page_fetcher()
    _history = History(os.path.join(files_dir, 'history.db'))
    if _ios_native is not None:
        _register_jsc_provider()
    _ready = True
    return json.dumps({'ok': True, 'override': bool(_core_override)}, ensure_ascii=False)


def preload():
    """App 启动、初始数据都显示出来以后，在后台先把 yt-dlp 和全部提取器加载好。"""
    t = time.monotonic()
    _core.yt()
    _core.new_ydl(_core.base_options(_settings(), _core._Logger()))
    return json.dumps({'elapsed': round(time.monotonic() - t, 2)})


def help_json():
    """新手帮助的文字（与电脑版、安卓版共用 app/help_guide.py）"""
    from app import help_guide
    return help_guide.as_json('phone')


def _use_ios_error_hints():
    """把电脑版提示（「设置里」「cookies 文件夹」）换成 iOS 版的入口。"""
    global _plain_error
    from app import explain
    explain.PHONE = True
    orig = _core.friendly_error
    if getattr(orig, '_ios', False):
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
        elif msg == _core.NO_WRITE_ACCESS:
            msg = '没有权限写入文件：请检查可用存储空间后重试'
        return msg.replace('设置 → 网络与登录', '设置 → 后台与网站登录 → 网站登录信息'), raw

    friendly._ios = True
    _core.friendly_error = friendly


def _settings():
    from app.config import Settings
    s = Settings()
    s.codec_preference = 'compat'
    return s


# ---------------------------------------------------------------- iOS 能合并 / 播放哪些格式
# 分开下载的视频流和音频流由系统 AVFoundation 合并（没有 ffmpeg）：
#   MP4：H.264 / H.265 / AV1（A17 Pro 及更新机型支持硬件解码） + AAC
#   VP9：iOS 原生 AVPlayer / AVAssetExportSession 不支持封装 WebM，过滤掉纯 VP9 分离流
_MUX_VIDEO = {'h264', 'h265', None, 'av1'}
_show_hdr = True                     # 列出 HDR / 杜比视界版本
_codec_pref = 'compat'               # 编码偏好：compat 兼容优先 / quality 体积优先 / best 画质优先
_CONTAINER = '_vd_container'         # 写在格式信息里：这条视频流合并成 mp4
_connections = 8                     # 直链多连接下载：每个文件同时用几条连接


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


def _is_aac(a):
    """没写编码的（HLS 里单独放的声音）当成 AAC：绝大多数都是"""
    c = (a.get('acodec') or '').lower()
    return c.startswith('mp4a') or a.get('ext') == 'm4a' or (not c and _core._is_audio(a))


def _media_container_for(fam, w, h, fps, hdr):
    if _ios_native is not None:
        try:
            return str(_ios_native.media_container_for(fam, w, h, float(fps), bool(hdr)))
        except Exception:  # noqa: BLE001
            return ''
    return 'mp4' if fam in ('h264', 'h265') else ''


def _phone_formats(info):
    """去掉这台 iPhone/iPad 合并不了 / 播放不了的 AV1、VP9 视频流。"""
    core = _core
    formats = info.get('formats') or []
    cache, keep = {}, []
    for f in formats:
        fam = core.codec_family(f.get('vcodec'))
        if fam in ('av1', 'vp9') and core._is_video(f) and not core._has_audio(f):
            w, h, fps = int(f.get('width') or 0), int(f.get('height') or 0), float(f.get('fps') or 0)
            hdr = (f.get('dynamic_range') or 'SDR').upper() != 'SDR'
            k = (fam, w, h, round(fps), hdr)
            if k not in cache:
                cache[k] = _media_container_for(fam, w, h, fps, hdr)
            c = cache[k]
            if not c:
                continue
            f[_CONTAINER] = c
        keep.append(f)
    return {**info, 'formats': keep}


def _phone_options(info):
    """iOS 版的清晰度列表：MP4 容器配 AAC 音轨，过滤掉需要 ffmpeg 转换的选项（GIF 由 Swift GifMaker 制作，M4A 由 AVAssetExportSession 提取）。"""
    core = _core
    if core.is_novel(info):
        return info, core.build_options(info)
    info = _phone_formats(info)
    formats = info.get('formats') or []
    main = [f for f in formats if f.get(_CONTAINER) != 'webm']
    aac_only = _is_aac if any(_is_aac(f) and f.get('vcodec') == 'none' for f in formats) else None
    options = core.build_options({**info, 'formats': main}, _codec_pref, merge_audio=aac_only, hdr=_show_hdr)
    if options and options[0].format == 'gallery+live':
        imgs = info['vd_gallery']
        n = sum(1 for i in imgs if i.get('live'))
        if n:
            label = f'全部 {len(imgs)} 张图片 · 其中 {n} 张存成实况照片（相册里长按会动）' if len(imgs) > 1 else '存成实况照片（相册里长按会动）'
            options.insert(1, core.QualityOption(label=label, tag=core.GALLERY_TAG, format='gallery+motion', kind='gallery',
                                                 streams=[('gallery', 0)]))
    # 无损音轨：手机上没有 ffmpeg 转存 .flac，原样保存（MP4 容器里的 FLAC，存成 .m4a，系统能放）
    for o in options:
        if o.convert == 'flac':
            o.convert = ''
            o.label = o.label.replace(' · FLAC · ', ' · M4A · ')
    return info, [o for o in options if _usable(info, o)]


_GALLERY_SAVE = {'gallery+live': '图片 + 视频', 'gallery+motion': '实况照片', 'gallery': '只要图片'}


def _usable(info, opt):
    """iOS 端能处理的选项：不需要 ffmpeg 转换（转 GIF 由 Swift GifMaker 做，提取音轨由 AVAssetExportSession 做），且两条流都能被系统合并。"""
    if opt.convert:
        return opt.convert in ('gif', 'm4a')
    if len(opt.streams) == 1:
        return True
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    v = fmts.get(opt.streams[0][0]) or {}
    a = fmts.get(opt.streams[1][0]) or {}
    if _core.codec_family(v.get('vcodec')) not in _MUX_VIDEO:
        return False
    return _is_aac(a)


def _merged_ext(info, opt):
    return 'mp4'


def _col_summary(col):
    if not col:
        return None
    entries = col.get('entries')
    from app import collection
    return {'kind': col['kind'], 'title': col.get('title') or '', 'current': col.get('current', -1),
            'count': len(entries) if entries is not None else -1,
            'pos': collection.position(col)}


def needs_queue(url):
    return json.dumps({'queued': bool(_core.needs_queue(url))})


def _print(_level, text):
    print(text)


def parse(url, probe=True, token=0):
    """解析链接，返回 JSON 字符串。token != 0 时通过 _ios_native.parse_note 汇报慢速提醒并检查卡片是否仍在。"""
    from app import explain
    core = _core
    bili = _bili_list_result(url)
    if bili is not None:
        return json.dumps(bili, ensure_ascii=False)
    s = _settings()
    logger = core._Logger()
    opts = core.base_options(s, logger)
    opts['extract_flat'] = 'in_playlist'
    opts['writesubtitles'] = True
    again = None
    if int(token or 0) and _ios_native is not None:
        t = int(token)
        again = lambda text: bool(_ios_native.parse_note(t, str(text)))
    plain_fn = _plain_error or core.friendly_error
    try:
        try:
            raw_info = core.extract(opts, url, log=_print, again=again)
        except Exception as e:  # noqa: BLE001
            if not core.worth_retry(*plain_fn(e, url)):
                raise
            print(f'解析时网络出错，再试一次：{str(e)[:160]}')
            if again and not again('网络不稳，正在重试'):
                return json.dumps({'error': '已停止'}, ensure_ascii=False)
            time.sleep(1.5)
            raw_info = core.extract(opts, url, log=_print, again=again)
    except Exception as e:  # noqa: BLE001
        msg, raw = plain_fn(e, url)
        why, raw_info = explain.explain(url, core.parse_message(msg, raw), raw, s, _login_saved, _print), None
        if why.act == explain.SNIFF:
            from app import page_sniff
            try:
                raw_info, drm, title = _sniff_page(url, opts, again) if url.startswith(('http://', 'https://')) else (None, False, '')
            except page_sniff.AudioOnly:
                why = explain.Why(page_sniff.AUDIO_NOTE)
            except InterruptedError:
                return json.dumps({'error': '已停止'}, ensure_ascii=False)
            else:
                if raw_info is None:
                    why = (explain.nothing_found(url, s, _login_saved, _print, drm=drm, title=title) if msg.startswith('暂不支持') or title else
                           explain.explain(url, core.parse_message(msg, raw), raw, s, _login_saved, _print, looked=True))
        if raw_info is None:
            return json.dumps(_failed(why, raw, logger), ensure_ascii=False)
    if raw_info.get('_type') == 'playlist':
        res = _playlist_result(raw_info, url, s, logger)
    else:
        res = _video_result(core.yt().YoutubeDL.sanitize_info(raw_info, True), url, s, logger, probe)
    if 'error' in res and 'act' not in res:
        res = _failed(explain.explain(url, res['error'], '', s, _login_saved, _print), '', logger)
    return json.dumps(res, ensure_ascii=False)


def _failed(why, raw, logger):
    from app import explain
    core = _core
    return {'error': why.head, 'body': why.body, 'act': why.act, 'site': why.site, 'dead': why.dead, 'help': why.help,
            'raw': raw[:500], 'outdated': explain.outdated(why, raw),
            'log': '\n'.join(w[:300] for w in logger.warnings),
            'latest_error': core.OUTDATED_LATEST_TEXT if why.head == core.OUTDATED_TEXT else ''}


def _bili_error(e):
    return str(e).replace('左下角头像菜单里', '在「设置」页顶部')


def _bili_list_result(url):
    if 'bilibili.com' not in url and 'b23.tv' not in url and 'bili2233.cn' not in url:
        return None
    from app import bili_lists
    proxy = _settings().proxy
    m = bili_lists.match(url)
    if m is None and bili_lists.is_short(url):
        try:
            m = bili_lists.match(bili_lists.resolve_short(url, proxy))
        except Exception:  # noqa: BLE001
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
    from app import collection
    info = ' · '.join(x for x in (collection.kind_label(col), collection.summary(col)) if x)
    try:
        _history.add_parse('video', col.get('pkey') or f'list:{url}', col.get('title') or url, col.get('platform') or '',
                           col.get('uploader') or '', url, info, len(col.get('entries') or []))
    except Exception:  # noqa: BLE001
        pass


def _list_sheet(col):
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
    from app import bili_lists
    try:
        col = bili_lists.my_collection(_settings().proxy)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': _bili_error(e)}, ensure_ascii=False)
    return json.dumps({'playlist': _list_sheet(col)}, ensure_ascii=False)


def _is_full_video(e):
    return bool(e.get('formats') or (e.get('url') and e.get('_type', 'video') == 'video'))


def _playlist_result(raw_info, url, s, logger):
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
    col = collection.from_playlist({'title': raw_info.get('title'), 'entries': refs}) if refs else None
    if col:
        col['platform'] = _core.platform_name(raw_info)
        _list_record(col, url)
        if col.get('posts'):
            return {'playlist': _list_sheet(col)}
        col['label'], col['summary'] = collection.kind_label(col), collection.summary(col)
    out = {}
    if videos:
        out['videos'] = videos
    if col:
        out['playlist'] = col
    return out or first_error or {'error': '播放列表是空的'}


def _video_result(info, url, s, logger, probe=True):
    core = _core
    if info.get('is_live'):
        return {'error': '正在直播的在手机上录不了：等直播结束、有了回放再下载，或者用电脑版录（边播边录，存成 MP4）'}
    info, options = _phone_options(info)
    if not _show_hdr and not any(o.kind == 'video' for o in options) and core.hdr_only(info):
        return {'error': '这个视频只有 HDR / 杜比视界版本：在「下载选项」里打开「列出 HDR / 杜比视界版本」后可以下载'}
    if not options:
        return {'error': '这个视频的格式 iOS 版暂时处理不了'}
    key = f'{info.get("extractor_key")}:{info.get("id")}'
    col = None
    if probe:
        from app import collection
        col = collection.probe(info, url, lambda u: core.Parser._flat(u, s))
    with _lock:
        _infos[key] = (info, options)
        if col:
            _cols[key] = col
    human, autos = ([], []) if core.is_novel(info) else core.pick_subtitles(info, 'zh_orig')
    subs = [core.sub_name(x) for x in human] + [core.sub_name(x, True) for x in autos]
    hist = []
    try:
        hist = [{'id': h['id'], 'quality': h['quality'], 'uri': h['filepath'], 'ts': h['ts']} for h in _history.lookup(info)]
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
    except Exception:  # noqa: BLE001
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
        'notice': core.preview_note(info),
        'subs': subs,
        'danmaku': core.has_danmaku(info),
        'comment_count': info.get('comment_count') or 0,
        'history': hist,
        'collection': _col_summary(col),
        'gallery': core.gallery_summary(info) if core.is_gallery(info) else '',
        'novel': core.novel_summary(info) if core.is_novel(info) else '',
        'images': [[it['i'], it['thumb'], it['live'], it['url']] for it in core.gallery_items(info)]
        if core.is_gallery(info) else [],
        'options': [{'label': o.label, 'tag': o.tag, 'kind': o.kind, 'size': o.size, 'res': o.res,
                     'preview': bool(getattr(o, 'preview', False)),
                     'streams': len(o.streams), 'save': _GALLERY_SAVE.get(o.format, '')} for o in options],
    }


def _sniff_page(url, opts, again=None):
    from app import page_sniff
    title, locked, audio = '', False, False

    def stopped():
        return again is not None and not again('正在从网页里找视频…')

    for look in (lambda: (*page_sniff.sniff_static(url, log=_print, stopped=stopped), False),
                 lambda: page_sniff.from_browser(_page_watch(url), url, _print, stopped=stopped) if _page_watch else ('', [], False)):
        if stopped():
            raise InterruptedError
        try:
            name, found, drm = look()
        except Exception as e:  # noqa: BLE001
            print(f'网页嗅探：{str(e)[:200]}')
            continue
        if stopped():
            raise InterruptedError
        info = _first_video(found, name or title, opts)
        if info is not None:
            return info, False, name
        title = name or title
        locked = locked or drm or any(r.protected for r in found)
        audio = audio or page_sniff.audio_only(found)
    if audio and not locked:
        raise page_sniff.AudioOnly(page_sniff.AUDIO_NOTE)
    return None, locked, title


def _first_video(found, title, opts):
    from app import page_sniff, sniffer
    cands = [r for r in page_sniff.ordered(found) if not r.protected and not r.small]
    cands.sort(key=lambda r: r.codec == 'H.265')
    core = _core
    first = source = None
    for res in cands[:3]:
        if first and (res.kind != 'file' or not res.heights or sniffer.media_group(res.url) != source):
            continue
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
        formats = info.get('formats') or []
        if formats and all(f.get('vcodec') == 'none' for f in formats):
            res.mime = 'audio/unknown'
            continue
        if res.kind != 'file' or not res.heights or len(formats) != 1 or formats[0].get('fragments'):
            if not first:
                return info
            continue
        height = res.heights[0]
        if not first:
            first, source = info, sniffer.media_group(res.url)
        elif not any(f.get('height') == height for f in first['formats']):
            first['formats'].append(dict(formats[0], format_id=f'sniff-{height}'))
    return first


def collection_entries(key):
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
                       'entries': col['entries']}, ensure_ascii=False)


class _TokenDownloadCallback:
    def __init__(self, token):
        self._token = int(token)
        self.top = 0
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
        if _ios_native is None:
            return
        try:
            _ios_native.dl_progress(self._token, *self._now, self._int(speed), str(stage or ''))
        except Exception:  # noqa: BLE001
            pass

    def say(self, text):
        self.on_progress(*self._now, 0, text)

    def restart(self, text):
        self.top = 0
        self.on_progress(0, 0, 0, text)

    def on_retry(self, text):
        if _ios_native is None:
            return
        try:
            _ios_native.dl_retry(self._token, str(text or ''))
        except Exception:  # noqa: BLE001
            pass

    def is_cancelled(self):
        if _ios_native is None:
            return False
        try:
            return bool(_ios_native.dl_is_cancelled(self._token))
        except Exception:  # noqa: BLE001
            return False


class _TokenProgressCallback:
    def __init__(self, token):
        self._token = int(token)

    def on_progress(self, p):
        if _ios_native is not None:
            try:
                _ios_native.core_progress(self._token, float(p))
            except Exception:  # noqa: BLE001
                pass


class _TokenCommentCallback:
    def __init__(self, token):
        self._token = int(token)

    def on_progress(self, json_str):
        if _ios_native is not None:
            try:
                _ios_native.comment_progress(self._token, str(json_str))
            except Exception:  # noqa: BLE001
                pass

    def is_cancelled(self):
        if _ios_native is None:
            return False
        try:
            return bool(_ios_native.comment_is_cancelled(self._token))
        except Exception:  # noqa: BLE001
            return False


_halfway = {}


def download(key, index, out_dir, token, want_subs=True, pick=''):
    core = _core
    callback = _TokenDownloadCallback(token)
    with _lock:
        pair = _infos.get(key)
    if not pair:
        return json.dumps({'error': '请重新解析这个视频'}, ensure_ascii=False)
    info, options = pair
    opt = options[index]
    os.makedirs(out_dir, exist_ok=True)
    if opt.kind == 'gallery':
        chosen = tuple(int(x) for x in str(pick or '').split(',') if x.strip().isdigit()) or None
        try:
            files, motion_pairs = _download_gallery(info, opt, out_dir, callback, chosen)
        except _Cancelled:
            return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            return json.dumps({'error': core.friendly_error(e)[0]}, ensure_ascii=False)
        return json.dumps({'files': files, 'gallery': True, 'gallery_motion': opt.format == 'gallery+motion',
                           'motion_pairs': motion_pairs, 'subs': [],
                           'title': info.get('title') or info.get('id'),
                           'tag': opt.tag, 'index': index, 'fallback': '', 'nodes': [],
                           'ext': os.path.splitext(files[0])[1].lstrip('.') or 'jpg',
                           'count': len(info.get('vd_gallery') or []),
                           'images': len(chosen) if chosen else len(info.get('vd_gallery') or [])},
                          ensure_ascii=False)
    from app import fastdl
    cands = [opt] if info.get('extractor_key') == 'DouyinShare' else [opt] + _fallback_options(options, opt)
    left = _halfway.pop(out_dir, None)
    i, frag = left if left and _half_done(out_dir) else (0, core.fragfix.FragState())
    first_error = None
    reparsed = 0
    got = -1
    idle = tries = stuck = 0
    since = time.monotonic()
    speeds = {}
    while i < len(cands):
        cand = cands[i]
        frag.next_round()
        try:
            if callback.is_cancelled():
                raise _Cancelled()
            files, nodes = _download_option(info, cand, out_dir, callback, frag, plain=stuck > 1, known=speeds)
        except _Cancelled:
            _halfway[out_dir] = i, frag
            return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
        except fastdl.ChangedPart:
            return json.dumps({'error': '原来的进度无法核实，请确认后重新下载。', 'restart': True}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            now = time.monotonic()
            if not isinstance(e, fastdl.Starved):
                speeds = {}
            if callback.top > got:
                idle = 0 if callback.top else idle
                got, tries, stuck, since = callback.top, 0, 0, now
            why = None
            if (isinstance(e, fastdl.ChangedStream) or _EXPIRED_RE.search(str(e))) and not idle and reparsed < 20:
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
                        info = _infos.get(key, (info,))[0]
                    if new is not None:
                        continue
            if frag.can_skip():
                continue
            half = _half_done(out_dir)
            lost = why is not None and _try_later(why, half)
            if lost or frag.offline or not frag.dead and _try_later(e, half):
                e = why if lost else e
                stuck = stuck + 1 if not (lost and half) and _answers(info, cands[min(i + 1, len(cands) - 1)], callback, not lost) else 0
                if stuck < (5 if half else 3):
                    if now - since > _NET_WAIT:
                        _halfway[out_dir] = i, frag
                        first_error = e
                        break
                    callback.say(f'{core.retry_reason(str(e))}，等一会儿接着下' if 'HTTP Error' in str(e) else '网络没有反应，正在重新连接')
                    end = time.monotonic() + core._retry_sleep(tries)
                    while time.monotonic() < end and not callback.is_cancelled():
                        time.sleep(0.2)
                    tries += 1
                    continue
            elif why is not None and half:
                _halfway[out_dir] = i, frag
                first_error = why
                break
            if half and i + 1 < len(cands) and not _answers(info, cands[i + 1], callback, False):
                _halfway[out_dir] = i, frag
                first_error = first_error or why or e
                break
            idle = 1 if why is not None else idle
            first_error = first_error or why or e
            if len(cands) == 1:
                _halfway[out_dir] = i, frag
            i += 1
            if i < len(cands):
                _clear_dir(out_dir)
                callback.restart(f'换成 {cands[i].tag} 重试')
                frag, got, tries, stuck, speeds = core.fragfix.FragState(), -1, 0, 0, {}
            continue
        if info.get('extractor_key') == 'Twitter':
            from app import extractors
            for f in files:
                if f.lower().endswith('.mp4'):
                    extractors.fix_mp4_ctts(f)
        subs = _download_subs(info, cand, out_dir, callback, sum(os.path.getsize(f) for f in files)) if want_subs and cand.kind == 'video' else []
        tag_note = _tag_song(files[0], info) if len(files) == 1 and cand.kind == 'audio' else ''
        note = '；'.join(x for x in (frag.note(info.get('duration')), tag_note) if x)
        ext = os.path.splitext(files[0].removesuffix('.part'))[1].lstrip('.') if len(files) == 1 else _merged_ext(info, cand)
        return json.dumps({'files': files, 'subs': subs, 'title': info.get('title') or info.get('id'),
                           'tag': cand.tag, 'index': options.index(cand),
                           'fallback': opt.tag if cand is not opt else '', 'note': note,
                           'ext': ext or 'mp4', 'nodes': nodes, 'extractAudio': cand.convert == 'm4a',
                           **({'gif': cand.limit} if cand.convert == 'gif' else {})}, ensure_ascii=False)
    return json.dumps({'error': core.friendly_error(first_error, info.get('webpage_url'))[0]}, ensure_ascii=False)


def _tag_song(path, info):
    """歌名、歌词写进歌曲文件（app/song_tags.py）。写失败时仅提示，不影响已下载文件。"""
    from app import song_tags
    if not (tags := song_tags.of(info)):
        return ''
    try:
        song_tags.write(path, tags)
    except Exception:  # noqa: BLE001
        return song_tags.FAILED
    return ''


class _Cancelled(Exception):
    pass


_NET_WAIT = 180


def _try_later(e, half=True):
    from app import fastdl
    from yt_dlp.networking.exceptions import CertificateVerifyError, HTTPError, TransportError
    for _ in range(12):
        if e is None or isinstance(e, fastdl.RangeUnsupported):
            return False
        code = e.status if isinstance(e, HTTPError) else int((re.search(r'HTTP Error (\d{3})', str(e)) or (0, 0))[1])
        if code:
            return code >= 500 or code == 429
        if isinstance(e, CertificateVerifyError):
            return half
        if isinstance(e, (TransportError, fastdl.DownloadFailed, ConnectionError, TimeoutError)) or 'Giving up after' in str(e):
            return True
        inner = getattr(e, 'exc_info', None)
        e = e.__cause__ or (inner[1] if isinstance(inner, tuple) and len(inner) > 1 else None) or e.__context__
    return False


def _answers(info, opt, callback, refused=True):
    from app import fastdl
    from yt_dlp.networking.exceptions import HTTPError
    core = _core
    f = next((f for f in info.get('formats') or [] if opt.streams and f.get('format_id') == opt.streams[0][0]), {})
    url = f.get('url') or f.get('manifest_url')
    if not url:
        return False
    try:
        with core.new_ydl(dict(core.base_options(_settings(), core._Logger()), socket_timeout=10)) as ydl:
            r = fastdl.connect(core.ydl_opener(ydl), url, _headers(info, f), callback.is_cancelled)
            try:
                return not fastdl.got_page(r, _is_direct(f))
            finally:
                r.close()
    except HTTPError as e:
        return refused and e.status < 500 and e.status != 429
    except Exception:  # noqa: BLE001
        return False


def _half_done(out_dir):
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
    from app import fastdl
    names = os.listdir(out_dir) if os.path.isdir(out_dir) else []
    size = 0
    for n in names:
        p = os.path.join(out_dir, n)
        if any(f'.{x}.' in n for x in {str(fid), _safe_fid(fid)}) and not n.endswith(('.vdstate', '.tmp', '.ytdl')):
            size += fastdl.saved_progress(p, p + '.vdstate')[0] if n + '.vdstate' in names else os.path.getsize(p)
    return size


_EXPIRED_RE = re.compile(r'HTTP Error 4(?:03|04|10)|(?<!certificate has )expired|收到的是一个网页|分片和上次的对不上', re.I)


def _refresh_info(key, opt, callback, strict=False):
    core = _core
    from app import fastdl
    with _lock:
        old, options = _infos.get(key, (None, None))
    url = old and (old.get('webpage_url') or old.get('original_url'))
    if not url:
        return None
    try:
        o = core.base_options(_settings(), core._Logger())
        o['writesubtitles'] = True
        o['vd_want'] = [fid for fid, _ in opt.streams]
        new = core.yt().YoutubeDL.sanitize_info(fastdl.cancellable(
            lambda: core.extract(o, url, again=lambda _text: not callback.is_cancelled()), callback.is_cancelled), True)
        if new.get('_type') == 'playlist' or not new.get('formats'):
            return None
        new, _ = _phone_options(new)
        core.same_song(old, new)
        new.update({k: old[k] for k in core._IDENTITY_KEYS if k in old})
    except fastdl.Cancelled:
        if strict:
            raise _Cancelled() from None
        return None
    except Exception:  # noqa: BLE001
        if strict:
            raise
        return None
    have = {f.get('format_id') for f in new['formats']}
    new['formats'] += [f for f in old.get('formats') or [] if f.get('format_id') not in have]
    with _lock:
        _infos[key] = (new, options)
    return new if all(fid in have for fid, _ in opt.streams) else None


def _download_gallery(info, opt, out_dir, callback, pick=None):
    from concurrent.futures import ThreadPoolExecutor

    from yt_dlp.utils import sanitize_filename
    core = _core
    jobs = core.gallery_files(info, opt.format in ('gallery+live', 'gallery+motion'), pick=pick)
    if not jobs:
        raise RuntimeError('这个图文里没有找到图片')
    title = info.get('title') or info.get('id') or 'image'
    short = sanitize_filename(title)[:40].strip(' .') or 'image'
    width = max(2, len(str(len(info.get('vd_gallery') or []) or len(jobs))))
    paths = [os.path.join(out_dir, f'{short}.{ext}' if len(jobs) == 1 else f'{short}_{i:0{width}d}.{ext}')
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
        total = got['bytes'] * n // got['done'] if got['done'] else 0
        callback.on_progress(got['bytes'], total, got['bytes'] / max(now - t0, 0.5), f'{got["done"]}/{n} 个文件')

    def on_bytes(k):
        with lock:
            got['bytes'] += k
        report()

    with core.new_ydl(dict(core.base_options(_settings(), core._Logger()), vd_cancel_http=callback.is_cancelled)) as ydl:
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
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
    if callback.is_cancelled():
        raise _Cancelled()
    if errors:
        raise errors[0]
    motion_pairs = []
    if opt.format == 'gallery+motion':
        photos = {}
        for job, path in zip(jobs, results):
            if not path:
                continue
            if not job[4]:
                photos[job[0]] = path
            elif job[0] in photos:
                motion_pairs.append([photos[job[0]], path])
    return [p for p in results if p], motion_pairs


def _fallback_options(options, opt, limit=2):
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


def _download_option(info, opt, out_dir, callback, frag=None, plain=True, known=None):
    core = _core
    from app import fastdl
    s = _settings()
    files, nodes = [], []
    streams = opt.streams
    fmts = {f.get('format_id'): f for f in info.get('formats') or []}
    totals = {fid: est or (int(16000 * (info.get('duration') or 0)) if (fmts.get(fid) or {}).get('vcodec') == 'none' else 0)
              for fid, est in streams}
    done = {fid: _on_disk(fid, out_dir) for fid, _ in streams}
    last = [0.0]
    data_at = [0.0]
    known = {} if known is None else known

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
        f = fmts.get(fid) or {}
        if _is_direct(f):
            def on_prog(d_, t_, sp, fid=fid):
                done[fid] = d_
                if t_:
                    totals[fid] = t_
                callback.on_progress(sum(done.values()), sum(totals.values()), sp, stage_of(fid))
            try:
                path, node = _fast_download(info, f, fid, out_dir, callback, on_prog, known,
                                            lambda text: callback.on_progress(sum(done.values()), sum(totals.values()), 0, text))
                files.append(path)
                nodes.append(node)
                continue
            except fastdl.Cancelled:
                raise _Cancelled() from None
            except Exception as e:  # noqa: BLE001
                part = _fast_path(info, f, fid, out_dir) + '.part'
                if (_EXPIRED_RE.search(str(e)) and os.path.exists(part + '.vdstate')
                        or (_on_disk(fid, out_dir) or not plain) and _try_later(e, _half_done(out_dir))):
                    raise
                for p in (part, part + '.vdstate', part + '.vdstate.tmp'):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                done[fid] = 0
        if not any(done.values()):
            callback.on_progress(0, 0, 0, '正在连接')
        logger, said = core._Logger(), ['', 0.0]

        def say(text):
            said[1] = time.monotonic()
            callback.on_progress(sum(done.values()), sum(totals.values()), 0, text)

        def waiting():
            if said[0] and time.monotonic() - max(data_at[0] + 1, said[1]) > 1:
                say(said[0])

        def on_retry(text, n, total):
            if callback.is_cancelled():
                raise core.yt().DownloadCancelled
            said[:] = f'{core.retry_reason(text)}，正在重试（{n}/{total}）', 0.0
            waiting()
        logger.on_retry = on_retry
        o = core.base_options(s, logger)
        core.rest_until_stopped(o, callback.is_cancelled, waiting)
        o.update({'format': fid, 'outtmpl': {'default': os.path.join(out_dir, f'%(id)s.{fid}.%(ext)s')},
                  'progress_hooks': [hook], 'continuedl': True, 'concurrent_fragment_downloads': min(_connections, 16), 'vd_frag': frag,
                  'vd_cancel_http': callback.is_cancelled, 'vd_on_stall': lambda: say('网络没有反应，正在重新连接')})
        try:
            with core.new_ydl(o) as ydl:
                r = ydl.process_ie_result(dict(info), download=True)
        except core.yt().DownloadCancelled:
            raise _Cancelled() from None
        path = (r.get('requested_downloads') or [{}])[0].get('filepath') or r.get('filepath')
        if not path or not os.path.exists(path):
            raise RuntimeError('下载结束但没有找到文件')
        with open(path, 'rb') as fh:
            page = fastdl.is_reply(fh.read(1024))
        if page:
            os.remove(path)
            raise fastdl.DownloadFailed(fastdl.PAGE_TEXT)
        core.fragfix.strip_id3(path)
        files.append(path)
    return files, nodes


def _is_direct(f):
    return bool(f.get('url')) and (f.get('protocol') or 'https') in ('http', 'https') and not f.get('fragments')


def _headers(info, f=None):
    h = (f or {}).get('http_headers') or info.get('http_headers') or {}
    return {k: v for k, v in h.items() if k.lower() not in ('cookie', 'range')}


def _safe_fid(fid):
    return re.sub(r'[^\w.-]+', '_', str(fid))


def _fast_path(info, f, fid, out_dir):
    return os.path.join(out_dir, f'{info.get("id") or "video"}.{_safe_fid(fid)}.{f.get("ext") or "mp4"}')


def _fast_download(info, f, fid, out_dir, callback, on_prog, known, say):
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
        on_prog(had, total, 0)
    with core.new_ydl(core.base_options(_settings(), core._Logger())) as ydl:
        opener = core.ydl_opener(ydl)
        headers = dict(_headers(info, f), **{'Accept-Encoding': 'identity'})
        urls = f.get('url_candidates') or [f['url']]
        if len(urls) > 1 and not known:
            say('挑选最快的下载节点')
        urls = fastdl.rank_urls(urls, headers, opener, is_cancelled=callback.is_cancelled, known=known)
        if not known:
            say('正在连接')
        chunk = (f.get('downloader_options') or {}).get('http_chunk_size') or 0
        fastdl.FastDownloader(urls, headers, part, opener, on_progress=on_prog, is_cancelled=callback.is_cancelled,
                              connections=_connections, max_request=chunk, state_path=part + '.vdstate', adopt_partial=True,
                              on_stall=lambda: say('网络没有反应，正在重新连接'), media=True,
                              total_hint=f.get('filesize') or f.get('filesize_approx') or 0).run()
    os.replace(part, path)
    return path, urlparse(urls[0]).hostname or ''


# ---------------------------------------------------------------- 只下载其中一段（ClipEngine）

_clips = {}
_clip_no = itertools.count(1)
_clip_renew_lock = threading.Lock()


class _NoClip(Exception):
    pass


def _clip_failed(e, info):
    from app import fastdl
    whole = isinstance(e, (fastdl.RangeUnsupported, _NoClip)) or fastdl._http_code(e) is not None
    return json.dumps({'error': _core.friendly_error(e, info.get('webpage_url'))[0], 'whole': whole}, ensure_ascii=False)


def _clip_reader(key, opt, info, f, callback):
    from app import clip, fastdl
    core = _core

    class Pace(fastdl.Pace):
        def heard(self, now):
            if self._told:
                callback.on_retry('')
            super().heard(now)

    ydl = core.new_ydl(dict(core.base_options(_settings(), core._Logger()),
                            vd_cancel_http=lambda: r.closed or callback.is_cancelled(),
                            vd_pace=Pace(), vd_on_stall=lambda: callback.on_retry('网络没有反应，正在重新连接')))

    def urls(x):
        return (x.get('url_candidates') or [x['url']]) if x else []

    def renew():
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
    from app import clip
    from yt_dlp.networking import Request
    core = _core
    f = dict(f)
    if f.get('fragments'):
        cut = clip.trim_fragments(f['fragments'], start, end)
        if cut:
            f['fragments'] = cut[0]
    elif (f.get('protocol') or '').startswith('m3u8'):
        with core.new_ydl(dict(core.base_options(_settings(), core._Logger()), vd_cancel_http=callback.is_cancelled)) as ydl:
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
    exact = clip.mp4_start(files[0])
    return files[0], exact if exact is not None and abs(exact - cut[1]) < 3 else cut[1]


def clip_prepare(key, index, start, end, out_dir, token):
    core = _core
    from app import clip, fastdl
    callback = _TokenDownloadCallback(token)
    start, end = float(start), float(end)
    with _lock:
        pair = _infos.get(key)
    if not pair:
        return json.dumps({'error': '请重新解析这个视频', 'whole': False}, ensure_ascii=False)
    info, options = pair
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
            info = new
            continue
        f = fmts.get(opt.streams[0][0]) or {}
        ext = _merged_ext(info, opt) if len(opt.streams) == 2 else \
            f.get('ext') if f.get('ext') in ('webm', 'mp3') else 'm4a' if opt.kind == 'audio' else 'mp4'
        return json.dumps({'title': info.get('title') or info.get('id'), 'index': index, 'ext': ext,
                           'tag': f'{opt.tag}] [片段 {clip.label((start, end))}', 'note': frag.note(end - start),
                           'streams': streams, 'cover': bool(_cover_url(info))}, ensure_ascii=False)


def clip_read(n, start, end):
    data = _clips[int(n)].read(int(start), int(end))
    return json.dumps({'b64': base64.b64encode(data).decode('ascii')})


def clip_error(n):
    r = _clips.get(int(n))
    return _clip_failed(r.error, r.info) if r and r.error else '{}'


def clip_close(n):
    r = _clips.pop(int(n), None)
    if r:
        r.closed = True
    return json.dumps({'ok': True})


# ---------------------------------------------------------------- 封面

def cover(key, out_dir):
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
    if float(end) > float(start):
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


# ---------------------------------------------------------------- 下载历史 & 分区

def history_add(key, index, uri, size, suffix=''):
    with _lock:
        info, options = _infos.get(key, (None, None))
    if not info:
        return json.dumps({'ok': False})
    v_title = info.get('title') or info.get('id')
    from app import details
    from app.history import video_key
    count = len(info.get('vd_gallery') or []) if options[index].kind == 'gallery' else 0
    _history.add_record(video_key(info), v_title, _core.platform_name(info), info.get('uploader') or '',
                        info.get('webpage_url') or '', options[index].tag + suffix, uri, int(size or 0), count=count,
                        meta=details.collect(info, options[index]))
    return json.dumps({'ok': True})


def gallery_name(key, name):
    """图文存进手机时用什么名字，标题一样的几篇不混在一起（见 History.own_name）"""
    from app.history import video_key
    with _lock:
        info, _ = _infos.get(key, (None, None))
    if not info:
        return json.dumps({'name': name}, ensure_ascii=False)
    return json.dumps({'name': _history.own_name(video_key(info), name, info.get('title') or info.get('id'))}, ensure_ascii=False)


def history_details(row_id, media_json='{}', where=''):
    from app import details
    rec = _history.record(int(row_id))
    if not rec:
        return '[]'
    return json.dumps(details.rows({**rec, 'filepath': ''}, _history.details([int(row_id)]).get(int(row_id)),
                                   json.loads(media_json or '{}'), where), ensure_ascii=False)


def parsed_details(key, url):
    from app import details
    with _lock:
        info, _ = _infos.get(key, (None, None))
    if not info:
        return '{}'
    rec, meta = details.parsed(info, _core.platform_name(info), url)
    return json.dumps({'rows': details.rows(rec, meta), 'texts': details.texts(rec['title'], (meta or {}).get('desc'))},
                      ensure_ascii=False)


def history_list(search='', section=-1):
    sec = None if int(section) < 0 else int(section)
    return json.dumps(_history.recent(search, section=sec, kind='video'), ensure_ascii=False)


def history_targets(mode, kind, section, search=''):
    sec = None if int(section) < 0 else int(section)
    return json.dumps(_history.targets(mode, kind, sec, search), ensure_ascii=False)


def history_delete_selected(mode, kind, section, search, ids_json):
    sec = None if int(section) < 0 else int(section)
    ids = json.loads(ids_json)
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        raise ValueError('记录编号无效')
    return json.dumps({'deleted': _history.delete_selected(mode, kind, sec, search, ids)}, ensure_ascii=False)


def history_sections():
    return json.dumps(_history.sections(), ensure_ascii=False)


def section_create(name, icon, kind='video'):
    return json.dumps({'id': int(_history.create_section(name, icon, kind or 'video'))})


def parse_add(kind, pkey, title, platform, uploader, url, info, count=0, size=0):
    return json.dumps({'id': int(_history.add_parse(kind, pkey, title, platform, uploader, url, info, int(count), int(size)))})


def parse_list(search='', kind='', section=-1, limit=500):
    sec = None if int(section) < 0 else int(section)
    return json.dumps(_history.parses(search, limit=int(limit), kind=kind or None, section=sec), ensure_ascii=False)


def parse_counts():
    h = _history
    return json.dumps({'all': h.parse_count(), 'video': h.parse_count(kind='video'), 'pan': h.parse_count(kind='pan'),
                       'downloads': h.count(kind='video')})


def parse_rename(row_id, title):
    _history.rename_parse(int(row_id), title)
    return json.dumps({'ok': True})


def parse_move(row_id, section_id):
    sid = int(section_id)
    _history.move_parses([int(row_id)], None if sid < 0 else sid)
    return json.dumps({'ok': True})


def parse_delete(row_id):
    _history.delete_parse(int(row_id))
    return json.dumps({'ok': True})


def parse_clear(kind=''):
    _history.clear_parses(kind or None)
    return json.dumps({'ok': True})


def section_update(section_id, name, icon):
    _history.update_section(int(section_id), name or None, icon or None)
    return json.dumps({'ok': True})


def section_hidden(section_id, hidden):
    _history.set_section_hidden(int(section_id), bool(hidden))
    return json.dumps({'ok': True})


def section_delete(section_id):
    return json.dumps({'ok': bool(_history.delete_section(int(section_id)))})


def history_move(row_id, section_id):
    sid = int(section_id)
    _history.move([int(row_id)], None if sid < 0 else sid)
    return json.dumps({'ok': True})


def history_rename(row_id, title):
    _history.rename(int(row_id), title)
    return json.dumps({'ok': True})


def history_delete(row_id):
    _history.delete(int(row_id))
    return json.dumps({'ok': True})


def history_clear():
    _history.clear()
    return json.dumps({'ok': True})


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


_MAGNET_RE = re.compile(r'magnet:\?[^\s"\'<>，。；！？、（）【】《》「」]+', re.I)


def extract_urls(text):
    return json.dumps(_core.extract_urls(_MAGNET_RE.sub(' ', text or '')))


def unwrap_links(text):
    return json.dumps({'text': _core.unwrap_links(text)}, ensure_ascii=False)


def no_link_reason(text):
    return json.dumps({'reason': _core.no_link_reason(text)}, ensure_ascii=False)


# ---------------------------------------------------------------- B站登录

def save_bilibili_cookies(cookie_header):
    from app import bilibili
    pairs = [p.split('=', 1) for p in cookie_header.split(';') if '=' in p]
    if not any(k.strip() == 'SESSDATA' for k, _ in pairs):
        return json.dumps({'logged_in': False, 'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400
    bilibili.save_cookies([bilibili._make_cookie(k.strip(), v.strip(), expires) for k, v in pairs])
    bilibili._save_meta({'login_type': 'webview', 'login_time': time.time()})
    return bili_status()


def bili_status():
    from app import bilibili
    if not bilibili.is_logged_in():
        return json.dumps({'logged_in': False}, ensure_ascii=False)
    try:
        info = bilibili.account_info()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'logged_in': True, 'offline': True, 'error': str(e)[:100]}, ensure_ascii=False)
    if not info:
        return json.dumps({'logged_in': False, 'expired': True}, ensure_ascii=False)
    return json.dumps({'logged_in': True, **info}, ensure_ascii=False)


def bili_logout():
    from app import bilibili
    bilibili.logout()
    return bili_status()


_qr_login = None


def qr_start(png_path):
    global _qr_login
    import segno
    from app import bilibili
    _qr_login = bilibili.TvQrLogin()
    try:
        url = _qr_login.generate()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': f'获取二维码失败：{e}'}, ensure_ascii=False)
    segno.make(url, error='m').save(png_path, scale=12, border=4, dark='#1e1b4b')
    return json.dumps({'ok': True}, ensure_ascii=False)


def qr_poll():
    if _qr_login is None:
        return json.dumps({'status': 'error', 'msg': '还没有生成二维码'}, ensure_ascii=False)
    try:
        status, msg = _qr_login.poll()
    except Exception as e:  # noqa: BLE001
        return json.dumps({'status': 'error', 'msg': str(e)[:100]}, ensure_ascii=False)
    res = {'status': status, 'msg': msg}
    if status == 'success':
        res.update(json.loads(bili_status()))
    return json.dumps(res, ensure_ascii=False)


# ---------------------------------------------------------------- 网站登录信息（cookies）

_YT_LOGIN_NAMES = {'SID', 'SAPISID', 'LOGIN_INFO', '__Secure-1PSID', '__Secure-3PSID', '__Secure-1PAPISID',
                   '__Secure-3PAPISID'}
_AUX_DOMAINS = {'google.com', 'gstatic.com', 'googleusercontent.com'}
_SITE_NAMES = {'youtube.com': 'YouTube', 'tiktok.com': 'TikTok', 'x.com': 'X', 'twitter.com': 'X',
               'instagram.com': 'Instagram', 'facebook.com': 'Facebook', 'vimeo.com': 'Vimeo',
               'bilibili.com': 'B站', 'douyin.com': '抖音', 'kuaishou.com': '快手', 'twitch.tv': 'Twitch',
               'reddit.com': 'Reddit', 'nicovideo.jp': 'niconico', 'weibo.com': '微博', 'xiaohongshu.com': '小红书',
               'pixiv.net': 'Pixiv', 'tencent.com': '腾讯元宝'}


def _site_of(domain):
    parts = domain.lstrip('.').lower().split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else domain.lstrip('.').lower()


def _site_label(site):
    return _SITE_NAMES.get(site, site)


def _cookie_files():
    _core._encrypt_plain_cookies()
    return _core.cookie_file_names()


def _cookie_path(name):
    return os.path.join(_core.COOKIE_DIR, name + '.bin')


def _yt_cookie_count():
    names = _cookie_files()
    return 1 if 'youtube.com' in names or 'youtube' in names else 0


def _login_saved(key):
    return _core.login_saved(key) or key == 'youtube.com' and bool(_yt_cookie_count())


def logins_check(force=False):
    from app import login_check
    key_of = {n: login_check.key_of(f'https://{"youtube.com" if n == "youtube" else n}/') for n in _cookie_files()}
    if not key_of:
        return '{}'
    res = {r.key: r for r in login_check.check_all(list(dict.fromkeys(key_of.values())), _settings(), _login_saved, bool(force), _print)}
    return json.dumps({n: {'state': res[k].state, 'text': res[k].text} for n, k in key_of.items() if k in res}, ensure_ascii=False)


def login_test(site):
    from app import login_check
    r = login_check.check(login_check.key_of(f'https://{site}/'), _settings(), True, True, _print)
    return json.dumps({'state': r.state, 'text': r.text, 'offline': r.offline}, ensure_ascii=False)


def cookies_import(path):
    import collections
    from app import secure_store
    try:
        with open(path, 'rb') as fp:
            cookies = secure_store.parse_cookies(fp.read().decode('utf-8-sig', 'replace'))
    except Exception:  # noqa: BLE001
        return json.dumps({'error': '这不是有效的 cookies 文件：请用浏览器扩展「Get cookies.txt LOCALLY」导出'},
                          ensure_ascii=False)
    if not cookies:
        return json.dumps({'error': '文件里没有 cookies：请在要下载的网站页面上点扩展导出'}, ensure_ascii=False)
    by_site = collections.defaultdict(list)
    for c in cookies:
        by_site[_site_of(c.domain)].append(c)
    aux = [c for site in list(by_site) if site in _AUX_DOMAINS for c in by_site.pop(site)]
    if aux:
        by_site['youtube.com'].extend(aux)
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
        secure_store.save_cookies(_cookie_path(site), items)
    if 'youtube.com' in by_site:
        secure_store.remove(_cookie_path('youtube'))
        secure_store.forget(_cookie_path('youtube'))
    res = json.loads(cookies_status())
    res['imported'] = [_site_label(s) for s in sorted(by_site, key=lambda x: -len(by_site[x]))]
    return json.dumps(res, ensure_ascii=False)


def site_cookies_save(site, cookies_json):
    import http.cookiejar
    from app import secure_store
    try:
        by_domain = json.loads(cookies_json)
    except ValueError:
        return json.dumps({'error': '登录信息格式不对'}, ensure_ascii=False)
    expires = int(time.time()) + 180 * 86400
    cookies = []
    for domain, pairs in by_domain.items():
        d = '.' + domain.lstrip('.')
        for name, value in (pairs or {}).items():
            cookies.append(http.cookiejar.Cookie(0, name, value, None, False, d, True, True, '/', True, True, expires,
                                                 False, None, None, {}))
    if not cookies:
        return json.dumps({'error': '没有拿到登录信息，请确认已经登录成功'}, ensure_ascii=False)
    site = re.sub(r'[^\w.-]+', '_', site)[:80] or 'site'
    secure_store.save_cookies(_cookie_path(site), cookies)
    return cookies_status()


def _login_expires(site, jar):
    from app import login_check
    key = login_check.key_of(f'https://{site}/')
    names = _YT_LOGIN_NAMES if key == 'youtube.com' else login_check.SITES[key][2] if key in login_check.SITES else None
    pick = min if key == 'youtube.com' else max
    end = pick((c.expires for c in jar if (c.expires or 0) > 0 and (names is None or c.name in names)), default=0)
    return end + 30 * 86400 if end and names is None else end


def cookies_status():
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
    from app import secure_store
    for name in _cookie_files():
        if site and name != site:
            continue
        secure_store.remove(_cookie_path(name))
        secure_store.forget(_cookie_path(name))
    return cookies_status()


# ---------------------------------------------------------------- YouTube JS 验证（iOS JavaScriptCore）

_JSC_REGISTERED = False

# yt-dlp-ejs 0.9.0 使用 structuredClone：iOS JavaScriptCore 内置环境无 DOM/Node globals，在此补全。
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
    return _V8_HEAD + stdin + '\n;__vd_out;'


def _register_jsc_provider():
    global _JSC_REGISTERED
    if _JSC_REGISTERED:
        return
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
    from yt_dlp.extractor.youtube.jsc.provider import (
        JsChallengeProviderError,
        register_preference,
        register_provider,
    )

    class _RuntimeInfo:
        name, path, version, version_tuple, supported = 'ios-jsc', '', '1', (1,), True

    @register_provider
    class IOSJSCJCP(EJSBaseJCP):
        PROVIDER_NAME = 'ios-jsc'
        JS_RUNTIME_NAME = 'ios-jsc'
        PROVIDER_VERSION = '1.0'
        BUG_REPORT_LOCATION = '链接解析下载器'

        @property
        def runtime_info(self):
            return _RuntimeInfo()

        def is_available(self):
            try:
                return self._available and _ios_native is not None and bool(_ios_native.js_available())
            except Exception:  # noqa: BLE001
                return False

        def _run_js_runtime(self, stdin, /):
            code = v8_script(stdin)
            try:
                out = _ios_native.js_evaluate(code)
            except Exception as e:  # noqa: BLE001
                raise JsChallengeProviderError(f'iOS JS 引擎执行失败：{e}') from e
            if not out:
                raise JsChallengeProviderError('iOS JS 引擎没有返回结果')
            return str(out)

    @register_preference(IOSJSCJCP)
    def _preference(provider, requests):
        return 1000

    _JSC_REGISTERED = True


# ---------------------------------------------------------------- 解析内核在线更新 / 软件新版本

def core_info():
    from app import core_update as cu
    if _core_override:
        _core.yt()
    active = cu.override_active()
    warning = ''
    if not active:
        if _core_override:
            warning = '更新的解析内核未通过自检，已自动回到内置版。可以重新检查更新。'
        elif _core_override_error[0]:
            warning = '更新的解析内核未能启用，已使用内置版。可以重新检查更新。'
    return json.dumps({
        'version': cu.current_version(block=False),
        'bundled': cu.bundled_version() or '',
        'downloaded': (cu.override_version() if active else cu.pending_version()) or '',
        'active': active,
        'error': warning,
    })


def core_latest(channel='stable'):
    from app import core_update as cu
    try:
        new, _ = cu.latest_version(channel=channel)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'ok': False, 'error': _net_error(e)})
    have = cu.pending_version() or cu.current_version(block=False)
    known = have not in ('未知', '（加载中）')
    newer = known and cu._norm(new) > cu._norm(have)
    return json.dumps({'ok': True, 'latest': new, 'newer': newer, 'uptodate': known and not newer})


def core_update(token, channel='stable'):
    from app import core_update as cu
    cb = _TokenProgressCallback(token)
    try:
        old, new, updated = cu.update_frozen(lambda p: cb.on_progress(float(p)), channel)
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
    from app import app_update
    try:
        rel = app_update.check('ios', current, repo='StarrySkyehk/link-downloader-iOS')
    except Exception as e:  # noqa: BLE001
        return json.dumps({'ok': False, 'error': _net_error(e)})
    return json.dumps({'ok': True, **(rel or {'version': ''})}, ensure_ascii=False)


def app_download(rel, folder, token, mirror=True):
    from app import app_update, fastdl
    cb = _TokenDownloadCallback(token)
    last = ['']

    def progress(done, total, speed):
        if speed:
            last[0] = ''
        cb.on_progress(done, total, speed, last[0])

    def note(text):
        last[0] = text
        cb.say(text)

    try:
        return json.dumps({'path': app_update.download_package(
            json.loads(rel) if isinstance(rel, str) else rel, folder, progress, cb.is_cancelled, note, mirror)},
            ensure_ascii=False)
    except InterruptedError:
        return json.dumps({'error': '已取消', 'cancelled': True}, ensure_ascii=False)
    except app_update.BadPackage as e:
        return json.dumps({'error': str(e), 'bad': True}, ensure_ascii=False)
    except fastdl.Starved:
        return json.dumps({'error': '一直收不到剩下的数据（网太慢，或者服务器不给）。过一会儿点「重试」会接着下，或者用浏览器下载'}, ensure_ascii=False)
    except fastdl.DownloadFailed as e:
        page = str(e) == fastdl.PAGE_TEXT
        return json.dumps({'error': '收到的是一个网页，不是安装包。公共 Wi-Fi 要先在浏览器里登录，登录好再点「重试」' if page else str(e)},
                          ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        if getattr(e, 'errno', None) == errno.ENOSPC:
            return json.dumps({'error': '手机的存储空间不够，安装包存不下。清理一些空间再试'}, ensure_ascii=False)
        if getattr(e, 'code', None):
            return json.dumps({'error': f'下载地址打不开（HTTP {e.code}）。过一会儿再试，或者用浏览器下载'}, ensure_ascii=False)
        return json.dumps({'error': _net_error(e)}, ensure_ascii=False)


def comments_fetch(url, opts, out_root, token, yt_key=''):
    from app import comments
    cb = _TokenCommentCallback(token)
    try:
        o = comments.Options.from_dict(json.loads(opts or '{}'))
    except ValueError:
        o = comments.Options()
    o.out_root = out_root
    o.embed = True
    cancel, done = threading.Event(), threading.Event()

    def watch():
        while not done.wait(0.3):
            try:
                if cb.is_cancelled():
                    cancel.set()
                    return
            except Exception:  # noqa: BLE001
                return

    def progress(d):
        cb.on_progress(json.dumps(d, ensure_ascii=False))

    threading.Thread(target=watch, daemon=True).start()
    try:
        os.makedirs(out_root, exist_ok=True)
        r = comments.Fetcher(o, '', progress, cancel, settings=_settings(), yt_key=yt_key or '').fetch(url)
    except comments.CommentError as e:
        return json.dumps({'error': str(e), 'need_login': e.need_login}, ensure_ascii=False)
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
        'stopped': r.stopped, 'notes': [n for n in r.notes if not n.startswith('没有登录')], 'need_login': r.need_login,
    }, ensure_ascii=False)


def health_check():
    """供 XCTest 验证嵌入的 Python 3.13 + yt-dlp + EJS + SSL + SQLite + JSC 是否正常工作。"""
    import sqlite3
    import ssl
    out = {
        'ok': True,
        'python': sys.version.split()[0],
        'platform': sys.platform,
        'ssl': ssl.OPENSSL_VERSION,
        'sqlite3': sqlite3.sqlite_version,
        'jsc_registered': _JSC_REGISTERED,
        'js_available': bool(_ios_native and _ios_native.js_available()),
    }
    for mod in ('yt_dlp', 'yt_dlp_ejs', 'requests', 'certifi', 'segno'):
        try:
            m = __import__(mod)
            ver = getattr(m, '__version__', '')
            if mod == 'yt_dlp':
                import yt_dlp.version
                ver = yt_dlp.version.__version__
            elif mod == 'certifi':
                ver = m.where()
            out[mod] = ver or 'ok'
        except Exception as e:  # noqa: BLE001
            out[mod] = f'ERR:{e}'
            out['ok'] = False
    return json.dumps(out, ensure_ascii=False)


def _net_error(e):
    if getattr(e, 'errno', None) == errno.ENOSPC:
        return '手机的存储空间不够，清理一些空间再试'
    msg = str(e) or type(e).__name__
    if any(k in msg for k in ('timed out', 'Timeout', 'URLError', 'getaddrinfo', 'Connection', 'SSL', 'Errno')):
        return '网络连接失败，请检查网络后重试（' + msg[:120] + '）'
    return msg[:300]


_FUNCS = {
    'init': init,
    'preload': preload,
    'help_json': help_json,
    'health_check': health_check,
    'needs_queue': needs_queue,
    'parse': parse,
    'collection_entries': collection_entries,
    'collection_switch': collection_switch,
    'bili_favorites': bili_favorites,
    'download': download,
    'clip_prepare': clip_prepare,
    'clip_read': clip_read,
    'clip_error': clip_error,
    'clip_close': clip_close,
    'comments_fetch': comments_fetch,
    'cover': cover,
    'danmaku_prepare': danmaku_prepare,
    'gallery_name': gallery_name,
    'history_add': history_add,
    'history_details': history_details,
    'parsed_details': parsed_details,
    'history_list': history_list,
    'history_targets': history_targets,
    'history_delete_selected': history_delete_selected,
    'history_sections': history_sections,
    'section_create': section_create,
    'section_update': section_update,
    'section_delete': section_delete,
    'section_hidden': section_hidden,
    'history_move': history_move,
    'history_rename': history_rename,
    'history_delete': history_delete,
    'history_clear': history_clear,
    'parse_add': parse_add,
    'parse_list': parse_list,
    'parse_counts': parse_counts,
    'parse_rename': parse_rename,
    'parse_move': parse_move,
    'parse_delete': parse_delete,
    'parse_clear': parse_clear,
    'cookies_import': cookies_import,
    'cookies_status': cookies_status,
    'cookies_clear': cookies_clear,
    'logins_check': logins_check,
    'login_test': login_test,
    'site_cookies_save': site_cookies_save,
    'save_bilibili_cookies': save_bilibili_cookies,
    'qr_start': qr_start,
    'qr_poll': qr_poll,
    'bili_status': bili_status,
    'bili_logout': bili_logout,
    'core_info': core_info,
    'core_latest': core_latest,
    'core_update': core_update,
    'core_reset': core_reset,
    'app_check': app_check,
    'app_download': app_download,
    'v8_script': v8_script,
    'set_codec_pref': set_codec_pref,
    'set_show_hdr': set_show_hdr,
    'set_connections': set_connections,
    'extract_urls': extract_urls,
    'unwrap_links': unwrap_links,
    'no_link_reason': no_link_reason,
}


def _dispatch(func_name, args_json='{}'):
    fn = _FUNCS.get(func_name)
    if fn is None:
        return json.dumps({'error': f'未知桥接方法：{func_name}'}, ensure_ascii=False)
    try:
        kwargs = json.loads(args_json or '{}')
        if not isinstance(kwargs, dict):
            return json.dumps({'error': '参数必须是 JSON 对象'}, ensure_ascii=False)
        res = fn(**kwargs)
        if isinstance(res, str):
            return res
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': str(e) or type(e).__name__}, ensure_ascii=False)
