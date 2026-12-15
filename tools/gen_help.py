"""把 app/help_guide.py 里的新手帮助写成 使用文档/新手帮助.md。

改了帮助内容就运行一次：.venv\\Scripts\\python.exe tools\\gen_help.py
tools/test_core_offline.py 会检查这个文件是不是最新的。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import help_guide  # noqa: E402

HELP_DOC = os.path.join(ROOT, '使用文档', '新手帮助.md')


def read_doc():
    """现在的 使用文档/新手帮助.md（没有就是空）"""
    try:
        with open(HELP_DOC, encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        return ''


def main():
    new = help_guide.markdown()
    if read_doc() == new:
        print('使用文档/新手帮助.md 已经是最新的')
        return
    os.makedirs(os.path.dirname(HELP_DOC), exist_ok=True)
    with open(HELP_DOC, 'w', encoding='utf-8', newline='\n') as f:
        f.write(new)
    print('已更新 使用文档/新手帮助.md')


if __name__ == '__main__':
    main()
