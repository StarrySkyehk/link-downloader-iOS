"""AI 助手（MCP）的测试：tools/agent_tests/ 里的每个文件各开一个进程，几个一起跑，最后合起来报。不联网、不碰真的登录。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\test_agent.py [文件名里的几个字…]
只跑一个用例：.venv\\Scripts\\python.exe -B -X utf8 -m unittest tools.agent_tests.test_mcp.类名.方法名"""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLOW = ('lifecycle', 'takeover', 'formats', 'recovery', 'web', 'integrity', 'limits')       # 慢的先跑，别留到最后一个人跑


def run(name):
    p = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m', 'unittest', '-v', f'tools.agent_tests.{name}'],
                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace')
    return name, p.returncode, p.stdout


def main():
    want = [a for a in sys.argv[1:] if not a.startswith('-')]
    names = [p.stem for p in (ROOT / 'tools' / 'agent_tests').glob('test_*.py') if not want or any(w in p.stem for w in want)]
    names.sort(key=lambda n: (n[5:] not in SLOW, n))
    began, total, skipped, bad = time.monotonic(), 0, 0, []
    with ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) // 2))) as pool:
        for name, code, text in pool.map(run, names):
            print(f'===== {name}\n{text}', flush=True)
            ran, end = re.search(r'^Ran (\d+) tests? in', text, re.M), re.search(r'^OK(?: \(skipped=(\d+)\))?$', text, re.M)
            total += int(ran[1]) if ran else 0
            skipped += int(end[1] or 0) if end else 0
            if code or not ran or not end:
                bad.append(name)
    print(f'Ran {total} tests in {time.monotonic() - began:.1f}s\n')
    print(f'FAILED ({"、".join(bad) or "没有找到测试"})' if bad or not names else 'OK' + f' (skipped={skipped})' * bool(skipped))
    return bool(bad) or not names


if __name__ == '__main__':
    sys.exit(main())
