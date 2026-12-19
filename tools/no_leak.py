"""要公开的东西里有没有不该带出去的：密钥、登录信息、私人的分享链接、本机用户名、手机型号、邮箱、测试用的假地址。

用法：.venv\\Scripts\\python.exe -X utf8 tools\\no_leak.py
      查要进仓库的全部文件（git 管的 + 没有忽略的新文件，git add 过又改了的两份都看），还有没推送到公开仓库的提交：说明、改过的文件
      （加了又删掉的，推上去以后在历史里照样看得到）。查到就列出来、返回 1。打好的安装包用 pkg_check.py 查，规则也是这一份。

私人的字样不能写在这里（这个文件是公开的），从「开发交接」里读，那个文件夹不进仓库：
- 私人字样.txt：一行一条「名字 = 正则」；
- 测试链接汇总.md、测试素材/*.txt、根目录的 test*.txt：里面每个链接带着的编号。
这台电脑上不进仓库的几个密钥文件（SECRETS）里的值，也原样拿来找。
读不到、认不出就报错停下，不会当成「没有问题」。"""
import glob
import io
import os
import re
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTES = os.path.join(ROOT, '开发交接')
RULES = {               # 谁的东西里都不该有的，写在这里没关系
    '密钥': r'\b\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY'
            r'|AIza[0-9A-Za-z_-]{35}|\bsk-[A-Za-z0-9-]{20,}|GOCSPX-[\w-]{20,}|\bya29\.[\w-]{20,}|\b1//0[\w-]{30,}'
            r'|\beyJ[\w-]{15,}\.[\w-]{15,}\.[\w-]{15,}',                  # 最后一种是 JWT：很多网站的登录令牌长这样
    '密码、密钥的值': r'(?i)(?<![a-z])(?:(?:store|key)Password|api_?hash|(?:secret_?)?access_?key(?:_?id)?|client_?secret)["\']?[ \t]*[:=][ \t]*["\']?'
                r'(?!0123456789abcdef)[A-Za-z0-9_!@#%^&*+/-]{8,}(?=["\'\s]|$)',
    # 等号、冒号、带引号的、浏览器插件导出的 {"name": …, "value": …} 都算；后面要像一串乱码（有数字，16 位以上），变量名、说明文字不算
    '登录信息': r'(?i)(?<!\w)(?:SESSDATA|bili_jct|auth_token|sessionid(?:_ss)?|sid_(?:tt|guard)|BDUSS(?:_BFESS)?|STOKEN|PTOKEN|ct0|web_session|__pu?us'
              r'|S?APISID|__Secure-[13]P(?:SID|APISID)|LOGIN_INFO|SUBP?(?==)|(?:refresh|access)_token)["\']?(?:,\s*["\']value["\'])?[ \t]*[:=][ \t]*["\']?(?=[A-Za-z%_|/+.-]*\d)[\w%|/+.-]{16,}',
    'cookies.txt 里的一行': r'(?m)^(?:#HttpOnly_)?\.?[\w.-]+\.\w+\t(?:TRUE|FALSE)\t/\S*\t(?:TRUE|FALSE)\t\d+\t[^\s]+\t[^\s]{12,}$',
    '测试用的地址': r'127\.0\.0\.1:18080',
}
SECRET_FILE = r'\.(?:jks|keystore|p12|pfx|pem|key)$'
SECRETS = ('签名密钥/*.properties', 'pan/internal/provider/telegram/builtin/api.txt')
SHARE = r'(?:/s/|/sph/|/123pan/|/file/|/folder/|[?&]surl=|/joinchat/|t\.me/\+|v\.douyin\.com/|b23\.tv/)([A-Za-z0-9_-]{6,})'       # 分享编号：全是字母的也算
URL = r'(?:https?://|magnet:|\bt\.me/)[^\s<>"\'`|，。；、（）【】]+'
PUBLIC = {'jNQXAC9IVRw', '27ti8QK', 'BV1GJ411x7h7', '7585423646034873642', 'zsygr222',           # 谁都能看的视频、频道，测试代码里一直拿它们当例子
          '08ada5a7a6183aae1e09d831df6748d566095a10'}                                           # Sintel，开源电影，网上教程都用它的种子


class NoList(Exception):
    """私人字样的清单读不到，没法查"""


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def rules():
    """全部规则：{名字: 正则}"""
    path = os.path.join(NOTES, '私人字样.txt')
    if not os.path.isfile(path):
        raise NoList(f'没有 {path}，不知道哪些是私人的字样（要写什么见 tools/no_leak.py 开头）')
    out = dict(RULES)
    for line in read(path).splitlines():
        if line.strip() and not line.startswith('#'):
            name, _, pattern = (x.strip() for x in line.partition('='))
            if not pattern:
                raise NoList(f'{path} 有一行没写全（一行一条「名字 = 正则」）')
            while name in out:                  # 名字写重了：两条都要查，不能后一条把前一条顶掉
                name += '＋'
            out[name] = pattern
    if len(out) == len(RULES):
        raise NoList(f'{path} 是空的')
    return out


def link_ids(text):
    """一段文字里，链接带着的编号：分享编号，还有路径、参数里别的看着像编号的（7 位以上，有数字，或者大小写混着）"""
    out = set(re.findall(SHARE, text))
    for url in re.findall(URL, text):
        # 样本里引用的公开仓库首页。只跳过这个网址，否则安卓的 createDragToOpenListener 也会被当成私人编号。
        if url in ('https://github.com/OpenListTeam/OpenList', 'https://github.com/OpenListTeam/OpenList/'):
            continue
        for x in re.findall(r'[A-Za-z0-9_-]{7,}', re.sub(r'^https?://[^/]*', '', url)):
            words = re.fullmatch(r'(?:[A-Za-z]?[a-z]+|\d{1,4})(?:[-_](?:[A-Za-z]?[a-z]+|\d{1,4}))*', x)        # debian-13、Big-Buck-Bunny、20261211
            if not words and (re.search(r'\d', x) or re.search('[a-z]', x) and re.search('[A-Z]', x)):
                out.add(x)
    out |= set(re.findall(r'pan\.baidu\.com/s/1([\w-]{8,})', text))        # 同一个分享的另一种写法 ?surl= 不带开头的 1
    return out - PUBLIC


def private_links():
    """用户自己的测试链接里的编号：代码、安装包、文档里都不能出现"""
    whole = os.path.join(NOTES, '测试链接汇总.md')
    if not os.path.isfile(whole):
        raise NoList(f'没有 {whole}，不知道哪些是私人的分享链接')
    files = [whole] + [os.path.join(ROOT, f) for f in os.listdir(ROOT) if re.fullmatch(r'test.*\.txt', f)]
    for d, _s, fs in os.walk(os.path.join(NOTES, '测试素材')):
        files += [os.path.join(d, f) for f in fs if f.endswith('.txt')]
    if not link_ids(read(whole)):
        raise NoList(f'{whole} 里一个链接都没认出来')
    return {k for f in files for k in link_ids(read(f))}


def secrets():
    """这台电脑上的密钥文件里写着的值（签名的密码、Telegram 的 api_hash）"""
    out = set()
    for f in (f for p in SECRETS for f in glob.glob(os.path.join(ROOT, p))):
        out |= {v for k, v in re.findall(r'(?m)^\s*(\w+)\s*=\s*(\S+)', read(f)) if re.search('(?i)hash|password|secret|token', k) and len(v) >= 6}
    return out


def git(*a):
    return subprocess.run(['git', '-C', ROOT, '-c', 'core.quotepath=false', *a], capture_output=True, check=True).stdout


def names(*a):
    return [f for f in git(*a, '-z').decode('utf-8').split('\0') if f]


def published():
    """要进仓库的文件：git 管的 + 没有忽略的新文件（相对路径）"""
    return [f for f in sorted(set(names('ls-files', '--cached', '--others', '--exclude-standard'))) if os.path.isfile(os.path.join(ROOT, f))]


def texts(name, b):
    """一个文件里的文字：[(叫什么, 文字)]。压缩包（docx、xlsx 也是）打开看里面的；图片这类不是文字的也看一遍，里面可能夹着字"""
    if b[:4] == b'PK\x03\x04':
        try:
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                return [x for n in z.namelist() for x in texts(f'{name} 里的 {n}', z.read(n))]
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise NoList(f'{name} 是打不开的压缩包，看不了里面') from None
    if b[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return [(name, b.decode('utf-16', 'replace'))]
    return [(name, b.decode('utf-8', 'replace'))]


class Checker:
    def __init__(self):
        self.pats = {k: re.compile(v) for k, v in rules().items()}
        self.links, self.secrets, self.bad = private_links(), secrets(), []

    def text(self, where, s, line=True):
        """where：写在哪；line：要不要说第几行"""
        for what, p in self.pats.items():
            self.bad += [f'{where}{f":{s.count(chr(10), 0, m.start()) + 1}" if line else ""}  {what}' for m in p.finditer(s)]
        self.bad += [f'{where}  测试链接里的编号 …{k[-4:]}' for k in self.links if k in s]
        self.bad += [f'{where}  密钥文件里的值' for k in self.secrets if k in s]

    def file(self, name, b, at=''):
        """at：这一份在哪（git add 的那份、哪个提交），文件夹里的不用写"""
        if re.search(SECRET_FILE, name):
            self.bad.append(f'{name}{at}  密钥文件')
        self.text(f'{name}{at}（文件名）', name, False)
        for where, s in texts(name + at, b):
            self.text(where, s)


def check(files):
    """查项目里的这些文件，返回 ['文件:行号  什么', …]"""
    c = Checker()
    for f in files:
        with open(os.path.join(ROOT, f), 'rb') as g:
            c.file(f, g.read())
    return c.bad


def check_git(public='origin/main'):
    """git 里已经有、文件夹里看不到的：git add 以后又改过的那一份，没推送到公开仓库的每个提交（说明、改过的文件）"""
    c = Checker()
    want = {(':' + f): (f, '（git add 的那份）') for f in names('diff', '--name-only', '--diff-filter=MD')}
    commits = git('rev-list', f'{public}..HEAD').decode().split()
    for one in commits:
        at = f'（提交 {one[:7]}）'
        c.text('说明' + at, git('show', '-s', '--format=%B', one).decode('utf-8', 'replace'), False)
        want.update({f'{one}:{f}': (f, at) for f in names('diff-tree', '-r', '-m', '--no-commit-id', '--name-only', '--no-renames', '--diff-filter=AM', one)})
    out = subprocess.run(['git', '-C', ROOT, 'cat-file', '--batch'], input='\n'.join(want).encode(), capture_output=True, check=True).stdout
    for name, at in want.values():          # 一份一份地：「编号 blob 多少字节」一行，后面是内容
        head, _, out = out.partition(b'\n')
        size = int(head.split()[-1])
        c.file(name, out[:size], at)
        out = out[size + 1:]
    return c.bad, len(commits)


def main():
    files = published()
    try:
        bad = check(files)
        more, commits = check_git()
    except NoList as e:
        sys.exit(f'没法查：{e}')
    if bad or more:
        sys.exit(f'有 {len(bad) + len(more)} 处不该公开的东西：\n  ' + '\n  '.join(bad + more))
    print(f'{len(files)} 个文件、{commits} 个没推送的提交，没有不该公开的东西')


if __name__ == '__main__':
    main()
