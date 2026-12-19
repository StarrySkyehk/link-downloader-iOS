"""本地测试服务器、通用设置和慢测试标记。"""
import http.cookiejar
import http.server
import socket
import threading
import urllib.request


def slow_suite(cls):
    """这三组耗时最长。只做标记，默认检查和按类名运行都会照常执行。"""
    cls.slow = True
    return cls


class _Server:
    """本地 HTTP 服务器：handler(请求处理器, 第几次请求) 负责回应"""

    def __init__(self, handler):
        outer = self
        self.count = 0
        self.seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                with lock:
                    outer.count += 1
                    n = outer.count
                outer.seen.append((self.headers.get('Host'), self.path, self.headers.get('Cookie')))
                try:
                    handler(self, n)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass                  # 客户端发现内容不对 / 这段被别的连接接走，主动断开

        lock = threading.Lock()
        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _cookie(name, value, domain, path='/', secure=False, subdomains=None):
    sub = domain.startswith('.') if subdomains is None else subdomains
    return http.cookiejar.Cookie(0, name, value, None, False, domain, sub, domain.startswith('.'), path, True,
                                 secure, None, True, None, None, {})


def _urlopen(url, headers):
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10)


def core_settings():
    from app import config
    return config.Settings()


def _small_buffer(sock, addr, real=socket.socket.connect):
    """代替 socket.connect：收数据的缓冲改小。不改的话，Linux 上一条连接能堵好几 MB 软件还没收的，「服务器一共发了多少」就不准"""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
    return real(sock, addr)
