"""直播、ffmpeg 下载和杜比视界合并。"""
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from testkit import PROGRAMS, needs, needs_program
from app import core, ffdl, ffprog, task_store
from .support import _Server, core_settings
from . import _TMP


class MissingNullTest(unittest.TestCase):
    def test_child_reads_eof_and_writes_more_than_a_pipe(self):
        from app import ffmpeg_runner
        code = ("import sys; assert not sys.stdin.buffer.read(); "
                "sys.stdout.buffer.write(b'x' * 1048576); sys.stderr.write('child-error'); sys.exit(3)")
        with mock.patch.object(os, 'devnull', os.path.join(_TMP, 'missing', 'device')):
            deadline = time.monotonic() + 10
            with self.assertRaisesRegex(RuntimeError, 'child-error'):
                ffmpeg_runner.run_ffmpeg([sys.executable, '-c', code], should_stop=lambda: time.monotonic() > deadline)
            with self.assertRaises(FileNotFoundError):
                ffmpeg_runner.run_ffmpeg([os.path.join(_TMP, 'no-such-exe')])


class MergeStartupTest(unittest.TestCase):
    def test_installed_and_portable_paths(self):
        from app import config
        root = tempfile.mkdtemp(prefix='两个 版本-', dir=_TMP)
        old = os.path.join(root, 'ffmpeg', config.exe_name('ffmpeg'))
        new = os.path.join(root, '_internal-2.9.7', 'ffmpeg', config.exe_name('ffmpeg'))
        for path in (old, new):
            os.makedirs(os.path.dirname(path))
            open(path, 'wb').close()

        def check(runtime, expected, present):
            with mock.patch.object(sys, '_MEIPASS', os.path.join(root, runtime), create=True), \
                    mock.patch.object(config, 'ROOT', root), mock.patch.object(sys, 'frozen', True, create=True), \
                    mock.patch.dict(os.environ):
                self.assertEqual(config.ffmpeg_dir(), os.path.dirname(expected) if present else None)
                self.assertEqual(config.ffmpeg_executable(), expected)
                self.assertEqual(config.ffmpeg_executable('ffprobe'), os.path.join(os.path.dirname(expected), config.exe_name('ffprobe')))
                self.assertEqual(core.base_options(core_settings(), core._Logger())['ffmpeg_location'], expected)

        check('_internal', old, True)
        check('_internal' + os.sep, old, True)
        check('_internal-2.9.7', new, True)
        os.remove(new)
        # 旧版本还没收走，也不能退到旧的、当前目录或 PATH 中的同名程序。
        check('_internal-2.9.7', new, False)

    def test_diagnosis_shows_cause_and_relative_path(self):
        from app import config
        exe = os.path.join(config.ROOT, '_internal-9.9', 'ffmpeg', 'ffmpeg.exe')
        busy = PermissionError('busy')
        busy.winerror = 32
        for result, reason, detail in (
                (FileNotFoundError(2, 'missing'), '找不到', '2'),
                (busy, '占用', 'WinError 32'),
                (subprocess.TimeoutExpired('ffmpeg', 5), '超时', '超时'),
                (subprocess.CompletedProcess([], -1073741515), '缺失', '0xC0000135'),
                (subprocess.CompletedProcess([], 0xc0000139), '版本不匹配', '0xC0000139'),
                (subprocess.CompletedProcess([], 0xc000007b), '版本不匹配', '0xC000007B'),
                (subprocess.CompletedProcess([], 0xc000001d), '处理器', '0xC000001D')):
            with self.subTest(result=result), mock.patch.object(subprocess, 'run', side_effect=[result]):
                error = ffprog._diagnose(exe)
                self.assertIn(reason, str(error))
                self.assertIn(detail, error.detail)
                self.assertIn('_internal-9.9', error.detail)
                self.assertNotIn(config.ROOT, error.detail)

    @needs('yt_dlp')
    def test_first_parse_probe_timeout_keeps_single_stream(self):
        """刚打开软件，还没下载过：解析时内核为默认清晰度检测 ffmpeg，超时不能挡住普通单流。"""
        from types import SimpleNamespace
        from app import config
        from app.core import session
        core.yt()
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        root = tempfile.mkdtemp(dir=_TMP)
        exe = os.path.join(root, 'ffmpeg', config.exe_name('ffmpeg'))
        os.mkdir(os.path.dirname(exe))
        open(exe, 'wb').close()
        children, cache = [], {None: None}
        start = subprocess.Popen.__init__

        def hang(proc, args, *rest, **kwargs):
            self.assertEqual(args, [exe, '-bsfs'])
            start(proc, [sys.executable, '-c', 'import time; time.sleep(1); print("ffmpeg version 8.0")'], *rest, **kwargs)
            children.append(proc)

        info = {'id': '123', 'title': '单流', 'extractor': 'generic', 'extractor_key': 'Generic',
                'formats': [dict(format_id='v', url='http://127.0.0.1:1/v.mp4', ext='mp4', vcodec='avc1', acodec='mp4a')]}
        opts = {'quiet': True, 'logger': core._Logger(), 'ffmpeg_location': exe}
        with mock.patch.object(config, 'ROOT', root), mock.patch.object(session, 'os', SimpleNamespace(name='nt'), create=True), \
                mock.patch.object(FFmpegPostProcessor, '_version_cache', cache), \
                mock.patch.object(FFmpegPostProcessor, '_features_cache', {}), \
                mock.patch.object(ffprog, '_PROBE_TIMEOUT', 0.25), \
                mock.patch.object(ffprog, 'install', wraps=ffprog.install) as install, core.new_ydl(opts.copy()) as ydl:
            with mock.patch.object(subprocess.Popen, '__init__', hang):
                result = ydl.process_ie_result(info, download=False)
            self.assertEqual(result['format_id'], 'v')
            self.assertFalse(cache[exe])
            self.assertEqual(len(children), 1)
            self.assertNotIn(children[0].returncode, (0, None))
            install.assert_called_once()
        with mock.patch.object(session, 'os', SimpleNamespace(name='posix'), create=True), \
                mock.patch.object(ffprog, 'install') as install, core.new_ydl(opts):
            install.assert_not_called()

    @needs('yt_dlp')
    def test_hung_probe_is_reaped_on_timeout_or_cancel(self):
        """第一次检测就卡住（如加载 DLL 时停住）也要能取消。子进程自己正常退出会打印可用的版本号。"""
        from types import SimpleNamespace
        from app import config
        core.yt()
        ffprog.install()
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        root = tempfile.mkdtemp(dir=_TMP)
        exe = os.path.join(root, 'ffmpeg', config.exe_name('ffmpeg'))
        os.mkdir(os.path.dirname(exe))
        open(exe, 'wb').close()
        start = subprocess.Popen.__init__

        def hang(proc, args, *rest, **kwargs):
            self.assertEqual(args, [exe, '-bsfs'])
            start(proc, [sys.executable, '-c', 'import time; time.sleep(1); print("ffmpeg version 8.0")'], *rest, **kwargs)
            children.append(proc)

        for cancel in (False, True):
            children = []
            ydl = SimpleNamespace(params={'ffmpeg_location': exe, 'vd_should_stop': lambda: cancel and bool(children)})
            cache = {None: None, exe: False}
            with self.subTest(cancel=cancel), mock.patch.object(config, 'ROOT', root), \
                    mock.patch.object(FFmpegPostProcessor, '_version_cache', cache), \
                    mock.patch.object(FFmpegPostProcessor, '_features_cache', {}), \
                    mock.patch.object(ffprog, '_PROBE_TIMEOUT', 0.3, create=True), \
                    mock.patch.object(subprocess.Popen, '__init__', hang):
                if cancel:
                    with self.assertRaises(core.yt().DownloadCancelled):
                        ffprog.prepare_merge(ydl, lambda _: False)
                else:
                    with self.assertRaisesRegex(ffprog.Unavailable, '超时'):
                        ffprog.prepare_merge(ydl, lambda _: False)
                self.assertFalse(cache[exe])
                self.assertEqual(len(children), 1 if cancel else 2)
                self.assertTrue(all(p.returncode not in (0, None) for p in children))

    @needs('yt_dlp')
    @needs_program('ffmpeg')
    def test_parallel_probe_keeps_another_downloads_success(self):
        """一项正在等重试，另一项已经修复缓存。先出错的任务不用重复启动，也不能盖掉成功结果。"""
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        core.yt()
        from yt_dlp.postprocessor import ffmpeg
        path = PROGRAMS['ffmpeg']
        ydl = SimpleNamespace(params={'ffmpeg_location': path})
        versions, features = {None: None, path: False}, {}
        waiting, ready = threading.Event(), threading.Event()
        original = ffmpeg._get_exe_version_output

        def wait(_seconds):
            waiting.set()
            self.assertTrue(ready.wait(10))
            return False

        def probe(exe, args):
            return original(exe, args) if waiting.is_set() else False

        with mock.patch.object(ffmpeg.FFmpegPostProcessor, '_version_cache', versions), \
                mock.patch.object(ffmpeg.FFmpegPostProcessor, '_features_cache', features), \
                mock.patch.object(ffmpeg, '_get_exe_version_output', side_effect=probe) as detect, \
                ThreadPoolExecutor(1) as pool:
            first = pool.submit(ffprog.prepare_merge, ydl, wait)
            try:
                self.assertTrue(waiting.wait(5))
                ffprog.prepare_merge(ydl, lambda _: self.fail('第二项无需等待'))
            finally:
                ready.set()
            first.result(timeout=10)
            self.assertTrue(versions[path])
            self.assertIn(path, features)
            self.assertEqual(detect.call_count, 2)


class MergeQueueTest(unittest.TestCase):
    def setUp(self):
        self.settings = core_settings()
        self.settings.max_concurrent = 3
        self.manager = core.DownloadManager(lambda: self.settings, lambda t: None, lambda *a: None)
        self.go = threading.Event()
        self.release = threading.Event()
        self.tasks = []
        self.started = []
        self.entered = []
        for _ in range(7):
            opt = core.QualityOption('视频', 'HD', 'v+a', 'video', streams=[('v', 16), ('a', 8)])
            vid = core.ParsedVideo(url='u', info={'id': 'one'}, title='x', platform='test',
                                   duration=None, uploader='', options=[opt])
            self.tasks.append(core.DownloadTask(vid, opt, _TMP))
            self.started.append(threading.Event())
            self.entered.append(threading.Event())

    def tearDown(self):
        self.go.set()
        self.release.set()
        for t in self.manager.tasks:
            for _ in range(200):
                if t.status != core.QUEUED and t._settled.wait(0.02):
                    break
                time.sleep(0.01)
            self.assertTrue(t._settled.is_set())
            self.assertNotEqual(t.status, core.QUEUED)
        self.assertEqual(self.manager._running, 0)

    def run_queue(self, n, work):
        def download(t):
            i = self.tasks.index(t)
            self.started[i].set()
            self.go.wait(5)
            work(i, t)
            if t._stop:
                self.manager._stopped(t)
            else:
                t.status = core.DONE
        self.manager._download = download
        for task in self.tasks[:n]:
            self.manager.add(task)
        self.go.set()

    def merge(self, t):
        self.manager._on_postprocess(t, {'status': 'started', 'postprocessor': 'Merger'})

    def test_three_local_merges_allow_three_more_downloads(self):
        def work(i, t):
            if i < 3:
                self.merge(t)
                self.merge(t)  # 重复通知不能重复归还
                self.entered[i].set()
            self.release.wait(6)
        self.run_queue(7, work)
        self.assertTrue(all(e.wait(2) for e in self.entered[:3]))
        self.assertTrue(self.started[5].wait(2), '三项在合并时，后面三项没有补满')
        self.assertEqual((self.manager._running, self.manager.running_count()), (3, 6))
        self.assertFalse(self.started[6].is_set())
        self.assertFalse(self.manager.remove(self.tasks[0]))

    def test_merge_backlog_bounded(self):
        self.settings.max_concurrent = 1
        def work(i, t):
            self.merge(t)
            self.entered[i].set()
            self.release.wait(6)
        self.run_queue(4, work)
        self.assertTrue(self.entered[0].wait(2))
        self.assertTrue(self.started[1].wait(2))
        self.assertFalse(self.entered[1].wait(0.15))
        self.assertFalse(self.started[2].is_set())

    def test_stream_finished_and_early_postprocessors_keep_slot(self):
        self.settings.max_concurrent = 1
        def work(i, t):
            self.manager._on_progress(t, {'status': 'finished', 'info_dict': {'format_id': 'v'}})
            for pp in ('ThumbnailsConvertor', 'MoveFiles', 'Unknown'):
                self.manager._on_postprocess(t, {'status': 'started', 'postprocessor': pp})
            self.entered[i].set()
            self.release.wait(6)
        self.run_queue(2, work)
        self.assertTrue(self.entered[0].wait(2))
        self.assertFalse(self.started[1].wait(0.15))
        self.assertEqual(self.manager._running, 1)

    def test_subtitles_wait_and_take_priority(self):
        self.settings.max_concurrent = 1
        extra = threading.Event()
        ready = threading.Event()
        order = []
        def work(i, t):
            if i == 0:
                self.merge(t)
                ready.set()
                t.filepath = os.path.join(_TMP, 'queue-extra.mp4')
                t.save_subs = True
                self.manager._download_extras(t, None)
            elif i == 1:
                self.release.wait(5)
            else:
                order.append('next')
        self.settings.save_subs = True
        fake = mock.MagicMock()
        def fetch(*a, **kw):
            order.append('subs')
            extra.set()
            return {}
        fake.__enter__.return_value.process_ie_result.side_effect = fetch
        with mock.patch.object(core, 'pick_subtitles', return_value=(['zh'], [])), \
                mock.patch.object(core, 'base_options', return_value={}), mock.patch.object(core, 'new_ydl', return_value=fake), \
                mock.patch.object(core, 'fix_hls_subs', return_value={}):
            self.run_queue(3, work)
            self.assertTrue(self.started[1].wait(2))
            self.assertTrue(ready.wait(2))
            self.assertFalse(extra.wait(0.15))
            self.release.set()
            self.assertTrue(extra.wait(2))
            self.assertTrue(self.started[2].wait(2))
            self.assertTrue(self.tasks[2]._settled.wait(2))
            self.assertTrue(self.tasks[0]._settled.wait(2))
        self.assertEqual(order, ['subs', 'next'])
        self.assertEqual(self.tasks[0].status, core.DONE)

    def test_cancel_returning_worker_and_failure_do_not_leak_slots(self):
        self.settings.max_concurrent = 1
        waiting = threading.Event()
        self.manager.on_update = lambda t: waiting.set() if t.stage == '等待下载' else None
        def work(i, t):
            if i == 0:
                self.merge(t)
                if not self.manager._network_again(t):
                    self.entered[i].set()
            elif i == 1:
                self.release.wait(5)
                self.merge(t)
                raise RuntimeError('合并失败')
        self.run_queue(3, work)
        self.assertTrue(waiting.wait(2))
        self.manager.cancel(self.tasks[0])
        self.assertTrue(self.entered[0].wait(2))
        self.assertTrue(self.tasks[0]._settled.wait(2))
        self.assertEqual(self.tasks[0].status, core.CANCELED)
        self.assertFalse(self.started[2].is_set())
        self.release.set()
        self.assertTrue(self.started[2].wait(2))
        self.assertTrue(self.tasks[1]._settled.wait(2))
        self.assertEqual(self.tasks[1].status, core.FAILED)

    def test_change_limit_wakes_waiting_merge(self):
        self.settings.max_concurrent = 1
        waiting = threading.Event()
        self.manager.on_update = lambda t: waiting.set() if t.stage == '等待合并' else None
        def work(i, t):
            if i < 2:
                self.merge(t)
                self.entered[i].set()
            self.release.wait(5)
        self.run_queue(5, work)
        self.assertTrue(waiting.wait(2))
        self.assertFalse(self.entered[1].is_set())
        self.settings.max_concurrent = 2
        self.manager._schedule()
        self.assertTrue(self.entered[1].wait(2))
        self.assertTrue(self.started[3].wait(2))
        self.assertEqual(self.manager._running, 2)
        self.assertFalse(self.started[4].is_set())


class PostProgressTest(unittest.TestCase):
    """合并、转换时的进度和「还要多久」（2.9.2，群友：几小时的合集合并要等很久，不知道还要多久）"""
    STEPS = ('bitrate=4521.3kbits/s\ntotal_size=1000\nout_time_us=2000000\nout_time=00:00:02.000000\nspeed=80x\nprogress=continue\n'
             'bitrate=4521.3kbits/s\ntotal_size=5000\nout_time_us=6000000\nout_time=00:00:06.000000\nspeed=80x\nprogress=continue\n')

    def test_fraction(self):
        for seconds, size, want in ((10, 0, 0.6), (0, 10000, 0.5), (None, 10000, 0.5), (10, 10000, 0.6), (3, 0, 1.0), (0, 0, 0.0)):
            self.assertAlmostEqual(ffprog.fraction(self.STEPS, seconds, size), want, msg=(seconds, size))
        self.assertEqual(ffprog.fraction('', 10, 10000), 0.0)                                   # 还没写第一段
        self.assertEqual(ffprog.fraction('total_size=N/A\nout_time_us=N/A\n', 10, 10000), 0.0)
        self.assertAlmostEqual(ffprog.fraction('me_us=9\ntotal_size=1\nout_time_us=3000000\npro', 10, 0), 0.3)     # 从半截读起

    def test_eta(self):
        clock = [0.0]
        m = ffprog.Eta(lambda: clock[0])
        seen = []
        for at, f in ((0, 0), (3, 0.05), (3.2, 0.07), (4, 0.15), (8, 0.55), (11, 0.85), (12, 0.85), (20, 0.85), (20, 0.5)):
            clock[0] = at
            seen.append(m.update(f))
        # 等了 3 秒才开始干：从那里起算。头半秒不估。进度没动（挪索引那一步）接着倒数，估少了也不写 0。往回报的不理
        self.assertEqual(seen, [None, None, None, 9, 5, 2, 1, 1, 1])
        self.assertEqual(m.fraction, 0.85)
        clock[0], m = 0.0, ffprog.Eta(lambda: clock[0])
        m.update(0.001)
        clock[0] = 5
        self.assertIsNone(m.update(0.004))              # 才多了不到 1%：一除就是几十分钟，先不写
        clock[0] = 6
        self.assertEqual(m.update(0.02), 310)

    def test_words(self):
        self.assertEqual([ffprog.left_text(n) for n in (0, 59, 60, 185, 3725, 7200)],
                         ['1 秒', '59 秒', '1 分', '3 分 5 秒', '1 小时 2 分', '2 小时'])
        self.assertEqual([ffprog.post_text(*a) for a in ((None, None), (0, 5), (0.43, None), (0.431, 12), (1.0, 1))],
                         ['', '', ' 43%', ' 43% · 还要约 12 秒', ' 99% · 还要约 1 秒'])           # 没做完不写 100%

    def test_reason(self):
        """ffmpeg 失败时最后一行常常是没有用的「Conversion failed!」：从前面的话里找原因，电脑的问题优先"""
        self.assertEqual(ffprog.reason('[png @ 0001] Invalid PNG signature 0x3C.\n[out#0/image2 @ 1] x\nConversion failed!\n'), 'Invalid PNG signature')
        self.assertEqual(ffprog.reason('[h264 @ 1] Invalid data found\n[out#0/mp4 @ 1] Error writing trailer: No space left on device\nConversion failed!'),
                         'No space left on device')
        self.assertEqual((ffprog.reason(''), ffprog.reason('Conversion failed!')), ('', ''))

    def test_last_words_go_to_the_log(self):
        """合并失败时 yt-dlp 只报最后一行：ffmpeg 最后说的十几行写进日志，认得的原因补在报错后面"""
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor, FFmpegPostProcessorError
        src, log = os.path.join(_TMP, 'post_bad.ts'), []
        with open(src, 'wb') as f:
            f.write(b'x')

        def broken(pp, *_a, **_k):
            pp.write_debug('ffmpeg command line: ffmpeg -i …')
            pp.write_debug('\n'.join([*(f'第 {i} 行' for i in range(30)), '[png @ 1] Invalid PNG signature', '', 'Conversion failed!']))
            raise FFmpegPostProcessorError('Conversion failed!')
        with mock.patch.object(FFmpegPostProcessor, 'real_run_ffmpeg', broken), mock.patch.object(FFmpegPostProcessor, '_vd_ffprog', False, create=True):
            ffprog._install()
            opts = {'logger': core._Logger(lambda level, text: log.append(text)), 'vd_post_progress': lambda d: None}
            with core.new_ydl(opts) as ydl:
                pp = FFmpegPostProcessor(ydl)
                pp.basename = 'ffmpeg'
                with self.assertRaisesRegex(FFmpegPostProcessorError, '^.*Conversion failed!（Invalid PNG signature）$'):
                    pp.real_run_ffmpeg([(src, [])], [(os.path.join(_TMP, 'post_bad.mp4'), [])])
        said = next(x for x in log if '最后说的是' in x)
        self.assertEqual(said.splitlines()[1:], [*(f'第 {i} 行' for i in range(20, 30)), '[png @ 1] Invalid PNG signature', 'Conversion failed!'])

    def test_postprocessor_reports(self):
        """给 ffmpeg 加上 -progress，另一个线程读它写的文件报给任务；ffmpeg 的参数、结果、出错都照原样"""
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor, FFmpegPostProcessorError
        src = os.path.join(_TMP, 'post_in.ts')
        with open(src, 'wb') as f:
            f.write(b'x' * 4000)
        calls, reports = [], []

        def fake(self, input_path_opts, output_path_opts, **kw):
            calls.append((input_path_opts, output_path_opts, kw))
            steps = next((o[o.index('-progress') + 1] for _p, o in input_path_opts if '-progress' in o), None)
            if steps is None:
                return 'stderr text'
            self.assertTrue(steps.startswith('file:'))
            with open(steps[5:], 'w', encoding='utf-8') as f:
                f.write(PostProgressTest.STEPS)
            for _ in range(100):
                if reports:
                    break
                time.sleep(0.05)
            if kw.get('expected_retcodes') == (9,):
                raise FFmpegPostProcessorError('boom')
            return 'stderr text'
        with mock.patch.object(FFmpegPostProcessor, 'real_run_ffmpeg', lambda pp, *a, **kw: fake(self, *a, **kw)), \
                mock.patch.object(FFmpegPostProcessor, '_vd_ffprog', False, create=True):
            ffprog._install()
            with core.new_ydl({'quiet': True, 'vd_post_progress': reports.append}) as ydl:
                pp = FFmpegPostProcessor(ydl)
                pp.basename = 'ffmpeg'
                self.assertEqual(pp.real_run_ffmpeg([(src, ['-f', 'mpegts'])], [(os.path.join(_TMP, 'post_out.mp4'), ['-c', 'copy'])]),
                                 'stderr text')
                (ins, outs, kw), = calls
                self.assertEqual((ins[0][0], ins[0][1][0], ins[0][1][2:], outs, kw),
                                 (src, '-progress', ['-f', 'mpegts'], [(os.path.join(_TMP, 'post_out.mp4'), ['-c', 'copy'])], {}))
                self.assertEqual({k: reports[0][k] for k in ('pp', 'size', 'tail')}, {'pp': pp.pp_key(), 'size': 4000, 'tail': True})
                self.assertAlmostEqual(ffprog.fraction(reports[0]['steps'], 10, 0), 0.6)
                steps = ins[0][1][1][5:]
                self.assertFalse(os.path.exists(steps))                          # 进度文件用完就删
                reports.clear()
                with self.assertRaises(FFmpegPostProcessorError):                # 出错照原样抛，文件一样删
                    pp.real_run_ffmpeg([(src, [])], [(os.path.join(_TMP, 'post_out.mkv'), [])], expected_retcodes=(9,))
                self.assertFalse(os.path.exists(calls[-1][0][0][1][1][5:]))
                self.assertFalse(reports[-1]['tail'])
            # 不是我们的任务（没给回调）：一个字不改
            with core.new_ydl({'quiet': True}) as ydl:
                pp = FFmpegPostProcessor(ydl)
                pp.basename = 'ffmpeg'
                pp.real_run_ffmpeg([(src, ['-f', 'mpegts'])], [(os.path.join(_TMP, 'post_out.mp4'), [])])
                self.assertEqual(calls[-1][0], [(src, ['-f', 'mpegts'])])

    def test_half_done_file_is_removed(self):
        """做到一半出错、被取消的文件没有用：删掉这一次写出来的；本来就在的不碰"""
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor, FFmpegPostProcessorError
        folder = tempfile.mkdtemp(dir=_TMP)
        src, new, old = (os.path.join(folder, x) for x in ('in.m4a', 'out.mp3', 'old.mp3'))
        for path in (src, old):
            with open(path, 'wb') as f:
                f.write(b'x')

        def half(pp, _inputs, outputs, **_kw):
            for path, _ in outputs:
                with open(path, 'wb') as f:
                    f.write(b'half')
            raise FFmpegPostProcessorError('boom')
        with mock.patch.object(FFmpegPostProcessor, 'real_run_ffmpeg', half), mock.patch.object(FFmpegPostProcessor, '_vd_ffprog', False, create=True):
            ffprog._install()
            for stop, error in ((False, FFmpegPostProcessorError), (True, core.yt().DownloadCancelled)):
                with core.new_ydl({'quiet': True, 'vd_post_progress': lambda d: None, 'vd_post_stop': lambda stop=stop: stop}) as ydl:
                    pp = FFmpegPostProcessor(ydl)
                    pp.basename = 'ffmpeg'
                    with self.assertRaises(error):
                        pp.real_run_ffmpeg([(src, [])], [(new, []), (old, [])])
                self.assertEqual(sorted(os.listdir(folder)), ['in.m4a', 'old.mp3'])

    def test_task_shows_progress(self):
        s = core_settings()
        updates = []
        m = core.DownloadManager(lambda: s, updates.append, lambda *a: None)
        opt = core.QualityOption('视频', 'HD', 'v+a', 'video', streams=[('v', 16), ('a', 8)])
        vid = core.ParsedVideo(url='u', info={'id': 'one', 'duration': 10}, title='x', platform='test', duration=10, uploader='', options=[opt])
        t = core.DownloadTask(vid, opt, _TMP)
        report = lambda steps, pp='FixupM3u8', tail=True: m._on_post_progress(t, {'pp': pp, 'steps': steps, 'size': 10000, 'tail': tail})
        report(self.STEPS)
        self.assertIsNone(t.post)                       # 还没开始后处理：不理
        with mock.patch.object(m, '_local_merge'):
            m._on_postprocess(t, {'status': 'started', 'postprocessor': 'FixupM3u8'})
        self.assertEqual((t.status, t.stage, t.post), (core.MERGING, '修复封装', None))
        updates.clear()
        report(self.STEPS)
        self.assertAlmostEqual(t.post, 0.6 * (1 - ffprog.TAIL))         # MP4 最后还要挪索引：留出那一截
        report(self.STEPS)
        self.assertEqual(len(updates), 1)                               # 数字没变不动界面
        t.video.info['duration'] = None
        report(self.STEPS.replace('5000', '9000'), pp='ExtractAudio')   # 转音频、又不知道多长：大小对不上，不拿它当进度
        self.assertAlmostEqual(t.post, 0.6 * (1 - ffprog.TAIL))
        report(self.STEPS.replace('5000', '9000'), tail=False)
        self.assertAlmostEqual(t.post, 0.9)
        t.section = (100, 105)                                          # 只下一段：按这一段的长度
        report(self.STEPS.replace('6000000', '4900000'), tail=False)
        self.assertAlmostEqual(t.post, 0.98)
        m._on_postprocess(t, {'status': 'finished', 'postprocessor': 'FixupM3u8', 'info_dict': {}})
        self.assertEqual((t.post, t.post_eta), (None, None))            # 后面的弹幕版、放字幕有自己的进度
        report(self.STEPS)
        self.assertIsNone(t.post)


class LiveTest(unittest.TestCase):
    """直播：清晰度按档位列出来（GitHub #25），录的时候文件名不重复、不和别的下载抢名额"""
    @staticmethod
    def info(**kw):
        def f(name, note, q, proto='https', codec='avc'):
            return {'format_id': name, 'format_note': note, 'quality': q, 'ext': 'flv' if proto == 'https' else 'mp4',
                    'url': 'http://x/' + name, 'protocol': proto, 'vcodec': codec}
        return core.tidy_live({
            'id': '1', 'title': '某某的直播 2026-12-12 04:27', 'is_live': True, 'extractor_key': 'BiliLive', 'extractor': 'BiliLive',
            'webpage_url': 'https://live.bilibili.com/1',
            'formats': [f('blue-1', '蓝光', 3), f('source-0', '原画', 4, codec='hevc'), f('source-4', '原画', 4), f('4K-1', '4K', 5),
                        f('high-1', '超清', 2), f('high-2', '超清', 2, 'm3u8_native')], **kw})

    def test_qualities(self):
        info = self.info()
        o = core.build_options(info)
        self.assertEqual([x.label for x in o if x.kind == 'video'], ['4K · H.264', '原画 · H.264', '蓝光 · H.264', '超清 · H.264'])
        self.assertEqual([x.format for x in o if x.kind == 'video'][1], 'source-4')        # 兼容优先：不选 H.265 那个
        self.assertEqual(core.short_summary(info, o), '正在直播 · 最高 4K')
        self.assertEqual(core.platform_name(info), 'B站')

    def test_tidy(self):
        info = self.info()
        self.assertEqual((info['title'], info['vd_title']), ('某某的直播',) * 2)
        self.assertEqual({f['ext'] for f in info['formats']}, {'ts'})
        # 不是直播的不动
        video = {'title': '第 1 天 2026-12-12 04:27', 'formats': [{'ext': 'mp4', 'vcodec': 'avc1'}]}
        self.assertEqual(core.tidy_live(dict(video)), video)

    def task(self, info):
        o = core.build_options(info)
        return core.DownloadTask(core.ParsedVideo(url='u', info=info, title=info['title'], platform='B站', duration=None,
                                                  uploader='', options=o), o[0], _TMP)

    @needs('yt_dlp')
    def test_file_name(self):
        s = core_settings()
        for title in ('某某的直播', '很长的标题' * 30):      # 标题长的时候 yt-dlp 加在后面的时间会被截掉，两次录的就重名了
            info = self.info()
            info.update(title=title + ' 2026-12-12 04:27', vd_title=title)
            for s.filename_template in ('title_quality', 'title', 'title_id', 'uploader_title'):
                tmpl = core.DownloadManager._outtmpl(self.task(info), s)
                with core.new_ydl({**core.base_options(s, core._Logger()), 'outtmpl': {'default': tmpl}}) as ydl:
                    name = os.path.basename(ydl.prepare_filename({**info, 'ext': 'ts'}))
                self.assertRegex(name, r'[^\d] \d{4}-\d\d-\d\d \d\d_\d\d_\d\d( \[.+\])?\.ts$')
                self.assertEqual(len(re.findall(r'\d{4}-\d\d-\d\d', name)), 1, name)

    def test_does_not_wait_for_a_slot(self):
        s = core_settings()
        s.max_concurrent = 1
        go = threading.Event()
        m = core.DownloadManager(lambda: s, lambda t: None, lambda *a: None)
        m._download = lambda t: (go.wait(5), setattr(t, 'status', core.DONE))
        video = {'id': '2', 'title': 'v', 'formats': [{'format_id': '1', 'ext': 'mp4', 'vcodec': 'avc1', 'height': 720, 'url': 'http://x'}]}
        a, b, live = self.task(dict(video)), self.task(dict(video)), self.task(self.info())
        for t in (a, b, live):
            m.add(t)
        self.assertEqual([t.status for t in (a, b, live)], [core.RUNNING, core.QUEUED, core.RUNNING])
        go.set()
        for _ in range(100):
            if b.status == core.DONE and m._running == 0:
                break
            time.sleep(0.05)
        self.assertEqual((b.status, m._running), (core.DONE, 0))

    def test_slot_is_given_back(self):
        """录的中途重新解析、对方正好下播（is_live 没了）：「同时下载几个」的名额不能算错"""
        s = core_settings()
        m = core.DownloadManager(lambda: s, lambda t: None, lambda *a: None)
        m._download = lambda t: (t.video.info.update(is_live=False), setattr(t, 'status', core.DONE))
        live = self.task(self.info())
        with mock.patch.object(m, '_schedule', wraps=m._schedule) as again:
            m.add(live)
            for _ in range(100):
                if live.status == core.DONE and again.call_count > 1:
                    break
                time.sleep(0.05)
        self.assertEqual((live.status, m._running), (core.DONE, 0))

    @needs('yt_dlp')
    def test_convert_failed(self):
        """录好了、没能转成 MP4：存成 .ts，不算失败，也不算「已暂停」（对方断开的那一刻点了「结束录制」的也一样）；不要了的就删掉"""
        s = core_settings()
        for stop, want in ((None, (core.DONE, ['a.ts'])), ('finish', (core.DONE, ['a.ts'])), ('cancel', (core.CANCELED, ['a.mp4']))):
            t = self.task(self.info())
            t.out_dir = out = tempfile.mkdtemp(dir=_TMP)

            class Ydl:
                __enter__, __exit__ = lambda me: me, lambda me, *_a: False
                prepare_filename = staticmethod(lambda _i: os.path.join(out, 'a.ts'))

                @staticmethod
                def process_ie_result(*_a, **_k):
                    for name in ('a.ts', 'a.mp4'):
                        with open(os.path.join(out, name), 'wb') as f:
                            f.write(b'x')
                    t._stop = stop
                    raise core.yt().DownloadError('Conversion failed!')
            m = core.DownloadManager(lambda: s, lambda _t: None, lambda *a: None)
            with mock.patch.object(core, 'new_ydl', lambda *_a: Ydl()), mock.patch.object(core, 'site_cookies_fresh'), \
                    mock.patch.object(core, 'pick_fast_urls', lambda *_a: []):
                m._download(t)
            self.assertEqual((t.status, sorted(os.listdir(out))), want, stop)

    @needs('yt_dlp')
    @needs_program('ffmpeg')
    def test_cover_moves_nothing(self):
        """录完转成 MP4、写上封面：目录在文件末尾，录到的画面不用往后挪。挪几个 GB 要好几分钟，挪到一半退出软件，后半段就花了，又没法重录"""
        folder = tempfile.mkdtemp(dir=_TMP)

        def ff(*args):
            return subprocess.run([_FFMPEG, '-v', 'error', *args], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, check=True).stdout
        ff('-f', 'lavfi', '-i', 'testsrc=size=160x120:rate=10:duration=3', '-f', 'lavfi', '-i', 'sine=duration=3', '-c:v', 'libx264', 'live.flv')
        ff('-i', 'live.flv', '-frames:v', '1', 'cover.jpg')

        def handler(h, _n):
            h.send_response(200)
            h.end_headers()                     # 不说有多大，发完就断开：对方下播了
            with open(os.path.join(folder, h.path[1:]), 'rb') as f:
                h.wfile.write(f.read())
        srv = _Server(handler)
        self.addCleanup(srv.close)
        site, s = f'http://127.0.0.1:{srv.port}/', core_settings()
        s.embed_cover = True
        info = {'id': '1', 'title': '某某的直播', 'is_live': True, 'extractor': 'generic', 'extractor_key': 'Generic', 'webpage_url': site,
                'thumbnail': site + 'cover.jpg', 'formats': [{'format_id': '0', 'ext': 'ts', 'vcodec': 'avc1', 'acodec': 'mp4a', 'url': site + 'live.flv'}]}
        t = self.task(info)
        t.out_dir = out = tempfile.mkdtemp(dir=_TMP)
        core.DownloadManager(lambda: s, lambda _t: None, lambda *a: None)._download(t)
        self.assertEqual((t.status, os.listdir(out), t.filepath[-4:]), (core.DONE, [os.path.basename(t.filepath)], '.mp4'), t.error)
        with open(t.filepath, 'rb') as f:
            data = f.read()
        self.assertLess(data.index(b'mdat'), data.index(b'moov'))
        self.assertIn(b'covr', data)
        self.assertEqual(*(ff('-i', name, '-map', '0:v:0', '-map', '0:a:0', '-f', 'md5', '-') for name in ('live.flv', t.filepath)))

    @needs('yt_dlp')
    def test_flv_address(self):
        """直播间网页里找到的 .flv 地址：服务器不说有多大的是直播，说了的是普通文件"""
        def handler(h, _n):
            whole = b'FLV' + bytes(4000)
            part = h.path == '/range.flv' and h.headers.get('Range')
            h.send_response(206 if part else 200)
            h.send_header('Content-Type', 'video/x-flv')
            if part:
                whole = whole[:2]
                h.send_header('Content-Range', 'bytes 0-1/4003')
            if h.path != '/live.flv':
                h.send_header('Content-Length', str(len(whole)))
            h.end_headers()
            h.wfile.write(whole)
            for _ in range(100 if h.path == '/live.flv' else 0):        # 一直有新内容，等对方断开
                time.sleep(0.05)
                h.wfile.write(whole)
        srv = _Server(handler)
        try:
            opts = core.base_options(core_settings(), core._Logger())
            got = {p: core.extract(opts, f'http://127.0.0.1:{srv.port}/{p}.flv') for p in ('live', 'range', 'file')}
        finally:
            srv.close()
        self.assertEqual({p: (bool(i.get('is_live')), i['formats'][0]['ext']) for p, i in got.items()},
                         {'live': (True, 'ts'), 'range': (False, 'flv'), 'file': (False, 'flv')})

    def test_not_saved_for_next_time(self):
        t = self.task(self.info())
        t.status = core.PAUSED
        self.assertEqual(task_store._snapshot([t]), [])             # 直播不能接着录：下次打开不恢复

    def test_hints(self):
        for raw, want in (('ERROR: [twitch:stream] x: The channel is not currently live', '现在没有在直播'),
                          ('ERROR: [youtube] x: This live event will begin in 3 hours.', '还没有开始播'),
                          ('ERROR: [youtube] x: Premieres in 2 hours', '还没有开始播'),
                          ('ERROR: [youtube] x: This live stream recording is not available.', '直播已经结束了')):
            self.assertTrue(core.friendly_error(Exception(raw))[0].startswith(want), raw)


@needs('yt_dlp')
class FfmpegDownloadTest(unittest.TestCase):
    """由 ffmpeg 下载的（片段、录直播）：要有进度，暂停、取消、结束录制马上生效。用一个假的 ffmpeg 代替"""
    FAKE = '''import sys, threading, time
mode = sys.argv[1]
quit = threading.Event()
threading.Thread(target=lambda: sys.stdin.read(1) == 'q' and quit.set(), daemon=True).start()
if mode == 'fail':
    print('[https @ 0] HTTP error 403 Forbidden', file=sys.stderr)
    sys.exit(1)
n = 0
while not quit.is_set() and not (mode == 'done' and n == 10):
    if mode != 'stall' or n < 3:
        n += 1
    print(f'total_size={n * 1000}\\nout_time_us={n * 1000000}\\nprogress=continue', flush=True)
    time.sleep(0.1)
'''

    def setUp(self):
        core.yt()
        ffdl.install()
        self.script = os.path.join(_TMP, 'fake_ffmpeg.py')
        with open(self.script, 'w', encoding='utf-8') as f:
            f.write(self.FAKE)
        p = mock.patch.object(ffdl, '_PROGRESS', [])        # 这几个参数是给真的 ffmpeg 的
        p.start()
        self.addCleanup(p.stop)
        self.seen = []

    def run_job(self, mode, info, stop=lambda: False, finish=None, stall=60):
        from yt_dlp.downloader import external
        test = self

        class FD:
            params = {'vd_should_stop': stop, 'vd_finish': finish}

            @staticmethod
            def undo_temp_name(name):
                return name.removesuffix('.part')

            @staticmethod
            def _hook_progress(d, _info):
                test.seen.append(d)
        ffdl._now.job = job = ffdl._Job(FD(), 'a.mp4.part', info)
        job.LIVE_STALL = stall
        try:
            with external.Popen([sys.executable, self.script, mode], stdin=subprocess.PIPE) as proc:
                try:
                    return proc.wait()
                except BaseException:
                    proc.kill()
                    raise
        finally:
            ffdl._now.job = None

    def test_section_progress(self):
        self.assertEqual(self.run_job('done', {'section_start': 100, 'section_end': 110}), 0)
        last = self.seen[-1]
        self.assertEqual(last['filename'], 'a.mp4')
        self.assertEqual(last['total_bytes_estimate'], 10000)        # 10 秒的片段、每秒 1000 字节
        self.assertGreater(last['downloaded_bytes'], self.seen[0]['downloaded_bytes'])
        self.assertTrue(any(d['speed'] and d['eta'] is not None for d in self.seen))

    def test_stops_at_once(self):
        t0 = time.monotonic()
        with self.assertRaises(core.yt().DownloadCancelled):
            self.run_job('forever', {'section_start': 0, 'section_end': 9999}, stop=lambda: time.monotonic() - t0 > 1)
        self.assertLess(time.monotonic() - t0, 4)

    def test_error_text(self):
        with self.assertRaises(core.yt().DownloadError) as e:
            self.run_job('fail', {'section_start': 0, 'section_end': 10})
        self.assertIn('HTTP Error 403: Forbidden', str(e.exception))        # 下载任务看到它会重新解析再试

    def test_live_finish_and_stall(self):
        t0 = time.monotonic()
        self.assertEqual(self.run_job('forever', {'is_live': True}, finish=lambda: time.monotonic() - t0 > 1), 0)
        self.assertGreater(self.seen[-1]['vd_seconds'], 2)
        t0 = time.monotonic()
        self.assertEqual(self.run_job('stall', {'is_live': True}, finish=lambda: False, stall=1), 0)       # 一直没有新数据：当成断了
        self.assertLess(time.monotonic() - t0, 6)


_FFMPEG = PROGRAMS['ffmpeg']


@needs('yt_dlp')
@needs_program('ffmpeg')
class DolbyVisionMergeTest(unittest.TestCase):
    """电脑版合并杜比视界：ffmpeg 默认会悄悄丢掉杜比视界标记（dvvC），存下来就只是普通 HDR"""

    @staticmethod
    def mark(data):
        """给普通 H.265 的 MP4 加上杜比视界标记（规格 8，能当 HLG 放）"""
        b = bytearray(data)
        boxes, at, end = [], 0, len(b)
        for name in (b'moov', b'trak', b'mdia', b'minf', b'stbl', b'stsd', b'hvc1'):
            while bytes(b[at + 4:at + 8]) != name:
                at += struct.unpack('>I', b[at:at + 4])[0]
                assert at < end
            end = at + struct.unpack('>I', b[at:at + 4])[0]
            boxes.append(at)
            at += 16 if name == b'stsd' else 8
        box = struct.pack('>I4s', 32, b'dvvC') + bytes([1, 0, 8 << 1, 4 << 3 | 0b101, 4 << 4]) + bytes(19)
        b[end:end] = box
        for i in boxes:
            b[i:i + 4] = struct.pack('>I', struct.unpack('>I', b[i:i + 4])[0] + len(box))
        return bytes(b)

    def setUp(self):
        core.yt()
        ffprog.install()
        self.dir = tempfile.mkdtemp(prefix='vd-dv-', dir=_TMP)
        self.files, self.asked = {}, []
        frag = ['-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4']
        for name, args in (('v.mp4', ['testsrc2=size=160x90:rate=10', '-t', '4', '-pix_fmt', 'yuv420p10le', '-c:v', 'libx265',
                                      '-x265-params', 'log-level=error:keyint=10', '-tag:v', 'hvc1']),
                           ('a.m4a', ['sine=duration=4', '-c:a', 'aac'])):
            out = os.path.join(self.dir, name)
            subprocess.run([_FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', *args, *frag, out], check=True, stdin=subprocess.DEVNULL)
            with open(out, 'rb') as f:
                self.files[name] = f.read()
            os.remove(out)
        self.files['v.mp4'] = self.mark(self.files['v.mp4'])
        self.srv = _Server(self.serve)
        self.addCleanup(self.srv.close)

    def serve(self, h, _n):
        data = self.files[h.path.strip('/')]
        self.asked.append(h.path)
        m = re.match(r'bytes=(\d+)-(\d*)', h.headers.get('Range') or '')
        a, z = (int(m[1]), min(int(m[2] or len(data)), len(data) - 1)) if m else (0, len(data) - 1)
        h.send_response(206 if m else 200)
        h.send_header('Accept-Ranges', 'bytes')
        h.send_header('Content-Length', str(z - a + 1))
        if m:
            h.send_header('Content-Range', f'bytes {a}-{z}/{len(data)}')
        h.end_headers()
        try:
            h.wfile.write(data[a:z + 1])
        except OSError:
            pass

    def prepare(self, update=lambda t: None):
        url = f'http://127.0.0.1:{self.srv.port}/'
        info = {'id': 'v1', 'title': '测试', 'webpage_url': url, 'extractor': 'generic', 'extractor_key': 'Generic', 'duration': 4,
                'formats': [{'format_id': 'a', 'url': url + 'a.m4a', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2'},
                            {'format_id': 'v', 'url': url + 'v.mp4', 'ext': 'mp4', 'vcodec': 'dvh1.08.01', 'acodec': 'none'}]}
        opt = core.QualityOption('杜比视界', '杜比视界', 'v+a', 'video', streams=[('v', 0), ('a', 0)])
        v = core.ParsedVideo(url=url, info=info, title='测试', platform='网页', duration=4, uploader='', options=[opt])
        mgr = core.DownloadManager(lambda: core_settings(), update, lambda lv, m: None)
        mgr._download_extras = lambda t, lg: None
        return mgr, core.DownloadTask(v, opt, self.dir)

    def download(self, section=None, precise=False, files=1):
        mgr, t = self.prepare()
        t.section, t.precise = section, precise
        mgr._download(t)
        self.assertEqual((t.status, t.error), (core.DONE, ''))
        self.assertEqual(len(os.listdir(self.dir)), files, os.listdir(self.dir))
        with open(t.filepath, 'rb') as f:
            return f.read()

    def test_download_and_merge_without_null_device(self):
        with mock.patch.object(os, 'devnull', os.path.join(self.dir, 'missing', 'device')):
            data = self.download()
        self.assertIn(b'dvvC', data)
        self.assertIn(b'mp4a', data)

    def test_merge_recovers_from_transient_probe_before_reading_media(self):
        """第一次启动被占用时，yt-dlp 会一直记着「没装」。重新检测后再下，两路各取一次。"""
        from yt_dlp.postprocessor import ffmpeg
        probe, attempts = ffmpeg._get_exe_version_output, []
        cache = {None: None, 'other': False, 'previous': '8.0'}

        def busy_once(path, args):
            if os.path.splitext(os.path.basename(path))[0] == 'ffmpeg':
                attempts.append(path)
                if len(attempts) == 1:
                    return False
            return probe(path, args)

        with mock.patch.object(ffmpeg.FFmpegPostProcessor, '_version_cache', cache), \
                mock.patch.object(ffmpeg.FFmpegPostProcessor, '_features_cache', {}), \
                mock.patch.object(ffmpeg, '_get_exe_version_output', busy_once):
            mgr, task = self.prepare()
            settings = core_settings()
            settings.connections = 1
            mgr.get_settings = lambda: settings
            mgr._download(task)
            self.assertEqual(task.status, core.DONE, task.error)
            with open(task.filepath, 'rb') as f:
                data = f.read()
        self.assertIn(b'dvvC', data)
        self.assertIn(b'mp4a', data)
        self.assertCountEqual(self.asked, ['/v.mp4', '/a.m4a'])
        self.assertEqual(len(attempts), 2)
        self.assertTrue(cache[attempts[-1]])
        self.assertEqual([cache[k] for k in (None, 'other', 'previous')], [None, False, '8.0'])

    def test_merge_probe_denied_then_manually_retried(self):
        """启动权限长期被拒绝时给出原因，解除后不必重开软件。"""
        from yt_dlp.postprocessor import ffmpeg
        mgr, task = self.prepare()
        settings = core_settings()
        settings.connections = 1
        mgr.get_settings = lambda: settings
        err = PermissionError('blocked')
        err.winerror = 5
        with mock.patch.object(ffmpeg.FFmpegPostProcessor, '_version_cache', {None: None, _FFMPEG: False}), \
                mock.patch.object(ffmpeg.FFmpegPostProcessor, '_features_cache', {}):
            with mock.patch.object(ffmpeg, '_get_exe_version_output', return_value=False), \
                    mock.patch.object(subprocess, 'run', side_effect=err):
                mgr.add(task)
                self.assertTrue(task._settled.wait(10))
            self.assertEqual((task.status, self.asked), (core.FAILED, []))
            self.assertIn('启动', task.error)
            self.assertIn('WinError 5', task.error_raw)
            mgr.resume(task)
            self.assertTrue(task._settled.wait(15))
            self.assertEqual((task.status, task.error_raw), (core.DONE, ''), task.error)
            self.assertCountEqual(self.asked, ['/v.mp4', '/a.m4a'])

    def test_merge_stop_during_second_probe(self):
        from yt_dlp.postprocessor import ffmpeg
        mgr, task = self.prepare()

        def cancel(task, _seconds):
            task._stop = 'cancel'
            return True

        mgr._wait = cancel
        with mock.patch.object(ffmpeg.FFmpegPostProcessor, '_version_cache', {None: None}), \
                mock.patch.object(ffmpeg, '_get_exe_version_output', return_value=False):
            mgr._download(task)
        self.assertEqual((task.status, self.asked), (core.CANCELED, []))

    def test_cached_probe_then_dll_failure_reuses_both_streams(self):
        """曾经可用，正式合并时丢了 DLL。模拟进程无输出退出，修复后重试只合并，不能把两路重新下。"""
        from yt_dlp.postprocessor import ffmpeg
        mgr, task = self.prepare()
        settings = core_settings()
        settings.connections = 1
        mgr.get_settings = lambda: settings

        class MissingDLL(ffmpeg.Popen):
            def __init__(self, args, *rest, **kwargs):
                super().__init__([sys.executable, '-c', 'pass'], *rest, **kwargs)

            def communicate_or_kill(self, *args, **kwargs):
                result = super().communicate_or_kill(*args, **kwargs)
                self.returncode = -1073741515
                return result

        cache = {None: None, _FFMPEG: '8.0'}
        with mock.patch.object(ffmpeg.FFmpegPostProcessor, '_version_cache', cache), \
                mock.patch.object(ffmpeg.FFmpegPostProcessor, '_features_cache', {_FFMPEG: {}}), \
                mock.patch.object(ffmpeg, '_get_exe_version_output', side_effect=AssertionError('已成功的检测不应重复')):
            with mock.patch.object(ffmpeg, 'Popen', MissingDLL):
                mgr.add(task)
                self.assertTrue(task._settled.wait(10))
            self.assertEqual(task.status, core.FAILED)
            self.assertIn('依赖', task.error)
            self.assertIn('0xC0000135', task.error_raw)
            self.assertNotIn(_FFMPEG, task.error_raw)
            self.assertCountEqual(self.asked, ['/v.mp4', '/a.m4a'])
            mgr.resume(task)
            self.assertTrue(task._settled.wait(15))
            self.assertEqual((task.status, task.error_raw), (core.DONE, ''), task.error)
            self.assertCountEqual(self.asked, ['/v.mp4', '/a.m4a'])

    def test_merge_keeps_dolby_vision(self):
        from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
        import shutil
        # 同盘保存只移动成品一次，不能额外复制整片。保留旁边的任务文件。
        neighbor = os.path.join(self.dir, '测试 [杜比视界].mp4.keep')
        with open(neighbor, 'wb') as f:
            f.write(b'other')
        merge = FFmpegMergerPP.run
        stamps = []

        def record(pp, info):
            result = merge(pp, info)
            stamps.append(os.stat(result[1]['filepath']).st_ino)
            return result

        with mock.patch.object(FFmpegMergerPP, 'run', record), mock.patch.object(shutil, 'copyfile', wraps=shutil.copyfile) as copy:
            self.assertIn(b'dvvC', self.download(files=2))
        copy.assert_not_called()
        output, = [p for p in os.listdir(self.dir) if p.endswith('.mp4')]
        self.assertEqual(stamps, [os.stat(os.path.join(self.dir, output)).st_ino])
        with open(neighbor, 'rb') as f:
            self.assertEqual(f.read(), b'other')

    def test_cancel_while_merging(self):
        """合并几个 GB 的视频要好几分钟：点取消马上停，什么都不留下。以前要等它做完，还显示「已完成」（2.9.5）"""
        at = []

        def update(t):
            if t.status == core.MERGING and not at:
                at.append(time.monotonic() + 0.5)
                threading.Timer(0.5, setattr, (t, '_stop', 'cancel')).start()
        mgr, t = self.prepare(update)
        build = mgr._build_opts
        # -re：照播放的速度读，4 秒的片子要合并 4 秒
        mgr._build_opts = lambda task, log: (o := build(task, log)) | {'postprocessor_args': {**o['postprocessor_args'], 'merger+ffmpeg_i1': ['-re']}}
        mgr._download(t)
        self.assertEqual((t.status, t.error), (core.CANCELED, ''))
        self.assertLess(time.monotonic() - at[0], 1.5)
        self.assertEqual(os.listdir(self.dir), [])

    def test_exit_while_processing(self):
        """合并、转 MP3、写封面、取音轨、换封装，做到一半退出软件：马上停下。重新打开点「继续」只再做这一步，不用重下，也不留半截文件"""
        from app import ffmpeg_runner, task_store
        url, run = f'http://127.0.0.1:{self.srv.port}/', ffmpeg_runner.run_ffmpeg
        tracks = ['-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10', '-f', 'lavfi', '-i', 'sine', '-t', '4', '-pix_fmt', 'yuv420p',
                  '-c:v', 'libx264', '-c:a', 'aac']
        for name, args in (('p.mp4', tracks), ('s.ts', tracks), ('c.jpg', ['-f', 'lavfi', '-i', 'testsrc2=size=160x90', '-frames:v', '1'])):
            subprocess.run([_FFMPEG, '-v', 'error', *args, os.path.join(self.dir, name)], check=True, stdin=subprocess.DEVNULL)
            with open(os.path.join(self.dir, name), 'rb') as f:
                self.files[name] = f.read()
            os.remove(os.path.join(self.dir, name))
        self.files['s.m3u8'] = b'#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\ns.ts\n#EXT-X-ENDLIST\n'
        whole = dict(format_id='p', url=url + 'p.mp4', ext='mp4', vcodec='avc1', acodec='mp4a.40.2')
        hls = whole | dict(url=url + 's.m3u8', protocol='m3u8_native')
        # 哪一步、下的是什么、转成什么、有没有封面、让哪个输入照播放的速度读（4 秒的片子做 4 秒）、成品开头
        for stage, fmt, convert, cover, slow, head in (
                ('合并音视频', None, '', False, 'merger+ffmpeg_i1', b'ftyp'), ('转换音频', None, 'mp3', False, 'extractaudio+ffmpeg_i', b'ID3'),
                ('写入封面', None, 'mp3', True, 'embedthumbnail+ffmpeg_i1', b'ID3'), ('提取音轨', whole, 'm4a', False, '', b'ftyp'),
                ('修复封装', hls, '', False, 'fixupm3u8+ffmpeg_i', b'ftyp')):
            for what in ('退出', '取消'):
                with self.subTest(stage, what=what):
                    at = []

                    def update(t):
                        if t.stage == stage and not at:
                            at.append(time.monotonic() + 0.5)
                            threading.Timer(0.5, mgr.pause_for_exit if what == '退出' else lambda: setattr(t, '_stop', 'cancel')).start()
                    mgr, t = self.prepare(update)
                    mgr.tasks.append(t)
                    if fmt:
                        t.video.info['formats'], t.option.format, t.option.streams = [fmt], 'p', [('p', 0)]
                    if convert:
                        t.option.kind, t.option.convert = 'audio', convert
                        if not fmt:
                            t.option.format, t.option.streams = 'a', [('a', 0)]
                    if cover:
                        t.video.info['thumbnail'] = url + 'c.jpg'
                    build = mgr._build_opts
                    mgr._build_opts = lambda task, log: (o := build(task, log)) | {'postprocessor_args': {**o['postprocessor_args'], slow: ['-re']}}
                    with mock.patch.object(ffmpeg_runner, 'run_ffmpeg', lambda cmd, **k: run([cmd[0], '-re', *cmd[1:]], **k)):
                        mgr._download(t)
                    self.assertEqual((t.status, t.error), (core.PAUSED if what == '退出' else core.CANCELED, ''))
                    self.assertLess(time.monotonic() - at[0], 1.5)
                    if what == '取消':
                        self.assertEqual(os.listdir(self.dir), [])
                        continue
                    with mock.patch.object(task_store, 'PATH', os.path.join(tempfile.mkdtemp(dir=_TMP), 'tasks.json')):
                        task_store.save([t])
                        t, = task_store.load()              # 重新打开软件
                    mgr._build_opts, self.asked = build, []
                    mgr._download(t)
                    self.assertEqual((t.status, t.error, {*self.asked} - {'/c.jpg'}), (core.DONE, '', set()))      # 封面那张小图可以再取一次
                    self.assertEqual(os.listdir(self.dir), [os.path.basename(t.filepath)])
                    with open(t.filepath, 'rb') as f:
                        self.assertIn(head, f.read(8))
                    os.remove(t.filepath)

    def test_section_keeps_dolby_vision(self):
        self.assertIn(b'dvvC', self.download((1, 3)))

    def test_precise_section_is_another_file(self):
        # 同一段先下了快速剪的，再要一份精确剪的：是另一个文件，不能显示「已存在」了事
        self.assertNotEqual(self.download((1, 3)), self.download((1, 3), precise=True, files=2))
