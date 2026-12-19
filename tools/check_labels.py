"""帮助、README、使用文档、最新的发布说明里用「」写的按钮名、菜单名、提示，软件里真的有吗。

只和软件真正显示的字比（代码里的字符串；注释、说明不算），而且要是完整的一段：按钮「全部下载」改了名，
别的话里还写着「按每张卡片的选择全部下载」，不能算有。数字、变量的地方两边都空着比。
对不上、check_labels_ok.txt 里也没写的，列出来并返回 1：
- 名字写错了、按钮改了名：改文档；
- 本来就不是我们的按钮（别的软件的按钮、系统的提示、文件夹、举的例子），或者只引了一句话的一部分：
  在 check_labels_ok.txt 里加一行，写清楚是什么。
用法：.venv\\Scripts\\python.exe -X utf8 tools\\check_labels.py"""
import ast
import glob
import os
import re
import sys

from kt_reader import HOLE, Kt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'check_labels_ok.txt')
sys.path.insert(0, ROOT)
from app import help_guide as hg  # noqa: E402

CUT = r'[\s（）()「」『』“”"\'：:，,。；;·|/？?！!、…→]*(?:[（）()「」『』“”"\'：:，,。；;·|/？?！!、…→\n\0]|\*\*|%[\w.]*|\{[^{}]*\}|\bN\b|\d+|xxx+|x\.y\.z)'


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def python(src):
    """Python 里的每一个字符串（说明文字不算），f'…' 里变量的地方是 HOLE"""
    tree = ast.parse(src)
    said = {id(x.value) for x in ast.walk(tree) if isinstance(x, ast.Expr)}
    for x in ast.walk(tree):
        if isinstance(x, ast.JoinedStr):
            yield ''.join(v.value if isinstance(v, ast.Constant) else HOLE for v in x.values)
        elif isinstance(x, ast.Constant) and isinstance(x.value, str) and id(x) not in said:
            yield x.value


def go(src):
    return [a or b for a, b in re.findall(r'//[^\n]*|/\*[\s\S]*?\*/|\'(?:\\.|[^\'\\])+\'|"((?:\\.|[^"\\\n])*)"|`([^`]*)`', src)]


def xml(src):
    src = re.sub(r'<!--[\s\S]*?-->', '', src)
    return re.findall(r'>([^<>]+)<', src) + re.findall(r'="([^"]*)"', src)


READERS = {'.py': python, '.kt': lambda src: Kt(src).strings, '.go': go, '.xml': xml}


def cut(s):
    """'合集 2/120 · 选集…' → '|合集|选集|'：标点、数字、变量的地方断开，空格去掉"""
    return '|' + ''.join(x + '|' for x in (re.sub(r'\s+', '', x) for x in re.split(CUT, s)) if x)


class Shown:
    """一端软件里显示的字。「」里引的是别的按钮，不能拿来证明那个按钮还在；整句就是这几个字的算"""

    def __init__(self, *pats):
        files = [f for p in pats for f in glob.glob(os.path.join(ROOT, p), recursive=True) if not f.endswith(('help_guide.py', '_test.go'))]
        said = [x for f in files for x in READERS[os.path.splitext(f)[1]](read(f))] + [e['t'] for e in ENTRIES]     # 也会引帮助里别的条目的标题
        self.whole = {cut(x) for x in said}
        self.parts = '\n'.join(cut(re.sub(r'「[^「」]*」', HOLE, x)) for x in said)

    def __contains__(self, label):
        return cut(label) in self.whole or cut(label) in self.parts


ENTRIES = [e for group in (hg.TOUR, hg.USAGE, hg.FAQ) for e in group]
PC = Shown('app/**/*.py', 'pan/**/*.go')
PHONE = Shown('android/app/src/main/java/com/videodl/app/*.kt', 'android/app/src/main/res/**/*.xml', 'android/app/src/main/AndroidManifest.xml',
              'android/app/src/main/python/*.py', 'app/explain.py', 'app/core/*.py', 'app/extractors.py', 'app/login_check.py', 'pan/**/*.go')


def missing(text, *sides):
    """text 里「」中的字，在给的几端里都找不到的。「A → B」拆开一个一个找"""
    for label in re.findall(r'「((?:[^「」]|「[^「」]*」)*)」', text):
        yield from (part for part in re.split(r' ?→ ?', label) if cut(part) != '|' and not any(part in side for side in sides))


def main():
    seen = {}                                               # 对不上的 → 在哪
    for e in ENTRIES:
        for key, sides in (('both', (PC, PHONE)), ('pc', (PC,)), ('phone', (PHONE,))):
            for part in missing(e.get(key) or '', *sides):
                seen.setdefault(part, set()).add(f'帮助「{e["t"]}」' + {'both': '', 'pc': '（电脑）', 'phone': '（手机）'}[key])
    notes = max(glob.glob(os.path.join(ROOT, '发布说明', '*.md')), key=lambda p: [int(x) for x in re.findall(r'\d+', os.path.basename(p))])
    for f in (os.path.join(ROOT, 'README.md'), os.path.join(ROOT, '使用文档', '功能说明.md'), notes):
        for part in missing(read(f), PC, PHONE):
            seen.setdefault(part, set()).add(os.path.basename(f))
    known = {line.split(' = ')[0] for line in read(KNOWN).splitlines() if line.strip() and not line.startswith('#')}
    bad = [x for x in seen if x not in known]
    for part in bad:
        print(f'「{part}」  ← ' + '；'.join(sorted(seen[part])))
    if known - set(seen):
        print('check_labels_ok.txt 里这几条用不着了，可以删掉：' + '、'.join(sorted(known - set(seen))))
    print(f'{len(bad)} 个对不上' if bad else f'都对得上（{len(seen)} 个不是软件里的按钮，写在 check_labels_ok.txt 里）')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
