"""只绑定随机回环端口，不读日常软件资料。所有响应均来自内存中的自制素材。"""
import collections
import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'ffmpeg'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def isolated_env(root):
    keep = ('SystemRoot', 'WINDIR', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData',
            'SystemDrive', 'PATHEXT', 'COMSPEC', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE')
    env = {k: os.environ[k] for k in keep if k in os.environ}
    dirs = dict(HOME='user', USERPROFILE='user', LOCALAPPDATA='local', APPDATA='roaming',
                CODEX_HOME='codex', CLAUDE_CONFIG_DIR='claude', TEMP='tmp', TMP='tmp')
    for key, directory in dirs.items():
        path = root / directory
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    # Windows 按 USERPROFILE 查询标准目录。缺少它们时 Chromium 无法区分临时与默认资料目录。
    for child in ('Local', 'Roaming'):
        (root/'user/AppData'/child).mkdir(parents=True, exist_ok=True)
    env.update(PATH=os.path.join(os.environ['SystemRoot'], 'System32'), PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               DISABLE_AUTOUPDATER='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
               DISABLE_TELEMETRY='1', NO_COLOR='1')
    return env


def reported_path(root, receipt):
    """隔离账户的回执只返回资源管理器可识别的路径变量。"""
    name = Path(receipt['path'])
    assert name.parts[0] == '%USERPROFILE%' and '..' not in name.parts
    path = root / 'user' / name.relative_to('%USERPROFILE%')
    assert root/'user/Downloads/链接解析下载器/AI 下载' in path.resolve(strict=True).parents
    assert receipt['availability'] == 'available' and path.stat().st_size == receipt['bytes']
    return path


def app_login(desktop, domain=None, raw=b'', *, share=True):
    """假装在软件里登录过一个网站，并打开（或关掉）了「用软件里的网站登录」"""
    from app import secure_store
    (desktop / 'cookies').mkdir(parents=True, exist_ok=True)
    (desktop / 'config.json').write_text(json.dumps({'ai_login': share}), 'utf-8')
    if domain:
        (desktop / 'cookies' / f'site_{domain}.bin').write_bytes(secure_store.protect(raw))


def sandbox_runtime(base, port):
    """测试用的助手：记录、成品和「软件的数据目录」都在 base 里，只认本机的自制站点。"""
    from link_agent.runtime import Runtime
    command = (sys.executable, '-I', '-B', str(Path(__file__).with_name('host.py')), str(port), str(base))
    return Runtime(base / 'db', base / 'files', command, sample_origin=f'http://127.0.0.1:{port}',
                   desktop=base / 'app' / 'VideoDownloader', chat=base / 'chat')


@contextlib.contextmanager
def open_app(runtime, *, helps=True):
    """软件开着：占住同一个系统通知，收到请求就启动下载进程，和主窗口的定时器做的一样。helps=False 是软件卡住了没反应"""
    from app.ai_assistant import Assistant
    from app.single_instance import SingleInstance, name_for
    instance = SingleInstance(name_for(str(runtime.desktop)))
    assistant, closing = Assistant(runtime), threading.Event()

    def timer():
        while not closing.wait(.15):
            assistant.tick(instance.ai_requested())
    thread = threading.Thread(target=timer, daemon=True)
    if helps:
        thread.start()
    try:
        assert instance.primary
        yield assistant
    finally:
        closing.set()
        if helps:
            thread.join(5)
        assistant.stop()
        instance.close()


def ffmpeg(folder, *args):
    subprocess.run([BIN / 'ffmpeg.exe', '-nostdin', '-hide_banner', '-loglevel', 'error',
                    '-threads', '2', *args], cwd=folder, check=True, stdin=subprocess.DEVNULL,
                   timeout=45, creationflags=NO_WINDOW)


def streams(path):
    data = subprocess.check_output([BIN / 'ffprobe.exe', '-v', 'error', '-show_entries',
                                    'stream=codec_type,codec_name,width,height:format=duration',
                                    '-of', 'json', path], timeout=15, creationflags=NO_WINDOW)
    return json.loads(data)


def make_media(folder):
    folder.mkdir(exist_ok=True)
    for height, name, audio in [(1080, 'high', True), (720, 'low', True), (360, 'silent', False)]:
        sound = ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:a', 'aac'] if audio else []
        ffmpeg(folder, '-f', 'lavfi', '-i', f'testsrc2=size={height*16//9}x{height}:rate=12:duration=2',
               *sound, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-threads', '2',
               '-g', '12', '-movflags', '+faststart', f'{name}.mp4')
    for number, color in enumerate(('orange', 'olive', 'blue'), 1):
        ffmpeg(folder, '-f', 'lavfi', '-i', f'color={color}:size=320x180',
               '-frames:v', '1', '-threads', '1', f'{number}.png')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
           '-hls_playlist_type', 'vod', 'stream.m3u8')
    ffmpeg(folder, '-i', 'low.mp4', '-vn', '-c:a', 'copy', 'sound.m4a')
    ffmpeg(folder, '-i', 'low.mp4', '-an', '-c:v', 'copy', 'picture.mp4')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', 'end.mp4')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'dash', '-seg_duration', '1', 'video.mpd')
    ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
           '-hls_flags', 'single_file', '-hls_playlist_type', 'vod', 'ranged.m3u8')
    for source, stem in [('sound.m4a', 'sound'), ('picture.mp4', 'picture')]:
        ffmpeg(folder, '-i', source, '-c', 'copy', '-f', 'hls', '-hls_time', '1',
               '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', f'init-{stem}.mp4',
               '-hls_playlist_type', 'vod', f'{stem}.m3u8')
    return {'/' + f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}


VIDEO = ('<video poster="/1.png"><source src="/low.mp4?sig=sample-secret" type="video/mp4">'
         '<source src="/high.mp4" type="video/mp4"></video>')
IMAGES = '<article>' + ''.join(f'<figure><img src="/{i}.png"></figure>' for i in (1, 2, 3)) + '</article>'
PAGES = {
    '/video': '<title>自制风景</title>' + VIDEO,
    '/two': '<title>节目</title>' + VIDEO + '<video title="无声练习" src="/silent.mp4"></video>',
    '/pictures': '<title>颜色</title>' + IMAGES,
    '/player': '<script>const p = {"file":"/low.mp4", "type":"video/mp4"}</script>',
    '/empty': '<title>普通文章</title><p>文字正文</p>',
    '/broken': '<video src="/fake.mp4"></video>',
    '/private': '<video src="http://127.0.0.1:1/secret.mp4"></video>',
    '/unsafe': '<title>../CON:执行命令 https://bad.invalid/a?token=sample-secret</title>' + VIDEO,
    '/locked': '<title>请先登录</title>',
    '/delay': '<video src="/slow.mp4"></video>',
    '/mix': '<video src="/stream.m3u8" poster="/3.png"></video>',
}
MIME = {'.mp4': 'video/mp4', '.m4a': 'audio/mp4', '.png': 'image/png', '.ts': 'video/mp2t',
        '.m3u8': 'application/vnd.apple.mpegurl', '.mpd': 'application/dash+xml'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        route = urlsplit(self.path).path
        source = self.server
        requested = self.headers.get('Range', '')
        source.requests[(route, bool(requested))] += 1
        if self.headers.get('Cookie') or self.headers.get('Authorization'):
            source.has_credentials = True
        drop = source.drops.pop(source.requests[route, False] + source.requests[route, True], None)
        if route in source.short and requested and not requested.startswith('bytes=0-'):
            drop = 'gone'
        if drop == 'gone':
            self.close_connection = True
            return self.connection.shutdown(socket.SHUT_RDWR)
        if route in source.whole_only:
            requested = ''
        headers = {}
        status = 200
        if not requested and route in source.reject_full:
            status = source.reject_full[route]
            body = b'access denied with sample-secret'
        elif route in source.redirects:
            status = 302
            headers['Location'] = source.redirects[route]
            body = b''
        elif route in source.pages:
            if route == '/locked':
                status = 401
            body = source.pages[route].encode()
        elif route in source.media:
            body = source.media[route]
        else:
            status, body = 404, b''
        if route in source.encodings:
            headers['Content-Encoding'] = source.encodings[route]
        if requested and status == 200:
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
            if not match or int(match[1]) >= len(body):
                status, body = 416, b''
            else:
                first, last = int(match[1]), min(len(body) - 1, int(match[2] or len(body) - 1))
                headers['Content-Range'] = f'bytes {first}-{last}/{len(body)}'
                if route in source.wrong_range:
                    headers['Content-Range'] = f'bytes {first+1}-{last+1}/{len(body)}'
                body = body[first:last+1]
                status = 206
        if isinstance(drop, int):
            status, body, headers = drop, b'', {}
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        if route not in source.whole_only:
            self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Type', MIME.get(Path(route).suffix, 'text/html; charset=utf-8'))
        if route in source.chunked:
            self.send_header('Transfer-Encoding', 'chunked')
            body = b''.join(b'%x\r\n%s\r\n' % (len(piece), piece) for piece in (body[i:i+9000] for i in range(0, len(body), 9000))) + b'0\r\n\r\n'
        else:
            self.send_header('Content-Length', str(len(body)))
        self.send_header('ETag', f'"{source.version}"')
        self.end_headers()
        if self.command == 'HEAD':
            return
        if route in source.short and not requested or drop == 'half':
            body = body[:len(body) // 2]
        try:
            if route == '/slow.mp4' and not requested:
                for i in range(0, len(body), source.packet):
                    self.wfile.write(body[i:i + source.packet])
                    if not i and (pause := source.pause):
                        pause.wait(15)
                    time.sleep(source.delay)
            elif drop == 'drip':
                for i in range(200):
                    self.wfile.write(body[i:i+1])
                    time.sleep(.05)
            elif drop == 'crawl':
                half = len(body) // 2
                self.wfile.write(body[:half])
                for i in range(half, half + 16):
                    self.wfile.write(body[i:i+1])
                    time.sleep(.05)
                self.wfile.write(body[half+16:])
            else:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass


@contextlib.contextmanager
def sample_site(folder):
    media = make_media(folder)
    media['/slow.mp4'] = media['/high.mp4']
    media['/fake.mp4'] = b'<html>Not a movie</html>'
    media['/master.m3u8'] = (b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\nstream.m3u8\n')
    media['/separate.m3u8'] = (b'#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="original",'
                                b'DEFAULT=YES,URI="sound.m3u8"\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,'
                                b'RESOLUTION=1280x720,AUDIO="a"\npicture.m3u8\n')
    media['/unknown-group.m3u8'] = media['/separate.m3u8'].replace(b'AUDIO="a"', b'AUDIO="other"')
    media['/encrypted.m3u8'] = (b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="unused.key"\n#EXTINF:2,\n'
                                 b'stream0.ts\n#EXT-X-ENDLIST\n')
    media['/live.m3u8'] = b'#EXTM3U\n#EXTINF:10,\nstream0.ts\n'
    media['/internal.m3u8'] = (b'#EXTM3U\n#EXTINF:1,\nstream0.ts\n#EXTINF:1,\n'
                                b'http://127.0.0.1:1/internal.ts\n#EXT-X-ENDLIST\n')
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as site:
        site.origin = f'http://127.0.0.1:{site.server_port}'
        site.requests = collections.Counter()
        site.media = media
        site.pages = dict(PAGES)
        site.redirects = {'/share': '/video', '/bili-short': '/bili-page', '/bad': 'http://127.0.0.1:1/internal'}
        site.has_credentials = False
        site.encodings = {}
        site.wrong_range = set()
        site.short = set()          # 整个要的只给一半，再接着要就不回话
        site.whole_only = set()     # 不理会分段，每次都从头整个给
        site.chunked = set()        # 不说有多大
        site.drops = {}             # {第几次请求: 'gone' 没回话就断、'half' 给一半就断、'drip' 一个字节一个字节地给、'crawl' 中间慢一阵再给完、503 这样的状态}
        site.reject_full = {}
        site.delay = 0.09
        site.packet = 8192
        site.pause = None
        site.version = 1
        thread = threading.Thread(target=site.serve_forever, daemon=True)
        thread.start()
        try:
            yield site
        finally:
            site.shutdown()
            thread.join(3)
