"""代理与 Clash 假地址。代理由本机线程冒充，不访问外网，也不读这台电脑真实的代理和软件设置。"""
import base64
import contextlib
import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase, mock
from urllib.parse import urlsplit

from app import secure_store
from link_agent import page_process
from link_agent.network import Network
from link_agent.proxy import Route
from link_agent.runtime import Problem, Runtime

from .fixture import isolated_env

PASSWORD = 'artificial-proxy-word'
REPLY = b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok'


class PlainTls:
    """代替 TLS。只记下要核对的主机名，不加密，这样代理线程能直接答话。"""
    def __init__(self):
        self.names = []

    def set_alpn_protocols(self, _):
        pass

    load_verify_locations = set_alpn_protocols

    def wrap_socket(self, sock, server_hostname):
        self.names.append(server_hostname)
        return sock


class FakeProxy(threading.Thread):
    """收下一次 CONNECT 或 SOCKS 握手，记下目标，再冒充目标网站回一个响应。"""
    def __init__(self, kind='http', reject=b''):
        super().__init__(daemon=True)
        self.kind, self.reject = kind, reject
        self.seen, self.requests, self.auth = [], [], []
        self.server = socket.create_server(('127.0.0.1', 0))
        self.port = self.server.getsockname()[1]
        self.start()

    def run(self):
        while True:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            with sock, contextlib.suppress(OSError, IndexError):
                sock.settimeout(3)
                getattr(self, self.kind)(sock)

    @staticmethod
    def head(sock):
        data = b''
        while b'\r\n\r\n' not in data:
            data += sock.recv(4096)
        return data.decode()

    def answer(self, sock):
        self.requests.append(self.head(sock))
        sock.sendall(REPLY)

    def http(self, sock):
        head = self.head(sock)
        self.seen.append(head.split()[1])
        self.auth += [line.split(' ', 1)[1] for line in head.split('\r\n') if line.startswith('Proxy-Authorization')]
        sock.sendall(self.reject or b'HTTP/1.1 200 Connection established\r\n\r\n')
        if not self.reject:
            self.answer(sock)

    def socks(self, sock):
        methods = sock.recv(sock.recv(2)[1])
        sock.sendall(b'\x05\x02' if 2 in methods else b'\x05\x00')
        if 2 in methods:
            sock.recv(1)
            self.auth += [sock.recv(sock.recv(1)[0]).decode() for _ in range(2)]
            sock.sendall(b'\x01\x00')
        kind = sock.recv(4)[3]
        host = sock.recv(sock.recv(1)[0]).decode() if kind == 3 else socket.inet_ntoa(sock.recv(4))
        self.seen.append(f'{host}:{int.from_bytes(sock.recv(2))}')
        sock.sendall(b'\x05\x00\x00\x01' + bytes(6))
        self.answer(sock)


def dns(*ips):
    return mock.patch('socket.getaddrinfo', side_effect=lambda host, port, *_a, **_k: [
        (socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in ips])


class ProxyCase(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desktop = self.root / 'roaming' / 'VideoDownloader'
        self.runtime = Runtime(self.root / 'state', self.root / 'out', (), desktop=self.desktop)
        self.system({})
        self.tls = PlainTls()
        patch = mock.patch('ssl.create_default_context', return_value=self.tls)
        patch.start()
        self.addCleanup(patch.stop)

    def system(self, proxies, bypass=False):
        for name, value in (('getproxies_registry', proxies), ('proxy_bypass_registry', bypass)):
            patch = mock.patch('urllib.request.' + name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def save(self, value, **extra):
        self.desktop.mkdir(parents=True, exist_ok=True)
        blob = base64.b64encode(secure_store.protect(value.encode())).decode()
        (self.desktop / 'config.json').write_text(json.dumps({'proxy': '', 'extra': {'encrypted_proxy': blob}} | extra))

    def proxy(self, *args, **kwargs):
        server = FakeProxy(*args, **kwargs)
        self.addCleanup(server.server.close)
        return server

    def get(self, url):
        with Network(self.runtime, timeout=3).open(url) as (response, _):
            return response.read()

    def failure(self, url, code):
        with self.assertRaises(Problem) as caught:
            self.get(url)
        self.assertEqual(caught.exception.code, code, caught.exception)
        for secret in (PASSWORD, '127.0.0.1'):
            self.assertNotIn(secret, str(caught.exception))
        return str(caught.exception)


class Proxies(ProxyCase):
    def test_app_setting_reaches_the_site_by_name_and_keeps_the_password(self):
        server = self.proxy()
        self.save(f'http://user:{PASSWORD}@127.0.0.1:{server.port}')
        # 需要代理的网站，本机解析常常失败或被污染，不能因此报错。
        with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy(OSError())):
            self.assertEqual(self.get('https://www.youtube.com/watch'), b'ok')
        self.assertEqual(server.seen, ['www.youtube.com:443'])
        self.assertEqual(self.tls.names, ['www.youtube.com'])
        self.assertEqual(base64.b64decode(server.auth[0].split()[1]).decode(), 'user:' + PASSWORD)
        self.assertIn('Host: www.youtube.com\r\n', server.requests[0])
        self.assertNotIn(PASSWORD, server.requests[0])

    @staticmethod
    def only_proxy(answer):
        real = socket.getaddrinfo

        def resolve(host, port, *args, **kwargs):
            if host == '127.0.0.1':
                return real(host, port, *args, **kwargs)
            if isinstance(answer, Exception):
                raise answer
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in answer]
        return resolve

    def test_socks5_with_account(self):
        server = self.proxy('socks')
        self.save(f'socks5://user:{PASSWORD}@127.0.0.1:{server.port}')
        with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy(OSError())):
            self.assertEqual(self.get('https://www.tiktok.com/x'), b'ok')
        self.assertEqual((server.seen, server.auth), (['www.tiktok.com:443'], ['user', PASSWORD]))

    def test_system_proxy_and_its_exceptions(self):
        server = self.proxy()
        self.system({'https': f'http://127.0.0.1:{server.port}', 'http': f'http://127.0.0.1:{server.port}'})
        with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy(['93.184.216.34'])):
            self.assertEqual(self.get('https://x.com/a'), b'ok')
        route = Route(self.desktop)
        self.assertEqual(route.proxy('https', 'x.com').port, server.port)
        self.system({'https': f'http://127.0.0.1:{server.port}'}, bypass=True)
        self.assertIsNone(Route(self.desktop).proxy('https', 'x.com'))
        # 软件里填了代理，就不再看系统的例外名单，和软件自己的行为一致。
        self.save('127.0.0.1:1')
        self.assertEqual(Route(self.desktop).proxy('https', 'x.com').port, 1)

    def test_plain_http_only_hands_over_the_checked_address(self):
        server = self.proxy()
        self.save(f'http://127.0.0.1:{server.port}')
        with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy(['93.184.216.34'])):
            self.assertEqual(self.get('http://media.example.org/a.mp4'), b'ok')
        self.assertEqual(server.seen, ['93.184.216.34:80'])
        self.assertIn('Host: media.example.org\r\n', server.requests[0])

    def test_private_targets_stay_blocked_behind_a_proxy(self):
        server = self.proxy()
        self.save(f'http://127.0.0.1:{server.port}')
        for ip in ('10.0.0.2', '192.168.1.1', '169.254.169.254', '172.16.3.4', '100.64.0.1'):
            with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy([ip])):
                self.failure('https://intranet.example.org/', 'blocked_url')
                self.failure('http://intranet.example.org/', 'blocked_url')
        with mock.patch('socket.getaddrinfo', side_effect=self.only_proxy(['127.0.0.1'])):
            self.failure('http://rebind.example.org/', 'blocked_url')
        self.assertEqual(server.seen, [])

    def test_failures_are_plain_and_have_no_secrets(self):
        with socket.create_server(('127.0.0.1', 0)) as closed:
            port = closed.getsockname()[1]
        self.save(f'http://user:{PASSWORD}@127.0.0.1:{port}')
        self.assertIn('代理', self.failure('https://x.com/a', 'network'))
        for reject, code in ((b'HTTP/1.1 407 Need\r\nContent-Length: 0\r\n\r\n', 'proxy'),
                             (b'HTTP/1.1 502 Bad\r\nContent-Length: 0\r\n\r\n', 'network')):
            server = self.proxy(reject=reject)
            self.save(f'http://user:{PASSWORD}@127.0.0.1:{server.port}')
            self.failure('https://x.com/a', code)
        for bad in (f'https://user:{PASSWORD}@127.0.0.1:1', 'http://127.0.0.1', 'ftp://127.0.0.1:1', 'http://127.0.0.1:x'):
            self.save(bad)
            self.failure('https://x.com/a', 'proxy')

    def test_missing_or_foreign_settings_follow_the_system(self):
        self.assertIsNone(Route(self.desktop).proxy('https', 'x.com'))
        self.assertFalse(self.desktop.exists())
        self.desktop.mkdir(parents=True)
        for text in ('', '[]', '{"extra": 1}', '{"extra": {"encrypted_proxy": "AAAA"}}', '{"proxy": 5}'):
            (self.desktop / 'config.json').write_text(text)
            self.assertIsNone(Route(self.desktop).proxy('https', 'x.com'), text)
            self.assertEqual((self.desktop / 'config.json').read_text(), text)
        (self.desktop / 'config.json').write_text('{"proxy": "127.0.0.1:7890"}')      # 旧版没加密的写法
        self.assertEqual(Route(self.desktop).proxy('https', 'x.com').port, 7890)
        self.assertEqual([p.name for p in self.desktop.iterdir()], ['config.json'])

    def test_no_desktop_folder_means_direct(self):
        self.system({'https': 'http://127.0.0.1:1'})
        self.assertIsNone(Route(None).proxy('https', 'x.com'))

    def test_child_sees_the_real_folder_but_no_proxy_variables(self):
        env = {k: os.environ[k] for k in ('SystemRoot', 'TEMP')} | {'APPDATA': str(self.desktop.parent),
                                                                   'HTTPS_PROXY': 'http://127.0.0.1:1'}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch('subprocess.Popen') as popen:
            self.runtime.prepare()
            self.assertNotEqual(os.environ['APPDATA'], str(self.desktop.parent))
            self.runtime.child('inspect')
            self.assertEqual(popen.call_args.kwargs['env']['APPDATA'], str(self.desktop.parent))
            self.assertNotIn('HTTPS_PROXY', popen.call_args.kwargs['env'])


class Addresses(ProxyCase):
    def test_clash_fake_addresses_work_directly(self):
        for ip in ('198.18.0.7', '198.19.255.1', 'fc00::9'):
            with dns(ip), mock.patch('socket.socket') as sock:
                Network(self.runtime).connection(mock.Mock(scheme='https', hostname='www.youtube.com', port=None,
                                                           netloc='www.youtube.com'))
                self.assertEqual(sock.return_value.connect.call_args.args[0][0], ip)
        # 链接里直接写这段地址不行，和内网地址混在一起也不行。
        self.failure('https://198.18.0.7/a', 'blocked_url')
        with dns('198.18.0.7', '10.0.0.1'), mock.patch('socket.socket') as sock:
            self.failure('https://www.youtube.com/a', 'blocked_url')
            sock.assert_not_called()

    def test_plain_http_behind_fake_addresses_goes_over_tls(self):
        """假地址看不出真正连到哪里，明文又没有证书可以核对：网页能借它碰到路由器。改走 HTTPS，连错了证书对不上"""
        for ip, port in (('198.18.0.7', 443), ('93.184.216.34', 80)):
            with dns(ip), mock.patch('socket.socket') as sock, mock.patch('ssl.create_default_context') as tls:
                Network(self.runtime).connection(urlsplit('http://xhslink.com/a/sample'))
                self.assertEqual(sock.return_value.connect.call_args.args[0], (ip, port))
                self.assertEqual(tls.return_value.wrap_socket.call_count, port == 443)
                if port == 443:
                    self.assertEqual(tls.return_value.wrap_socket.call_args.kwargs, {'server_hostname': 'xhslink.com'})

    def test_polluted_answers_are_a_network_problem(self):
        with dns('2001::1f0d:5512'), mock.patch('socket.socket') as sock:
            self.failure('https://www.youtube.com/a', 'network')
            sock.assert_not_called()
        with dns('2001::1f0d:5512', '93.184.216.34'), mock.patch('socket.socket') as sock:
            sock.return_value.connect.side_effect = OSError
            self.failure('https://www.youtube.com/a', 'network')
            self.assertEqual(sock.return_value.connect.call_count, 1)


class DouyinPage(ProxyCase):
    def test_page_uses_the_same_proxy_only_for_listed_sites(self):
        self.save('http://127.0.0.1:7890')
        flags = page_process.destinations({'www.douyin.com', 'lf.example.org'}, Route(self.desktop))
        pac = base64.b64decode(next(f for f in flags if f.startswith('--proxy-pac-url=')).split(',', 1)[1]).decode()
        self.assertIn('"www.douyin.com": "PROXY 127.0.0.1:7890"', pac)
        self.assertIn('PROXY blocked.invalid:9', pac)
        self.assertIn('MAP * ~NOTFOUND', flags[0])
        self.assertFalse([f for f in flags if f.startswith('--proxy-server')])
        self.save('socks5://127.0.0.1:7891')
        flags = page_process.destinations({'www.douyin.com'}, Route(self.desktop))
        self.assertIn('SOCKS5 127.0.0.1:7891', base64.b64decode(flags[-1].split(',', 1)[1]).decode())
        for unusable in (f'http://user:{PASSWORD}@127.0.0.1:7890', 'socks4://127.0.0.1:7890'):
            self.save(unusable)
            with self.assertRaises(Problem) as caught:
                page_process.destinations({'www.douyin.com'}, Route(self.desktop))
            self.assertNotIn(PASSWORD, str(caught.exception))

    def browse(self, kind, scheme):
        exe = page_process.installed()
        if not exe:
            self.skipTest('未安装可用的 Chrome 或 Edge')
        server = self.proxy(kind)
        self.save(f'{scheme}://127.0.0.1:{server.port}')
        with mock.patch.dict(os.environ, isolated_env(self.root), clear=True):
            self.runtime.prepare()
            with page_process.open_page(self.runtime, exe, {'listed.invalid'}) as channel:
                for host, expected, limit in (('other.invalid', [], 1.5), ('listed.invalid', ['listed.invalid:443'], 8)):
                    request = next(channel.requests(f'https://{host}/a'))
                    channel.send('Fetch.continueRequest', requestId=request['requestId'])
                    deadline = time.monotonic() + limit
                    while time.monotonic() < deadline and not (expected and server.seen):
                        time.sleep(.05)
                    self.assertEqual(sorted(set(server.seen)), expected)

    def test_real_browser_reaches_only_listed_sites_through_http_proxy(self):
        self.browse('http', 'http')

    def test_real_browser_reaches_only_listed_sites_through_socks_proxy(self):
        self.browse('socks', 'socks5')

    def test_profiles_left_by_a_killed_process_are_removed(self):
        """AI 工具关掉时会连带结束正在开网页的进程，它的临时资料来不及删（每份几 MB）。下次开网页时清掉，正在用的不碰"""
        base = self.runtime.home / 'isolated'
        for name, age in (('public-page-old', 3600), ('public-page-now', 5), ('VideoDownloader', 3600)):
            (base / name / 'Default').mkdir(parents=True)
            (base / name / 'Default' / 'Cache').write_bytes(b'x')
            os.utime(base / name, (time.time() - age,) * 2)
        with dns('93.184.216.34'), mock.patch.object(page_process, 'Channel', side_effect=OSError), \
                self.assertRaises(Problem), page_process.open_page(self.runtime, 'x.exe', {'www.douyin.com'}):
            pass
        self.assertEqual({p.name for p in base.iterdir()}, {'public-page-now', 'VideoDownloader'})

    def test_fake_address_is_pinned(self):
        with dns('198.18.0.7'):
            flags = page_process.destinations({'www.douyin.com'}, Route(self.desktop))
        self.assertIn('MAP www.douyin.com 198.18.0.7', flags[0])
