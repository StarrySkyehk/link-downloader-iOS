"""Windows 上的临时无窗口网页进程。只通过继承的匿名管道通信，不连接已有浏览器。"""
import base64
import contextlib
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .network import NETWORK, Network
from .proxy import Route
from .runtime import NO_WINDOW, Problem, check_local

UNAVAILABLE = '本机无窗口网页组件未能完成加载。请检查 Chrome 或 Edge 能否正常使用。'
TIMEOUT = '抖音作品页在时限内没有返回对应作品。普通浏览器可能正常播放，请稍后再试。'
MAX_MESSAGE = 8 * 1024 * 1024
PROFILE = 'public-page-'


def installed():
    if os.name != 'nt':
        return
    for rel in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'):
        for root in ('ProgramFiles', 'ProgramFiles(x86)'):
            if root in os.environ:
                exe = Path(os.environ[root]) / rel
                if exe.is_file():
                    return check_local(exe)


def directive(proxy):
    """PAC 里的写法。这两种代理浏览器没法不弹窗地使用。"""
    if proxy.user or proxy.password or proxy.kind == 'socks4':
        raise Problem('proxy', '抖音网页组件用不了带密码的代理和 SOCKS4 代理，请换成不带密码的 http:// 或 socks5:// 代理。')
    host = f'[{proxy.host}]' if ':' in proxy.host else proxy.host
    return f"{'PROXY' if proxy.kind == 'http' else 'SOCKS5'} {host}:{proxy.port}"


def destinations(hosts, route):
    """名单里的主机直连时钉住核对过的地址，走代理时由 PAC 指路。名单之外的不解析，也连不出去。"""
    table, rules = {}, []
    for host in sorted(hosts):
        if proxy := route.proxy('https', host):
            Network.check_name(host, 443)
            table[host] = directive(proxy)
            rules.append('EXCLUDE ' + proxy.host)
            continue
        try:
            ips = [a[4][0] for a in Network.resolve(host, 443)]
        except OSError:
            continue
        if ips:
            table[host] = 'DIRECT'
            rules.append(f"MAP {host} {next((ip for ip in ips if ':' not in ip), f'[{ips[0]}]')}")
    if not table:
        raise Problem('network', NETWORK)
    resolver = '--host-resolver-rules=' + ', '.join([*dict.fromkeys(rules), 'MAP * ~NOTFOUND'])
    if set(table.values()) == {'DIRECT'}:
        return [resolver, '--proxy-server=http://blocked.invalid:9',
                '--proxy-bypass-list=<-loopback>;' + ';'.join(f'https://{host}:443' for host in table)]
    pac = ('function FindProxyForURL(url, host) { var to = ' + json.dumps(table)
           + '; return url.indexOf("https://") == 0 && to[host] || "PROXY blocked.invalid:9"; }')
    return [resolver, '--proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,'
            + base64.b64encode(pac.encode()).decode()]


def launch(exe, directory, routing):
    import msvcrt

    # 给浏览器的启动参数没有网址、个人资料或账号。实际导航只在拦截规则准备好后发出。
    args = [exe, '--headless=new', '--incognito', '--mute-audio', '--disable-extensions', '--disable-sync',
            '--disable-background-networking', '--disable-background-mode', '--disable-component-update',
            '--disable-default-apps', '--no-first-run', '--no-default-browser-check', '--no-pings',
            '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
            '--remote-debugging-pipe', f'--user-data-dir={directory}', *routing]
    with contextlib.ExitStack() as child, contextlib.ExitStack() as parent:
        incoming, write = os.pipe()
        child.callback(os.close, incoming)
        parent.callback(os.close, write)
        read, outgoing = os.pipe()
        child.callback(os.close, outgoing)
        parent.callback(os.close, read)
        handles = [msvcrt.get_osfhandle(fd) for fd in (incoming, outgoing)]
        # 解析进程一次只启动一个页面。子进程继承白名单由 Windows 显式限制。
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        info = subprocess.STARTUPINFO()
        info.lpAttributeList = {'handle_list': handles}
        args += ['--remote-debugging-io-pipes=' + ','.join(map(str, handles)), 'about:blank']
        proc = subprocess.Popen(args, close_fds=True, cwd=directory, creationflags=NO_WINDOW, startupinfo=info,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        parent.pop_all()
        return proc, read, write


class Channel:
    """只消费当前页面事件。请求有统一截止时间，缓存和协议消息都有上限。"""

    def __init__(self, exe, directory, routing, end):
        self.end = end
        self.serial = 0
        self.session = None
        self.pending = deque()
        self.messages = queue.Queue(maxsize=384)
        self.failed = threading.Event()
        self.process, self.read, self.write = launch(exe, directory, routing)
        self.pump = threading.Thread(target=self._receive, daemon=True)
        try:
            self.pump.start()
        except RuntimeError:
            os.close(self.read)
            os.close(self.write)
            self.process.kill()
            self.process.wait(timeout=3)
            raise Problem('browser', UNAVAILABLE) from None

    def _receive(self):
        buffer = bytearray()
        try:
            while chunk := os.read(self.read, 65536):
                buffer.extend(chunk)
                if len(buffer) > MAX_MESSAGE:
                    return
                while (i := buffer.find(0)) >= 0:
                    doc = json.loads(buffer[:i])
                    del buffer[:i+1]
                    if not isinstance(doc, dict):
                        return
                    if 'id' in doc or doc.get('method') in ('Fetch.requestPaused', 'Page.javascriptDialogOpening'):
                        self.messages.put_nowait(doc)
        except (OSError, ValueError, RecursionError, queue.Full):
            pass
        finally:
            os.close(self.read)
            self.failed.set()
            with contextlib.suppress(queue.Full):
                self.messages.put_nowait(None)

    def message(self):
        left = self.end - time.monotonic()
        if left > 0:
            try:
                message = self.messages.get(timeout=left)
            except queue.Empty:
                pass
            else:
                if message is None or self.failed.is_set():
                    raise Problem('browser', UNAVAILABLE)
                return message
        raise Problem('timeout', TIMEOUT)

    def send(self, method, **params):
        self.serial += 1
        doc = dict(id=self.serial, method=method, params=params)
        if self.session and method.split('.')[0] not in ('Browser', 'Target'):
            doc['sessionId'] = self.session
        data = json.dumps(doc, separators=(',', ':')).encode() + b'\0'
        if os.write(self.write, data) != len(data):
            raise Problem('browser', UNAVAILABLE)
        return self.serial

    def call(self, method, **params):
        rid = self.send(method, **params)
        while True:
            doc = self.message()
            if doc.get('id') == rid:
                if 'error' in doc:
                    raise Problem('browser', UNAVAILABLE)
                return doc['result']
            if 'method' in doc:
                if len(self.pending) >= 256:
                    raise Problem('browser', UNAVAILABLE)
                self.pending.append(doc)

    def requests(self, url):
        self.call('Browser.setDownloadBehavior', behavior='deny')
        target = self.call('Target.createTarget', url='about:blank')['targetId']
        self.session = self.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
        self.call('Page.enable')
        frame = self.call('Page.getFrameTree')['frameTree']['frame']['id']
        self.call('Network.setBypassServiceWorker', bypass=True)
        self.call('Fetch.enable', patterns=[dict(urlPattern='*', requestStage='Request')])
        self.send('Page.navigate', url=url)
        while True:
            doc = self.pending.popleft() if self.pending else self.message()
            if doc.get('sessionId') != self.session:
                continue
            if doc.get('method') == 'Page.javascriptDialogOpening':
                raise Problem('browser_check', '抖音网页要求交互，已停止。请本人在网站检查。')
            if doc.get('method') == 'Fetch.requestPaused':
                event = doc['params']
                if event.get('frameId') == frame:
                    yield event
                else:
                    self.send('Fetch.failRequest', requestId=event['requestId'], errorReason='BlockedByClient')

    def close(self):
        if self.process.poll() is None:
            with contextlib.suppress(OSError, Problem):
                self.send('Browser.close')
        os.close(self.write)
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        self.pump.join(timeout=1)


@contextlib.contextmanager
def open_page(runtime, executable, hosts):
    end = time.monotonic() + 23
    routing = destinations(hosts, Route(runtime.desktop))
    base = check_local(runtime.home/'isolated')
    base.mkdir(parents=True, exist_ok=True)
    for old in base.glob(PROFILE + '*'):
        # AI 工具关掉时会连带结束正在开网页的进程，来不及删。一次最多用二十几秒，放了十分钟的就是没人要的。
        with contextlib.suppress(OSError, Problem):
            if check_local(old).stat().st_mtime < time.time() - 600:
                shutil.rmtree(old, ignore_errors=True)
    try:
        with tempfile.TemporaryDirectory(dir=base, prefix=PROFILE) as folder:
            directory = check_local(Path(folder))
            if directory.resolve().parent != base.resolve():
                raise Problem('unsafe_path', UNAVAILABLE)
            with contextlib.closing(Channel(executable, directory, routing, end)) as channel:
                yield channel
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        raise Problem('browser', UNAVAILABLE) from None
