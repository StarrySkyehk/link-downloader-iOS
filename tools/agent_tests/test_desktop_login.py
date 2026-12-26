"""用软件自己的保存函数写下合成的登录和设置，软件退出后，助手要能读到同样的内容，而且一个字节也不改。"""
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

from link_agent.desktop import downloads, saved_proxy
from link_agent.local_login import site_login
from link_agent.runtime import NO_WINDOW, ROOT, Runtime

from .fixture import isolated_env
from .test_local_login import TOKEN

SAVE = """
import os, sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, sys.argv[1])
appdata = root / 'roaming' / 'VideoDownloader'
assert Path(os.environ['APPDATA']) == appdata.parent
appdata.mkdir(exist_ok=True)
if not sys.argv[3:]:
    (appdata / 'config.json').write_text('{}', encoding='utf-8')
from app import bilibili, site_login
from app.config import Settings
if sys.argv[3:]:
    s = Settings.load()
    s.ai_login, s.proxy, s.download_dir = True, 'http://127.0.0.1:7890', str(root / 'saved here')
    s.save()
    raise SystemExit
assert Path(bilibili.COOKIE_PATH).parent == appdata
assert Path(site_login.COOKIE_DIR).parent == appdata
def sample(domain, name):
    return dict(domain='.' + domain, name=name, value=sys.argv[2], path='/', secure=True,
                httpOnly=True, session=True)
for domain, name in [('youtube.com','SAPISID'), ('x.com','auth_token'), ('douyin.com','sessionid'),
                     ('xiaohongshu.com','web_session'), ('tiktok.com','sessionid')]:
    cookies = [sample(domain, name)]
    if domain == 'youtube.com':
        cookies.append(sample('google.com', 'ignored'))
    assert site_login.save(site_login.get(domain), cookies, name='test') == len(cookies)
bilibili.save_cookies([site_login._to_cookie(sample('bilibili.com', 'SESSDATA'))])
"""


class DesktopLogin(TestCase):
    def test_after_original_process_has_exited(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = isolated_env(root)
            appdata = root / 'roaming' / 'VideoDownloader'
            runtime = Runtime(root / 'state', root / 'out', (), desktop=appdata)
            def run(*args):
                result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', *args],
                                        cwd=root, env=env, input=b'', capture_output=True,
                                        creationflags=NO_WINDOW, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace')[-500:])
                self.assertNotIn(TOKEN.encode(), result.stdout + result.stderr)

            def snapshot():
                return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in appdata.rglob('*') if p.is_file()}

            run('-c', SAVE, ROOT, TOKEN)
            self.assertEqual(site_login(runtime, 'YouTube'), [])
            self.assertEqual((downloads(runtime), saved_proxy(appdata)), (root / 'out', ''))
            run('-c', SAVE, ROOT, TOKEN, 'settings')
            before = snapshot()
            self.assertEqual(downloads(runtime), (root / 'saved here').resolve() / 'AI 下载')
            self.assertEqual(saved_proxy(appdata), 'http://127.0.0.1:7890')
            for platform in ['YouTube', 'X', '抖音', '小红书', 'TikTok', '哔哩哔哩']:
                with self.subTest(platform=platform):
                    record, = site_login(runtime, platform)
                    self.assertEqual(record.value, TOKEN)
                    self.assertNotIn('google', record.domain)
            self.assertEqual(snapshot(), before)
            self.assertFalse((root / 'out').exists())
