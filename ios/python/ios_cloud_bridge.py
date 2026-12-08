"""iOS 端的谷歌云盘桥接：复用电脑版的 app/gdrive.py（登录、建文件夹、断点续传、上传队列都一样）。"""
import json
import os
import time

try:
    import _ios_native
except ImportError:
    _ios_native = None

_drive = None
_uploader = None


def _gd():
    from app import gdrive
    return gdrive


def _to_trash(path):
    if _ios_native is None:
        return False
    try:
        return bool(_ios_native.trash_file(path))
    except Exception:  # noqa: BLE001
        return False


def setup():
    _gd().to_recycle_bin = _to_trash
    _activate()
    return json.dumps({'ok': True})


def _activate():
    global _drive, _uploader
    g = _gd()
    if _uploader is not None or not g.available():
        return
    _drive = g.Drive()
    _uploader = g.Uploader(_drive)


def state():
    g = _gd()
    auth = _drive.auth if _drive else None
    return json.dumps({'has_key': g.available(), 'logged_in': bool(auth and auth.logged_in),
                       'email': auth.email if auth else '', 'pending': _uploader.pending() if _uploader else 0})


def import_key(path):
    err = _gd().import_client(path)
    if not err and _drive is not None:
        _drive.auth.logout()
        _drive.auth = _gd().Auth(_drive.session)
    if not err:
        _activate()
    return json.dumps({'error': err}, ensure_ascii=False)


def login():
    if _drive is None:
        return json.dumps({'error': '请先导入谷歌云盘客户端密钥'}, ensure_ascii=False)
    try:
        _drive.auth.login(open_browser=lambda url: _ios_native.open_browser(url) if _ios_native else None)
        user = _drive.account().get('user') or {}
        email = user.get('emailAddress') or user.get('displayName') or ''
        _drive.auth.set_email(email)
        _uploader.wake()
        return json.dumps({'email': email}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': str(e) or type(e).__name__}, ensure_ascii=False)


def logout():
    if _drive:
        _drive.auth.logout()
    return json.dumps({'ok': True})


def _sidecars(path):
    g = _gd()
    out = g.sidecars(path)
    d, base = os.path.split(path)
    stem = os.path.splitext(base)[0]
    subs = os.path.join(d, '字幕')
    try:
        out += [os.path.join(subs, n) for n in sorted(os.listdir(subs)) if g.is_sidecar(stem, n)]
    except OSError:
        pass
    return out


def add_video(path, platform, ts, title, group, keep_local):
    if not _uploader or not path or not os.path.isfile(path):
        return json.dumps({'count': 0})
    folder = _gd().video_folder(platform, ts or time.time())
    n = 0
    for p in [path] + _sidecars(path):
        if _uploader.add(p, folder, title, group, bool(keep_local)):
            n += 1
    return json.dumps({'count': n})


def add_files(paths_json, provider_name, ts, save_dir, title, group, keep_local):
    if not _uploader:
        return json.dumps({'count': 0})
    g = _gd()
    n = 0
    files = []
    for p in json.loads(paths_json):
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                files += sorted(os.path.join(root, x) for x in names if not x.endswith('.part'))
        else:
            files.append(p)
    for p in files:
        if not os.path.isfile(p):
            continue
        rel = os.path.relpath(os.path.dirname(p), save_dir) if save_dir else ''
        folder = g.pan_folder(provider_name, ts or time.time(), '' if rel.startswith('..') else rel)
        if _uploader.add(p, folder, title, group, bool(keep_local)):
            n += 1
    return json.dumps({'count': n})


def summary():
    if not _uploader:
        return json.dumps({'groups': {}, 'pending': 0})
    titles = {}
    for j in list(_uploader.jobs.values()):
        titles.setdefault(j['group'], j.get('title') or '')
    out = {}
    for gname, title in titles.items():
        st = _uploader.group_state(gname)
        if st:
            out[gname] = {**dict(zip(('state', 'done', 'total', 'ndone', 'n', 'error'), st)), 'title': title}
    return json.dumps({'groups': out, 'pending': _uploader.pending()}, ensure_ascii=False)


def uploaded(path):
    info = _uploader.uploaded_info(path) if _uploader and path else None
    return json.dumps({'id': info['id'] if info else ''})


def retry(group):
    if _uploader:
        for j in _uploader.group_jobs(group):
            if j['state'] == 'failed':
                _uploader.retry(j['id'])
    return json.dumps({'ok': True})


def guide():
    from app import cloud_guide as c
    return json.dumps({'intro': c.INTRO, 'steps': c.STEPS, 'faq': c.FAQ}, ensure_ascii=False)


_FUNCS = {
    'setup': setup,
    'state': state,
    'import_key': import_key,
    'login': login,
    'logout': logout,
    'add_video': add_video,
    'add_files': add_files,
    'summary': summary,
    'uploaded': uploaded,
    'retry': retry,
    'guide': guide,
}


def _dispatch(func_name, args_json='{}'):
    fn = _FUNCS.get(func_name)
    if fn is None:
        return json.dumps({'error': f'未知云盘方法：{func_name}'}, ensure_ascii=False)
    try:
        kwargs = json.loads(args_json or '{}')
        if not isinstance(kwargs, dict):
            return json.dumps({'error': '参数必须是 JSON 对象'}, ensure_ascii=False)
        res = fn(**kwargs)
        return res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({'error': str(e) or type(e).__name__}, ensure_ascii=False)
