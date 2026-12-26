"""下载任务、文件归属、谷歌云盘和打包。"""
import contextlib
import hashlib
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from testkit import PROGRAMS, needs, needs_program, net_drive, ROOT, unplugged
from app import core, gdrive, task_store
from .support import core_settings
from . import _TMP


@unittest.skipUnless(os.name == 'nt', 'Windows 文件权限')
class OutputPermissionsTest(unittest.TestCase):
    @staticmethod
    def permissions(path):
        import ctypes as c
        api = c.windll.advapi32
        data = c.create_string_buffer(65536)
        if not api.GetFileSecurityW(str(path), 4, data, len(data), c.byref(c.c_ulong())):
            raise c.WinError()
        control = c.c_ushort()
        if not api.GetSecurityDescriptorControl(data, c.byref(control), c.byref(c.c_ulong())):
            raise c.WinError()
        return control.value & 0x1000, data.raw   # SE_DACL_PROTECTED、完整的访问控制表

    @needs_program('ffmpeg')
    def test_rendered_files_inherit(self):
        from pathlib import Path
        from uuid import uuid4
        from app import danmaku, gif
        # 测试沙盒本身就是 mkdtemp，不能拿它当普通的下载目录。
        folder = Path(tempfile.gettempdir()) / uuid4().hex
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        ff = PROGRAMS['ffmpeg']
        src, ass = folder / 'src.mp4', folder / 'test.ass'
        ass.write_text(danmaku.to_ass([], 160, 120), encoding='utf-8')
        subprocess.run([ff, '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x120:duration=0.3', src], check=True)
        original = src.read_bytes()
        protected, expected = self.permissions(ass)
        self.assertFalse(protected)
        mkdir = os.makedirs

        def deny(path, *args, **kwargs):
            if Path(path).parent == folder:
                raise PermissionError()
            return mkdir(path, *args, **kwargs)

        for fallback in (False, True):
            for ext in ('gif', 'mp4'):
                with self.subTest(ext=ext, fallback=fallback), mock.patch('os.makedirs', deny if fallback else mkdir):
                    dst = folder / f'成品{fallback}.{ext}'
                    if ext == 'gif':
                        gif.make(ff, src, dst)
                    else:
                        danmaku.burn(ff, src, ass, dst)
                    self.assertEqual(src.read_bytes(), original)
                    self.assertGreater(dst.stat().st_size, 0)
                    protected, acl = self.permissions(dst)
                    self.assertFalse(protected)
                    self.assertTrue(acl == expected, '成品的权限与旁边的新文件不同')


class SidecarTest(unittest.TestCase):
    def test_only_generated_attachments(self):
        d = tempfile.mkdtemp(dir=_TMP)
        names = ['Ep.1.mp4', 'Ep.1.jpg', 'Ep.1.zh-Hans.srt', 'Ep.1.danmaku.ass', 'Ep.1.danmaku.xml',
                 'Ep.1.5 特别篇.mp4', 'Ep.1.5 特别篇.jpg', 'Ep.1.笔记.txt', 'Ep.1.notes.txt', 'Ep.1.mp4.part']
        for n in names:
            open(os.path.join(d, n), 'wb').close()
        got = [os.path.basename(p) for p in gdrive.sidecars(os.path.join(d, 'Ep.1.mp4'))]
        self.assertEqual(got, ['Ep.1.danmaku.ass', 'Ep.1.danmaku.xml', 'Ep.1.jpg', 'Ep.1.zh-Hans.srt'])


class _FakeDrive:
    def __init__(self, remote):
        self.auth = types.SimpleNamespace(email="a@example.invalid", logged_in=True)
        self.remote = remote          # [{'id', 'size', 'md5Checksum'}]
        self.uploads = 0

    def ensure_folder(self, parts):
        return 'folder'

    def _list(self, name, parent, folder=False):
        return self.remote

    def find_same(self, *a, **k):
        return gdrive.Drive.find_same(self, *a, **k)

    def start_upload(self, path, parent, name):
        return 'session'

    def upload(self, path, session, progress, cancelled):
        self.uploads += 1
        return 'new-id'


class TaskEventsTest(unittest.TestCase):
    def test_once_and_only_for_the_selected_account(self):
        from app import task_events
        h = mock.Mock(history=None, _batch_done=0)
        h.settings.notify_done = False
        h.cloud_account.return_value = 'A'
        t = types.SimpleNamespace(id=1, status=core.RUNNING, cloud=True, cloud_account='A', filepath='x')
        previous = {}

        def changed(task, prev):
            task_events.on_status_changed(h, task, prev, None)

        def update(status):
            t.status = status
            task_events.advance(previous, t, changed)
        update(core.RUNNING)
        update(core.DONE)
        update(core.DONE)
        update(core.EXISTS)
        h.cloud_upload_task.assert_called_once_with(t)
        self.assertEqual(h._batch_done, 1)
        h.cloud_account.return_value = 'B'
        update(core.PAUSED)
        update(core.DONE)
        h.cloud_upload_task.assert_called_once_with(t)
        self.assertEqual(h._batch_done, 2)
        self.assertEqual(h._tasks_save_timer.start.call_count, 5)


class UploaderDedupTest(unittest.TestCase):
    def _run(self, remote_md5):
        d = tempfile.mkdtemp(dir=_TMP)
        path = os.path.join(d, 'v.mp4')
        with open(path, 'wb') as f:
            f.write(b'new!')
        drive = _FakeDrive([{'id': 'old-id', 'size': '4', 'md5Checksum': remote_md5}])
        up = gdrive.Uploader(drive, workers=0)
        up._persist = lambda: None
        recycled = []
        orig = gdrive.to_recycle_bin
        gdrive.to_recycle_bin = lambda p: recycled.append(p) or True
        try:
            j = {'path': path, 'account': gdrive.account_key(drive.auth), 'identity': gdrive._identity(path),
                 'folder': ['a'], 'size': 4, 'session': '', 'keep_local': False, 'state': 'running',
                 'done': 0}
            up._run(j)
        finally:
            gdrive.to_recycle_bin = orig
        return drive, j, recycled, up, path

    def test_same_name_size_but_different_content_is_uploaded(self):
        drive, j, recycled, _, _ = self._run(hashlib.md5(b'old!').hexdigest())
        self.assertEqual(drive.uploads, 1)
        self.assertEqual(j['file_id'], 'new-id')
        self.assertEqual(len(recycled), 1)          # 真传上去了，才按设置回收本地文件

    def test_identical_content_skips_upload(self):
        drive, j, recycled, _, _ = self._run(hashlib.md5(b'new!').hexdigest())
        self.assertEqual(drive.uploads, 0)
        self.assertEqual(j['file_id'], 'old-id')

    def test_replaced_file_is_not_considered_uploaded(self):
        _, _, _, up, path = self._run(hashlib.md5(b'new!').hexdigest())
        self.assertIsNotNone(up.uploaded_info(path))
        with open(path, 'wb') as f:
            f.write(b'a newer, longer version')
        self.assertIsNone(up.uploaded_info(path))


class TaskStoreTest(unittest.TestCase):
    def test_skipped_segments_survive_a_restart(self):
        """跳过了两片以后关掉软件，再打开接着下完：还是要告诉用户缺了多少。旧版本存的文件里没有这一项，也能读"""
        opt = core.QualityOption('1080p', '1080p', 'v', 'video', streams=[('v', 1)])
        info = {'id': 'v1', 'title': '测试', 'webpage_url': 'http://x/v', 'formats': [{'format_id': 'v', 'url': 'http://x/v'}]}
        t = core.DownloadTask(core.ParsedVideo(url='http://x/v', info=info, title='测试', platform='网页', duration=60, uploader='',
                                               options=[opt]), opt, _TMP)
        t.status = core.PAUSED
        t._frag.seen('v.mp4', 30)
        t._frag.missing.update({('v.mp4', 12): 'gone', ('v.mp4', 20): 'gone'})
        items = json.loads(json.dumps(task_store._snapshot([t])))
        path = os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')
        for old in (False, True):
            if old:
                items[0].pop('skipped')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(items, f)
            with mock.patch.object(task_store, 'PATH', path):
                back, = task_store.load()
            self.assertEqual(back._frag.note(60), '' if old else '服务器上缺了 2 小段视频（约 4 秒），已跳过')

    def test_estimated_size_survives_a_restart(self):
        """分片的视频总大小是边下边估的，带小数：关掉软件再打开，大小还在，也不会说任务列表坏了。2.9.2 存下的小数也认"""
        opt = core.QualityOption('1080p', '1080p', 'v', 'video', streams=[('v', 0)])
        info = {'id': 'v1', 'title': '测试', 'webpage_url': 'http://x/v', 'formats': [{'format_id': 'v', 'url': 'http://x/v'}]}
        t = core.DownloadTask(core.ParsedVideo(url='http://x/v', info=info, title='测试', platform='网页', duration=60, uploader='',
                                               options=[opt]), opt, _TMP)
        manager = core.DownloadManager(core_settings, lambda _t: None, lambda *a: None)
        t.status = core.RUNNING
        manager._on_progress(t, {'status': 'downloading', 'downloaded_bytes': 1000, 'total_bytes_estimate': 3419378.4,
                                 'info_dict': {'format_id': 'v'}})
        t.status = core.PAUSED
        items = json.loads(json.dumps(task_store._snapshot([t])))
        self.assertEqual((items[0]['downloaded'], items[0]['total']), (1000, 3419378))
        for total in (3419378, 3419378.4):
            path = os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')
            items[0]['total'] = total
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(items, f)
            with mock.patch.object(task_store, 'PATH', path):
                back, = task_store.load()
            self.assertEqual((back.downloaded, back.total, type(back.total)), (1000, 3419378, int))
            self.assertEqual(os.listdir(os.path.dirname(path)), ['tasks.json'])

    def test_place_cannot_be_opened(self):
        """打开软件时保存位置在、可是打不开（没联网的 NAS、没解锁的 BitLocker 盘）：任务和它的登记都还在，盘好了能接着下。
        原来整个任务没了，存盘的文件跟着也被盖掉"""
        from pathlib import Path
        opt = core.QualityOption('1080p', '1080p', 'v', 'video')
        disk = Path(tempfile.mkdtemp(dir=_TMP)) / 'disk'
        tasks = []
        for name in ('a', 'b'):
            info = {'id': name, 'title': name, 'formats': [{'format_id': 'v', 'url': 'http://x/v'}]}
            folder = disk if name == 'a' else disk.with_name('local')
            folder.mkdir()
            t = core.DownloadTask(core.ParsedVideo('http://x/v', info, name, '网页', 0, '', [opt]), opt, str(folder))
            t.status, t._expected_name = core.PAUSED, str(folder / 'v.mp4')
            part = Path(t.files.temp(t._expected_name) + '.part')
            part.write_bytes(b'half')
            t.files.remember(str(part))
            tasks.append(t)
        with mock.patch.object(task_store, 'PATH', str(disk.with_name('tasks.json'))):
            task_store.save(tasks)
            for code in (0, 53, 1231, 64, 121, 1117, -2144272384):
                with self.subTest(code=code):
                    with unplugged(disk, code):
                        self.assertEqual(task_store.save(task_store.load()), 2)     # 打开以后软件自己会存一次
                    back = task_store.load()
                    self.assertEqual([(t.video.title, t.files.temp(t._expected_name)) for t in back],
                                     [(t.video.title, t.files.temp(t._expected_name)) for t in tasks])

    def test_canceled_never_comes_back(self):
        """点了取消、下载线程还没停下来就关软件：下次打开不再出现，半成品也清掉。原来会以「已暂停」回来"""
        from pathlib import Path
        d = Path(tempfile.mkdtemp(dir=_TMP))
        with mock.patch.object(task_store, 'PATH', str(d / 'tasks.json')):
            tasks = []
            for i in range(3):
                info = {'id': str(i), 'title': 't', 'formats': [{'format_id': 'v', 'url': 'https://example.invalid/v.mp4'}]}
                opt = core.QualityOption('1080P', '1080P', 'v', 'video')
                t = core.DownloadTask(core.ParsedVideo('https://example.invalid/', info, 't', '网页', 0, '', [opt]), opt, str(d))
                t._expected_name = str(d / f'{i}.mp4')
                part = Path(t.files.temp(t._expected_name) + '.part')
                part.write_bytes(b'half')
                t.status = core.RUNNING
                t._settled.clear()
                tasks.append((t, part))
            (gone, half), (kept, mine), (late, other) = tasks
            gone._stop, kept._stop, late._stop = 'cancel', 'pause', 'cancel'
            late.status = core.FAILED           # 还没来得及取消就失败了的，列表里还在，下次打开也要在
            for t, _ in tasks:
                t.files.collect()
            task_store.save([gone, kept, late])
            self.assertEqual([t.video.info['id'] for t in task_store.load()], ['1', '2'])
            self.assertEqual((half.exists(), half.parent.exists(), mine.exists(), other.exists()), (False, False, True, True))

            def stopped():                      # 来得及停下来的：等它自己收拾完，不写进去
                time.sleep(0.1)
                gone.status = core.CANCELED
                gone._settled.set()
            threading.Thread(target=stopped).start()
            self.assertEqual(task_store.save([gone]), 0)

    def test_older_snapshot_cannot_overwrite_newer(self):
        old_path = task_store.PATH
        task_store.PATH = os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')
        try:
            old_seq = task_store._next_seq()        # 后台线程先拿到旧快照……
            new_seq = task_store._next_seq()
            task_store._write([{'id': 'new'}], new_seq)     # ……退出时的同步保存先写完
            task_store._write([{'id': 'old'}], old_seq)     # 旧快照这时才拿到文件锁
            with open(task_store.PATH, encoding='utf-8') as f:
                self.assertEqual(json.load(f), [{'id': 'new'}])
        finally:
            task_store.PATH = old_path


@needs('yt_dlp')
class GalleryCancelTest(unittest.TestCase):
    """图文的图直接存进用户的文件夹：取消时只能删这个任务自己新下的"""

    def setUp(self):
        from pathlib import Path
        self.dest = Path(tempfile.mkdtemp(dir=_TMP))
        self.text, self.bad, self.stop_at = b'old', (), 0       # text 为空：图里写的是哪一篇的
        self.asked, self.gate, self.lock, self.history = [], None, threading.Lock(), None
        self.manager = core.DownloadManager(core_settings, lambda t: None, lambda *_: None)
        self.enterContext(mock.patch.object(core, 'fetch_file', self.fetch))

    def fetch(self, _ydl, urls, _headers, path, on_bytes, _stopped):
        post, i = re.search(r'(\w+)/(\d+)\b', urls[0]).groups()
        i = int(i)
        self.asked.append(i)
        if self.gate:
            self.gate.wait(20)
        if i in self.bad:
            raise OSError('HTTP Error 404: Not Found')
        if self.stop_at and i >= self.stop_at:              # 前面几张都下好了，用户这时候点了取消
            until, new = time.monotonic() + 5, 0
            while time.monotonic() < until and new < self.stop_at - 1:
                time.sleep(0.01)
                with self.lock:                             # 正看着的文件，Windows 上别的线程换不掉
                    new = sum(b'new' in p.read_bytes() for p in self.dest.rglob('*.jpg'))
            self.task._stop = 'cancel'
            raise core._Stopped()
        with self.lock:
            with open(path + '.part', 'wb') as f:
                f.write(self.text or post.encode())
            os.replace(path + '.part', path)
        on_bytes(3)
        return 3, path

    def make(self, post='g1', count=8, title='旅行', wait=True, info=None, live=False, **k):
        info = info or {'id': post, 'title': title, 'vd_gallery': [
            {'url': f'https://example.invalid/{post}/{i}.jpg', 'ext': 'jpg', 'live': live and {'url': f'https://example.invalid/{post}/{i}.mp4'}} for i in range(1, count + 1)]}
        opt, title = core.gallery_options(info)[0], info['title']
        self.task = core.DownloadTask(core.ParsedVideo(f'https://example.invalid/{post}', info, title, '网页', 0, '', [opt]), opt, str(self.dest))
        for name, value in k.items():
            setattr(self.task, name, value)
        self.manager.add(self.task)
        return self.settle(self.task) if wait else self.task

    def settle(self, task):
        task._settled.wait(20)
        if self.history and task.status in (core.DONE, core.EXISTS):        # 和 task_events.py 一样，「已存在」的也记
            self.history.add(task)
        return task

    def again(self, task):
        """点「重试」「继续」"""
        self.manager.resume(task)
        return self.settle(task).status

    def open_history(self, path):
        """和打开软件时一样，接上历史库"""
        from app.history import History
        self.history = History(str(path))
        self.addCleanup(self.history.conn.close)
        self.manager.places, self.manager.placed = self.history.places, self.history.placed

    def reopen(self):
        """关掉软件再打开：没下完的任务从存盘文件里读回来"""
        with mock.patch.object(task_store, 'PATH', os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')):
            task_store.save(self.manager.tasks)
            self.manager.tasks[:] = task_store.load()
        return self.manager.tasks

    def left(self):
        return {int(p.stem[-2:]): p.read_bytes().decode() for p in self.dest.rglob('*.jpg')}

    def test_redownload_then_cancel(self):
        """「重新下载」下到一半取消：以前就有的图一张都不能少。原来 8 张只剩 3 张"""
        self.assertEqual(self.make().status, core.DONE)
        next(self.dest.rglob('*_02.jpg')).unlink()          # 这张用户自己删掉了：这次新下的，取消时删
        self.text, self.stop_at = b'new', 6
        self.assertEqual(self.make(overwrite=True).status, core.CANCELED)
        self.assertEqual(self.left(), {1: 'new', 3: 'new', 4: 'new', 5: 'new', 6: 'old', 7: 'old', 8: 'old'})

    def test_pictures_another_task_finished_with(self):
        """两个任务存进同一个文件夹，后一个用了前一个下好的图：它下完了，这几张就归它，前一个再取消也不能删"""
        self.bad = (5,)
        first = self.make()
        self.assertEqual((first.status, len(self.left())), (core.FAILED, 7))
        self.bad = ()
        self.assertEqual(self.make(pick=(4, 5, 6)).status, core.DONE)
        self.manager.cancel(first)
        self.assertEqual(set(self.left()), {4, 5, 6})

    def test_pictures_another_task_finished_with_while_unplugged(self):
        """打开软件时盘没插、插上以后后一个下完了：前一个再取消也不能删它的，关掉软件再打开以后取消也一样"""
        home = self.dest
        for later in (False, True):
            with self.subTest(later=later):
                disk = self.dest = home / f'disk{later}'
                disk.mkdir()
                self.manager.tasks.clear()
                self.bad = (4, 5, 6)
                self.assertEqual([self.make(count=6).status, self.make(count=6, pick=(2, 3, 4)).status], [core.FAILED] * 2)
                self.bad = ()
                with unplugged(disk):
                    first, second = self.reopen()
                self.assertEqual(self.again(second), core.DONE)
                if later:
                    first, = self.reopen()
                self.manager.cancel(first)
                self.assertEqual(set(self.left()), {2, 3, 4})       # 自己下的那张删了，归了后一个的都在

    def test_picture_both_tasks_were_writing(self):
        """两个任务同时下同一张：前一个先存好、下完了，后一个写完再取消，不能把前一个的删掉"""
        self.text = b'new'
        first, slow = self.make(), core.DownloadTask(self.task.video, self.task.option, str(self.dest))
        slow.files.release(p for p in map(str, self.dest.rglob('*.jpg')))
        for p in self.dest.rglob('*.jpg'):
            slow.files.remember(str(p))
        slow.files.cleanup()
        self.assertEqual((first.status, len(self.left())), (core.DONE, 8))

    def inside(self):
        """每个文件夹里都是谁的图：{'旅行': 'aaa', '旅行 (2)': 'bb'}。只有一张图的直接是文件"""
        out = {}
        for p in sorted(self.dest.rglob('*.jpg')):
            name = (p.stem if p.parent == self.dest else p.parent.name).replace(' [图文]', '')
            out[name] = out.get(name, '') + p.read_bytes().decode()
        return out

    def names(self):
        return sorted((str(p.relative_to(self.dest)).replace('\\', '/').replace(' [图文]', ''), p.read_bytes().decode()) for p in self.dest.rglob('*.jpg'))

    def test_same_title(self):
        """标题一样的几篇（日常打卡之类）：各存各的文件夹。原来都存进一个，后面几篇的图被当成下过了，还说「已完成」"""
        self.text = b'one'
        self.assertEqual(self.make('a', 3).status, core.DONE)
        self.text = b'two'
        self.assertEqual(self.make('b', 5).status, core.DONE)
        self.assertEqual(self.names(), [(f'旅行 (2)/旅行_0{i}.jpg', 'two') for i in range(1, 6)] + [(f'旅行/旅行_0{i}.jpg', 'one') for i in range(1, 4)])
        self.manager.tasks.clear()                              # 从列表里移除了，文件夹还在
        self.text = b'six'
        self.make('c', 2)
        self.assertEqual(self.names()[-5:-3], [('旅行 (3)/旅行_01.jpg', 'six'), ('旅行 (3)/旅行_02.jpg', 'six')])

    def test_same_title_one_picture(self):
        self.text = b'one'
        self.assertEqual(self.make('a', 1).status, core.DONE)
        self.text = b'two'
        self.assertEqual(self.make('b', 1).status, core.DONE)
        self.assertEqual(self.names(), [('旅行 (2).jpg', 'two'), ('旅行.jpg', 'one')])
        self.assertEqual([(t.status, os.path.basename(t.filepath)) for t in (self.make(p, 1) for p in 'ab')],       # 再点一次：还是自己那张
                         [(core.EXISTS, '旅行 [图文].jpg'), (core.EXISTS, '旅行 [图文] (2).jpg')])

    def test_same_title_picked_later(self):
        """同一篇接着补下别的几张、重新下载：还用它自己的文件夹，不管排在第几个；历史里的也认"""
        self.open_history(':memory:')

        def got(*a, **k):
            task = self.make(*a, **k)
            return os.path.relpath(task.filepath, self.dest).replace(' [图文]', '').replace('\\', '/')
        self.assertEqual([got('a', 3), got('b', 5, pick=(4,)), got('b', 5, pick=(1, 2)), got('b', 5, overwrite=True)],
                         ['旅行', '旅行 (2)/旅行_04.jpg', '旅行 (2)', '旅行 (2)'])
        self.assertEqual(len(self.names()), 3 + 5)
        self.manager.tasks.clear()
        shutil.rmtree(self.dest / '旅行 [图文]')                   # 前一篇的文件夹删掉了：也不搬到它那儿去，那个名字留给下一篇
        self.bad = (2,)
        half = self.make('c', 2)                                  # 用了那个名字的下到一半：接着下还在那儿
        self.bad = ()
        self.assertEqual([got('b', 5, pick=(3,)), self.again(half), got('c', 2), got('a', 3)], ['旅行 (2)', core.DONE, '旅行', '旅行 (3)'])

    def test_same_title_in_another_case(self):
        """标题只差大小写的两篇一起下：Windows 上是同一个文件夹，也要分开存。原来后下的把先下的盖掉，两个都显示完成"""
        self.text, self.gate = None, threading.Barrier(4)           # 两篇都定好了名字才开始写
        both = [self.make(post, 2, title, wait=False) for post, title in (('a', 'Good Morning'), ('b', 'Good morning'))]
        self.assertEqual([self.settle(t).status for t in both], [core.DONE] * 2)
        self.assertEqual(sorted(self.inside().values()), ['aa', 'bb'])

    def test_same_title_while_unplugged(self):
        """甲「旅行」早就下好了，盘没插时给同名的乙点了下载，插上再点重试：乙存进自己的文件夹。
        原来马上显示「已存在」，打开全是甲的图"""
        self.text, home = None, self.dest
        for count in (3, 1):
            with self.subTest(count=count):
                self.dest = home / f'disk{count}'
                self.dest.mkdir()
                self.make('a', count)
                self.manager.tasks.clear()
                with unplugged(self.dest):
                    task = self.make('b', count)
                self.assertEqual((task.status, self.again(task)), (core.FAILED, core.DONE))
                self.assertEqual(self.inside(), {'旅行': 'a' * count, '旅行 (2)': 'b' * count})

    @contextlib.contextmanager
    def version_2_9_2(self):
        """用 2.9.2 的办法下：不看名字是谁的，也不登记"""
        def place(_manager, task, paths, target):
            task._expected_name = target
            return paths
        self.open_history(':memory:')
        self.manager.tasks.clear()
        with mock.patch.object(core.DownloadManager, '_gallery_place', place):
            yield

    def had(self, post):
        """再点「下载」时会不会问「已经下载过了」"""
        return [h['exists'] for h in self.history.lookup({'id': post})]

    def test_same_title_left_by_2_9_2(self):
        """2.9.2 把同名的几篇存进了一个文件夹：没下完的，更新以后接着下要换到自己的文件夹。原来显示「已存在」，里面是别人的图"""
        self.text, home = None, self.dest
        for what, posts, want in (('甲下好了', (('a', 3, ()), ('b', 5, (5,))), {'旅行': 'aaab', '旅行 (2)': 'bbbbb'}),
                                  ('都没下完', (('a', 3, (3,)), ('b', 5, (5,))), {'旅行': 'aabb', '旅行 (2)': 'aaa', '旅行 (3)': 'bbbbb'}),
                                  ('乙补了甲缺的那张', (('a', 3, (2,)), ('b', 3, ())), {'旅行': 'aba', '旅行 (2)': 'aaa'}),
                                  ('只有一张图', (('b', 1, (1,)), ('a', 1, ())), {'旅行': 'a', '旅行 (2)': 'b'})):
            with self.subTest(what):
                self.dest = home / what
                self.dest.mkdir()
                with self.version_2_9_2():
                    for post, count, self.bad in posts:
                        self.make(post, count)
                self.bad = ()
                self.assertEqual([self.again(t) for t in self.reopen()], [core.DONE] * sum(bool(bad) for _, _, bad in posts))
                self.assertEqual(self.inside(), want)
        with self.subTest('乙补了甲缺的那张，更新以后先重新下载乙'):
            self.dest = home / '先乙'
            self.dest.mkdir()
            with self.version_2_9_2():
                for post, self.bad in (('a', (2,)), ('b', ())):
                    self.make(post, 3)
            half, = self.reopen()
            self.assertEqual((self.make('b', 3, overwrite=True).status, self.again(half)), (core.DONE, core.DONE))
            self.assertEqual(self.inside(), {'旅行': 'aba', '旅行 (2)': 'bbb', '旅行 (3)': 'aaa'})

    def test_x_posts_without_words(self):
        """X 上同一个作者没写字的几条图片，标题都叫「甲 的图片」：各存各的，同一条再点一次还认得自己那份。
        2.9.2 第二条显示「已存在」，一张都没下（议题 74）"""
        import yt_dlp
        from yt_dlp.extractor.twitter import TwitterIE
        from app import extractors
        extractors._patch_twitter()
        ie = TwitterIE(yt_dlp.YoutubeDL({'quiet': True}))

        def tweet(post, count):                 # 没写字时，接口给的文字是图片自己的短链接，每条不一样
            media = [{'type': 'photo', 'media_url_https': f'https://pbs.twimg.com/media/{post}/{i}.jpg'} for i in range(1, count + 1)]
            status = {'full_text': f'https://t.co/{post}', 'user': {'name': '甲', 'screen_name': 'jia'}, 'extended_entities': {'media': media}}
            with mock.patch.object(ie, '_call_graphql_api'), mock.patch.object(ie, '_graphql_to_legacy', return_value=status):
                return {**ie._real_extract(f'https://x.com/jia/status/20{ord(post)}'), 'extractor_key': 'Twitter'}
        self.text, home = None, self.dest
        for one, two in ((1, 1), (3, 3), (2, 4)):
            with self.subTest(one=one, two=two):
                self.dest = home / f'{one}-{two}'
                self.dest.mkdir()
                tasks = [self.make(info=tweet(*post)) for post in (('a', one), ('b', two), ('a', one), ('b', two))]
                self.assertEqual([t.status for t in tasks], [core.DONE, core.DONE, core.EXISTS, core.EXISTS])
                self.assertEqual([t.filepath for t in tasks[2:]], [t.filepath for t in tasks[:2]])
                self.assertEqual(self.inside(), {'甲 的图片': 'a' * one, '甲 的图片 (2)': 'b' * two})

    def test_same_title_recorded_by_2_9_2(self):
        """2.9.2 显示「已存在」的那篇其实没下，下载记录却写着存在前一篇那里。更新以后再下它：不能说下载过，存进自己的文件夹。
        原来先问「已经下载过了」，选「重新下载」就把前一篇的图盖掉"""
        self.text, home, had = None, self.dest, self.had
        for what, one, two, live in (('只有一张图', 1, 1, False), ('一样多', 3, 3, False), ('后一篇图更多', 3, 5, False),
                                     ('后一篇有实况视频', 3, 3, True), ('2.8 的，没有记是哪些图', 3, 3, False)):
            with self.subTest(what):
                self.dest = home / what
                self.dest.mkdir()
                with self.version_2_9_2():
                    self.assertEqual([self.make('a', one).status, self.make('b', two, live=live).status],
                                     [core.DONE, core.DONE if two > one or live else core.EXISTS])
                self.manager.tasks.clear()
                before = self.names()
                if what.startswith('2.8'):
                    self.history.conn.execute('UPDATE downloads SET meta=NULL')
                else:                                   # 前一篇的还是它自己的，不另存
                    self.assertEqual((self.make('a', one).status, self.names()), (core.EXISTS, before))
                self.assertEqual((had('a'), had('b')), ([True], [False]))
                self.assertEqual(self.make('b', two, live=live, overwrite=True).status, core.DONE)
                self.assertEqual([n for n in self.names() if '(2)' not in n[0]], before)       # 前一篇的一张都没动
                self.assertEqual((self.inside()['旅行 (2)'], self.make('b', two, live=live).status, had('b')), ('b' * two, core.EXISTS, [True]))
        with self.subTest('一起下的，互相盖掉了'):
            # 里面谁的都不全：两篇都不能说下载过，各另存一份完整的。原来先下了一篇，剩下的那篇就又变成「已经下载过了」
            self.dest = home / '混着'
            self.dest.mkdir()
            with self.version_2_9_2():
                self.make('a', 3), self.make('b', 3, overwrite=True), self.make('a', 3, overwrite=True, pick={2, 3})
            self.manager.tasks.clear()
            self.assertEqual((self.inside(), had('a'), had('b')), ({'旅行': 'baa'}, [False], [False]))
            self.assertEqual((self.make('b', 3).status, had('a'), had('b')), (core.DONE, [False], [True]))
            self.assertEqual((self.make('a', 3).status, had('a'), had('b')), (core.DONE, [True], [True]))
            self.assertEqual(self.inside(), {'旅行': 'baa', '旅行 (2)': 'bbb', '旅行 (3)': 'aaa'})

        with self.subTest('一起下的，一篇刚存好、还没记下来就被另一篇盖掉'):       # 两条记录里是同一个文件，看不出是谁的
            self.dest = home / '同一个'
            self.dest.mkdir()
            with self.version_2_9_2():
                self.make('a', 1), self.make('b', 1, overwrite=True)
            self.manager.tasks.clear()
            self.history.conn.execute('UPDATE downloads SET meta=(SELECT meta FROM downloads ORDER BY ts DESC LIMIT 1)')
            self.assertEqual((had('a'), had('b')), ([False], [False]))
            self.make('a', 1, overwrite=True)
            self.assertEqual(self.inside(), {'旅行': 'b', '旅行 (2)': 'a'})

    def test_picked_in_2_9_2(self):
        """2.9.2 里只选了几张的：里面只有它自己的图，还归它；选的那张其实是前一篇的，不能说下载过"""
        self.text, home = None, self.dest
        for what, first, second, had in (('前一篇选了两张', dict(count=4, pick=(1, 2)), dict(count=2), [True, False]),
                                         ('后一篇只选了一张', dict(count=3), dict(count=4, pick=(3,)), [True, False]),
                                         ('两篇各一张', dict(count=4, pick=(1,)), dict(count=4, pick=(3,)), [False, False])):
            with self.subTest(what):
                self.dest = home / what
                self.dest.mkdir()
                with self.version_2_9_2():
                    self.make('a', **first), self.make('b', **second)
                self.manager.tasks.clear()
                self.assertEqual([h for post in 'ab' for h in self.had(post)], had)
                self.assertEqual(self.make('b', second['count']).status, core.DONE)
                self.assertEqual(self.make('a', first['count']).status, core.EXISTS if what.startswith('后') else core.DONE)
                self.assertEqual(sorted(x for x in self.inside().values() if len(set(x)) == 1), sorted(['a' * first['count'], 'b' * second['count']]))

    def test_only_record_left_by_2_9_2(self):
        """2.9.2 里前一篇的下载记录清空过，只剩后一篇「已存在」的那条，看不出图是谁的：选「重新下载」就另存一份，前一篇的一张都不能盖掉"""
        self.text = None
        with self.version_2_9_2():
            self.make('a', 3)
            self.history.clear()
            self.assertEqual(self.make('b', 3).status, core.EXISTS)
        self.manager.tasks.clear()
        self.assertEqual(self.make('b', 3, overwrite=True).status, core.DONE)
        self.assertEqual(self.inside(), {'旅行': 'aaa', '旅行 (2)': 'bbb'})
        self.make('b', 3, overwrite=True)                       # 现在知道是它的了，再重新下载就在原来那里
        self.assertEqual(self.inside(), {'旅行': 'aaa', '旅行 (2)': 'bbb'})

    def test_one_picture_beside_a_folder(self):
        """标题一样的两篇，一篇只有一张图，一篇有好几张：好几张的那篇只选一张、已经有了，不能记成另一篇的那张图"""
        self.text = None
        self.open_history(':memory:')
        self.make('a', 1), self.make('b', 3)
        task = self.make('b', 3, pick=(2,))
        self.assertEqual((task.status, os.path.basename(task.filepath), self.had('b')), (core.EXISTS, '旅行 [图文]', [True]))

    def test_title_like_a_file_name(self):
        """标题自己就像文件名（「a.jpg」）、文件名里只有标题的两篇一起下：也要分开存"""
        from app.task_files import TaskFiles
        self.text, both_named, makedirs = None, threading.Barrier(2), TaskFiles.makedirs

        def later(files, *a):                   # 两篇都定好了名字才建文件夹
            both_named.wait(20)
            makedirs(files, *a)
        with mock.patch.object(TaskFiles, 'makedirs', later), \
                mock.patch.object(self.manager, '_outtmpl', lambda t, s: os.path.join(t.out_dir, '%(title)s.%(ext)s')):
            both = [self.make(post, 2, 'a.jpg', wait=False) for post in 'ab']
            self.assertEqual([self.settle(t).status for t in both], [core.DONE] * 2)
        self.assertEqual(sorted(''.join(p.read_text() for p in folder.iterdir()) for folder in self.dest.iterdir()), ['aa', 'bb'])

    @unittest.skipUnless(os.name == 'nt', 'Windows 上只差大小写的才是同一个文件夹')
    def test_another_case_recorded_by_2_9_2(self):
        """2.9.2 里标题只差大小写的两篇，也是后一篇没下、记的是前一篇的文件夹"""
        self.text = None
        with self.version_2_9_2():
            self.assertEqual([self.make('a', 2, 'Good Morning').status, self.make('b', 2, 'Good morning').status], [core.DONE, core.EXISTS])
        self.manager.tasks.clear()
        self.assertEqual([h['exists'] for post in 'ab' for h in self.history.lookup({'id': post})], [True, False])
        self.assertEqual(self.make('b', 2, 'Good morning', overwrite=True).status, core.DONE)
        self.assertEqual(self.inside(), {'Good Morning': 'aa', 'Good morning (2)': 'bb'})

    def test_again_after_removing(self):
        """有一张没下成、从列表里移除了，再下同一篇：回到原来的文件夹，只补没下成的那张，关掉软件再打开也一样。
        原来另开一个「旅行 (2)」整个重下。清空下载记录时，这个也一起忘掉"""
        self.text, db = None, self.dest.parent / f'{self.dest.name}.db'
        self.open_history(db)
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.bad = (3,)
                post = f'a{restart}'
                self.assertTrue(self.manager.remove(self.make(post, 5, post)))
                self.make('b', 2, post)                             # 中间又下了一篇同名的
                self.bad = ()
                if restart:
                    self.history.conn.close()
                    self.open_history(db)
                self.asked.clear()
                self.assertEqual((self.make(post, 5, post).status, self.asked), (core.DONE, [3]))
                self.assertEqual(self.inside()[post], post * 5)
        for forget in (lambda: self.history.delete(self.history.recent()[0]['id']), self.history.clear):
            self.assertTrue(self.history.places(str(self.dest)))
            forget()
        self.assertEqual(self.history.places(''), [])

    def test_folders_made_for_nothing(self):
        """暂停过、重开过软件再取消：新建的几层空文件夹收回，保存位置和里面有别的东西的不动"""
        for keep in (False, True):
            with self.subTest(keep=keep), mock.patch.object(self.manager, '_outtmpl', lambda t, s: os.path.join(t.out_dir, '抖音', '某人', '%(title)s.%(ext)s')):
                self.text, self.stop_at, home = b'new', 3, self.dest / '抖音'
                with mock.patch.object(core.DownloadManager, '_stopped', lambda m, t: m._transition(t, core.PAUSED)):
                    task = self.make()
                self.assertTrue((home / '某人').is_dir())
                if keep:
                    (home / '用户自己放的.txt').write_text('x', 'utf-8')
                task.files.restore(json.loads(json.dumps(task.files.dump())))
                self.manager.cancel(task)
                self.assertEqual([str(p.relative_to(self.dest)) for p in self.dest.rglob('*')], ['抖音', os.path.join('抖音', '用户自己放的.txt')] if keep else [])

    def test_place_cannot_be_opened(self):
        """保存位置打不开（盘没插、没解锁，NAS 没连上）：加得进列表，说清楚是哪里的事，好了以后点重试接着下。
        视频下到一半断开的也写这句，那是要从头下的：不能写「会接着下」"""
        self.assertNotIn('接着', core.NO_PLACE)
        disk = self.dest / 'disk'
        self.dest = disk / '下载'
        self.dest.mkdir(parents=True)
        for code in (0, 53, 1231, 64, 121, 1117, -2144272384):
            with self.subTest(code=code):
                with unplugged(disk, code):
                    task = self.make(count=3)
                    self.assertIn(task, self.manager.tasks)
                    self.assertEqual((task.status, task.error[:8]), (core.FAILED, '保存位置打不开（'))
                self.assertEqual(self.again(task), core.DONE)
                self.assertEqual((len(self.left()), len(task.outputs)), (3, 3))
                shutil.rmtree(task.filepath)

    def test_outputs_when_the_drive_is_back(self):
        """图文下到一半、打开软件时盘没插（网络盘没连上）：插上接着下完，交给云盘和下载记录的清单要有全部的图。
        原来移动硬盘的只有后下的几张，网络盘的一张都没有"""
        home = self.dest
        for net in (False, True):
            with self.subTest(net=net):
                self.dest = home / f'disk{net}'
                net_drive(self.dest, home / 'nas') if net else self.dest.mkdir()
                self.manager.tasks.clear()
                self.bad = (4, 5, 6)
                self.assertEqual(self.make(count=6).status, core.FAILED)
                self.bad = ()
                with unplugged(self.dest):
                    task, = self.reopen()
                self.assertEqual((self.again(task), len(self.left())), (core.DONE, 6))
                self.assertEqual([f['index'] for f in task.outputs], [1, 2, 3, 4, 5, 6])

    def test_drive_not_plugged_in(self):
        """移动硬盘没插的时候打开过软件：登记的东西原样留着，插上以后接着下、取消时照样清掉"""
        from app.task_files import TaskFiles
        home, away = self.dest / 'disk', self.dest / 'away'
        home.mkdir()
        files = TaskFiles(str(home))
        part = files.temp(str(home / '片子.mp4')) + '.part'
        with open(part, 'wb') as f:
            f.write(b'half')
        files.remember(part)
        saved = json.loads(json.dumps(files.dump()))
        home.rename(away)
        later = TaskFiles(str(home))
        later.restore(saved)
        self.assertEqual((later.dump(), later.has_temp()), (saved, True))
        self.assertEqual(later.cleanup(), 0)
        away.rename(home)
        for what in ('接着下', '取消'):
            again = TaskFiles(str(home))
            again.restore(later.dump())
            if what == '接着下':
                self.assertEqual(again.temp(str(home / '片子.mp4')) + '.part', part)
            else:
                later.cleanup()
                self.assertEqual(os.listdir(home), [])

    def test_exit_while_editing(self):
        """成品正在原来的文件里改（往 MP4 里写封面）时退出：不管它叫什么，重新打开都清掉重下，不能当成下好的。改完了的不算"""
        from app.task_files import TaskFiles
        files = TaskFiles(str(self.dest))
        done = os.path.splitext(files.temp(str(self.dest / '片子.webm')))[0] + '.mp4'
        for text in ('whole', 'half'):
            with open(done, 'w') as f, files.editing(done):
                f.write(text)
                files.collect()
                saved = json.loads(json.dumps(files.dump()))
        files.collect()
        self.assertEqual((files.dump()['cut'], os.path.exists(done)), ({}, True))
        again = TaskFiles(str(self.dest))
        again.restore(saved)
        again.drop_cut()
        self.assertEqual(os.listdir(self.dest), [])

    def test_drive_or_folder_gone(self):
        """盘进不去，和只是文件夹被删了，要分得开：前一种登记的文件还在那个盘上，后一种已经没了"""
        from app.task_files import away
        home, inside = self.dest / 'disk', self.dest / 'disk' / '下载' / 'B站'
        home.mkdir()
        self.assertEqual((away(str(home)), away(str(inside))), (False, False))
        with unplugged(home):
            self.assertEqual((away(str(home)), away(str(inside))), (True, True))
        if os.name == 'nt':
            letter = next(x for x in 'QRSTUVWXYZ' if not os.path.exists(f'{x}:\\'))
            self.assertEqual((away(f'{letter}:\\'), away(f'{letter}:\\下载\\B站')), (True, True))

    @unittest.skipUnless(os.name == 'nt', 'Windows 的网络盘')
    def test_top_of_a_share(self):
        """保存位置就是网络盘最上面那一层（\\\\nas\\共享名、映射的 Z:\\）：里面的文件算在里面，不然视频下完了也交不了、取消也清不掉。
        名字只多几个字的另一个共享不算"""
        from app.task_files import TaskFiles

        def final(path):            # 真的共享返回的就是这样，末尾没有反斜杠
            p = re.sub(r'^\\\\\?\\(UNC\\)?', lambda m: '\\\\' if m[1] else '', path)
            p = re.sub(r'(?i)^z:', lambda _m: r'\\nas\video', p)
            return '\\\\?\\UNC\\' + p.strip('\\') if p.startswith('\\\\') else '\\\\?\\' + p
        with mock.patch.object(ntpath, '_getfinalpathname', final):
            for root in (r'\\nas\video', '\\\\nas\\video\\', 'Z:\\', r'\\nas\video\下载', 'Z:\\下载', 'D:\\', 'D:\\下载'):
                files = TaskFiles(root)
                for name in ('a.mp4', r'.vd-0123456789abcdef\a.mp4'):
                    with self.subTest(root=root, name=name):
                        self.assertTrue(files._inside(os.path.join(root, name)))
                for other in (r'\\nas\video2\a.mp4', r'\\nas\videos', r'\\nas2\video\a.mp4', r'E:\a.mp4', r'C:\下载\a.mp4'):
                    with self.subTest(root=root, other=other):
                        self.assertFalse(files._inside(other))
            self.assertFalse(TaskFiles('D:\\下载')._inside(r'D:\下载2\a.mp4'))

    def test_cut_off_halfway(self):
        """下到一半盘被拔掉：盘回来以后点重试、取消，那份半成品都清得掉（重开过软件也一样），也不接着用。
        同一个任务别的能接着下的、用户自己放进去的不动"""
        from pathlib import Path
        from app.task_files import TaskFiles
        run = types.SimpleNamespace(live=False)
        for n, (saved, what, mine) in enumerate((a, b, c) for a in ('没存过盘', '拔之前存过盘', '拔了以后重开软件') for b in ('重试', '取消') for c in (False, True)):
            with self.subTest(saved=saved, what=what, mine=mine):
                home = self.dest / f'disk{n}'
                home.mkdir()
                files = TaskFiles(str(home))
                good = Path(files.temp(str(home / '另一个.mp4')) + '.part')         # 上次好好暂停的，登记对得上
                good.write_bytes(b'good')
                files.collect()
                files.watch(None, run)
                temp = files.temp(str(home / '片子.mp4'))
                part, state = Path(temp + '.part'), Path(temp + '.part.vdstate')
                part.write_bytes(b'half')
                state.write_bytes(b'half')
                if saved == '拔之前存过盘':
                    files.collect()
                state.unlink()                          # 每秒换一个新文件
                state.write_bytes(b'new')
                part.write_bytes(b'more than half')
                if mine:
                    Path(temp).with_name('我自己放的.txt').write_text('别删', 'utf-8')
                with unplugged(home):
                    files.collect(last=True)            # 下载器报错，交回来
                    if saved == '拔了以后重开软件':
                        data = json.loads(json.dumps(files.dump()))
                        files = TaskFiles(str(home))
                        files.restore(data)
                    self.assertTrue(files.has_temp())
                files.open()
                left = ['我自己放的.txt'] * mine
                if what == '取消':
                    files.cleanup()
                else:
                    files.drop_cut()
                    files.watch(None, run)
                    self.assertNotEqual(files.temp(str(home / '片子.mp4')), temp)
                    self.assertEqual(files.temp(str(home / '另一个.mp4')) + '.part', str(good))
                    left.append(good.name)
                self.assertEqual(sorted(p.name for p in home.rglob('*') if p.is_file()), sorted(left))

    def test_paused_half_survives_a_lost_drive(self):
        """好好暂停的，网络盘断了又点继续：正在等它回话时界面存盘也会来登记一次，不能当成半路断开的清掉"""
        from app.task_files import TaskFiles
        home = self.dest / 'disk'
        home.mkdir()
        files = TaskFiles(str(home))
        temp = files.temp(str(home / '片子.mp4'))
        with open(temp + '.part', 'wb') as f:
            f.write(b'half')
        files.collect()
        with unplugged(home):
            files.collect()
        files.open()
        files.drop_cut()
        files.watch(None, types.SimpleNamespace(live=False))
        self.assertEqual(files.temp(str(home / '片子.mp4')), temp)
        with open(temp + '.part', 'rb') as f:
            self.assertEqual(f.read(), b'half')


@needs('yt_dlp')
class PictureInUseTest(unittest.TestCase):
    """图片下完改成正式文件名时，被杀毒软件或者同一篇的另一个任务占着：等一会儿再试。真存不进去的，不换着地址白下"""

    def fetch(self, blocked, stop=None):
        import io
        dest, asked, real = os.path.join(tempfile.mkdtemp(dir=_TMP), '图_01.jpg'), [], os.replace

        def urlopen(req):
            asked.append(req.url)
            r = io.BytesIO(b'\xff\xd8\xff' + b'x' * 99)
            r.headers = {'Content-Type': 'image/jpeg'}
            return r

        def replace(a, b):
            nonlocal blocked
            blocked -= 1
            if blocked >= 0:
                raise PermissionError(13, 'WinError 5', b)
            return real(a, b)
        try:
            with mock.patch.object(os, 'replace', replace), mock.patch.object(core, '_FILE_RETRY_WAIT', (0, 0, 0, 0, 5 if stop else 0)):
                core.fetch_file(types.SimpleNamespace(urlopen=urlopen), ['https://example.invalid/1', 'https://example.invalid/2'], {}, dest, None, stop)
            return len(asked), os.listdir(os.path.dirname(dest))
        except (PermissionError, core._Stopped) as e:
            return len(asked), type(e).__name__

    @unittest.skipUnless(os.name == 'nt', '只有 Windows 会这样')
    def test_wait_and_try_again(self):
        self.assertEqual(self.fetch(5), (1, ['图_01.jpg']))
        self.assertEqual(self.fetch(99), (1, 'PermissionError'))
        t0 = time.monotonic()
        self.assertEqual(self.fetch(99, lambda: True), (1, '_Stopped'))         # 等的时候点了取消，马上停
        self.assertLess(time.monotonic() - t0, 2)


class DriveTokenTest(unittest.TestCase):
    """谷歌云盘令牌：手机上以前是明文 JSON，现在和 B站登录一样加密；旧文件读出来就换成新格式"""

    def setUp(self):
        from app import secure_store
        self.ss = secure_store
        self.saved = (gdrive.TOKEN_PATH, gdrive.DIR, secure_store._backend)
        d = tempfile.mkdtemp(dir=_TMP)
        gdrive.DIR, gdrive.TOKEN_PATH = d, os.path.join(d, 'token.bin')
        # 假的 Keystore：按位取反，能看出来确实不是明文
        secure_store.set_backend(lambda b: bytes(x ^ 0xFF for x in b), lambda b: bytes(x ^ 0xFF for x in b))

    def tearDown(self):
        gdrive.TOKEN_PATH, gdrive.DIR, self.ss._backend = self.saved

    def _raw(self):
        with open(gdrive.TOKEN_PATH, 'rb') as f:
            return f.read()

    def test_old_plaintext_token_is_migrated(self):
        with open(gdrive.TOKEN_PATH, 'w', encoding='utf-8') as f:
            json.dump({'refresh_token': 'r-secret', 'email': 'a@b.c'}, f)
        self.assertEqual(gdrive.Auth._load_token(), ('r-secret', 'a@b.c'))
        raw = self._raw()
        self.assertTrue(raw.startswith(self.ss.MAGIC))
        self.assertNotIn(b'r-secret', raw)
        self.assertEqual(gdrive.Auth._load_token(), ('r-secret', 'a@b.c'))      # 新格式能读回来

    def test_new_token_is_encrypted_and_logout_removes_it(self):
        auth = gdrive.Auth.__new__(gdrive.Auth)
        auth._lock, auth._session = threading.Lock(), (lambda: None)
        auth.refresh_token, auth.email, auth._access, auth._expires = 'tok-2', 'x@y.z', None, 0
        auth._save_token()
        self.assertNotIn(b'tok-2', self._raw())
        self.assertEqual(gdrive.Auth._load_token(), ('tok-2', 'x@y.z'))
        auth.refresh_token = None                 # 不去谷歌那边撤销（离线）
        auth.logout()
        self.assertFalse(os.path.exists(gdrive.TOKEN_PATH))

    @unittest.skipUnless(os.name == 'nt', '旧的 Windows 令牌是 DPAPI 密文')
    def test_old_windows_dpapi_token_is_migrated(self):
        self.ss._backend = None
        with open(gdrive.TOKEN_PATH, 'wb') as f:
            f.write(self.ss.dpapi(json.dumps({'refresh_token': 'w-tok', 'email': ''}).encode(), True))
        self.assertEqual(gdrive.Auth._load_token(), ('w-tok', ''))
        self.assertTrue(self._raw().startswith(self.ss.MAGIC))
        self.assertEqual(gdrive.Auth._load_token(), ('w-tok', ''))


class PortableZipTest(unittest.TestCase):
    """免安装版 zip：程序文件夹里有个人数据（设置、登录、历史、日志……）就不生成"""

    def test_personal_files_are_found(self):
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import make_portable_zip as mpz
        d = tempfile.mkdtemp(dir=_TMP)
        for rel in ('LinkDownloader.exe', '_internal/app/fonts/OFL.txt', '_internal/certifi/cacert.pem', 'ffmpeg/ffmpeg.exe'):
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            open(os.path.join(d, rel), 'wb').close()
        self.assertEqual(mpz.find_personal(d), [])
        for rel in ('config.json', 'history.db', 'cookies/x.txt', 'logs/app.log'):
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            open(os.path.join(d, rel), 'wb').close()
        found = {h.rstrip('\\/') for h in mpz.find_personal(d)}
        self.assertEqual(found, {'config.json', 'history.db', 'cookies', 'logs'})


@unittest.skipUnless(os.name == 'nt', '只有 Windows 电脑版用')
class BackgroundPriorityTest(unittest.TestCase):
    """干重活的子进程用「低于正常」优先级（1-11）"""

    def test_flags(self):
        from app import proc_job
        self.assertEqual(proc_job._program([r'C:\a b\FFmpeg.EXE', '-i', 'x']), 'ffmpeg')
        self.assertEqual(proc_job._program('"C:/a b/ffprobe.exe" -v error'), 'ffprobe')
        self.assertEqual(proc_job._program(['D:/x/pan-engine.exe', '-data']), 'pan-engine')
        self.assertEqual(proc_job._program(None), '')
        no_window = 0x08000000
        self.assertEqual(proc_job.background_flags(['ffmpeg', '-i'], no_window), no_window | 0x4000)
        self.assertEqual(proc_job.background_flags(['ffmpeg'], 0x20), 0x20)          # 调用方自己指定了优先级：不动
        self.assertEqual(proc_job.background_flags(['msedge.exe', '--x'], 0), 0)      # 内置浏览器、Deno 等不改
        self.assertEqual(proc_job.background_flags(['deno', 'run'], 0), 0)
