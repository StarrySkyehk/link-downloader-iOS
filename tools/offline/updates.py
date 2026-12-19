"""内核和 YouTube 组件的离线更新。用内存里的版本清单和小压缩包替代远程服务器。"""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import core_update as cu, runtime_update as rt
from . import _TMP


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for filename, content in files.items():
            z.writestr(filename, content)
    return data.getvalue()


def reply(data):
    if isinstance(data, dict):
        data = json.dumps(data).encode()
    stream = io.BytesIO(data)
    stream.headers = {'Content-Length': str(len(data))}
    return stream


class ComponentUpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=_TMP)
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        self.keep = [root / '另一任务.part', root / '我的视频.mp4', root / 'deno.exe.bak']
        for f in self.keep:
            f.write_bytes(f.name.encode())
        self.active = root / 'core'
        self.active.mkdir()
        (self.active / 'original').write_bytes(b'old')
        self.pending = root / 'pending'
        self.deno = root / 'deno.exe'
        self.enterContext(patch.multiple(cu, OVERRIDE_DIR=str(self.active), PENDING_DIR=str(self.pending),
                                         RESET_MARK=str(root / 'reset'), current_version=lambda: '2025.1.1'))
        self.enterContext(patch.multiple(rt, RUNTIME_DIR=str(root), DENO=str(self.deno),
                                         META=str(root / 'meta.json'), _verified=None))

    def tearDown(self):
        for f in self.keep:
            self.assertEqual(f.read_bytes(), f.name.encode())
        self.assertEqual((self.active / 'original').read_bytes(), b'old')

    def pypi(self, broken=False):
        urls = {}
        for pkg, ver in [('yt_dlp', '2026.1.1'), ('yt_dlp_ejs', '1.0')]:
            name = pkg.replace('_', '-')
            data = archive({f'{pkg}/__init__.py': '', f'{pkg}/version.py': f"__version__ = '{ver}'",
                            'unrelated/file': 'not installed'})
            url = f'https://example.invalid/{pkg}.whl'
            urls[url] = data
            main = pkg == 'yt_dlp'
            api = name if main else name + '/' + ver
            urls[f'https://pypi.org/pypi/{api}/json'] = {
                'info': {'version': ver, 'requires_dist': ['yt-dlp-ejs==1.0'] if main else []},
                'urls': [{'packagetype': 'bdist_wheel', 'filename': name + '-py3-none-any.whl', 'url': url,
                          'digests': {'sha256': '' if broken and not main else hashlib.sha256(data).hexdigest()}}]}
        return self.enterContext(patch.object(cu, '_open', side_effect=lambda url, timeout: reply(urls[url])))

    def test_paired_update_pending_only_once(self):
        service = self.pypi()
        progress = []
        self.assertEqual(cu.update_frozen(progress.append), ('2025.1.1', '2026.1.1', True))
        self.assertEqual(progress[-1], 1)
        meta = json.loads((self.pending / 'versions.json').read_bytes())
        self.assertEqual(meta['yt-dlp-ejs'], '1.0')
        self.assertEqual(meta['files'], cu._file_hashes(str(self.pending)))
        self.assertTrue((self.pending / 'yt_dlp_ejs/__init__.py').is_file())
        self.assertFalse((self.pending / 'unrelated').exists())
        service.reset_mock()
        self.assertEqual(cu.update_frozen(), ('2025.1.1', '2026.1.1', True))
        self.assertEqual(service.call_count, 1)

    def test_missing_second_digest_preserves_previous_pending(self):
        self.pypi(broken=True)
        self.pending.mkdir()
        old = self.pending / 'previous'
        old.write_bytes(b'previous')
        with self.assertRaisesRegex(RuntimeError, '校验值'):
            cu.update_frozen()
        self.assertEqual(old.read_bytes(), b'previous')
        self.assertFalse((self.root / 'core.download').exists())

    def deno_service(self, corrupt=False):
        data = archive({'deno.exe': b'only test bytes', 'other.txt': b'skip'})
        digest = hashlib.sha256(data).hexdigest()
        url = 'https://example.invalid/deno.zip'
        api = {'tag_name': 'v2.0.1', 'assets': [{'name': rt._asset_name(), 'browser_download_url': url,
                                                 'digest': 'sha256:' + digest, 'size': len(data)}]}
        routes = {rt._API: api, url: data + b'bad' if corrupt else data}
        service = self.enterContext(patch.object(rt, '_opener')).return_value
        service.open.side_effect = lambda req, timeout: reply(routes[req.full_url])
        return service

    def test_install_once_and_recheck_changed_file(self):
        service = self.deno_service()
        self.assertEqual(rt.ensure(), str(self.deno))
        self.assertEqual(rt.installed_version(), '2.0.1')
        self.assertEqual(self.deno.read_bytes(), b'only test bytes')
        self.assertFalse((self.root / 'other.txt').exists())
        self.assertEqual(rt.ensure(), str(self.deno))
        self.assertEqual(service.open.call_count, 2)
        self.deno.write_bytes(b'damaged')
        self.assertIsNone(rt.deno_path())
        self.assertFalse(self.deno.exists())

    def test_reject_bad_deno_keeps_installed_version(self):
        self.deno_service(corrupt=True)
        self.deno.write_bytes(b'old')
        with self.assertRaisesRegex(RuntimeError, '校验不通过'):
            rt.install()
        self.assertEqual(self.deno.read_bytes(), b'old')
        self.assertFalse((self.root / 'deno.zip.part').exists())
        self.assertFalse((self.root / 'deno.exe.new').exists())
