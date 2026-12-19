"""登录文件与浏览器的 Cookie。"""
import os
import threading
import time
from .. import bilibili, secure_store, core
from ..config import DATA


_BROWSER_KEY = '_vd_cookies_from_browser'
_browser_cookies = {}       # 浏览器名 -> (读取时间, Cookie 列表)
_browser_lock = threading.Lock()
BROWSER_COOKIE_TTL = 600


def browser_mode_cookies(name, logger=None):
    """「从浏览器读取」模式：读出这个浏览器的 Cookie，10 分钟内重复用同一份。读不出来返回空（1 分钟后再试）。"""
    with _browser_lock:
        cached = _browser_cookies.get(name)
        now = time.monotonic()
        if cached and now - cached[0] < (BROWSER_COOKIE_TTL if cached[1] else 60):
            return cached[1]
        try:
            from yt_dlp.cookies import extract_cookies_from_browser
            cookies = list(extract_cookies_from_browser(name, logger=logger))
        except Exception as e:  # noqa: BLE001
            cookies = []
            if logger:
                logger.warning(f'从浏览器 {name} 读取 cookies 失败：{e}（新版 Chrome / Edge 读不出来，建议在 设置 → 网络与登录 里用内置浏览器登录）')
        _browser_cookies[name] = (now, cookies)
        return cookies


COOKIE_DIR = os.path.join(DATA, 'cookies')
imported_plain = []     # 刚刚自动加密的明文 cookies 文件名（界面取走后提示用户一次）
_not_cookies = {}       # 路径 -> 修改时间：放在 cookies 文件夹里、但不是 cookies 的 .txt，不反复去读


def _encrypt_plain_cookies():
    """用户手动放进 cookies 文件夹的 .txt（浏览器扩展导出的）：加密存成同名 .bin，再删掉明文文件。
    登录信息在磁盘上不留明文（数据文件夹被别的程序读走、或发给别人排查问题时不会把账号交出去）。"""
    try:
        names = [n for n in os.listdir(core.COOKIE_DIR) if n.lower().endswith('.txt')]
    except OSError:
        return
    for name in names:
        path = os.path.join(core.COOKIE_DIR, name)
        if name.lower() == 'bilibili.txt':       # 很早的版本把 B站登录放在这里：交给 bilibili.py 处理
            bilibili.adopt_plain(path)
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if _not_cookies.get(path) == mtime:
            continue
        try:
            n = secure_store.import_plain_cookies(path, os.path.splitext(path)[0] + '.bin')
        except OSError:
            n = -1
        if n > 0 and os.path.lexists(path):
            core.startup_log.append(('warning', f'{name} 已导入，原文件未删除，请检查 cookies 文件夹'))
            _not_cookies[path] = mtime
        elif n > 0:
            core.imported_plain.append(name)
        else:
            _not_cookies[path] = mtime


def folder_cookies():
    """cookies 文件夹里保存的网站登录信息（加密的 .bin：内置浏览器登录的、导入的 cookies.txt）和 B站扫码登录都自动生效。
    只解密到内存里。浏览器登录得到的（文件名就是网站域名）比手动导入的新，后加载、同名时以它为准。"""
    cookies = list(bilibili.load_cookies())     # B站扫码登录（保存在用户数据目录）
    _encrypt_plain_cookies()
    for name in cookie_file_names():
        cookies.extend(secure_store.load_cookies(os.path.join(core.COOKIE_DIR, name + '.bin')))
    return cookies


def cookie_file_names():
    """已保存登录信息的名字（不带扩展名）。手动导入的在前，内置浏览器登录的（site_ 开头）在后。"""
    try:
        names = [n[:-4] for n in os.listdir(core.COOKIE_DIR) if n.lower().endswith('.bin')]
    except OSError:
        return []
    return sorted(names, key=lambda n: (n.startswith(SITE_PREFIX), n.lower()))


SITE_PREFIX = 'site_'       # 内置浏览器登录的网站：cookies\site_youtube.com.bin


def adopt_stray_cookie_files(folder=DATA):
    """直接放在数据文件夹里（没放进 cookies 子文件夹）的 cookies.txt：挪进 cookies 文件夹，下次读取时会自动加密。
    只认文件开头写着「Netscape HTTP Cookie File」的，别的 .txt 不动。返回挪了哪些。"""
    moved = []
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith('.txt')]
    except OSError:
        return moved
    for name in names:
        path = os.path.join(folder, name)
        if name.lower() == 'bilibili.txt' or not os.path.isfile(path):
            continue
        try:
            with open(path, 'rb') as f:
                head = f.read(200)
        except OSError:
            continue
        if b'HTTP Cookie File' not in head:
            continue
        try:
            os.makedirs(core.COOKIE_DIR, exist_ok=True)
            os.replace(path, os.path.join(core.COOKIE_DIR, name))
            moved.append(name)
        except OSError:
            pass
    return moved
