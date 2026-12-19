"""Go 代码的格式检查：和 GitHub 上的「格式检查」一样，只是不管换行符
（Windows 上的文件可能是 CRLF，直接跑 gofmt -l 会把它们全列出来）。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\check_gofmt.py      PATH 里要有 gofmt；有要整理的返回 1"""
import os
import shutil
import subprocess
import sys

PAN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'pan')


def main():
    exe = shutil.which('gofmt')
    if not exe:
        sys.exit('没有找到 gofmt：把 Go 的 bin 文件夹加到 PATH')
    r = subprocess.run([exe, '-l', '.'], cwd=PAN, capture_output=True)
    if r.returncode:                                        # 有语法错误，读不下去
        sys.exit(r.stderr.decode('utf-8', 'replace'))
    bad = []
    for f in r.stdout.decode('utf-8').splitlines():
        with open(os.path.join(PAN, f), 'rb') as g:
            src = g.read().replace(b'\r\n', b'\n')
        if subprocess.run([exe, '-d'], input=src, capture_output=True).stdout:
            bad.append(f.replace('\\', '/'))
    if bad:
        sys.exit('要整理格式（gofmt -w）：\n  ' + '\n  '.join(bad))
    print('Go 格式没有问题')


if __name__ == '__main__':
    main()
