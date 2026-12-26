"""分片下载、重试和断点恢复。"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from testkit import needs, BRIDGE
from app import core, fastdl, fragfix
from .support import _Server, core_settings, slow_suite
from . import _TMP


@needs('yt_dlp')
class SessionCancellationTest(unittest.TestCase):
    def test_manifest_retry_limits(self):
        from app.core import session
        from yt_dlp.networking import Request
        from yt_dlp.networking.exceptions import CertificateVerifyError, ProxyError, TransportError
        url = 'http://127.0.0.1/playlist?test=1'
        for request, error, attempts in (
                (Request(url), TransportError, 3),
                (Request(url), CertificateVerifyError, 1),
                (Request(url), ProxyError, 1),
                (Request(url, headers={'Range': 'bytes=0-9'}), TransportError, 1),
                (Request(url, data=b'test'), TransportError, 1),
                (Request(url + '0'), TransportError, 1)):
            with self.subTest(request=request, error=error):
                send = mock.Mock(side_effect=error('test'))
                ydl = mock.Mock(urlopen=send, params=dict(vd_manifests={url}, vd_cancel=lambda: False,
                                                         vd_manifest_retry=lambda *_: True))
                session._patch_urlopen(ydl)
                with self.assertRaises(error):
                    ydl.urlopen(request)
                self.assertEqual(send.call_count, attempts)

    def test_retired_parser_does_not_rewrite_cookie_file(self):
        from pathlib import Path
        path = Path(tempfile.mkdtemp(dir=_TMP)) / 'test.txt'
        path.write_text('# Netscape HTTP Cookie File\n', encoding='utf8')
        stopped = threading.Event()
        opts = core.base_options(core_settings(), core._Logger())
        opts.update(cookiefile=str(path), vd_reparse_stop=stopped.is_set)
        with core.new_ydl(opts) as ydl:
            self.assertEqual(len(ydl.cookiejar), 0)
            stopped.set()
            path.write_bytes(b'new session')
        self.assertEqual(path.read_bytes(), b'new session')

    def test_stop_attachment_read_and_further_requests(self):
        reached, release, stopped = (threading.Event() for _ in range(3))

        def serve(h, n):
            h.send_response(200)
            h.send_header('Content-Length', '5')
            h.end_headers()
            h.wfile.write(b'part')
            reached.set()
            release.wait(8)
            h.wfile.write(b'!')
        srv = _Server(serve)
        self.addCleanup(srv.close)
        url = f'http://127.0.0.1:{srv.port}/extra'
        opts = core.base_options(core_settings(), core._Logger())
        opts.update(vd_cancel_http=stopped.is_set, vd_cancel=lambda: False)
        outcome = []
        with core.new_ydl(opts) as ydl:
            def read():
                try:
                    with ydl.urlopen(url) as r:
                        outcome.append(r.read())
                except fastdl.Cancelled:
                    outcome.append('stopped')
            worker = threading.Thread(target=read)
            worker.start()
            try:
                self.assertTrue(reached.wait(5))
                stopped.set()
                worker.join(2)
                self.assertEqual(outcome, ['stopped'])
                with self.assertRaises(fastdl.Cancelled):
                    ydl.urlopen(url)
                self.assertEqual(srv.count, 1)
            finally:
                release.set()
                worker.join(8)


@needs('yt_dlp')
@slow_suite
class FragFixTest(unittest.TestCase):
    """分片视频（HLS）：某一片一直下不下来时停在 98%（1-10）；暂停再继续丢段（断点文件记错）"""
    SEGS = 30

    def setUp(self):
        core.yt()
        self.dir = tempfile.mkdtemp(prefix='vd-frag-', dir=_TMP)
        self.parts = [(b'%04dmoof' % i) * 250 for i in range(1, self.SEGS + 1)]         # 开头像视频：加密的解出来不像就当成没解开
        self.bad = {}               # 第几片 → 状态码 / 'cut'（传一半断开）
        self.lag = lambda i: 0
        self.token = [1, 10 ** 9]   # 地址里的令牌、还能用几次
        self.upto = self.SEGS       # 这个地址只给到第几片，再往后就过期了
        self.hits = {}
        self.manifest = self.send = None        # 换个法子回应清单、某一片：回应了就返回真
        self.srv = _Server(self.serve)
        self.addCleanup(self.srv.close)
        self.url = f'http://127.0.0.1:{self.srv.port}/index.m3u8'
        keep = core._retry_sleep
        core._retry_sleep = lambda n: 0
        self.addCleanup(lambda: setattr(core, '_retry_sleep', keep))

    def serve(self, h, _n):
        path, _, q = h.path.partition('?')
        if path.endswith('.m3u8'):
            if self.manifest and self.manifest(h, _n):
                return
            body = '#EXTM3U\n#EXT-X-TARGETDURATION:2\n' + ''.join(
                f'#EXTINF:2,\n{i}.ts?{self.token[0]}\n' for i in range(1, self.SEGS + 1)) + '#EXT-X-ENDLIST\n'
            data, status = body.encode(), 200
        else:
            i = int(path.strip('/').split('.')[0])
            self.hits[i] = self.hits.get(i, 0) + 1
            time.sleep(self.lag(i))
            data, status = self.parts[i - 1], 200
            if q != str(self.token[0]) or self.token[1] <= 0 or i > self.upto:
                status = 403
            elif isinstance(self.bad.get(i), int):
                status = self.bad[i]
            self.token[1] -= 1
            if status == 200 and self.send and self.send(h, i, data):
                return
        h.send_response(status)
        h.send_header('Content-Type', 'application/vnd.apple.mpegurl' if path.endswith('.m3u8') else 'video/mp2t')
        cut = status == 200 and not path.endswith('.m3u8') and self.bad.get(i) == 'cut'
        h.send_header('Content-Length', str(len(data) if status == 200 else 0))
        h.end_headers()
        if status == 200:
            h.wfile.write(data[:len(data) // 2] if cut else data)

    def task(self, sniffed=False):
        info = {'id': 'sniff_1' if sniffed else 'v1', 'title': '测试', 'webpage_url': self.url, 'extractor': 'generic',
                'extractor_key': 'Generic', 'duration': 2 * self.SEGS,
                'formats': [{'format_id': '0', 'url': self.url, 'protocol': 'm3u8_native', 'ext': 'mp4'}]}
        opt = core.QualityOption('原画质', '原画质', '0', 'video', streams=[('0', 0)])
        v = core.ParsedVideo(url=self.url, info=info, title='测试', platform='网页', duration=2 * self.SEGS, uploader='',
                             options=[opt])
        return core.DownloadTask(v, opt, self.dir)

    def run_task(self, task, reparse=None, update=None):
        logs = []
        mgr = core.DownloadManager(lambda: core_settings(), update or (lambda t: None), lambda lv, m: logs.append(m))
        opts = mgr._build_opts
        mgr._build_opts = lambda t, lg: dict(opts(t, lg), fixup='never')     # 测试数据不是真的视频
        mgr._reparse = reparse or (lambda t, info, lg: info)
        mgr._download_extras = lambda t, lg: None
        mgr._download(task)
        return logs

    def content(self):
        files = [f for f in os.listdir(self.dir)]
        self.assertEqual(len(files), 1, files)          # 没有留下临时文件
        with open(os.path.join(self.dir, files[0]), 'rb') as f:
            return f.read()

    def expect(self, missing=()):
        return b''.join(p for i, p in enumerate(self.parts, 1) if i not in missing)

    def test_disk_full_while_joining(self):
        """拼到一半磁盘满了：清出空间点重试，从写不进去的那一片接着，不能少一段、多半段"""
        from yt_dlp.downloader.fragment import FragmentFD
        prepare = FragmentFD._prepare_frag_download
        for wrote in (0, 700):          # 一点没写进去、写进去一半
            left = [6]

            class Full:
                def __init__(self, stream):
                    self.stream = stream

                def write(self, data):
                    if data and left:
                        left[0] -= 1
                        if not left[0]:
                            left.clear()
                            self.stream.write(data[:wrote])
                            raise OSError(28, 'No space left on device')
                    return self.stream.write(data)

                def __getattr__(self, name):
                    return getattr(self.stream, name)

            def full(fd, ctx):
                prepare(fd, ctx)
                ctx['dest_stream'] = Full(ctx['dest_stream'])
            with self.subTest(wrote=wrote), mock.patch.object(FragmentFD, '_prepare_frag_download', full):
                self.dir, self.hits = tempfile.mkdtemp(prefix='vd-frag-', dir=_TMP), {}
                task = self.task()
                self.run_task(task)
                self.assertEqual((task.status, task.error), (core.FAILED, core.DISK_FULL))
                self.run_task(task)
                self.assertEqual((task.status, task.note), (core.DONE, ''), task.error)
                self.assertTrue(self.content() == self.expect())
                self.assertEqual({i: n for i, n in self.hits.items() if n > 1}, {})      # 下好的都没有重下

    def test_stopped_just_before_the_rename(self):
        """有一片刚好收满、还没改名就停了：接着下时服务器回 416，不能当成这一片下不下来、跳过去"""
        from yt_dlp.downloader.common import FileDownloader
        from yt_dlp.utils import DownloadCancelled
        rename, ranges = FileDownloader.try_rename, []

        def stop(fd, old, new):
            if new.endswith('-Frag5') and not ranges:
                ranges.append('stopped')
                raise DownloadCancelled()
            return rename(fd, old, new)

        def send(h, i, data):
            asked = h.headers.get('Range')
            if i == 5 and len(ranges) and ranges[0] == 'stopped':
                ranges.append(asked)
            if not asked:
                return False
            a = int(asked[6:-1])
            h.send_response(206 if a < len(data) else 416)
            h.send_header('Content-Range', f'bytes {a}-{len(data) - 1}/{len(data)}' if a < len(data) else f'bytes */{len(data)}')
            h.send_header('Content-Length', str(max(0, len(data) - a)))
            h.end_headers()
            h.wfile.write(data[a:])
            return True
        self.send = send
        task = self.task()
        with mock.patch.object(FileDownloader, 'try_rename', stop):
            self.run_task(task)
            self.assertEqual(task.status, core.PAUSED)
            self.run_task(task)
        self.assertEqual((task.status, task.note), (core.DONE, ''), task.error)
        self.assertEqual(ranges, ['stopped', f'bytes={len(self.parts[4])}-', None])
        self.assertTrue(self.content() == self.expect())

    def test_server_gives_only_part_of_the_rest(self):
        """断了以后从中间要，服务器一次只肯给一截（206，写着 a-b/总大小）：接着要到底，不能当成下完了，也不能要十来次就放弃"""
        data, ranges, silent, busy = os.urandom(400 * 1024), [], False, []

        def send(h, asked):
            ranges.append(asked)
            if busy and len(ranges) == 5:           # 要下一截时碰上一次忙：等一下接着要，不能整个任务失败
                h.send_response(busy.pop())
                h.end_headers()
                return True
            a = int(asked[6:-1]) if asked else 0
            b = min(a + 20 * 1024, len(data)) - 1 if asked else len(data) - 1
            h.send_response(206 if asked else 200)
            if asked:
                h.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
            if not (asked and silent):              # 分截给的，有的不写这一截多长
                h.send_header('Content-Length', str(b - a + 1))
            h.end_headers()
            h.wfile.write(data[a:b + 1] if asked else data[:100 * 1024])       # 头一次给到一半就断
            return True
        # 分片视频里的一片
        self.send = lambda h, i, _data: i == 7 and send(h, h.headers.get('Range'))
        want = self.parts[6]
        for silent in (False, True):
            with self.subTest(silent=silent):
                self.dir, self.parts[6] = tempfile.mkdtemp(prefix='vd-frag-', dir=_TMP), want
                ranges.clear()
                task = self.task()
                self.run_task(task)
                self.assertEqual((task.status, task.note), (core.DONE, ''), task.error)
                self.parts[6] = data
                self.assertTrue(self.content() == self.expect())
                self.assertGreater(len(ranges), 12)
        # 一条连接下的直链
        silent = False
        srv = _Server(lambda h, n: send(h, h.headers.get('Range')))
        self.addCleanup(srv.close)
        settings = core_settings()
        settings.connections = 1
        for busy in ([], [502]):
            with self.subTest(busy=busy), mock.patch(f'{__name__}.core_settings', lambda: settings):
                self.dir = tempfile.mkdtemp(prefix='vd-frag-', dir=_TMP)
                ranges.clear()
                task = self.task()
                task.video.info['formats'][0].update(url=f'http://127.0.0.1:{srv.port}/a.mp4', protocol='http')
                self.run_task(task)
                self.assertEqual((task.status, busy), (core.DONE, []), task.error)
                self.assertTrue(self.content() == data)
                self.assertGreater(len(ranges), 12)

    def test_manifest_timeout_then_partial_read(self):
        from app.core import session
        release = threading.Event()

        def manifest(h, n):
            if n == 1:
                release.wait(8)   # 连上了，收不到响应头
            elif n == 2:
                h.send_response(200)
                h.send_header('Content-Length', '500')
                h.end_headers()
                h.wfile.write(b'#EXTM3U\n')   # 刚读到开头就断开
            return n <= 2
        self.manifest = manifest
        task = self.task()
        try:
            with mock.patch.object(session, '_FRAG_TIMEOUTS', (0.5, 2, 4)):
                self.run_task(task)
        finally:
            release.set()
        self.assertEqual((task.status, task.note), (core.DONE, ''), task.error)
        self.assertEqual(self.srv.count, 3 + self.SEGS)
        self.assertEqual(self.content(), self.expect())

    def test_manifest_gives_up(self):
        self.manifest = lambda h, n: True   # 每次都是无响应断开
        task = self.task()
        self.run_task(task)
        self.assertEqual(task.status, core.FAILED)
        self.assertEqual(self.srv.count, 3)
        self.assertFalse(any(files for _, _, files in os.walk(self.dir)))
        task.files.cleanup()   # 失败后可重试，只剩本任务创建的空目录
        self.assertEqual(os.listdir(self.dir), [])

    def test_cancel_stalled_manifest_read(self):
        reached, release = threading.Event(), threading.Event()

        def manifest(h, n):
            h.send_response(200)
            h.send_header('Content-Length', '10')
            h.end_headers()
            h.wfile.write(b'#EXTM3U')
            reached.set()
            release.wait(8)
            return True
        self.manifest = manifest
        task = self.task()
        worker = threading.Thread(target=self.run_task, args=(task,))
        worker.start()
        try:
            self.assertTrue(reached.wait(5))
            task._stop = 'cancel'
            worker.join(2)
            self.assertEqual(task.status, core.CANCELED)
        finally:
            release.set()
            worker.join(8)
        self.assertEqual(self.srv.count, 1)
        self.assertEqual(os.listdir(self.dir), [])

    def test_manifest_retry_wait_can_pause(self):
        self.manifest = lambda h, n: True
        waiting = threading.Event()

        def wait(_n):
            waiting.set()
            return 6
        task = self.task()
        with mock.patch.object(core, '_retry_sleep', wait):
            worker = threading.Thread(target=self.run_task, args=(task,))
            worker.start()
            try:
                self.assertTrue(waiting.wait(3))
                task._stop = 'pause'
                worker.join(2)
                self.assertEqual(task.status, core.PAUSED)
            finally:
                task._stop = 'pause'
                worker.join(8)
        self.assertEqual(self.srv.count, 1)

    def test_cancel_expired_reparse_releases_queue_and_ignores_late_result(self):
        reached, release, ended, next_done = (threading.Event() for _ in range(4))
        task, other = self.task(), self.task()
        original = task.video.info
        settings = core_settings()
        settings.max_concurrent = 1
        results = []

        def manifest(h, n):
            if n == 1:
                h.send_error(403)   # 过期直接换地址，不要对同一地址反复试
                return True

        def blocked(opts, url, log, again):
            try:
                reached.set()
                release.wait(10)   # 解析器稍后才响应，已取消的尝试不能再发请求或改进度
                results.append(again('迟到的重试'))
                with core.new_ydl(opts) as ydl:
                    try:
                        ydl.urlopen(url)
                    except fastdl.Cancelled:
                        results.append('blocked')
                return dict(original, id='late')
            finally:
                ended.set()

        def update(t):
            if t is other and t.status == core.DONE:
                next_done.set()
        self.manifest = manifest
        mgr = core.DownloadManager(lambda: settings, update, lambda *a: None)
        build = mgr._build_opts
        mgr._build_opts = lambda t, lg: dict(build(t, lg), fixup='never')
        with mock.patch.object(core, 'extract', blocked):
            try:
                mgr.add(task)
                self.assertTrue(reached.wait(5), task.error)
                self.assertEqual(self.srv.count, 1)
                mgr.add(other)
                self.assertEqual(other.status, core.QUEUED)
                mgr.cancel(task)
                self.assertTrue(task._settled.wait(2))
                self.assertEqual(task.status, core.CANCELED)
                self.assertTrue(next_done.wait(5), other.error)
                task._stop = None    # 继续时会清掉停止请求，旧解析也不能因此复活
            finally:
                release.set()
                ended.wait(4)
                task._settled.wait(5)
        self.assertEqual(results, [False, 'blocked'])
        self.assertIs(task.video.info, original)
        self.assertNotEqual(task.retry, '迟到的重试')
        self.assertEqual(self.srv.count, 2 + self.SEGS)
        self.assertEqual(self.content(), self.expect())

    def test_last_fragment_not_skipped(self):
        self.bad = {self.SEGS: 404}
        t = self.task()
        self.run_task(t)
        self.assertEqual(t.status, core.FAILED)
        self.assertFalse(t._frag.missing)
        self.bad = {}
        self.run_task(t)
        self.assertEqual(self.content(), self.expect())

    def test_phone_last_fragment_not_skipped(self):
        self.bad = {self.SEGS: 'cut'}
        result, _ = self.phone_download()
        self.assertIn('error', result)
        self.bad = {}
        result, _ = self.phone_download()
        self.assertNotIn('error', result)
        self.assertEqual(self.content(), self.expect())

    def test_cancel_stalled_last_fragment(self):
        reached, release = threading.Event(), threading.Event()

        def lag(i):
            if i == self.SEGS:
                reached.set()
                release.wait(7)
            return 0
        self.lag = lag
        task = self.task()
        worker = threading.Thread(target=self.run_task, args=(task,))
        worker.start()
        try:
            self.assertTrue(reached.wait(8))
            task._stop = 'cancel'
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(task.status, core.CANCELED)
        finally:
            release.set()
            worker.join(8)

    def both(self, cancel=lambda said: False):
        """电脑版、手机版各下一遍：交出 (哪一边, 下好了没有, 卡片上出现过的说明)。cancel(说明) 返回真就点取消"""
        for phone in (False, True):
            said = []
            self.hits.clear()
            if phone:
                result, _ = self.phone_download(stages=said, cancelled=lambda: cancel(said))
                self.assertIn(result.get('error'), (None, '已取消'))
                done, self.note = 'error' not in result, result.get('note')
            else:
                task, over = self.task(), threading.Event()

                def watch():
                    while not over.wait(0.05):
                        if cancel(said):
                            task._stop = 'cancel'
                user = threading.Thread(target=watch)
                user.start()
                self.run_task(task, update=lambda t: said.append(t.retry))
                over.set()
                user.join()
                self.assertIn(task.status, (core.DONE, core.CANCELED), task.error)
                done, self.note = task.status == core.DONE, task.note
            yield '手机版' if phone else '电脑版', done, said
            for name in os.listdir(self.dir):
                os.remove(os.path.join(self.dir, name))

    def crawl(self, bad, ranges=True, hang=None, shown=None):
        """每片 100 KB，这几片第一次给的时候一秒只给 10 KB（有 hang 的，给一点就不给了，连着，也没断），再要一次才正常。
        ranges：让不让从中间接着要。shown：再要的时候先不出声，等到它"""
        self.parts = [(b'%04dmoof' % i) * 12800 for i in range(1, self.SEGS + 1)]

        def send(h, i, data):
            at = int(h.headers['Range'][6:].split('-')[0]) if ranges and h.headers.get('Range') else 0
            slow = i in bad and self.hits[i] == 1
            if shown and i in bad and not slow:
                shown.wait(5)
            h.send_response(206 if at else 200)
            if at:
                h.send_header('Content-Range', f'bytes {at}-{len(data) - 1}/{len(data)}')
            h.send_header('Content-Length', str(len(data) - at))
            h.end_headers()
            while at < len(data):
                step = 1024 if slow else len(data)
                h.wfile.write(data[at:at + step])
                at += step
                if slow:
                    hang.wait(9) if hang else time.sleep(0.1)
            return True
        self.send = send

    def test_crawling_fragment_is_replaced(self):
        """有几片连接没断，一秒只给几 KB：另开一条接着要，内容一个字节不差。以前几片都这样，进度条就停住不走"""
        bad = (12, 20, self.SEGS)
        for ranges in (True, False):
            self.crawl(bad, ranges)
            with mock.patch.object(fastdl, 'SPARE_WAIT', 0.5):
                for side, done, _ in self.both():
                    with self.subTest(side=side, ranges=ranges):
                        self.assertTrue(done)
                        self.assertEqual([self.hits[i] for i in bad], [2, 2, 2])
                        self.assertTrue(self.content() == self.expect())

    def test_silent_fragment_is_replaced(self):
        """最后一片给一点就没有数据了：几秒就另开一条，卡片上说一声正在重新连接。以前要等 10 秒超时，卡片上什么都不说"""
        hang, shown, note = threading.Event(), threading.Event(), '网络没有反应，正在重新连接'
        self.addCleanup(hang.set)
        self.crawl((self.SEGS,), hang=hang, shown=shown)
        with mock.patch.object(fastdl, 'STALL', 0.8):
            for side, done, said in self.both(lambda said: note in said and shown.set()):
                with self.subTest(side=side):
                    self.assertTrue(done)
                    self.assertIn(note, said)
                    self.assertTrue(self.content() == self.expect())
                shown.clear()

    def test_cancel_while_waiting_to_try_again(self):
        """一片下不下来，要等几秒再试：卡片上说明原因；这时候点取消马上停，不等它过去"""
        self.bad, at = {self.SEGS: 503}, []

        def cancel(said):
            if '服务器出错（503），正在重试（1/10）' in said and not at:
                at.append(time.monotonic())
            return bool(at)
        with mock.patch.object(core, '_retry_sleep', lambda n: 6):
            for side, done, said in self.both(cancel):
                with self.subTest(side=side):
                    self.assertFalse(done)
                    self.assertLess(time.monotonic() - at.pop(), 1.5)
                    self.assertEqual(self.hits[self.SEGS], 1)

    def lock(self, give=lambda h, n: False, tail=bytes([16]) * 16, change=lambda data: data):
        """每一片都加密，密钥（self.key）单独要。give(请求, 第几次)：给密钥之前做的事，返回真就不给了。
        tail：末尾补的，2000 个字节正好整块，按规矩要再补一块；change：加密以后再改"""
        from yt_dlp.aes import aes_cbc_encrypt_bytes
        self.key, asked = bytes(range(16)), []
        self.parts = [change(aes_cbc_encrypt_bytes(p + tail, self.key, bytes(16))) for p in self.parts]

        def manifest(h, _n):
            if h.path.startswith('/key'):
                asked.append(1)
                if give(h, len(asked)):
                    return True
                data = self.key
            else:
                data = ('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-KEY:METHOD=AES-128,URI="key.m3u8",IV=0x' + '0' * 32 + '\n' + ''.join(
                    f'#EXTINF:2,\n{i}.ts?1\n' for i in range(1, self.SEGS + 1)) + '#EXT-X-ENDLIST\n').encode()
            h.send_response(200)
            h.send_header('Content-Length', str(len(data)))
            h.end_headers()
            h.wfile.write(data)
            return True
        self.manifest = manifest
        return asked

    def test_key_fails_once(self):
        """分片加了密，密钥第一次没要到（连上就断了）：再要一次就行，不能整个任务失败"""
        want = self.expect()
        asked = self.lock(lambda h, n: n == 1)
        for side, done, _ in self.both():
            with self.subTest(side=side):
                self.assertTrue(done)
                self.assertEqual(len(asked), 2)
                self.assertTrue(self.content() == want)
            asked.clear()

    def test_cancel_while_waiting_for_the_key(self):
        hold, at = threading.Event(), []
        self.addCleanup(hold.set)
        self.lock(lambda h, n: at.append(time.monotonic()) or hold.wait(9) or True)
        for side, done, _ in self.both(lambda said: bool(at) and time.monotonic() > at[0] + 0.3):
            with self.subTest(side=side):
                self.assertFalse(done)
                self.assertLess(time.monotonic() - at[0], 2)
            at.clear()

    def test_sloppy_padding(self):
        """加密的分片按规矩要补齐到 16 的倍数，补几个字节就写几。有的网站不补、补的是 0、多几个字节、少几个字节，播放器照样放：
        一样要能下。以前有的报错，有的多删掉一截画面，有的整片都当成空的"""
        plain, wrong = self.parts, b'\x05' * 15 + b'\xc8'
        for name, tail, change, extra in (('没补', b'', bytes, b''), ('补 0', bytes(16), bytes, bytes(16)), ('写错了', wrong, bytes, wrong),
                                          ('最后一个写了几，前面的是 0', bytes(15) + bytes([16]), bytes, b''), ('前面的是乱码', b'\x9a\x03\x71' * 5 + bytes([16]), bytes, b''),
                                          ('多三个', bytes([16]) * 16, lambda d: d + b'abc', b''),
                                          ('少五个', bytes([16]) * 16, lambda d: d[:-5], b'')):
            self.parts = plain
            self.lock(tail=tail, change=change)
            for side, done, _ in self.both():
                with self.subTest(name, side=side):
                    self.assertTrue(done)
                    self.assertTrue(self.content() == b''.join(p + extra for p in plain))
                    twice = sum(n - 1 for n in self.hits.values())          # 长度不对的，头几片多要一次核对，后面的不再核对
                    self.assertTrue(0 < twice < self.SEGS if len(self.parts[0]) % 16 else not twice, self.hits)

    def test_bad_locked_fragment_is_fetched_again(self):
        """加密视频有一片给错了：没收完（没写一共多长，半路断了），或者回了一句话。再要一次就好；一直不给就跳过，说一声。
        以前坏的那片留在磁盘上，点多少次「重试」都不重新下，永远停在这里"""
        plain, bad = self.parts, 9
        self.lock()

        def send(h, i, data):
            if i != bad or self.hits[i] > broken:
                return False
            h.close_connection = True
            h.send_response(200)
            h.end_headers()
            h.wfile.write(data[:1000 + 7 * self.hits[i]] if cut else b'{"code": 1, "msg": "busy"}')
            return True
        self.send = send
        for cut, broken, hits in ((True, 1, 2), (True, 2, 3), (True, 99, 6), (False, 1, 2), (False, 2, 3), (False, 99, 3)):
            for side, done, _ in self.both():
                with self.subTest(side=side, cut=cut, broken=broken):
                    self.assertTrue(done)
                    self.assertEqual(self.hits[bad], hits)
                    self.assertTrue(self.content() == b''.join(p for i, p in enumerate(plain, 1) if i != bad or broken < 99))
                    self.assertEqual(self.note, '有 1 小段视频（约 2 秒）一直下不下来，已跳过；想要完整的可以过会儿重新下载' if broken == 99 else '')

    def test_wrong_key(self):
        """密钥不对（网站自己又加了一道，或者给的是登录网页）：直说解不开，不能存下来一个放不了的文件还显示「下载完成」。
        密钥给对了，点「重试」就好"""
        want = self.expect()
        self.lock()
        right = self.key
        for wrong in (bytes(16), bytes(32), b'', b'<html>login</html>'):
            for phone in (False, True):
                with self.subTest(wrong, phone=phone):
                    task = self.task()
                    for self.key, error in ((wrong, core.fragfix.LOCKED), (right, '')):
                        if phone:
                            self.assertEqual(self.phone_download()[0].get('error', ''), error)
                        else:
                            self.run_task(task)
                            self.assertEqual((task.status, task.error), (core.FAILED if error else core.DONE, error))
                    self.assertTrue(self.content() == want)
                for name in os.listdir(self.dir):
                    os.remove(os.path.join(self.dir, name))

    def test_unpad(self):
        packets = (b'G' + bytes(186) + b'\x05') * 4          # TS 正好是整包的，没有补；最后一个字节碰巧像是补了 5 个
        for data, want in ((packets, packets), (packets[:-188] + bytes(3) + b'\x04', packets[:-188]), (b'\x10' * 16, b''), (b'moof\0', b'moof\0'), (b'', b'')):
            self.assertEqual(core.fragfix.unpad(data), want)

    def test_error_text_instead_of_a_segment(self):
        """没加密的分片，有一片第一次回的是 200 加一句出错的话：再要一次，不能混进视频里。以前悄悄少一段（分段的 MP4 是后面全没了），还显示「下载完成」"""
        for body in (b'{"code":50013,"msg":"busy"}', '服务器忙，请稍后再试'.encode(), b'<?xml version="1.0"?>\n<Error><Code>SlowDown</Code></Error>', b'<html>busy</html>'):
            def send(h, i, data):
                if i != 9 or self.hits[9] > 1:
                    return False
                h.send_response(200)
                h.send_header('Content-Length', str(len(body)))
                h.end_headers()
                h.wfile.write(body)
                return True
            self.send = send
            for side, done, _ in self.both():
                with self.subTest(body, side=side):
                    self.assertTrue(done)
                    self.assertTrue(self.content() == self.expect())
                    self.assertEqual((self.hits[9], self.note), (2, ''))

    def test_missing_segments_are_skipped_and_reported(self):
        self.bad = {12: 404, 29: 404}
        t = self.task()
        self.run_task(t)
        self.assertEqual((t.status, t.error), (core.DONE, ''))
        self.assertEqual(self.content(), self.expect({12, 29}))
        self.assertEqual(t.note, '服务器上缺了 2 小段视频（约 4 秒），已跳过')

    def test_dash_bad_segments(self):
        """DASH 没有 m3u8 能重新拿：靠别的片判断网络是好的，照样跳过下不下来的那几片"""
        for bad, note in (({12: 404}, '服务器上缺了 1 小段视频（约 2 秒），已跳过'), ({12: 'cut'}, '有 1 小段视频（约 2 秒）一直下不下来')):
            with self.subTest(bad=bad):
                self.bad = bad
                t = self.task()
                t.video.info['formats'][0].update(protocol='http_dash_segments', fragments=[
                    {'url': f'http://127.0.0.1:{self.srv.port}/{i}.ts?1', 'duration': 2.0} for i in range(1, self.SEGS + 1)])
                self.run_task(t)
                self.assertEqual((t.status, t.error), (core.DONE, ''))
                self.assertEqual(self.content(), self.expect({12}))
                self.assertIn(note, t.note)
                for f in os.listdir(self.dir):
                    os.remove(os.path.join(self.dir, f))

    def test_segment_that_never_completes(self):
        self.bad = {29: 'cut'}                          # 每次都传到一半断开
        t = self.task(sniffed=True)
        self.run_task(t)
        self.assertEqual((t.status, t.error), (core.DONE, ''))
        self.assertEqual(self.content(), self.expect({29}))
        self.assertIn('有 1 小段视频（约 2 秒）一直下不下来', t.note)

    def test_expired_address_loses_nothing(self):
        self.upto = 12

        def reparse(task, info, logger):
            self.token[0] += 1
            self.upto += 12
            return info
        t = self.task()
        self.run_task(t, reparse)
        self.assertEqual((t.status, t.error, t.note), (core.DONE, '', ''))
        self.assertEqual(self.content(), self.expect())
        self.assertLess(max(self.hits.values()), 11)    # 不用每片试满 10 次才去拿新地址

    def test_late_segment_does_not_wait(self):
        """地址过期，别的片已经停下了：晚开始的那一片也试几次就停，不用试满 10 次（真的下载时要多等一分钟）"""
        st = fragfix.FragState()
        got = [[st.refused(('v', n), 403, 10) for n in (13, 15)] for _ in range(fragfix.DENIED_TRIES)]
        self.assertEqual(got, [[None, None]] * 3 + [['stop', 'stop']])
        st.done(('v', 12), 'http://x/12')               # 早就开始的一片这时才下完
        self.assertEqual([st.refused(('v', 14), 403, 10) for _ in range(4)], [None, None, None, 'stop'])
        st = fragfix.FragState()                        # 只有这一片被拒绝：照旧试满，可能只是服务器一时不给
        self.assertEqual([st.refused(('v', 14), 403, 10) for _ in range(11)], [None] * 10 + ['stop'])

    def test_expired_address_that_cannot_be_refreshed(self):
        self.token = [1, 12]
        t = self.task(sniffed=True)                     # 网页里找到的地址没法重新解析
        self.run_task(t)
        self.assertEqual(t.status, core.FAILED)         # 不能跳过一大段还说「下载完成」
        self.assertIn('过期', t.error)

    def test_first_segment_is_never_skipped(self):
        self.bad = {1: 404}
        t = self.task()
        self.run_task(t)
        self.assertEqual(t.status, core.FAILED)

    def test_no_skip_without_network(self):
        st, asked, up = fragfix.FragState(), [], ['down']

        def give_up(n):                                         # 第 n 片重试完了还是连不上
            return st.failed(('v', n), st.net('v', lambda *good: asked.append(good) or up[0]))
        st.seen('v', 31)
        self.assertEqual(give_up(30), 'stop')                   # 什么都没下成过、没有能拿来问的：看不出来，当成断网
        self.assertFalse(st.can_skip())
        self.assertEqual(st.retries(('v', 31), 'x', 10), 0)     # 别的片不用再等
        st.next_round()
        self.assertEqual(st.retries(('v', 31), 'x', 10), 10)
        st.done(('a', 30), 'http://x/a30')                      # 音频那一路通了，不代表视频这一路
        self.assertEqual((give_up(30), st.offline), ('stop', True))
        st.next_round()
        st.done(('v', 29))                                      # 本来就在磁盘上、等着合并的：没有联网
        self.assertEqual((give_up(30), st.offline, asked), ('stop', True, []))
        st.next_round()
        st.sample('v', 'http://x/index.m3u8', None)             # 还没有下成过，先拿 m3u8 的地址来问
        self.assertEqual((give_up(30), st.offline, asked.pop()), ('stop', True, ('http://x/index.m3u8', None)))
        st.next_round()
        st.done(('v', 28), 'http://x/28', {'a': '1'})           # 真的从网上下成了一片：以后拿它来问
        self.assertEqual((give_up(30), st.offline, asked), ('stop', True, [('http://x/28', {'a': '1'})]))
        self.assertFalse(st.can_skip())
        st.next_round()
        up[0] = 'ok'                                            # 那一片还给，就是第 30 片自己的毛病
        self.assertEqual((give_up(30), st.can_skip()), ('stop', True))
        st.next_round()
        up[0] = 'down'                                          # 再来一轮时又断网了：不跳过，前面记下的也不算
        self.assertEqual((give_up(30), st.can_skip()), ('stop', False))
        st.next_round()
        self.assertEqual(st.known, {})
        up[0] = 'ok'
        self.assertEqual((give_up(30), st.can_skip()), ('stop', True))
        st.next_round()
        self.assertEqual(give_up(30), 'skip')
        self.assertEqual(st.missing, {('v', 30): 'bad'})
        st.next_round()
        up[0] = 'refused'                                       # 那一片也被拒绝：地址过期了，不是这一片的毛病
        st.known = {('v', 29): 'bad'}
        self.assertEqual((give_up(29), st.can_skip(), st.offline), ('stop', False, False))
        saved = json.loads(json.dumps(st.dump()))               # 关掉软件再打开
        again = fragfix.FragState()
        again.load(saved)
        self.assertEqual(again.note(60), st.note(60))
        again.load(None)
        st.done(('v', 30))                                      # 后来又下成了
        self.assertEqual((st.missing, st.dump()), ({}, None))

    def test_what_the_probe_gets(self):
        """拿以前下成过的一片、或者 m3u8 去问网络通不通：给的是网页、一句「服务器忙」，不算通；很短的 m3u8 也全是文字，不能当成一句话"""
        for body, want in ((b'\0\0\0\x18moof', 'ok'), (b'#EXTM3U\n#EXTINF:2,\n1.ts\n', 'ok'), (b'\xef\xbb\xbf#EXTM3U\r\n1.ts', 'ok'),
                           (b'{"code":50013,"msg":"busy"}', 'down'), (b'<html>login</html>', 'down'), (b'', 'down')):
            with self.subTest(body):
                ydl = mock.Mock(urlopen=lambda _req, body=body: io.BytesIO(body))
                self.assertEqual(fragfix.probe(ydl, 'http://x/1', None), want)

    def test_lost_network_is_not_missing(self):
        """DASH：断网时正在下的那一片不能跳过（它后面的几片已经在磁盘上，接着下时不联网也算「下成了」）。
        电脑版等网络恢复自动接着下，一片不少。"""
        down, later = threading.Event(), threading.Event()
        serve = self.serve

        def handle(h, n):
            i = int(h.path.strip('/').split('.')[0])
            if i == 14:
                later.set()
            if i == 9 and not down.is_set() and not self.hits.get(9) and later.wait(5):
                down.set()
            if down.is_set():
                h.close_connection = True
                return h.connection.shutdown(2)
            serve(h, n)
        self.serve = handle
        self.srv.close()
        self.srv = _Server(lambda h, n: self.serve(h, n))
        self.addCleanup(self.srv.close)
        self.url = f'http://127.0.0.1:{self.srv.port}/index.m3u8'
        t = self.task()
        t.video.info['formats'][0].update(protocol='http_dash_segments', fragments=[
            {'url': f'http://127.0.0.1:{self.srv.port}/{i}.ts?1', 'duration': 2.0} for i in range(1, self.SEGS + 1)])
        def reconnect(task, seconds):
            self.assertTrue(down.is_set())
            self.assertFalse(task._frag.missing)
            down.clear()
            self.hits[9] = 1
            return False
        with mock.patch.object(core.DownloadManager, '_wait', side_effect=reconnect) as waited:
            self.run_task(t)
            self.assertTrue(waited.called)
        self.assertEqual((t.status, t.error, t.note), (core.DONE, '', ''))
        self.assertEqual(self.content(), self.expect())

    def test_header_segment_is_not_repeated(self):
        """头部单独放的 HLS（fMP4）：断网等待中暂停、恢复时又断、再继续。头部和前面下好的都不能重复"""
        header, st = b'\0\0\0\x18ftypINIT' + os.urandom(100), {'down': False, 'hit': False}

        def handle(h, n):
            path = h.path.partition('?')[0].strip('/')
            if path == 'index.m3u8':
                body = ('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MAP:URI="init"\n' + ''.join(
                    f'#EXTINF:2,\n{i}.ts\n' for i in range(1, self.SEGS + 1)) + '#EXT-X-ENDLIST\n').encode()
            elif path == 'init':
                body = header
            else:
                i = int(path.split('.')[0])
                if i == 13 and not st['hit']:
                    st.update(hit=True, down=True)
                if st['down']:
                    h.close_connection = True
                    return h.connection.shutdown(2)
                body = self.parts[i - 1]
            h.send_response(200)
            h.send_header('Content-Length', str(len(body)))
            h.end_headers()
            h.wfile.write(body)
        self.srv.close()
        self.srv = _Server(handle)
        self.addCleanup(self.srv.close)
        self.url = f'http://127.0.0.1:{self.srv.port}/index.m3u8'
        t, got = self.task(), []
        for down in (True, True, False):
            st['down'] = down and st['hit']
            def pause(task, _seconds):
                task._stop = 'pause'
                return True
            t._stop = None
            with mock.patch.object(core.DownloadManager, '_wait', side_effect=pause):
                self.run_task(t)
            got.append(t.status)
        self.assertEqual(got, [core.PAUSED, core.PAUSED, core.DONE])
        self.assertEqual(self.content(), header + self.expect())

    def test_resume_counts_from_the_start_of_the_playlist(self):
        """接着下时，合并过的片不再下，可「这是第几片」「读到文件的哪里了」还得从头数：密钥没写 IV 的按第几片解密；
        所有片放在一个文件里、没写从哪开始的，接着上一片。以前暂停一次，后面的内容全是错的，还显示「下载完成」"""
        from yt_dlp.aes import aes_cbc_encrypt_bytes
        key, header, stop, plain = bytes(range(16)), b'\0\0\0\x18ftypINIT' + os.urandom(84), 12, self.parts
        asked, limit = [], [stop]

        def playlist(kind):
            if kind == 'key':
                return '#EXT-X-MEDIA-SEQUENCE:7\n#EXT-X-KEY:METHOD=AES-128,URI="key.m3u8"\n' + ''.join(
                    f'#EXTINF:2,\n{i}.ts?1\n' for i in range(1, self.SEGS + 1))
            first = len(header) if kind == 'header' else 0
            return f'#EXT-X-MAP:URI="1.ts?1",BYTERANGE="{first}@0"\n' * bool(first) + ''.join(
                f'#EXTINF:2,\n#EXT-X-BYTERANGE:{len(p)}{"" if i else f"@{first}"}\n1.ts?1\n' for i, p in enumerate(plain))

        def manifest(h, _n):
            data = key if h.path.startswith('/key') else f'#EXTM3U\n#EXT-X-TARGETDURATION:2\n{playlist(kind)}#EXT-X-ENDLIST\n'.encode()
            h.send_response(200)
            h.send_header('Content-Length', str(len(data)))
            h.end_headers()
            h.wfile.write(data)
            return True

        def send(h, i, data):
            if kind != 'key':
                at, end = map(int, h.headers['Range'][6:].split('-'))
                first = len(header) if kind == 'header' else 0
                i, data = (at - first) // len(plain[0]) + 1, (header[:first] + b''.join(plain))[at:end + 1]
            asked.append(i)
            h.send_response(403 if i > limit[0] else 200 if kind == 'key' else 206)
            h.send_header('Content-Length', str(0 if i > limit[0] else len(data)))
            h.end_headers()
            if i <= limit[0]:
                h.wfile.write(data)
            return True
        self.manifest, self.send = manifest, send
        for kind in ('key', 'range', 'header'):
            self.parts = [aes_cbc_encrypt_bytes(p + bytes([16]) * 16, key, i.to_bytes(16, 'big')) for i, p in enumerate(plain, 7)
                          ] if kind == 'key' else plain
            for phone in (False, True):
                with self.subTest(kind=kind, phone=phone):
                    task = self.task(sniffed=True)          # 网页里找到的地址没法重新解析：下到第 12 片就停
                    for limit[0] in (stop, self.SEGS):
                        asked.clear()
                        if phone:
                            done = 'error' not in self.phone_download()[0]
                        else:
                            self.run_task(task)
                            done = task.status == core.DONE
                        self.assertEqual(done, limit[0] == self.SEGS)
                    self.assertGreater(min(i for i in asked if i > 0), stop)            # 是接着下的，没有从头来
                    self.assertTrue(self.content() == header * (kind == 'header') + b''.join(plain))
                for name in os.listdir(self.dir):
                    os.remove(os.path.join(self.dir, name))

    def test_changed_playlist_is_not_complete(self):
        """接着下的时候，m3u8 变成了网页 / 一片都没有 / 片比已经下好的少（地址过期）：不能把已经下好的那半截当成下完了"""
        serve, fake = self.serve, []

        def handle(h, n):
            if h.path.endswith('.m3u8') and fake:
                h.send_response(200)
                h.send_header('Content-Length', str(len(fake[0])))
                h.end_headers()
                return h.wfile.write(fake[0])
            serve(h, n)
        self.srv.close()
        self.srv = _Server(handle)
        self.addCleanup(self.srv.close)
        self.url = f'http://127.0.0.1:{self.srv.port}/index.m3u8'
        t = self.task(sniffed=True)                     # 网页里找到的地址没法重新解析
        self.upto = done = 12                           # 下到第 12 片时过期
        self.run_task(t)
        self.assertEqual(t.status, core.FAILED)
        with open(self.marker(), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['downloader']['current_fragment']['index'], done)
        for body in (b'<!DOCTYPE html>\n<html>expired</html>', *(
                ('#EXTM3U\n' + ''.join(f'#EXTINF:2,\n{i}.ts?1\n' for i in range(1, n + 1)) + '#EXT-X-ENDLIST\n').encode()
                for n in (0, 1, done - 1))):
            fake[:] = [body]
            self.run_task(t)
            self.assertEqual(t.status, core.FAILED, body)
            self.assertIn('过期', t.error)
        fake.clear()
        self.upto = self.SEGS
        self.run_task(t)
        self.assertEqual((t.status, t.note), (core.DONE, ''))
        self.assertEqual(self.content(), self.expect())

    def test_file_is_busy_when_renaming(self):
        """下完改名时文件被别的程序占着（杀毒软件）超过 10 秒：再来一次直接改名。
        yt-dlp 这时已经删了断点文件，不补上的话会从第 1 片重下、接在后面，整个视频重复一遍"""
        real = os.replace
        for kind in ('hls', 'dash'):
            with self.subTest(kind=kind):
                busy = [7]                      # yt-dlp 自己试 6 次

                def replace(src, dst, **kw):
                    if str(src).endswith('.mp4.part') and busy[0]:      # 分片自己的临时文件是 .part-Frag1.part，不算
                        busy[0] -= 1
                        raise PermissionError(13, 'being used by another process', src)
                    return real(src, dst, **kw)
                self.hits.clear()
                t = self.task()
                if kind == 'dash':
                    t.video.info['formats'][0].update(protocol='http_dash_segments', fragments=[
                        {'url': f'http://127.0.0.1:{self.srv.port}/{i}.ts?1', 'duration': 2.0} for i in range(1, self.SEGS + 1)])
                with mock.patch.object(os, 'replace', replace), mock.patch.object(core, '_FILE_RETRY_WAIT', (0,) * 5), \
                        mock.patch.object(core.DownloadManager, '_wait', lambda *a: False):
                    self.run_task(t)
                self.assertEqual((t.status, t.error, busy), (core.DONE, '', [0]))
                self.assertEqual(self.content(), self.expect())
                self.assertEqual(max(self.hits.values()), 1)        # 没有重下
                for f in os.listdir(self.dir):
                    os.remove(os.path.join(self.dir, f))

    def marker(self):
        from pathlib import Path
        marker, = Path(self.dir).rglob('*.ytdl')
        return marker

    def test_part_without_its_marker(self):
        """半成品还在、断点文件没了（被清理软件删了）：不知道下到第几片，从头写，不能接在后面"""
        t = self.task(sniffed=True)
        self.upto = 12
        self.run_task(t)
        self.assertEqual(t.status, core.FAILED)
        os.remove(self.marker())
        self.upto = self.SEGS
        self.run_task(t)
        self.assertEqual((t.status, t.note), (core.DONE, ''))
        self.assertEqual(self.content(), self.expect())

    def test_refused_segment(self):
        """第二轮还是被拒绝的片：别的片下得到才跳过"""
        def verdict(status, ref, fresh=False, playlist=True):
            st = fragfix.FragState()
            st.done(('v', 3), 'http://x/3')
            st.next_round()
            st.known = {('v', 5): 'bad'}
            if playlist:
                st.alive('v')
            if fresh:
                st.done(('v', 4), 'http://x/4')
            self.assertIsNone(st.refused(('v', 5), status, 10))
            self.assertEqual(st.refused(('v', 5), status, 10), 'check')
            return st.net('v', lambda *a: ref, status)
        self.assertEqual(verdict(403, 'refused'), 'refused')            # 全都 403：地址过期
        self.assertEqual(verdict(403, 'refused', fresh=True), 'ok')     # 别的片这一轮刚下成
        self.assertEqual(verdict(403, 'ok'), 'ok')
        self.assertEqual(verdict(404, 'refused'), 'ok')                 # 刚拿到的 m3u8 里有、服务器说没有
        self.assertEqual(verdict(404, 'refused', playlist=False), 'refused')
        self.assertEqual(verdict(404, 'down'), 'down')

    def test_too_many_requests_is_not_missing(self):
        st = fragfix.FragState()
        st.known = {('v', 5): 'bad'}
        self.assertTrue(all(st.refused(('v', 5), 429, 10) is None for _ in range(10)))
        self.assertEqual(st.refused(('v', 5), 429, 10), 'stop')
        self.assertFalse(st.missing)

    def test_resume_marker_is_the_merged_segment(self):
        """几个线程一起下时，断点文件里要写真正合并到的那一片（yt-dlp 原来会写成「下完了几片」，接着下时中间的就丢了）"""
        import random

        from yt_dlp.downloader.fragment import FragmentFD
        core.new_ydl(core.base_options(core_settings(), core._Logger())).close()        # 打上补丁
        rnd = random.Random(1)
        lags = {i: rnd.uniform(0, 0.03) for i in range(1, self.SEGS + 1)}
        self.lag = lags.get
        seen, real = [], FragmentFD._write_ytdl_file

        def spy(fd, ctx):
            real(fd, ctx)
            with open(fd.ytdl_filename(ctx['filename']), encoding='utf-8') as f:
                seen.append(json.load(f)['downloader']['current_fragment']['index'])
        FragmentFD._write_ytdl_file = spy
        self.addCleanup(lambda: setattr(FragmentFD, '_write_ytdl_file', real))
        t = self.task()
        self.run_task(t)
        self.assertEqual(t.status, core.DONE)
        self.assertEqual(seen, list(range(0, self.SEGS + 1)))
        self.assertEqual(self.content(), self.expect())

    def phone_download(self, options=1, stages=None, cancelled=lambda: False):
        """手机版的下载（android_bridge.download）：返回 (结果, 进度里出现过的说明)"""
        sys.path.insert(0, BRIDGE)
        import android_bridge as b
        stages = [] if stages is None else stages

        class _Cb:
            def on_progress(self, done, total, speed, stage):
                stages.append(stage)

            def is_cancelled(self):
                return cancelled()          # 手机上是界面线程改的，下载这边每 0.1 秒问一次

        saved = (b._core, b._refresh_info, b._download_subs, b._video_result)
        b._core = core
        b._refresh_info = lambda *a: None       # 假装拿不到新地址
        b._download_subs = lambda *a: []
        base = core.base_options
        core.base_options = lambda *a, **k: dict(base(*a, **k), fixup='never')
        try:
            t = self.task()
            info = t.video.info
            opts = [core.QualityOption('原画质', '原画质', '0', 'video', res=1080, streams=[('0', 0)])]
            if options > 1:
                info['formats'].append(dict(info['formats'][0], format_id='1'))
                opts.append(core.QualityOption('720p', '720p', '1', 'video', res=720, streams=[('1', 0)]))
            b._infos['k'] = (info, opts)
            return json.loads(b.download('k', 0, self.dir, _Cb())), stages
        finally:
            b._core, b._refresh_info, b._download_subs, b._video_result = saved
            core.base_options = base

    def test_phone_skips_missing_segments_too(self):
        self.bad = {12: 404, 29: 404}
        r, _ = self.phone_download(options=2)
        self.assertNotIn('error', r)
        self.assertEqual((r['tag'], r['fallback']), ('原画质', ''))        # 跳过缺的，不换成低一档的清晰度从头下
        self.assertEqual(r['note'], '服务器上缺了 2 小段视频（约 4 秒），已跳过')
        self.assertEqual(self.content(), self.expect({12, 29}))

    def test_phone_without_missing_segments_has_no_note(self):
        r, _ = self.phone_download()
        self.assertEqual((r['note'], r['fallback']), ('', ''))
        self.assertEqual(self.content(), self.expect())

    def test_existing_fragment_files_do_not_mean_already_downloaded(self):
        lg = core._Logger()
        lg.debug('[download] D:/x/a [原画质].mp4.part-Frag11 has already been downloaded')
        self.assertFalse(lg.already_downloaded)
        lg.debug('[download] D:/x/a [原画质].mp4 has already been downloaded')
        self.assertTrue(lg.already_downloaded)

    def test_retry_reason(self):
        for text, want in (('Got error: HTTP Error 503: x. Retrying (1/10)...', '服务器出错（503）'),
                           ('Read timed out.. Retrying (1/4)...', '服务器没响应'),
                           ('412190 bytes read, 412190 more expected. Retrying (2/10)...', '传到一半断开'),
                           ('HTTP Error 429: Too Many Requests', '请求太频繁'),
                           ('[WinError 10054] 远程主机强迫关闭了一个现有的连接。', '连接断开')):
            self.assertEqual(core.retry_reason(text), want)
