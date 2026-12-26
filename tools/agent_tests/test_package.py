"""打包以后的样子：两个程序各自少了哪些组件也能启动，程序名在每一步都对得上。不生成安装包。"""
import ast
import subprocess
import sys
from pathlib import Path
from unittest import TestCase

from link_agent import runtime

ROOT = Path(__file__).resolve().parents[2]


def text(*parts):
    return ROOT.joinpath(*parts).read_text(encoding='utf-8-sig')


def excluded():
    """build.spec 里两次 Analysis 各自不收的模块"""
    tree, found, names = ast.parse(text('build.spec')), {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'excludes':
            names['excludes'] = ast.literal_eval(node.value)
        if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'Analysis':
            value = next(k.value for k in node.keywords if k.arg == 'excludes')
            found[ast.literal_eval(node.args[0])[0]] = names[value.id] if isinstance(value, ast.Name) else ast.literal_eval(value)
    return found


class Package(TestCase):
    def load(self, blocked, modules):
        code = ('import importlib, sys\n'
                f'sys.path.insert(0, {str(ROOT)!r})\n'
                f'sys.modules.update(dict.fromkeys({blocked!r}))\n'
                f'for name in {modules!r}: importlib.import_module(name)\n')
        done = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code], capture_output=True, encoding='utf-8', timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])

    def test_each_program_starts_without_the_others_components(self):
        """开发环境里什么都装着，少收了组件要到用户电脑上才发现"""
        without = excluded()
        self.assertEqual(set(without), {'main.py', 'agent_main.py'})
        self.assertIn('PySide6', without['agent_main.py'])
        self.assertIn('mcp', without['main.py'])
        helper = [f'link_agent.{p.stem}' for p in (ROOT / 'link_agent').glob('*.py') if p.stem not in ('__init__', 'workspace')]
        self.load(without['agent_main.py'], ['agent_main', *helper, 'yt_dlp.extractor.youtube.jsc._builtin.deno'])
        self.load(without['main.py'], ['app.gui', 'app.qr_import', 'link_agent.workspace'])

    def test_names_agree_at_every_step(self):
        name, spec, setup = runtime.PROGRAM, text('build.spec'), text('installer.iss')
        self.assertIn(f"\nMCP_NAME = '{name}'", text('tools', 'make_portable_zip.py'))
        self.assertIn(f"name='{name.removesuffix('.exe')}'", spec)
        self.assertIn(f'#define McpExe "{name}"', setup)
        self.assertIn(repr(name), text('tools', 'notices.py'))
        build = text('tools', 'build_release.py')
        for part in ('installed-entry.exe', 'installed-mcp.exe'):
            self.assertIn(f"'{part}'", spec)
            self.assertIn(f"'{part}'", build)
        for define in ('InstalledExe', 'InstalledMcp', 'Manifest'):
            self.assertIn(f'#ifndef {define}\n', setup.replace('\r\n', '\n'))
            self.assertIn(f"f'/D{define}=", build)
        for staged in ('entry.new', 'mcp.new'):                       # 先放进新运行库，核对清单后再换上
            self.assertIn(f'DestName: "{staged}"', setup)
            self.assertIn(f"'{staged}': require(", build)
        self.assertIn("glob('mcp*.old')", text('app', 'ai_assistant.py'))
        for file in ('SKILL.md', 'agents/openai.yaml'):
            self.assertIn(f"'{file}'", spec)
            self.assertTrue((ROOT / 'skills' / 'link-downloader' / file).is_file())
