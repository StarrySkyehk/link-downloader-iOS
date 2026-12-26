"""模拟一个用户同时打开离屏桌面版并用独立助手下载，互相不改对方的状态。"""
import asyncio
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters

from .fixture import NO_WINDOW, ROOT, isolated_env, streams
from .test_mcp import Harness


@unittest.skipUnless(importlib.util.find_spec('PySide6'), '使用项目完整开发环境验证图形版共存')
class Coexist(Harness):
    async def test_offscreen_desktop_and_agent_write_at_same_time(self):
        env = isolated_env(self.root)
        env.update(QT_QPA_PLATFORM='offscreen', LD_ISOLATED_TEST=str(self.root))
        proc = subprocess.Popen([sys.executable, '-I', '-B', str(Path(__file__).with_name('gui_fixture.py'))],
                                env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=NO_WINDOW)

        async def wait_for(name):
            async with asyncio.timeout(45):
                while not (self.root/name).exists():
                    self.assertIsNone(proc.poll())
                    await asyncio.sleep(.1)

        try:
            await wait_for('gui-ready')
            box = Path((self.root / 'gui-ready').read_text('utf-8'))
            self.assertIn(self.root, box.parents)
            env['APPDATA'] = str(box)
            self.params = self.params.model_copy(update={'env': env})
            self.site.delay = .03
            async with self.client() as client:
                job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/delay')))
                await self.wait_some_bytes(client, job)
                (self.root / 'agent-downloading').touch()
                await wait_for('gui-changed')
                video, = await self.finished(client, job)
                self.assertEqual(streams(video)['streams'][0]['height'], 1080)
                self.assertEqual(len((await self.call(client, 'recent_downloads'))['jobs']), 1)
                self.assertFalse(list((self.root/'db').rglob('history.db')))
                self.assertFalse(list((self.root/'db').rglob('gui-only.txt')))
            # 用面向用户的入口在同样的隔离用户配置下冷启动，不能把桌面版历史当作自己的任务。
            official = StdioServerParameters(command=sys.executable, cwd=self.root, env=env,
                                              args=['-I', '-B', str(ROOT/'agent_main.py'), 'serve'])
            async with Client(official, read_timeout_seconds=20) as client:
                self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
                blocked = await self.call(client, 'inspect_media', text='http://localhost/test')
                self.assertEqual(blocked['code'], 'blocked_url')
            # 数据目录不在系统默认位置时，记录跟着数据目录走，不碰用户文件夹
            self.assertTrue((box/'VideoDownloader'/'ai'/'agent.db').is_file())
            self.assertFalse(list((self.root/'user').rglob('agent.db')))
        finally:
            (self.root/'agent-downloading').touch(exist_ok=True)
            (self.root/'agent-finished').touch()
            try:
                output, _ = await asyncio.to_thread(proc.communicate, timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                self.fail('本轮离屏窗口未按时退出')
            self.assertEqual(proc.returncode, 0, output.decode('utf-8', 'replace')[-900:])
