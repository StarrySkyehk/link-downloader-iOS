"""必须经 MCP stdio 发现并调用工具，最后独立读取磁盘和音视频轨道。"""
import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp_types import ElicitResult

from app import APP_VERSION
from link_agent.server import BLINK

from .fixture import open_app, sample_site, sandbox_runtime, streams


class Harness(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='ld 验收 ')
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.site = cls.enterClassContext(sample_site(cls.base / 'samples'))

    def setUp(self):
        self.root = self.base / self._testMethodName
        self.root.mkdir()
        self.runtime = sandbox_runtime(self.root, self.site.server_port)
        command, *self.args = self.runtime.command
        self.params = StdioServerParameters(command=command, args=self.args, cwd=self.root)
        self.site.requests.clear()
        self.site.has_credentials = False

    def client(self, *, elicitation_callback=None, **kwargs):
        async def form(ctx, params):
            # 协议里表单的最外层只有这几项。新版 Codex 见到别的，会直接当用户关掉了表单
            self.assertLessEqual(set(params.requested_schema), {'$schema', 'type', 'properties', 'required'})
            return await elicitation_callback(ctx, params)
        return Client(self.params, read_timeout_seconds=35, elicitation_callback=elicitation_callback and form, **kwargs)

    async def call(self, client, tool, **arguments):
        result = await client.call_tool(tool, arguments)
        encoded = result.model_dump_json(by_alias=True)
        for secret in ('sample-secret', 'Set-Cookie', 'Authorization:', '127.0.0.1', 'Traceback'):
            self.assertNotIn(secret, encoded)
        self.assertIsInstance(result.structured_content, dict, encoded[:400])
        return result.structured_content

    async def inspect(self, client, route='/share'):
        doc = await self.call(client, 'inspect_media', text=f'朋友分享的链接：{self.site.origin}{route}，看看吧')
        self.assertEqual(doc['status'], 'ready', doc)
        return doc

    @staticmethod
    def choice(doc, kind='video', height=None, item=0, cover=False):
        media = doc['items'][item]
        entry = next(o for o in media['options'] if o['kind'] == kind and (not height or o.get('height') == height))
        return dict(inspection_id=doc['inspection_id'], item_id=media['item_id'], option_id=entry['option_id'],
                    confirmed=True, save_cover=cover)

    async def wait_job(self, client, job):
        async with asyncio.timeout(40):
            while job['status'] in ('queued', 'running', 'processing', 'publishing', 'canceling'):
                job = await self.call(client, 'get_status', job_id=job['job_id'], wait_seconds=1)
        return job

    async def finished(self, client, job):
        job = await self.wait_job(client, job)
        self.assertEqual(job['status'], 'completed', job)
        paths = [Path(os.path.expandvars(f['path'])) for f in job['files']]
        self.assertTrue(paths)
        for f, meta in zip(paths, job['files']):
            self.assertIn((self.root/'files').resolve(), f.resolve().parents)
            self.assertGreater(f.stat().st_size, 0)
            self.assertEqual(f.stat().st_size, meta['bytes'])
        return paths

    @property
    def database(self):
        return self.root / 'db' / 'agent.db'

    def execute(self, sql, parameters=()):
        db = sqlite3.connect(self.database, timeout=4)
        try:
            with db:
                return db.execute(sql, parameters).fetchall()
        finally:
            db.close()

    def desktop(self, **kwargs):
        return open_app(self.runtime, **kwargs)

    async def wait_some_bytes(self, client, job):
        async with asyncio.timeout(8):
            while job['bytes_received'] == 0:
                self.assertIn(job['status'], ('running', 'queued'))
                await asyncio.sleep(.15)
                job = await self.call(client, 'get_status', job_id=job['job_id'])
            self.assertEqual(job['status'], 'running')
            self.assertGreater(job['percent'], 0)
            self.assertLess(job['percent'], 100)
        return job


class Integration(Harness):
    async def test_connection_is_static_and_cannot_target_a_download(self):
        async with self.client() as client:
            doc = await self.call(client, 'get_status', job_id='connection')
            self.assertEqual(set(doc), {'status', 'app', 'version', 'app_open', 'uses_saved_login', 'message'})
            self.assertEqual((doc['status'], doc['version']), ('connected', APP_VERSION))
            self.assertIs(doc['app_open'], False)
            self.assertIs(doc['uses_saved_login'], False)
            with self.desktop():
                doc = await self.call(client, 'get_status', job_id='connection')
                self.assertIs(doc['app_open'], True)
            for tool, args in [('cancel_download', {}), ('retry_download', dict(attempt=1, confirmed=True))]:
                result = await self.call(client, tool, job_id='connection', **args)
                self.assertEqual(result['code'], 'arguments')
            self.assertEqual((await self.call(client, 'get_status', job_id='login'))['code'], 'arguments')
            self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
            self.assertFalse(self.site.requests)

    async def test_discovery_selection_and_cover(self):
        async with self.client() as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            self.assertTrue({'inspect_media', 'choose_download', 'start_download', 'get_status',
                             'cancel_download', 'recent_downloads', 'retry_download'} <= tools)
            doc = await self.inspect(client)
            self.assertEqual(len(doc['items']), 1)
            item = doc['items'][0]
            self.assertTrue(item['cover_available'])
            self.assertEqual({o['height'] for o in item['options'] if o['kind'] == 'video'}, {720, 1080})
            self.assertFalse(any((self.root / 'files').glob('**/*')))
            self.assertEqual(self.site.requests['/high.mp4', False], 0)
            selection = self.choice(doc, height=1080, cover=True)
            job = await self.call(client, 'start_download', **selection)
            video, cover = await self.finished(client, job)
            tracks = streams(video)['streams']
            self.assertEqual([(t['codec_type'], t.get('height')) for t in tracks], [('video', 1080), ('audio', None)])
            self.assertEqual(cover.read_bytes(), self.site.media['/1.png'])
            second = await self.call(client, 'start_download', **selection)
            self.assertEqual(second['job_id'], job['job_id'])
            self.assertEqual(self.site.requests['/high.mp4', False], 1)
            self.assertFalse(self.site.has_credentials)

    async def test_audio_and_gallery(self):
        async with self.client() as client:
            doc = await self.inspect(client)
            for kind, codec in [('audio', 'aac'), ('mp3', 'mp3')]:
                job = await self.call(client, 'start_download', **self.choice(doc, kind))
                path, = await self.finished(client, job)
                self.assertEqual([s['codec_name'] for s in streams(path)['streams']], [codec])
            gallery = await self.inspect(client, '/pictures')
            selection = self.choice(gallery, 'gallery')
            job = await self.call(client, 'start_download', **selection, images=[1, 3])
            paths = await self.finished(client, job)
            self.assertEqual([p.read_bytes() for p in paths], [self.site.media[f'/{i}.png'] for i in (1, 3)])

    async def test_form_and_cancel(self):
        answers = ['cancel', 'decline', 'default', '720']
        forms = []

        async def answer(ctx, params):
            form = params.requested_schema
            options = form['properties']['choice']['enum']
            self.assertIn('不下载', options[0])
            forms.append(form)
            action = answers.pop(0)
            if action in ('cancel', 'decline'):
                await asyncio.sleep(BLINK + .1)         # 人看见了才关的
                return ElicitResult(action=action)
            chosen = options[0] if action == 'default' else next(v for v in options if '720' in v and '封面' not in v)
            return ElicitResult(action='accept', content={'choice': chosen})

        async with self.client(elicitation_callback=answer) as client:
            doc = await self.inspect(client)
            form_args = dict(inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
            for _ in range(3):
                no = await self.call(client, 'choose_download', **form_args)
                self.assertEqual(no['status'], 'not_submitted', no)
            self.assertFalse(any((self.root / 'files').glob('**/*')))
            job = await self.call(client, 'choose_download', **form_args)
            video, = await self.finished(client, job)
            self.assertEqual(streams(video)['streams'][0]['height'], 720)
            self.assertEqual(len(forms), 4)

    async def test_silent_multiple_and_no_form(self):
        async with self.client(mode='legacy') as client:
            doc = await self.inspect(client, '/two')
            self.assertEqual(len(doc['items']), 2)
            self.assertEqual({o['kind'] for o in doc['items'][1]['options']}, {'video'})
            out = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                  item_id=doc['items'][1]['item_id'])
            self.assertEqual(out['status'], 'awaiting_choice', out)
            no = self.choice(doc, height=360, item=1)
            no['confirmed'] = False
            self.assertEqual((await self.call(client, 'start_download', **no))['status'], 'not_submitted')
            self.assertFalse(any((self.root / 'files').glob('**/*')))
