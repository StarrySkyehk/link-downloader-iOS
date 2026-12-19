"""粗略地读 Kotlin：不是真的编译，够查名字、参数个数、里面写了哪些字。test_consistency.py、check_labels.py 用"""
import re

HOLE = '\0'            # 字符串里写变量的地方
PAIRS = {'(': ')', '[': ']', '{': '}'}


class Kt:
    """text = 去掉注释的源码；code = 再去掉字符串里的内容，数括号、逗号用。去掉的地方填空格，两份的位置和原文对得上。
    strings = 里面写的每一个字符串，变量的地方是 HOLE"""

    def __init__(self, src):
        src += '\n'
        text, code = list(src), list(src)
        self.strings = []

        def hide(a, b, *outs):
            for k in range(a, b):
                for out in outs:
                    out[k] = '\n' if src[k] == '\n' else ' '

        def char(i):
            return src.index("'", i + (3 if src[i + 1] == '\\' else 2)) + 1

        def string(i):
            """i 是开头的引号，返回结尾引号的后一个位置。字符串模板 ${…} 里的代码也算字符串的内容"""
            q = '"""' if src.startswith('"""', i) else '"'
            i += len(q)
            said = []
            while not src.startswith(q, i):
                if q == '"' and src[i] == '\\':
                    said.append({'n': '\n', 't': '\t'}.get(src[i + 1], src[i + 1]))
                    i += 2
                elif src.startswith('${', i):
                    said.append(HOLE)
                    i = template(i + 2)
                elif name := re.match(r'\$[A-Za-z_]\w*', src[i:i + 60]):
                    said.append(HOLE)
                    i += name.end()
                else:
                    said.append(src[i])
                    i += 1
            self.strings.append(''.join(said))
            return i + len(q)

        def template(i):
            depth = 1
            while depth:
                if src[i] == '"':
                    i = string(i)
                    continue
                if src[i] == "'":
                    i = char(i)
                    continue
                depth += {'{': 1, '}': -1}.get(src[i], 0)
                i += 1
            return i

        i = 0
        while i < len(src):
            j = i + 1
            if src.startswith('//', i):
                j = src.index('\n', i)
                hide(i, j, text, code)
            elif src.startswith('/*', i):
                j = src.index('*/', i) + 2
                hide(i, j, text, code)
            elif src[i] in '"\'':
                j = (string if src[i] == '"' else char)(i)
                hide(i + 1, j - 1, code)
            i = j
        self.text, self.code = ''.join(text), ''.join(code)

    def close(self, i):
        """code[i] 是左括号：配对的右括号在哪"""
        want = []
        for k in range(i, len(self.code)):
            c = self.code[k]
            if c in PAIRS:
                want.append(PAIRS[c])
            elif c == want[-1]:
                want.pop()
                if not want:
                    return k
        raise AssertionError('括号没有配上')

    def split(self, i):
        """code[i] 是左括号：里面按最外层的逗号分开，返回每一段的原文"""
        end = self.close(i)
        inner = self.code[i + 1:end]
        while True:                                     # 类型里的逗号不算：Map<String, Int>
            plain = re.sub(r'<[\w\s,.?*]*>', lambda m: ' ' * len(m.group()), inner)
            if plain == inner:
                break
            inner = plain
        out, start, depth = [], 0, 0
        for k, c in enumerate(inner + ','):
            depth += (c in PAIRS) - (c in PAIRS.values())
            if c == ',' and not depth:
                out.append(self.text[i + 1 + start:i + 1 + k].strip())
                start = k + 1
        return [x for x in out if x]

    def calls(self, pattern):
        """每一处 pattern(…)：(匹配到的, 参数的原文)"""
        for m in re.finditer(pattern + r'\(', self.code):
            yield m, self.split(m.end() - 1)

    def line(self, m):
        return self.code.count('\n', 0, m.start()) + 1

    def methods(self, name):
        """类 / object / interface 里的方法：{名字: 能接受的参数个数}"""
        m = re.search(rf'\b(?:class|object|interface)\s+{name}\b', self.code)
        if not m:
            return None
        i = m.end()
        if self.code[i:].lstrip().startswith('('):      # 跳过构造函数的参数
            i = self.close(self.code.index('(', i))
        i = self.code.index('{', i)
        end, out, depth, k = self.close(i), {}, 0, i + 1
        for f in re.finditer(r'((?:@\w+\s+)*)((?:\w+\s+)*)fun\s+(\w+)\s*\(', self.code[:end]):
            if f.start() < i:
                continue
            depth += sum((c == '{') - (c == '}') for c in self.code[k:f.start()])
            k = f.start()
            if depth or 'private' in f.group(2):
                continue
            args = self.split(f.end() - 1)
            least = len(args) - sum('=' in a for a in args) if '@JvmOverloads' in f.group(1) else len(args)
            out[f.group(3)] = range(least, len(args) + 1)
        return out
