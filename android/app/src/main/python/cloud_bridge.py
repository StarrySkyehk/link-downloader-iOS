"""安卓端的谷歌云盘：直接用电脑版的 app/gdrive.py（登录、建文件夹、断点续传、上传队列都一样）。

和电脑版不同的地方：
- 登录：打开系统浏览器授权，谷歌跳回 127.0.0.1 上 App 自己开的临时网页（和电脑版同一个「桌面应用」密钥）；
- 文件：下载的视频存在「下载/链接解析下载器」，Kotlin 把 content:// 换成真实路径再传进来（App 自己的文件可以按路径读）；
- 删除本地文件：交给 Kotlin 移到系统回收站（安卓 11 起），做不到就保留，不会直接删掉；
- 进度：Kotlin 每秒问一次 summary()。
"""
import json
import os
import time

_drive = None
_uploader = None
_trash = None
_network = None


def _gd():
    from app import gdrive
    return gdrive


def setup(trash_hook=None, network=None):
    """App 启动时调用（init 之后）。trash_hook.trash(path) -> bool：把文件移到系统回收站。"""
    global _trash, _network
    _network = network
    if trash_hook is not None:
        _trash = trash_hook
        _gd().to_recycle_bin = _to_trash
    _activate()


def _to_trash(path):
    try:
        return bool(_trash.trash(path)) if _trash else False
    except Exception:  # noqa: BLE001
        return False


def _blocked():
    # 刚启动时，等手机确认网络以后再恢复磁盘上的队列。
    return _network is None or _network.blocked()


def wake():
    if _uploader:
        _uploader.wake()


def _activate():
    global _drive, _uploader
    g = _gd()
    if _uploader is not None or not g.available():
        return
    _drive = g.Drive()
    _uploader = g.Uploader(_drive, blocked=_blocked)


def state():
    g = _gd()
    auth = _drive.auth if _drive else None
    return json.dumps({'has_key': g.available(), 'logged_in': bool(auth and auth.logged_in),
                       'account': g.account_key(auth) if auth else '', 'email': auth.email if auth else '', 'pending': _uploader.pending() if _uploader else 0})


def import_key(path):
    err = _gd().import_client(path)
    if not err and _drive is not None:
        _drive.auth.logout()
        _drive.auth = _gd().Auth(_drive.session)
    if not err:
        _activate()
    return json.dumps({'error': err})


def login(opener):
    """阻塞：打开浏览器授权，等用户点完。opener.open(url) 由 Kotlin 打开浏览器。"""
    try:
        _drive.auth.login(open_browser=lambda url: opener.open(url))
        user = _drive.account().get('user') or {}
        email = user.get('emailAddress') or user.get('displayName') or ''
        _drive.auth.set_email(email)
        _uploader.wake()
        return json.dumps({'email': email})
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': str(e) or type(e).__name__})


def logout():
    if _drive:
        _drive.auth.logout()
        _uploader.wake()


def add_video(paths_json, platform, ts, title, group, keep_local, owner, expected=None):
    """自动和手动都用同一份已保存清单，不按名字猜字幕或相册里的其他照片。"""
    if not _uploader:
        return 0
    folder = _gd().video_folder(platform, ts or time.time())
    files = []
    rows = json.loads(paths_json)
    for item in rows:
        identity = item.get('identity')
        if isinstance(identity, str):
            identity = json.loads(identity)
        if isinstance(identity, list) and len(identity) in (5, 6):
            files.append((item['path'], folder, identity, bool(keep_local) and not item.get('cache')))
    report = _gd().UploadReport(skipped=max(0, (len(rows) if expected is None else expected) - len(files)))
    n = len(_uploader.add_many(files, title, group, owner=owner, report=report))
    return n if expected is None else _receipt(n, report)


def _receipt(n, report):
    return json.dumps(dict(added=n, skipped=report.skipped, confirmed=_uploader.checkpoint(),
                           message='' if n else report.empty_message()), ensure_ascii=False)


def add_files(paths_json, provider_name, ts, save_dir, title, group, keep_local, owner, receipt=False):
    """引擎给的本次成品清单；旧版只认明确的单文件，不递归上传目录。"""
    if not _uploader:
        return 0
    from app.task_files import batch_file_count, batch_paths
    g = _gd()
    files = []
    rows = json.loads(paths_json)
    for p, stamp in batch_paths(rows):
        rel = os.path.relpath(os.path.dirname(p), save_dir) if save_dir else ''
        folder = g.pan_folder(provider_name, ts or time.time(), '' if rel.startswith('..') else rel)
        files.append((p, folder, stamp))
    report = g.UploadReport(skipped=max(0, batch_file_count(rows) - len(files)))
    n = len(_uploader.add_many(files, title, group, bool(keep_local), owner=owner, report=report))
    return _receipt(n, report) if receipt else n


def summary():
    """每个上传组的状态：{group: {state, done, total, ndone, n, error}}，以及还没传完的个数"""
    if not _uploader:
        return json.dumps({'groups': {}, 'pending': 0})
    account, groups, pending = _uploader.group_states()
    fields = ('state', 'done', 'total', 'ndone', 'n', 'error')
    out = {name: dict(zip(fields, st), title=title) for name, (title, st) in groups.items()}
    return json.dumps({'account': account, 'groups': out, 'pending': pending})


def uploaded(path):
    info = _uploader.uploaded_info(path) if _uploader and path else None
    return info['id'] if info else ''


def retry(group, owner):
    if _uploader and owner and owner == _gd().account_key(_drive.auth):
        for j in _uploader.group_jobs(group):
            if j.get('account') == owner and j['state'] == 'failed':
                _uploader.retry(j['id'])


def guide():
    from app import cloud_guide as c
    return json.dumps({'intro': c.INTRO, 'steps': c.STEPS, 'faq': c.FAQ}, ensure_ascii=False)
