"""只使用测试目录创建连接点或硬链接。检查不会沿它们读写别处。"""
import _winapi
import concurrent.futures
import hashlib
import io
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from link_agent import output, worker
from link_agent.output import Stage, identity, verify_files
from link_agent.runtime import Problem, Runtime, check_local
from link_agent.store import Store, unseal
from link_agent.workspace import configure

from .fixture import NO_WINDOW
from .test_mcp import Harness


class Filesystem(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='ld check ')))
        self.data = self.root/'db'
        self.data.mkdir()
        self.other = self.root/'other'
        self.other.mkdir()
        self.runtime = Runtime(self.data, self.root/'out', ())

    def test_first_database_open_in_parallel(self):
        # MCP 与双击启动器可能碰巧在同一时刻首次切换 SQLite 日志模式。
        def start(runtime, barrier):
            barrier.wait(timeout=5)
            return Store(runtime)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for index in range(24):
                folder = self.data/str(index)
                folder.mkdir()
                runtime = Runtime(folder, self.runtime.output, ())
                barrier = threading.Barrier(2)
                starts = [pool.submit(start, runtime, barrier) for _ in range(2)]
                for result in starts:
                    with result.result(timeout=12).db() as db:
                        self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
                        self.assertEqual(db.execute('PRAGMA quick_check').fetchone()[0], 'ok')
                        self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)

    def test_initialization_only_retries_busy(self):
        busy = sqlite3.OperationalError('fixture')
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        connect = sqlite3.connect
        count = 0

        def first_busy(*args, **kwargs):
            nonlocal count
            count += 1
            if count == 1:
                raise busy
            return connect(*args, **kwargs)

        with patch('sqlite3.connect', side_effect=first_busy):
            self.assertEqual(Store(self.runtime).recent()['jobs'], [])
        with patch('sqlite3.connect', side_effect=sqlite3.OperationalError('other')) as blocked:
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.runtime)
            self.assertEqual(blocked.call_count, 1)
        # 假设一次连接已经用完原有等待时间，不得再无限重复。
        with patch('link_agent.store.time.monotonic', side_effect=[1, 1, 8]), \
                patch('sqlite3.connect', side_effect=busy) as occupied:
            with self.assertRaises(Problem) as exc:
                Store(self.runtime)
            self.assertEqual(exc.exception.code, 'busy')
            self.assertEqual(occupied.call_count, 1)

    def test_config_does_not_follow_junction(self):
        project = self.root/'workspace'
        project.mkdir()
        link = project/'.codex'
        _winapi.CreateJunction(str(self.other), str(link))
        try:
            with self.assertRaises(Problem):
                configure(project, (str(self.root/'app.exe'),))
            self.assertEqual(list(self.other.iterdir()), [])
            self.assertEqual(list(project.iterdir()), [link])
        finally:
            link.rmdir()

    def test_hardlinked_database_and_sidecars(self):
        for name in ('agent.db', 'agent.db-wal', 'agent.db-shm', 'agent.db-journal', 'executor.lock'):
            with self.subTest(name=name):
                target = self.other/name
                target.touch()
                link = self.data/name
                os.link(target, link)
                try:
                    with self.assertRaises(Problem) as exc:
                        Store(self.runtime)
                    self.assertEqual(exc.exception.code, 'unsafe_path')
                    self.assertEqual(target.stat().st_size, 0)
                finally:
                    link.unlink(missing_ok=True)

    def test_refuse_remote_or_relative(self):
        for path in ('../user', 'ordinary/file', r'\\example.invalid\share\x', r'\\?\C:\temp\file'):
            with self.assertRaises(Problem):
                check_local(Path(path))

    def test_default_receipt_does_not_disclose_windows_account(self):
        profile = self.root / 'synthetic-profile'
        output = profile / 'Downloads' / '链接解析下载器' / 'AI 下载'
        path = output / '下载 - 测试' / '视频.mp4'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'local')
        private = {'path': str(path), '_stamp': identity(path)}
        with patch.object(Path, 'home', return_value=profile):
            report, = verify_files([dict(private)])
            self.assertEqual(report['availability'], 'available')
            self.assertEqual(report['path'], r'%USERPROFILE%\Downloads\链接解析下载器\AI 下载\下载 - 测试\视频.mp4')
            self.assertNotIn('synthetic-profile', str(report))
        with patch.object(Path, 'home', return_value=self.root / 'someone-else'):
            # 保存在用户文件夹以外（别的盘）时照实给出位置，不然找不到文件
            report, = verify_files([dict(private)])
            self.assertEqual((report['availability'], report['path']), ('available', str(path)))


class Delivery(unittest.TestCase):
    """文件下好了，正好被别的程序开着（杀毒软件、搜索索引、同步盘）：Windows 不让改名"""
    KEY = 'd_0123456789'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='ld 成品 ')))
        (self.root / 'db').mkdir()
        self.out = self.root / 'out'
        self.store = Store(Runtime(self.root / 'db', self.out, ()))
        self.execute("INSERT INTO jobs(id,selection,status,created,updated,expires) VALUES(?,'x','running',0,0,0)", self.KEY)

    def execute(self, sql, *args):
        with self.store.db(True) as db:
            return db.execute(sql, args).fetchall()

    def staged(self):
        stage = Stage(self.store, self.KEY)
        self.addCleanup(stage.close)
        path = stage.ready / '视频.mp4'
        with stage.create(path) as f:
            f.write(b'finished video')
        stage.add(path, dict(kind='video'))
        return stage, path

    def held(self, path, seconds=None):
        f = open(path, 'rb')
        self.addCleanup(f.close)
        if seconds:
            timer = threading.Timer(seconds, f.close)
            timer.start()
            self.addCleanup(timer.join)
        return f

    def job(self):
        row, = self.execute('SELECT * FROM jobs')
        return row, verify_files(unseal(row['result']))

    def test_briefly_occupied(self):
        stage, path = self.staged()
        self.held(path, .5)
        stage.publish('样品')
        stage.close()
        self.assertEqual((self.out / '下载 - 样品' / '视频.mp4').read_bytes(), b'finished video')
        self.assertEqual([p.name for p in self.out.iterdir()], ['下载 - 样品'])
        row, files = self.job()
        self.assertEqual((row['status'], row['message'], files[0]['availability']), ('completed', '', 'available'))

    def test_occupied_all_the_time(self):
        """一直改不了名：文件是完整的，就在原处交付，说清楚在哪。不能删掉让用户重新下"""
        stage, path = self.staged()
        held = self.held(path)
        with patch.object(output, 'WAITS', (.01, .01)):
            stage.publish('样品')
        held.close()
        row, files = self.job()
        self.assertEqual((row['status'], row['code'], files[0]['availability']), ('completed', 'occupied', 'available'))
        self.assertIn('占着', row['message'])
        self.store.reconcile()                      # 没来得及收尾就断电，下次收拾现场也不能把它当成半成品清掉
        self.assertEqual(path.read_bytes(), b'finished video')
        stage.close()
        self.assertEqual(path.read_bytes(), b'finished video')
        self.assertFalse(self.execute('SELECT * FROM staging'))
        self.assertFalse((self.out / '下载 - 样品').exists())

    def test_very_deep_download_folder(self):
        """下载文件夹很深：标题少写几个字，整个路径不超过 Windows 的上限。实在太深就直说，不能下完了才发现打不开"""
        for length in (150, 199, 201):
            self.out = self.root / 'o'
            while len(str(self.out)) < length:
                left = length - len(str(self.out)) - 1
                self.out /= 'd' * (left if left <= 40 else 38)
            store = Store(Runtime(self.root / 'db', self.out, ()))
            with self.subTest(length=length):
                if length > 200:
                    with self.assertRaises(Problem) as caught:
                        Stage(store, self.KEY)
                    self.assertIn('路径太长', str(caught.exception))
                    continue
                stage = Stage(store, self.KEY)
                self.addCleanup(stage.close)
                with stage.create(stage.ready / '图片_01.jpeg') as f:
                    f.write(b'picture')
                stage.add(stage.ready / '图片_01.jpeg', dict(kind='image'))
                stage.publish('很长的标题' * 12)
                saved, = self.out.rglob('*.jpeg')
                self.assertLessEqual(len(str(saved)), 259)
                self.assertEqual((saved.read_bytes(), self.job()[1][0]['availability']), (b'picture', 'available'))
                self.assertGreater(len(saved.parent.name), 25)

    def test_picture_briefly_occupied(self):
        stage = Stage(self.store, self.KEY)
        self.addCleanup(stage.close)
        transfer = worker.Transfer(self.store, self.KEY)
        transfer.stage = stage

        def check(_runtime, path):
            self.held(path, .5)
            return 'png', dict(kind='image')
        with patch.object(worker.Transfer, 'copy', lambda _self, _source, f, *_: f.write(b'picture')), \
                patch.object(worker, 'check_image', check):
            transfer.image({}, '图片_01')
        self.assertEqual((stage.ready / '图片_01.png').read_bytes(), b'picture')

    def test_products_get_the_folders_permissions(self):
        """下载文件夹共享给电视、别的账户时，AI 下的文件也要能打开，和软件自己下的一样"""
        def acl(path):          # 先写文件名，后面才是权限。英文 Windows 打不出中文名，只能比后面的
            text = subprocess.run(['icacls', path], capture_output=True, creationflags=NO_WINDOW, check=True).stdout
            return [line.strip() for line in text.decode('mbcs', 'replace').split('.mp4 ', 1)[1].splitlines()[:-1] if line.strip()]
        self.out.mkdir()
        subprocess.run(['icacls', self.out, '/grant', '*S-1-1-0:(OI)(CI)RX'], capture_output=True,
                       creationflags=NO_WINDOW, check=True)                                 # 所有人可读
        stage, _path = self.staged()
        self.assertRegex(stage.work.name, r'^\.work-01234567-\w{8,}$')
        stage.publish('样品')
        plain = self.out / '平常下的.mp4'
        plain.write_bytes(b'x')
        self.assertTrue(any(line.endswith('(RX)') for line in acl(plain)))                 # 真的读到了刚才给的
        self.assertEqual(acl(self.out / '下载 - 样品' / '视频.mp4'), acl(plain))


class Pieces(Harness):
    """YouTube 的文件一次 10 MB 地要，整个一次要会被限速。这里换成认本机的网站，每次 128 KB"""

    def fetch(self, route, *, sliced=True, **source):
        body = self.site.media[route]
        if span := source.get('span'):
            first, last = map(int, span[6:].split('-'))
            body = body[first:last+1]
        self.runtime.home.mkdir(exist_ok=True)
        store = Store(self.runtime)
        with store.db(True) as db:
            db.execute("INSERT OR REPLACE INTO jobs(id,selection,status,created,updated,expires) VALUES('d_1','x','running',0,0,0)")
        source = dict(url=self.site.origin + route, filesize=len(body), etag=f'"{self.site.version}"', head_size=99,
                      head_sha256=hashlib.sha256(body[:99]).hexdigest()) | source
        self.site.requests.clear()
        transfer, out = worker.Transfer(store, 'd_1'), io.BytesIO()
        with patch.object(worker, 'SLICE', 128 * 1024), patch.object(worker, 'RESERVE_BYTES', 1 << 40), \
                patch.object(worker, 'urlsplit', lambda url: SimpleNamespace(hostname='r1.googlevideo.com' if sliced else 'example.org')):
            try:
                transfer.copy(source, out, '下载中')
            except Problem as exc:
                return exc.code, str(exc)
        self.assertEqual(out.getvalue(), body)
        self.assertEqual(transfer.received, len(body))
        return self.site.requests[route, True], self.site.requests[route, False]

    def test_big_files_come_in_pieces(self):
        body = self.site.media['/high.mp4']
        times = -(-len(body) // (128 * 1024))
        self.assertGreater(times, 2)
        self.assertEqual(self.fetch('/high.mp4'), (times, 0))
        self.assertEqual(self.fetch('/high.mp4', sliced=False), (0, 1))
        self.assertEqual(self.fetch('/1.png'), (0, 1))                          # 小文件一次要完
        self.assertEqual(worker.slices(dict(url='https://r1.googlevideo.com/a', filesize=25 * 1024**2)),
                         ['bytes=0-10485759', 'bytes=10485760-20971519', 'bytes=20971520-26214399'])
        for source in (dict(filesize=0), dict(filesize=99 * 1024**2, span='bytes=5-9'), dict(filesize=10 * 1024**2)):
            self.assertEqual(worker.slices(dict(source, url='https://r1.googlevideo.com/a')), [source.get('span', '')])
        self.assertEqual(worker.slices(dict(url='https://googlevideo.com.example.org/a', filesize=99 * 1024**2)), [''])

    def test_pieces_that_do_not_fit(self):
        """中途网站换了文件、给错了位置：停下来，不能拼出一个坏的"""
        self.site.wrong_range.add('/high.mp4')
        self.addCleanup(self.site.wrong_range.discard, '/high.mp4')
        self.assertEqual(self.fetch('/high.mp4')[0], 'range')
        self.site.wrong_range.discard('/high.mp4')
        version, real = self.site.version, worker.Transfer.report

        def swap(transfer, *args, **kwargs):
            if transfer.received >= 128 * 1024:
                self.site.version = version + 1
            return real(transfer, *args, **kwargs)
        self.addCleanup(setattr, self.site, 'version', version)
        with patch.object(worker.Transfer, 'report', swap):
            self.assertEqual(self.fetch('/high.mp4')[0], 'changed')

    def shaky(self, drops, waits=(0, 0, 0), route='/high.mp4', **source):
        self.site.drops.clear()
        self.site.drops.update(drops)
        self.addCleanup(self.site.drops.clear)
        with patch.object(worker, 'AGAIN', waits):
            return self.fetch(route, **source)

    def test_line_that_drops_for_a_moment(self):
        """没连上、回 503、给到一半断了：从断的地方接着要，一次掉线不能让整个任务从头下"""
        times = -(-len(self.site.media['/high.mp4']) // (128 * 1024))
        self.assertEqual(self.shaky({1: 'gone', 3: 503, 5: 'half', 6: 'gone'}), (times + 4, 0))
        self.assertEqual(self.shaky({times: 'half'}), (times + 1, 0))
        self.assertFalse(self.site.drops)
        whole = dict(sliced=False)
        self.assertEqual(self.shaky({1: 'half', 2: 'half', 3: 503}, **whole), (3, 1))
        for source in (dict(filesize=None, etag=None), dict(span='bytes=1000-299999'), dict(span='bytes=1000-299999', etag=None)):      # 清单里的一片
            with self.subTest(source=source):
                self.assertEqual(sum(self.shaky({1: 'half', 2: 'gone'}, **whole, **source)), 3)

    def test_line_that_stays_down(self):
        """一直连不上：试几次就停。网站说不行的只要一次，再要也一样"""
        down = {n: 'gone' for n in range(2, 9)}
        self.assertEqual(self.shaky(down)[0], 'network')
        self.assertEqual(self.site.requests['/high.mp4', True], 5)
        self.assertEqual(self.shaky(down | {1: 'gone'}, waits=(0,) * 5)[0], 'network')
        self.assertEqual(self.site.requests['/high.mp4', True], 3)                  # 一点都还没收到，多半是根本连不上，早点说
        for status, code in ((403, 'access'), (429, 'access'), (404, 'http')):
            with self.subTest(status=status):
                self.assertEqual(self.shaky({2: status})[0], code)
                self.assertEqual(self.site.requests['/high.mp4', True], 2)

    def test_cancel_while_waiting_to_continue(self):
        real, begun = worker.Transfer.stopped, time.monotonic()
        with patch.object(worker.Transfer, 'stopped', lambda t: self.site.requests['/high.mp4', True] >= 2 or real(t)), \
                self.assertRaises(InterruptedError):
            self.shaky({2: 'gone'}, waits=(30,))
        self.assertLess(time.monotonic() - begun, 5)

    def test_server_that_cannot_continue(self):
        """不让从半路接着要的网站：收得不多就从头再来，前面收的不能留在文件里。收了很多的才算没下成"""
        self.addCleanup(self.site.whole_only.clear)
        self.addCleanup(self.site.chunked.clear)
        self.site.whole_only.update(('/1.png', '/high.mp4'))
        self.assertEqual(self.shaky({1: 'half'}, route='/1.png'), (1, 2))
        self.assertEqual(self.shaky({1: 'half'}, route='/1.png', etag=None, filesize=None), (1, 2))
        self.assertEqual(self.shaky({1: 'half'}, sliced=False)[0], 'incomplete')
        self.site.chunked.add('/1.png')         # 连多大都不说，断了看得出来，也从头再来
        self.assertEqual(self.shaky({1: 'half', 2: 'half'}, route='/1.png', filesize=None), (0, 3))
        self.assertEqual(self.shaky({n: 'half' for n in range(1, 9)}, route='/1.png', filesize=None)[0], 'incomplete')
        self.assertEqual(sum(self.site.requests.values()), 4)

    def test_connection_that_crawls(self):
        """没断，但是一秒只给几个字节：换一条接着要。换了几条都这样，就是线路慢，随它"""
        with patch.object(worker, 'CRAWL', (.3, 1000)):
            self.assertEqual(self.shaky({1: 'drip', 2: 'drip'}, sliced=False), (2, 1))
            self.assertEqual(self.shaky({1: 'drip'}, route='/1.png'), (1, 1))
            with patch.object(worker, 'CRAWL', (.3, 1 << 40)):
                self.site.delay, delay = .2, self.site.delay
                self.addCleanup(setattr, self.site, 'delay', delay)
                self.site.packet, packet = 400000, self.site.packet
                self.addCleanup(setattr, self.site, 'packet', packet)
                self.assertEqual(self.fetch('/slow.mp4', sliced=False)[1], 1)

    def test_slow_for_a_while_without_a_size(self):
        """网站没说多大、中间又慢了一阵：不能把收到的一半当成全部"""
        self.addCleanup(self.site.chunked.clear)
        self.site.chunked.add('/high.mp4')
        with patch.object(worker, 'CRAWL', (.3, 1000)):
            for source in (dict(filesize=None), dict(filesize=None, etag=None, head_size=0)):
                with self.subTest(source=source):
                    self.assertEqual(self.shaky({1: 'crawl'}, sliced=False, **source), (0, 1))

    def test_rare_codes_for_a_dead_network(self):
        """系统报的断网错误码有几种 Python 不算 ConnectionError：一样接着下，不能说成磁盘出错"""
        real, me = socket.socket.recv_into, threading.current_thread()
        for code in worker.GONE if hasattr(worker, 'GONE') else (10050,):
            with self.subTest(code=code):
                script = iter((0, 0, 0, code))

                def recv_into(sock, *args):
                    if threading.current_thread() is me and (error := next(script, 0)):
                        raise OSError(None, '', None, error)
                    return real(sock, *args)
                with patch.object(socket.socket, 'recv_into', recv_into):
                    self.assertEqual(self.shaky({}, sliced=False), (1, 1))

    def test_server_that_ignores_pieces(self):
        with patch.object(worker, 'slices', lambda source: ['', 'bytes=131072-262143']):       # 第一次就整个给了
            self.assertEqual(self.fetch('/high.mp4'), (0, 1))

    def test_address_that_expired(self):
        """下载地址放久了会失效，网站回的是 401、403：要说重新解析，不能让人以为这个作品不给下"""
        self.addCleanup(self.site.reject_full.clear)
        for status in (401, 403):
            self.site.reject_full['/1.png'] = status
            code, message = self.fetch('/1.png')
            self.assertEqual(code, 'access')
            self.assertIn('重新解析', message)
            self.assertIn(str(status), message)


class Integrity(Harness):
    async def test_reconnect_does_not_follow_redirected_output(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            job = await self.call(client, 'start_download', **self.choice(doc, height=1080))
            await self.finished(client, job)
        link, other = self.root/'files', self.root/'archived'
        link.rename(other)
        _winapi.CreateJunction(str(other), str(link))
        try:
            async with self.client() as client:
                result = await self.call(client, 'get_status', job_id=job['job_id'])
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['files'][0]['availability'], 'unverified')
                self.assertIn('notice', result)
                retry = await self.call(client, 'start_download', **self.choice(doc, height=1080))
                self.assertTrue(retry['duplicate'])
                second = await self.call(client, 'start_download', **self.choice(doc, kind='mp3'))
                self.assertEqual(second['code'], 'unsafe_path')
                self.assertEqual(len(list(other.iterdir())), 1)
        finally:
            link.rmdir()

    async def test_junction_cannot_redirect_download(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            link = self.root/'files'
            elsewhere = self.root/'foreign'
            elsewhere.mkdir()
            _winapi.CreateJunction(str(elsewhere), str(link))
            try:
                job = await self.call(client, 'start_download', **self.choice(doc))
                self.assertEqual(job.get('code'), 'unsafe_path', job)
                self.assertFalse(self.execute('SELECT id FROM jobs'))
                self.assertFalse(list(elsewhere.iterdir()))
                self.assertEqual(self.site.requests['/high.mp4', False], 0)
            finally:
                link.rmdir()

    async def test_cover_receipt_and_execution_notice(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            self.assertFalse(doc['app_open'])
            self.assertIn('没有打开', doc['notice'])
            self.enterContext(self.desktop())
            doc = await self.inspect(client)
            self.assertTrue(doc['app_open'])
            self.assertNotIn('notice', doc)
            opts = self.choice(doc, height=1080, cover=True)
            job = await self.wait_job(client, await self.call(client, 'start_download', **opts))
            self.assertEqual(job['status'], 'completed')
            total = len(self.site.media['/high.mp4']) + len(self.site.media['/1.png'])
            self.assertEqual(job['bytes_received'], total)
            self.assertEqual(job['total_bytes'], total)

    async def test_encrypted_catalog_does_not_contain_routing_data(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            catalog, = self.execute('SELECT data FROM offers')
            blob, = catalog
            self.assertNotIn(b'sample-secret', blob)
            self.assertNotIn(self.site.origin.encode(), blob)
            self.assertNotIn(doc['items'][0]['item_id'].encode(), blob)
            self.assertNotIn(b'sample-secret', self.database.read_bytes())
