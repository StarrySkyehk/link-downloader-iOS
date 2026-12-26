"""复现 Windows Job 清理、无 Job 的主机断连和执行器被中断。只操作本测试启动的进程。"""
import asyncio
import json
import sys
import threading

from .fixture import NO_WINDOW, streams
from .test_mcp import Harness


class Lifecycle(Harness):
    async def test_retry_respects_queue_capacity_and_order(self):
        # 用六张自制图的不同组合排满队列，两个独立客户端抢同一个空位。
        self.site.pages['/six'] = '<article>' + ''.join(f'<img src="/{n}.png">' for n in (1, 2, 3)*2) + '</article>'
        pause = threading.Event()
        self.site.pause = pause
        try:
            async with self.client() as client, self.client(mode='legacy') as other:
                one = await self.inspect(client, '/delay')
                opts = self.choice(await self.inspect(client, '/six'), 'gallery')
                self.site.short.add('/1.png')
                first = await self.call(client, 'start_download', **opts, images=[1])
                failed = await self.wait_job(client, first)
                self.assertTrue(failed['can_retry'])
                self.site.short.discard('/1.png')
                retry = dict(job_id=failed['job_id'], attempt=1, confirmed=True)
                slow = await self.call(client, 'start_download', **self.choice(one))
                await self.wait_some_bytes(client, slow)
                waiting = []
                for bits in range(2, 22):
                    indices = [i+1 for i in range(6) if bits & (1 << i)]
                    job = await self.call(client, 'start_download', **opts, images=indices)
                    self.assertEqual(job['status'], 'queued')
                    waiting.append(job['job_id'])
                recent = await self.call(other, 'recent_downloads')
                self.assertEqual([j['job_id'] for j in recent['jobs']], waiting[-1:-16:-1])
                over = await self.call(other, 'start_download', **opts, images=[6])
                self.assertEqual(over.get('code'), 'busy')
                blocked = await self.call(client, 'retry_download', **retry)
                self.assertEqual(blocked.get('code'), 'busy', blocked)
                self.assertEqual((await self.call(client, 'get_status', job_id=retry['job_id']))['attempt'], 1)
                await self.call(other, 'cancel_download', job_id=waiting.pop())
                replies = await asyncio.gather(*(self.call(c, 'retry_download', **retry) for c in (client, other)))
                for reply in replies:
                    self.assertEqual(reply['attempt'], 2)
                    self.assertEqual(reply['jobs_ahead'], 20)
                for key in waiting:
                    await self.call(client, 'cancel_download', job_id=key)
                await self.call(other, 'cancel_download', job_id=slow['job_id'])
                pause.set()
                path, = await self.finished(client, replies[0])
                self.assertEqual(path.read_bytes(), self.site.media['/1.png'])
                self.assertEqual(self.site.requests['/1.png', False], 2)
        finally:
            self.site.short.discard('/1.png')
            self.site.pages.pop('/six', None)
            self.site.pause = None
            if self.database.is_file():
                self.execute("UPDATE jobs SET status='canceled' WHERE status='queued'")
                self.execute("UPDATE jobs SET status='canceling' WHERE status='running'")
            pause.set()

    async def test_cancel_when_the_connection_stalls(self):
        pause = threading.Event()
        self.site.pause = pause
        try:
            async with self.client() as client:
                doc = await self.inspect(client, '/delay')
                job = await self.call(client, 'start_download', **self.choice(doc))
                await self.wait_some_bytes(client, job)
                await asyncio.sleep(.4)
                await self.call(client, 'cancel_download', job_id=job['job_id'])
                outcome = await self.call(client, 'get_status', job_id=job['job_id'], wait_seconds=3)
                self.assertEqual(outcome['status'], 'canceled', outcome)
                self.assertFalse(list((self.root/'files').glob('**/*')))
                self.assertEqual(self.site.requests['/slow.mp4', False], 1)
        finally:
            pause.set()
            self.site.pause = None

    async def test_queue_positions_and_cancel_before_transfer(self):
        self.enterContext(self.desktop())
        async with self.client() as client:
            one = await self.inspect(client, '/delay')
            gallery = await self.inspect(client, '/pictures')
            start = await self.call(client, 'start_download', **self.choice(one))
            await self.wait_some_bytes(client, start)
            opts = self.choice(gallery, 'gallery')
            second = await self.call(client, 'start_download', **opts, images=[2])
            third = await self.call(client, 'start_download', **opts, images=[1, 3])
            self.assertEqual((second['jobs_ahead'], third['jobs_ahead']), (1, 2))
            self.assertEqual(third['selection']['images'], [1, 3])
            self.assertEqual((await self.call(client, 'cancel_download', job_id=second['job_id']))['status'],
                             'canceled')
            newer = await self.call(client, 'get_status', job_id=third['job_id'])
            self.assertEqual(newer['jobs_ahead'], 1)
            paths = await self.finished(client, newer)
            self.assertEqual([p.name for p in paths], ['图片_01.png', '图片_03.png'])
            self.assertEqual(self.site.requests['/2.png', False], 0)
            self.assertEqual(len(await self.finished(client, start)), 1)

    async def test_open_app_keeps_downloading_after_the_ai_tool_quits(self):
        assistant = self.enterContext(self.desktop())
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            job = await self.call(client, 'start_download', **self.choice(doc))
            snapshot = await self.wait_some_bytes(client, job)
            self.assertIs(snapshot['run_by_app'], True)
            self.assertNotIn('notice', snapshot)
            self.assertEqual(assistant.pending(), 1)
        # 上个 MCP 客户端已经回收整个进程树。在连接新客户端之前必须能看到下载仍在进行。
        await asyncio.sleep(.8)
        self.assertGreater(self.execute('SELECT bytes FROM jobs')[0][0], snapshot['bytes_received'])
        async with self.client(mode='legacy') as client:
            recent = await self.call(client, 'recent_downloads')
            self.assertEqual(recent['jobs'][0]['job_id'], job['job_id'])
            video, = await self.finished(client, recent['jobs'][0])
            self.assertEqual(streams(video)['streams'][0]['height'], 1080)
            self.assertEqual(self.site.requests['/slow.mp4', False], 1)
            # 做完队列自己退出。再有新的，软件再启动一个。
            async with asyncio.timeout(8):
                while assistant.downloading():
                    await asyncio.sleep(.1)
            self.assertEqual((assistant.pending(), assistant.jobs()), (0, {'completed': 1}))
            doc = await self.inspect(client, '/silent.mp4')
            await self.finished(client, await self.call(client, 'start_download', **self.choice(doc)))
            self.assertEqual(assistant.jobs(), {'completed': 2})

    async def test_frozen_app_does_not_block_the_download(self):
        self.enterContext(self.desktop(helps=False))
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            self.assertTrue(doc['app_open'])
            job = await self.call(client, 'start_download', **self.choice(doc))
            job = await self.wait_some_bytes(client, job)
            self.assertIs(job['run_by_app'], False)
            await self.finished(client, job)

    async def test_sdk_tree_termination_and_retry(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            args = self.choice(doc)
            job = await self.call(client, 'start_download', **args)
            job = await self.wait_some_bytes(client, job)
            self.assertIs(job['run_by_app'], False)
            self.assertIn('没有打开', job['notice'])
        async with self.client() as client:
            same = await self.call(client, 'start_download', **args)
            self.assertEqual(same['job_id'], job['job_id'])
            self.assertEqual(same['status'], 'interrupted')
            self.assertTrue(same['can_retry'])
            self.assertEqual(self.site.requests['/slow.mp4', False], 1)
            retry = {'job_id': job['job_id'], 'attempt': same['attempt'], 'confirmed': True}
            self.site.delay = .005
            try:
                again = await self.call(client, 'retry_download', **retry)
                self.assertEqual(again['attempt'], 2)
                await self.finished(client, again)
                self.assertEqual((await self.call(client, 'retry_download', **retry))['status'], 'completed')
                self.assertEqual(self.site.requests['/slow.mp4', False], 2)
                self.assertEqual(len(list((self.root / 'files').glob('**/*.mp4'))), 1)
                self.assertFalse(list((self.root / 'files').glob('.work-*')))
            finally:
                self.site.delay = .09

    async def test_only_mcp_killed_and_reconnected(self):
        # 模拟只结束 MCP 主进程的宿主，不借用 SDK 上层对整个 Job 的清理策略。
        proc = await asyncio.create_subprocess_exec(sys.executable, *self.args, cwd=self.root,
                                                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, creationflags=NO_WINDOW)

        async def send(method, params, n=None):
            request = dict(jsonrpc='2.0', method=method, params=params)
            if n is not None:
                request['id'] = n
            proc.stdin.write(json.dumps(request).encode() + b'\n')
            await proc.stdin.drain()
            if n is None:
                return
            async with asyncio.timeout(15):
                while True:
                    response = json.loads(await proc.stdout.readline())
                    if response.get('id') == n:
                        self.assertNotIn('error', response)
                        return response['result']

        try:
            info = dict(name='isolated-test', version='1')
            await send('initialize', dict(protocolVersion='2025-11-25', clientInfo=info, capabilities={}), 1)
            await send('notifications/initialized', {})
            args = dict(text=self.site.origin + '/delay')
            doc = (await send('tools/call', dict(name='inspect_media', arguments=args), 2))['structuredContent']
            call = dict(name='start_download', arguments=self.choice(doc))
            job = (await send('tools/call', call, 3))['structuredContent']
            self.assertIn(job['status'], ('running', 'queued'))
            async with asyncio.timeout(8):
                while not self.execute('SELECT bytes FROM jobs')[0][0]:
                    await asyncio.sleep(.2)
        finally:
            if proc.returncode is None:
                proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=6)
        self.assertEqual(await proc.stderr.read(), b'')
        async with self.client() as client:
            doc = await self.call(client, 'get_status', job_id=job['job_id'])
            await self.finished(client, doc)
        self.assertEqual(self.site.requests['/slow.mp4', False], 1)

    async def test_quitting_the_app_interrupts_its_download(self):
        assistant = self.enterContext(self.desktop())
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            job = await self.call(client, 'start_download', **self.choice(doc))
            await self.wait_some_bytes(client, job)
            await asyncio.to_thread(assistant.stop)
            # 不用等 AI 工具来查：退出时就记成中断，半成品也清掉
            self.assertEqual(assistant.jobs(), {'interrupted': 1})
            self.assertFalse(list((self.root / 'files').glob('.work-*')))
            status = await self.call(client, 'get_status', job_id=job['job_id'])
            self.assertEqual(status['status'], 'interrupted')
            self.assertTrue(status['can_retry'])
            stopped = await self.call(client, 'cancel_download', job_id=job['job_id'])
            self.assertEqual(stopped['status'], 'canceled')

    async def test_cancel_and_preserve_foreign_files(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            job = await self.call(client, 'start_download', **self.choice(doc))
            await self.wait_some_bytes(client, job)
            output = self.root / 'files'
            work, = output.glob('.work-*')
            foreign = work / '用户文件.tmp'
            foreign.write_bytes(b'unchanged')
            extras = await self.inspect(client, '/silent.mp4')
            queued = await self.call(client, 'start_download', **self.choice(extras))
            self.assertEqual(queued['status'], 'queued')
            self.assertEqual((await self.call(client, 'cancel_download', job_id=queued['job_id']))['status'], 'canceled')
            stopping = await self.call(client, 'cancel_download', job_id=job['job_id'])
            self.assertEqual((await self.wait_job(client, stopping))['status'], 'canceled')
            self.assertFalse(list(output.glob('**/*.mp4')))
            self.assertEqual(foreign.read_bytes(), b'unchanged')
            self.assertEqual(self.site.requests['/silent.mp4', False], 0)
            again = await self.call(client, 'start_download', **self.choice(doc))
            self.assertEqual((again['status'], again['duplicate']), ('canceled', True))
            self.assertIn('重新解析', again['notice'])               # 不会自己又下起来，但要说清楚怎么再下
            job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/silent.mp4')))
            await self.finished(client, job)
