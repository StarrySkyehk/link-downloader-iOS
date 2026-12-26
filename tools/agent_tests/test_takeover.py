"""下载进程中途没了：软件开着就接着下，软件没开就等下次打开时把记录改对。只操作本测试启动的进程。"""
import asyncio
import contextlib
import threading
import time
import types
from unittest import mock

from app import ai_assistant
from app.ai_assistant import Assistant
from link_agent import worker
from link_agent.store import Store

from .test_mcp import Harness


class Takeover(Harness):
    async def wait_jobs(self, assistant, expected, seconds=25):
        try:
            async with asyncio.timeout(seconds):
                while assistant.jobs() != expected:
                    await asyncio.sleep(.1)
        except TimeoutError:
            self.assertEqual(assistant.jobs(), expected)

    async def take_over(self, gave_up):
        """软件没开时 AI 工具自己先下着，用户照提示打开了软件。关掉 AI 工具以后，正在下的和排队的都由软件接着下"""
        pause = self.site.pause = threading.Event()
        self.addCleanup(pause.set)
        self.addCleanup(setattr, self.site, 'pause', None)
        self.addCleanup(setattr, self.site, 'delay', self.site.delay)
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            first = await self.call(client, 'start_download', **self.choice(doc))
            self.assertIn('没有打开', (await self.wait_some_bytes(client, first))['notice'])
            assistant = self.enterContext(self.desktop())
            doc = await self.inspect(client, '/silent.mp4')
            second = await self.call(client, 'start_download', **self.choice(doc))
            self.assertEqual((second['status'], second['run_by_app']), ('queued', False))
            self.assertNotIn('notice', second)              # 软件已经开着，不再说「没有打开」
            self.execute("UPDATE jobs SET updated=updated-60 WHERE status='queued'")        # 排了一分钟
            async with asyncio.timeout(11):
                while not assistant.downloading():              # 软件派了一个进程去等着
                    await asyncio.sleep(.05)
                while gave_up and assistant.downloading():      # 等了几秒没轮到，退出了
                    await asyncio.sleep(.05)
        self.site.pause, self.site.delay = None, .01
        await self.wait_jobs(assistant, {'completed': 2})
        self.assertEqual([row[0] for row in self.execute('SELECT id FROM jobs ORDER BY updated')],
                         [first['job_id'], second['job_id']])           # 做到一半的那个先下
        self.assertEqual(self.site.requests['/slow.mp4', False], 2)
        self.assertFalse(list((self.root / 'files').glob('.work-*')))

    async def test_app_takes_over_while_its_process_still_waits_for_a_turn(self):
        await self.take_over(gave_up=False)

    async def test_app_takes_over_after_its_process_gave_up_waiting(self):
        await self.take_over(gave_up=True)

    async def test_another_ai_tool_does_not_spoil_the_takeover(self):
        """两个 AI 工具都连着，软件中途打开了，关掉正在下的那个：另一个查进度、看最近下载、接着下别的，都轮不到它来记成「已中断」"""
        self.addCleanup(setattr, self.site, 'pause', None)
        self.addCleanup(setattr, self.site, 'delay', self.site.delay)
        async with self.client() as other:
            for ask in ('get_status', 'recent_downloads', 'start_download'):
                with self.subTest(ask=ask):
                    pause, self.site.delay = threading.Event(), .01
                    self.site.pause = pause
                    extra = self.choice(await self.inspect(other, '/silent.mp4'))
                    async with self.client() as client:
                        job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/delay')))
                        await self.wait_some_bytes(client, job)
                        app = self.desktop()
                        assistant = app.__enter__()
                        self.addCleanup(app.__exit__, None, None, None)
                        async with asyncio.timeout(5):
                            while not assistant._live:
                                await asyncio.sleep(.05)
                        self.site.pause = None
                    pause.set()
                    jobs = [job]
                    if ask == 'recent_downloads':
                        await self.call(other, ask)
                    elif ask == 'start_download':
                        jobs.append(await self.call(other, ask, **extra))
                    for one in jobs:
                        self.assertEqual((await self.wait_job(other, one))['status'], 'completed')
                    app.__exit__(None, None, None)
                    self.assertFalse(list((self.root / 'files').glob('.work-*')))

    async def test_an_app_that_never_comes_is_not_waited_for(self):
        """软件开着却卡住了：等它一会儿，一直没来就记成中断，不能永远显示在下"""
        pause = self.site.pause = threading.Event()
        self.addCleanup(pause.set)
        self.addCleanup(setattr, self.site, 'pause', None)
        async with self.client() as other:
            async with self.client() as client:
                job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/delay')))
                await self.wait_some_bytes(client, job)
                self.enterContext(self.desktop(helps=False))
            self.assertEqual((await self.call(other, 'get_status', job_id=job['job_id']))['status'], 'running')
            self.execute("UPDATE jobs SET updated=updated-60 WHERE status='running'")
            ended = await self.call(other, 'get_status', job_id=job['job_id'])
            self.assertEqual((ended['status'], ended['can_retry']), ('interrupted', True))

    async def test_a_stalled_download_still_counts_as_looked_after(self):
        """连接卡着、一个字节都没来的时候，也隔几秒记一次时间"""
        pause = self.site.pause = threading.Event()
        self.addCleanup(pause.set)
        self.addCleanup(setattr, self.site, 'pause', None)
        async with self.client() as client:
            job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/delay')))
            await self.wait_some_bytes(client, job)
            (before,), = self.execute("SELECT updated FROM jobs WHERE status='running'")
            async with asyncio.timeout(8):
                while self.execute("SELECT updated FROM jobs WHERE status='running'")[0][0] - before < 3:
                    await asyncio.sleep(.3)

    def test_waiting_behind_a_busy_queue_means_taking_it_over(self):
        """软件派去的进程要等锁，说明刚才还有人在下，等到了就接着下。锁空着，才是上次剩下的"""
        self.runtime.home.mkdir(parents=True)
        store, seen = Store(self.runtime), []
        with mock.patch.object(worker, 'drain', lambda _store, *how: seen.append(how)):
            for by_app in (True, False):
                worker.run_queue(self.runtime, by_app)
                with store.execution_lock():
                    waiting = threading.Thread(target=worker.run_queue, args=(self.runtime, by_app))
                    waiting.start()
                    time.sleep(.3)
                waiting.join(5)
        self.assertEqual(seen, [(True, False), (True, True), (False, False), (False, False)])

    def test_someone_is_always_on_record_while_taking_over(self):
        """接手时，清掉旧的「谁在下」和记上自己是一次写进去的。分两次的话，另一个 AI 工具正好在中间排了一个，会记成「未能启动」"""
        self.runtime.home.mkdir(parents=True)
        for by_app in (True, False):
            store, seen = Store(self.runtime), []
            with store.db(True) as db:
                db.execute('DELETE FROM runner')
                db.execute('INSERT INTO runner(id,by_app) VALUES(1,0)')

            @contextlib.contextmanager
            def watched(write=False, real=store.db):
                with real(write) as db:
                    yield db
                with real() as db:
                    seen.append([row['by_app'] for row in db.execute('SELECT by_app FROM runner')])
            with mock.patch.object(store, 'db', watched), mock.patch.object(worker.proc_job, 'install'):
                worker.drain(store, by_app, resume=by_app)
            self.assertEqual((seen[0], seen[1], seen[-1]), ([by_app], [by_app], []))

    async def test_crashed_download_does_not_take_the_queue_along(self):
        """软件自己启动的下载进程崩了：正在下的记为中断，不反复试；后面排队的接着下"""
        assistant = self.enterContext(self.desktop())
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            await self.wait_some_bytes(client, await self.call(client, 'start_download', **self.choice(doc)))
            doc = await self.inspect(client, '/silent.mp4')
            await self.call(client, 'start_download', **self.choice(doc))
            self.execute("UPDATE jobs SET updated=updated-60 WHERE status='queued'")
            assistant._proc.kill()
        await self.wait_jobs(assistant, {'completed': 1, 'interrupted': 1})
        self.assertEqual(self.site.requests['/slow.mp4', False], 1)
        if list((self.root / 'files').glob('.work-*')):         # 电脑忙时系统还没放开那个文件：登记留着，下次再清
            Store(self.runtime).reconcile(force=True)
        self.assertFalse(list((self.root / 'files').glob('.work-*')))

    async def test_leftovers_are_settled_when_the_app_starts(self):
        """软件没开时关掉了 AI 工具：下次打开软件就把记录改对、清掉半成品，不会自己下起来"""
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            await self.wait_some_bytes(client, await self.call(client, 'start_download', **self.choice(doc)))
            doc = await self.inspect(client, '/silent.mp4')
            await self.call(client, 'start_download', **self.choice(doc))
        self.execute("UPDATE jobs SET updated=updated-60 WHERE status='queued'")
        self.assertEqual(Assistant(self.runtime).jobs(), {'running': 1, 'queued': 1})
        self.assertTrue(list((self.root / 'files').glob('.work-*')))
        assistant = self.enterContext(self.desktop())
        await self.wait_jobs(assistant, {'interrupted': 2})
        self.assertFalse(list((self.root / 'files').glob('.work-*')))
        self.assertEqual((self.site.requests['/slow.mp4', False], self.site.requests['/silent.mp4', False]), (1, 0))

    def test_broken_helper_is_not_started_over_and_over(self):
        """下载进程一启动就退出（程序文件坏了）：越隔越久才再试，不会每几秒来一次"""
        clock, started = [100.0], []
        assistant = Assistant(self.runtime)
        with mock.patch.object(ai_assistant.time, 'monotonic', lambda: clock[0]), \
                mock.patch.object(assistant, '_counts', lambda since=0: {'running': 1}), \
                mock.patch.object(type(self.runtime), 'start', lambda _self, mode: started.append(mode)
                                  or types.SimpleNamespace(poll=lambda: 1)):
            for _ in range(3600 * 4):
                clock[0] += .25
                assistant.tick(False)
        self.assertEqual(started[0], 'app-drain')
        self.assertLess(len(started), 12)
        self.assertGreater(len(started), 5)
