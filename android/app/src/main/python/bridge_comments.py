"""评论导出与错误提示。"""
import errno
import json
import os
import threading


def comments_fetch(url, opts_json, out_root, callback, yt_key=''):
    """抓评论区并导出到 out_root（App 缓存目录）；Kotlin 端再把文件存进「下载/链接解析下载器/评论」。
    网页把图片、头像、表情嵌在里面（只有一个文件，手机上打开、发给别人都能看到图）。
    callback（Kotlin 对象）：on_progress(json 字符串)、is_cancelled()。
    yt_key：YouTube Data API v3 密钥（可选；空 = 用 yt-dlp 抓）。
    返回 {ok, key, folder, out_dir, files: {html/xlsx/csv: 文件名}, pics: [图片的相对路径], title, n_main, n_sub, n_pics,
         stopped, notes, need_login} 或 {error, need_login}"""
    from app import comments
    try:
        o = comments.Options.from_dict(json.loads(opts_json or '{}'))
    except ValueError:
        o = comments.Options()
    o.out_root = out_root
    o.embed = True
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
        os.makedirs(out_root, exist_ok=True)
        r = comments.Fetcher(o, '', progress, cancel, settings=bridge._settings(), yt_key=yt_key or '').fetch(url)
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


def _net_error(e):
    if getattr(e, 'errno', None) == errno.ENOSPC:           # 文字里也有 Errno，别当成断网
        return '手机的存储空间不够，清理一些空间再试'
    msg = str(e) or type(e).__name__
    if any(k in msg for k in ('timed out', 'Timeout', 'URLError', 'getaddrinfo', 'Connection', 'SSL', 'Errno')):
        return '网络连接失败，请检查网络后重试（' + msg[:120] + '）'
    return msg[:300]


# 定义完成后再取共享入口，单独导入本模块也不会拿到一半的定义。
import android_bridge as bridge  # noqa: E402
