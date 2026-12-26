"""AI 助手：让 Codex、Claude Code 等 AI 工具用本软件解析和下载（MCP）。

AI 工具启动的是 agent_main.py（打包后叫 LinkDownloaderMCP.exe），代码在 link_agent 里。这里是软件这一边要做的：
准备给 AI 工具打开的对话文件夹、给出接到别处用的命令、软件开着时替它下载、看它在下什么。界面在 settings_dialog.py。
"""
import contextlib
import re
import sqlite3
import time
from pathlib import Path

from link_agent import desktop, workspace
from link_agent.runtime import FROZEN, ROOT, Problem, default_runtime, execution_lock
from link_agent.store import ACTIVE, Store

__all__ = ('Assistant', 'Problem')
LOOK = 3        # 隔几秒看一次，有没有没下完却没人在下的


class Assistant:
    def __init__(self, runtime=None):
        self.runtime = runtime or default_runtime()
        self._proc = None
        self._wanted = self._closed = False
        self._live = False      # 上次看的时候有人在下（软件或者 AI 工具自己）
        self._look_at, self._pause = 0, LOOK

    # ------------------------------------------------------------ 接入
    @property
    def folder(self):
        return str(self.runtime.chat)

    def installed(self):
        """AI 工具要启动的那个程序还在不在（可能被杀毒软件删了）"""
        return Path(self.runtime.command[0]).is_file()

    def ready(self):
        return workspace.ready(self.runtime.chat)

    def prepare(self):
        """准备对话文件夹。已经有了就更新成现在的程序位置和说明。
        返回没有动、该说一声的文件名：被改过而软件有了新内容，或者本来就是别人的。"""
        return workspace.configure(self.runtime.chat, self.runtime.command)

    def refresh(self):
        """软件更新、换了文件夹以后，对话文件夹里记的程序位置要跟着变。用户改过的不动。"""
        if FROZEN:              # 更新时正被 AI 工具用着的旧助手，安装器改名留在这里（installer.iss）。还在用就下次再删
            for old in ROOT.glob('mcp*.old'):
                with contextlib.suppress(OSError):
                    old.unlink()
        if self.ready():
            with contextlib.suppress(Problem, OSError):
                self.prepare()

    def remove(self):
        """撤下自己放进去的文件，别的都留着。返回因为改过而留下的文件名"""
        kept = workspace.configure(self.runtime.chat, self.runtime.command, disconnect=True)
        with contextlib.suppress(OSError):
            self.runtime.chat.rmdir()               # 里面还有用户的东西就删不掉，正好
        return kept

    def snippet(self, kind):
        """接到别处用的内容：claude、codex 是在终端里运行的命令，json 是通用配置"""
        if kind == 'json':
            return workspace.json_config(self.runtime.command)
        # 总是加引号：PowerShell 里括号、&、; 都有别的意思。引号里的 $、` 和中文引号，前面再加一个 `
        program = ' '.join('"' + re.sub('[$`“”„]', r'`\g<0>', part) + '"' for part in self.runtime.command)
        scope = '--scope user ' if kind == 'claude' else ''
        return f'{kind} mcp add {scope}{workspace.SERVER} -- {program}'

    # ------------------------------------------------------------ 替它下载
    def tick(self, asked):
        """软件开着时隔一会儿叫一次。助手来请了，或者有没下完的却没人在下，就启动一个下载进程。
        它跟着软件一起退出，排队的做完自己也会退出。
        刚才还有人在下（AI 工具关掉时会把它自己的下载进程一起带走），软件接着下。一打开软件就看到的是上次剩下的，
        只把记录改对、清掉半成品，不会自己下起来。"""
        self._wanted = self._wanted or asked
        if self.downloading():
            self._live = True
        elif not self._closed and (self._wanted or self._abandoned()):
            self._wanted = False
            self.runtime.home.mkdir(parents=True, exist_ok=True)
            self._proc = self.runtime.start('app-resume' if self._live else 'app-drain')

    def _abandoned(self):
        now = time.monotonic()
        if now < self._look_at:
            return False
        self._look_at = now + LOOK
        counts = self._counts()
        if counts is None:                          # 这一下没读出来，下次再看
            return False
        if not _unfinished(counts):
            self._live, self._pause = False, LOOK
            return False
        if self._taken():
            self._live, self._pause = True, LOOK
            return False
        self._pause = min(self._pause * 2, 3600)    # 启动了也没用（程序文件坏了），越隔越久才再试
        self._look_at = now + self._pause
        return True

    def downloading(self):
        return self._proc is not None and self._proc.poll() is None

    def stop(self):
        """退出软件时用。没下完的马上记为中断、清掉半成品，可以在 AI 工具里重试。"""
        self._closed = True
        if self.downloading():
            self._proc.kill()
            self._proc.wait(5)
            with contextlib.suppress(Problem, sqlite3.Error, OSError):
                Store(self.runtime).reconcile(force=True)

    # ------------------------------------------------------------ 看状态
    def output(self):
        return str(desktop.downloads(self.runtime))

    def jobs(self):
        """{状态: 个数}，只算最近一天的。没用过、读不出时是空的"""
        return self._counts(time.time() - 86400) or {}

    def _counts(self, since=0):
        """从某个时间起的 {状态: 个数}。没用过是空的，读不出是 None"""
        path = self.runtime.home / 'agent.db'
        try:
            if not path.is_file():
                return {}
            with contextlib.closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True, timeout=.3)) as db:
                return dict(db.execute('SELECT status, count(*) FROM jobs WHERE updated>? GROUP BY status', (since,)))
        except (sqlite3.Error, OSError):
            return None

    def pending(self, *, everyone=False):
        """还没下完的有几个。平时只算软件替它下的；更新软件时要连 AI 工具自己在下的一起算，用的是同一套程序文件。"""
        return _unfinished(self.jobs()) if self.downloading() or everyone and self._taken() else 0

    def _taken(self):
        """AI 工具自己开的下载进程正在干活。只看有没有占着那把锁，记录里的状态可能是断电留下的"""
        lock = self.runtime.home / 'executor.lock'
        try:
            if not lock.is_file():
                return False
            with execution_lock(lock) as free:
                return not free
        except (Problem, OSError):
            return False


def _unfinished(counts):
    return sum(counts.get(s, 0) for s in ACTIVE)
