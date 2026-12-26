"""接入仅作用于明确指定的专用下载文件夹。"""
import base64
import json
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ai_assistant import Assistant
from link_agent import workspace
from link_agent.runtime import Runtime
from link_agent.workspace import MANIFEST, SERVER, configure, toml_config

from .fixture import NO_WINDOW

APPROVAL = f'\n[mcp_servers.{SERVER}.tools.inspect_media]\napproval_mode = "approve"\n'     # Codex 的「允许并不再询问」


class Workspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='本地 助手 ')))
        self.project = self.root / '下载对话'
        self.command = (str(self.root / '示例 程序' / 'link_agent.exe'),)

    def test_app_prepares_refreshes_and_removes_the_folder(self):
        assistant = Assistant(Runtime(self.root / 'home', self.root / 'out', self.command, chat=self.project))
        self.assertFalse(assistant.ready())
        assistant.refresh()                         # 没用过 AI 助手的人，不替他建文件夹
        self.assertFalse(self.project.exists())
        assistant.prepare()
        self.assertTrue(assistant.ready())
        # 软件换了位置（免安装版换文件夹）：下次打开软件时，记着的程序位置跟着变
        moved = Assistant(Runtime(self.root / 'home', self.root / 'out', (r'D:\新位置\LinkDownloaderMCP.exe',), chat=self.project))
        moved.refresh()
        self.assertIn('新位置', (self.project / '.mcp.json').read_text('utf-8'))
        (self.project / 'AGENTS.md').write_bytes(b'mine')
        self.assertEqual(moved.prepare(), [])       # 用户改过说明：不覆盖。软件这边没有新的说明，就不用提
        self.assertEqual((self.project / 'AGENTS.md').read_bytes(), b'mine')
        (self.project / '我的笔记.txt').write_bytes(b'note')
        self.assertEqual(moved.remove(), ['AGENTS.md'])                     # 留下的说清楚是哪个
        self.assertEqual({f.name for f in self.project.rglob('*')}, {'我的笔记.txt', 'AGENTS.md'})
        self.assertFalse(moved.ready())
        for f in self.project.iterdir():
            f.unlink()
        moved.prepare()
        self.assertEqual(moved.remove(), [])
        self.assertFalse(self.project.exists())

    def test_clients_may_write_into_the_two_configs(self):
        """「允许并不再询问」、用户自己加的别的服务都写在这里。换了位置只改自己的那一项，移除也只拿走自己的"""
        moved = (str(self.root / '新 位置' / 'a.exe'), '-B')
        configure(self.project, self.command)
        codex, claude = self.project / '.codex/config.toml', self.project / '.mcp.json'
        codex.write_text(codex.read_text('utf-8') + APPROVAL, 'utf-8')
        servers = json.loads(claude.read_bytes())['mcpServers']
        claude.write_text(json.dumps({'mcpServers': {**servers, 'other': {'command': 'other.exe'}}}), 'utf-8')
        for _ in range(2):
            self.assertEqual(configure(self.project, moved), [])
            self.assertEqual(codex.read_text('utf-8'), toml_config(moved) + APPROVAL)
            servers = json.loads(claude.read_bytes())['mcpServers']
            self.assertEqual((servers[SERVER]['command'], servers[SERVER]['args']), (moved[0], ['-B']))
            self.assertEqual(servers['other'], {'command': 'other.exe'})
            stamps = [p.stat().st_mtime_ns for p in (codex, claude)]
        configure(self.project, moved)
        self.assertEqual([p.stat().st_mtime_ns for p in (codex, claude)], stamps)       # 没有要改的就不写
        self.assertEqual(configure(self.project, moved, disconnect=True), [])
        self.assertEqual([p for p in self.project.rglob('*') if p.is_file()], [claude])
        self.assertEqual(json.loads(claude.read_bytes()), {'mcpServers': {'other': {'command': 'other.exe'}}})

    def test_other_codex_settings_stay_as_written(self):
        before, after = '# 我的备注\nmodel = "m"\n\n', '\n[profiles.a]\nlist = [\n  1,\n]\ncommand = "keep"\n'
        configure(self.project, self.command)
        codex = self.project / '.codex/config.toml'
        codex.write_text(before + toml_config(self.command) + APPROVAL + after, 'utf-8')
        self.assertEqual(configure(self.project, ('D:\\新\\1.exe',)), [])
        self.assertEqual(codex.read_text('utf-8'), before + toml_config(('D:\\新\\1.exe',)) + APPROVAL + after)
        self.assertEqual(configure(self.project, self.command, disconnect=True), [])
        self.assertEqual(codex.read_text('utf-8'), before + after.lstrip())

    def test_notes_about_the_next_section_stay(self):
        """两段设置之间的备注说的是下一段，移除自己这一段时留着"""
        note = '# 下面是公司的服务\n# 别删\n'
        for after in ('[mcp_servers.other]\ncommand = "x"\n', ''):
            configure(self.project, self.command)
            codex = self.project / '.codex/config.toml'
            codex.write_text(toml_config(self.command) + '\n' + APPROVAL + '\n' + note + after, 'utf-8')
            self.assertEqual(configure(self.project, self.command, disconnect=True), [])
            self.assertEqual(codex.read_text('utf-8').lstrip(), note + after)
            codex.unlink()

    def test_prepare_again_when_only_notes_are_left(self):
        """移除以后只剩用户的备注：再准备时把自己那段接在后面，不能当成别人的文件"""
        codex = self.project / '.codex/config.toml'
        for before, after in (('', '# 我记一笔\n'), ('', '\n# 没有换行'), ('# 写在最前面\n', ''), ('', '\n\n')):
            with self.subTest(before=before, after=after):
                configure(self.project, self.command)
                codex.write_text(before + toml_config(self.command) + after, 'utf-8', newline='')
                for _ in range(2):
                    self.assertEqual(configure(self.project, self.command, disconnect=True), [])
                    self.assertEqual(configure(self.project, self.command), [])
                    text = codex.read_text('utf-8')
                    self.assertEqual(tomllib.loads(text), tomllib.loads(toml_config(self.command)))
                    self.assertIn((before + after).strip(), text)
                configure(self.project, self.command, disconnect=True)
                codex.unlink(missing_ok=True)

    def test_a_config_it_cannot_read_is_left_and_named(self):
        codex = self.project / '.codex/config.toml'
        for text in ('not toml [', '[mcp_servers.other]\ncommand = "x"\n', f'mcp_servers.{SERVER} = {{ command = "x" }}\n'):
            configure(self.project, self.command)
            codex.write_text(text, 'utf-8')
            self.assertEqual(configure(self.project, ('D:\\新\\1.exe',)), ['.codex/config.toml'], text)
            self.assertIn('新', (self.project / '.mcp.json').read_text('utf-8'))          # 别的照常更新
            self.assertEqual(configure(self.project, self.command, disconnect=True), ['.codex/config.toml'])
            self.assertEqual([p for p in self.project.rglob('*') if p.is_file()], [codex])
            self.assertEqual(codex.read_text('utf-8'), text)
            codex.unlink()

    def test_new_rules_do_not_replace_edited_ones(self):
        configure(self.project, self.command, rules='old')
        mine = self.project / 'AGENTS.md'
        mine.write_bytes(b'mine')
        for _ in range(2):
            self.assertEqual(configure(self.project, self.command), ['AGENTS.md'])      # 有新的说明没换上：说一声
            self.assertEqual(mine.read_bytes(), b'mine')
            self.assertEqual((self.project / 'CLAUDE.md').read_text('utf-8'), workspace.RULES)
        mine.unlink()
        self.assertEqual(configure(self.project, self.command), [])
        self.assertEqual(mine.read_text('utf-8'), workspace.RULES)

    def test_versions_with_more_or_fewer_files(self):
        everything = workspace.render

        def fewer(*args, **kwargs):
            files = everything(*args, **kwargs)
            del files['CLAUDE.md']
            return files
        with patch.object(workspace, 'render', fewer):
            configure(self.project, ('old.exe',))
        self.assertFalse((self.project / 'CLAUDE.md').exists())
        self.assertEqual(configure(self.project, self.command), [])                     # 新版多了一个文件
        self.assertTrue((self.project / 'CLAUDE.md').exists())
        with patch.object(workspace, 'render', fewer):
            self.assertEqual(configure(self.project, ('old.exe',)), [])                 # 退回旧版
        self.assertIn('old.exe', (self.project / '.mcp.json').read_text('utf-8'))

    def test_snippets_survive_spaces_and_chinese_in_the_path(self):
        assistant = Assistant(Runtime(self.root, self.root, self.command, chat=self.project))
        for kind, start in (('claude', 'claude mcp add --scope user link_downloader -- "'),
                            ('codex', 'codex mcp add link_downloader -- "')):
            text = assistant.snippet(kind)
            self.assertTrue(text.startswith(start), text)
            self.assertTrue(text.endswith(self.command[0] + '"'), text)
        server = json.loads(assistant.snippet('json'))['mcpServers']['link_downloader']
        self.assertEqual((server['command'], server['args']), (self.command[0], []))

    def test_snippets_in_a_real_powershell(self):
        """路径里有括号、&、单引号、$、中文引号：在 PowerShell 里粘贴运行，收到的还是原来的路径"""
        paths = [r'D:\下载(1)\LinkDownloaderMCP.exe', r"E:\a & b; it's $home`n\我的“软件”\LinkDownloaderMCP.exe"]
        lines = [Assistant(Runtime(self.root, self.root, (path,))).snippet(kind) for path in paths for kind in ('claude', 'codex')]
        script = ('[Console]::OutputEncoding=[Text.Encoding]::UTF8\nfunction claude { $args[-1] }\nfunction codex { $args[-1] }\n'
                  + '\n'.join(lines))
        out = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                              base64.b64encode(script.encode('utf-16-le')).decode()],
                             capture_output=True, creationflags=NO_WINDOW, timeout=60).stdout.decode('utf-8-sig')
        self.assertEqual(out.splitlines(), [path for path in paths for _ in range(2)])

    def test_missing_helper_is_noticed(self):
        assistant = Assistant(Runtime(self.root, self.root, self.command, chat=self.project))
        self.assertFalse(assistant.installed())             # 被杀毒软件删了
        Path(self.command[0]).parent.mkdir()
        Path(self.command[0]).touch()
        self.assertTrue(assistant.installed())

    def test_rollback_when_a_file_is_busy(self):
        configure(self.project, ('old.exe',), rules='old')
        orig = workspace.replace

        def fail(path, before, after):
            if path == self.project/'CLAUDE.md':
                raise OSError('busy')
            orig(path, before, after)
        with patch.object(workspace, 'replace', side_effect=fail), self.assertRaises(OSError):
            configure(self.project, self.command)
        self.assertIn('old.exe', (self.project/'.mcp.json').read_text())
        self.assertEqual((self.project/'AGENTS.md').read_text(), 'old')

    def test_both_clients_direct_paths_and_skills(self):
        command = (*self.command, '-I', '-B', str(self.root / 'agent main.py'))
        configure(self.project, command)
        codex = tomllib.loads((self.project/'.codex/config.toml').read_text('utf-8'))
        claude = json.loads((self.project/'.mcp.json').read_bytes())
        self.assertEqual(list(codex), ['mcp_servers'])
        self.assertEqual(list(claude), ['mcpServers'])
        for client in [codex['mcp_servers'], claude['mcpServers']]:
            server = client['link_downloader']
            self.assertEqual([server['command'], *server['args']], [*command])
            self.assertNotIn('env', server)
        a = self.project / '.agents/skills/link-downloader'
        b = self.project / '.claude/skills/link-downloader'
        self.assertEqual((a / 'SKILL.md').read_bytes(), (b / 'SKILL.md').read_bytes())
        self.assertIn('choose_download', (a / 'SKILL.md').read_text('utf-8'))
        self.assertIn('link-downloader', (a / 'agents/openai.yaml').read_text('utf-8'))
        for name in ['AGENTS.md', 'CLAUDE.md']:
            rules = (self.project/name).read_text('utf-8')
            for term in ('链接', 'inspect_media', 'next_step', 'ask', 'answers', 'choose_download', 'reply', 'not_submitted', 'get_status'):
                self.assertIn(term, rules)
            self.assertNotIn('sample.invalid', rules)

    def test_idempotent_moved_folder_and_disconnect(self):
        configure(self.project, self.command)
        config = self.project / '.mcp.json'
        stamp = config.stat().st_mtime_ns
        configure(self.project, self.command)
        self.assertEqual(stamp, config.stat().st_mtime_ns)
        moved = (str(self.root / '新路径' / 'agent.exe'),)
        configure(self.project, moved)
        self.assertIn('新路径', config.read_text('utf-8'))
        added = self.project / '.codex' / '我的文件.md'
        added.write_bytes(b'mine')
        configure(self.project, moved, disconnect=True)
        configure(self.project, moved, disconnect=True)
        self.assertEqual(added.read_bytes(), b'mine')
        self.assertFalse(config.exists())
        self.assertFalse((self.project/MANIFEST).exists())
        self.assertEqual([p for p in self.project.rglob('*') if p.is_file()], [added])

    def test_unknown_or_changed_file_is_never_overwritten(self):
        config, folder = self.project / '.mcp.json', self.project / 'AGENTS.md'
        folder.mkdir(parents=True)
        config.write_bytes(b'other')
        for text in (b'other', b'changed'):
            self.assertEqual(configure(self.project, self.command), ['.mcp.json', 'AGENTS.md'])
            self.assertTrue((self.project / 'CLAUDE.md').exists())
            self.assertEqual(config.read_bytes(), text)
            config.write_bytes(b'changed')
        self.assertEqual(configure(self.project, self.command, disconnect=True), ['.mcp.json', 'AGENTS.md'])
        self.assertEqual(config.read_bytes(), b'changed')
        self.assertEqual(set(self.project.rglob('*')), {config, folder})

    def test_untrusted_manifest_cannot_select_target(self):
        configure(self.project, self.command)
        outside = self.root/'outside'
        outside.write_bytes(b'test')
        marker = self.project/MANIFEST
        data = json.loads(marker.read_bytes())
        data['../outside'] = workspace.digest(b'test')
        for bad in (json.dumps(data).encode(), b'\xff', b'[]', b'{"AGENTS.md": 1}'):
            marker.write_bytes(bad)
            self.assertEqual(configure(self.project, self.command), [])         # 清单坏了，内容对得上的照样认得
            self.assertEqual(set(json.loads(marker.read_bytes())), set(data) - {'../outside'})
        marker.write_text(json.dumps(data))
        self.assertEqual(configure(self.project, self.command, disconnect=True), [])
        self.assertEqual(outside.read_bytes(), b'test')
        self.assertFalse(list(self.project.iterdir()))
