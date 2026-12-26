"""UC网盘的备用网页登录。只在临时浏览器中访问官网登录页，结果交给网盘引擎验证。"""
import queue
import re
import tempfile
import threading
from urllib.parse import urlsplit

from . import browser

_LOGIN_PAGE = 'https://drive.uc.cn/'
_MEMBER = 'https://pc-api.uc.cn/1/clouddrive/member'
_NAMES = ('__pus', '__puus')
# Cookie 值的有效字符。排除分号、引号、反斜杠、逗号、空白和控制字符。
_VALUE = re.compile(r'[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+')


def _login_cookie(items):
    """只接收 UC 网盘登录项。浏览器若给出不同账号的同名值，不能替用户决定用哪一个。"""
    values = {}
    for item in items:
        name, value = item.get('name'), item.get('value')
        if name not in _NAMES or item.get('domain', '').lower().lstrip('.') not in ('uc.cn', 'pc-api.uc.cn'):
            continue
        if not value or not _VALUE.fullmatch(value) or values.get(name, value) != value:
            return ''
        values[name] = value
    return '; '.join(f'{key}={values[key]}' for key in _NAMES if key in values) if '__pus' in values else ''


def _wait_for_login(stop):
    if stop.is_set():
        return ''
    exe, name = browser.find_browser()
    if not exe:
        raise browser.BrowserError(browser.NOT_FOUND)
    private = '--inprivate' if name == 'Edge' else '--incognito'
    with tempfile.TemporaryDirectory(prefix='vd-uc-', ignore_cleanup_errors=True) as profile:
        b = browser.Browser(url=_LOGIN_PAGE, profile=profile, name=name, extra=(private,))
        try:
            session = target = None
            while b.alive and not stop.is_set():
                page = next((p for p in b.pages() if _is_uc_page(p.get('url', ''))), None)
                if page:
                    if page['targetId'] != target:
                        target = page['targetId']
                        session = b.cdp.call('Target.attachToTarget', {'targetId': target, 'flatten': True},
                                             timeout=4)['sessionId']
                    # 限定为会员接口会收到的登录信息。网页输入框、微信页面和其他域名均不读取。
                    result = b.cdp.call('Network.getCookies', {'urls': [_MEMBER]}, session=session, timeout=4)
                    token = _login_cookie(result.get('cookies', ()))
                    if token and not stop.is_set():
                        return token
                stop.wait(0.8)
        finally:
            b.close()
    return ''


def _is_uc_page(url):
    try:
        parsed = urlsplit(url)
        return parsed.scheme == 'https' and parsed.netloc.lower() == 'drive.uc.cn'
    except ValueError:
        return False


def login(parent):
    """GUI 线程调用。返回给 loginToken 的凭证，取消或没有登录时返回空串。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

    from . import ui
    from .ui_kit import button, label

    dlg = ui.Modal(parent)
    dlg.setWindowTitle('登录 UC网盘')
    dlg.setFixedWidth(428)
    body = QVBoxLayout(dlg)
    body.setContentsMargins(26, 22, 26, 18)
    body.setSpacing(12)
    body.addWidget(label('在 UC 网页中登录', 'sectionTitle'))
    body.addWidget(label('在新打开的 UC 官网页面选择微信扫码、短信验证或密码登录。登录后窗口会自动关闭。'
                         '本次使用独立的临时窗口，登录信息由网盘组件验证并加密保存在本机。', 'rowDesc', wrap=True))
    status = label('正在等待官网登录…', 'meta', wrap=True)
    body.addWidget(status)
    actions = QHBoxLayout()
    actions.addStretch(1)
    cancel = button('取消', dlg.reject, 'ghost')
    actions.addWidget(cancel)
    body.addLayout(actions)
    stop = threading.Event()
    answer = queue.SimpleQueue()
    token = ''

    def worker():
        try:
            result = _wait_for_login(stop)
            answer.put((result, '没有检测到登录。可重新打开网页登录，或使用 UC 扫码。'))
        except Exception:  # 浏览器或网页的异常信息可能带有登录内容
            answer.put(('', '网页登录窗口未能正常打开或已经关闭，请重试。也可以选择 UC 扫码。'))

    def tick():
        nonlocal token
        try:
            token, hint = answer.get_nowait()
        except queue.Empty:
            return
        timer.stop()
        if token:
            dlg.accept()
        else:
            status.setText(hint)
            cancel.setText('关闭')

    timer = QTimer(dlg, interval=250)
    timer.timeout.connect(tick)
    timer.start()
    threading.Thread(target=worker, name='uc-web-login', daemon=True).start()
    try:
        return token if dlg.exec() else ''
    finally:
        stop.set()
