"""把电脑版的线条图标（app/icons.py）和平台单色 logo（app/brand_logos.py）
转成 iOS Asset Catalog SVG 图标集与 Swift 常量（ios/LinkDownloader/UI/LineIcons.swift）。

运行（项目根目录）：python3 界面设计/gen_ios_icons.py
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


def _stub_pyside6():
    if 'PySide6' in sys.modules:
        return
    for name in ('PySide6', 'PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtSvg'):
        mod = types.ModuleType(name)
        mod.__getattr__ = lambda _attr: type(_attr, (), {})
        sys.modules[name] = mod


_stub_pyside6()
from app.brand_logos import LOGOS  # noqa: E402
from app.icons import BODIES, SECTION_ICONS  # noqa: E402

ASSETS = os.path.join(ROOT, 'ios', 'LinkDownloader', 'Resources', 'Assets.xcassets')
ICONS_DIR = os.path.join(ASSETS, 'Icons')
SWIFT_OUT = os.path.join(ROOT, 'ios', 'LinkDownloader', 'UI', 'LineIcons.swift')


def _camel(name):
    parts = name.split('_')
    return parts[0].lower() + ''.join(p.capitalize() for p in parts[1:])


def _write_json(path, obj):
    with open(path, 'w', encoding='utf-8', newline='\n') as fp:
        json.dump(obj, fp, indent=2, ensure_ascii=False)
        fp.write('\n')


def _write_imageset(name, svg_content):
    folder = os.path.join(ICONS_DIR, f'{name}.imageset')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f'{name}.svg'), 'w', encoding='utf-8', newline='\n') as fp:
        fp.write(svg_content)
    _write_json(os.path.join(folder, 'Contents.json'), {
        'images': [
            {
                'filename': f'{name}.svg',
                'idiom': 'universal',
            }
        ],
        'info': {
            'author': 'xcode',
            'version': 1,
        },
        'properties': {
            'preserves-vector-representation': True,
            'template-rendering-intent': 'template',
        },
    })


def _line_svg(body):
    body = body.replace('{c}', '#000000')
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="#000000" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        f'{body}</svg>\n'
    )


def _brand_svg(info):
    x, y, w, h = info['box']
    side = max(w, h) * 1.06
    vx, vy = x + w / 2 - side / 2, y + h / 2 - side / 2
    rule = ' fill-rule="evenodd"' if info['evenodd'] else ''
    d = ' '.join(info['paths'])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        f'viewBox="{vx:.3f} {vy:.3f} {side:.3f} {side:.3f}">'
        f'<path d="{d}" fill="#000000"{rule}/></svg>\n'
    )


def main():
    os.makedirs(ASSETS, exist_ok=True)
    _write_json(os.path.join(ASSETS, 'Contents.json'), {'info': {'author': 'xcode', 'version': 1}})
    os.makedirs(ICONS_DIR, exist_ok=True)
    _write_json(os.path.join(ICONS_DIR, 'Contents.json'), {
        'info': {'author': 'xcode', 'version': 1},
        'properties': {'provides-namespace': False},
    })

    for name, body in BODIES.items():
        _write_imageset(name, _line_svg(body))
    for key, info in LOGOS.items():
        _write_imageset(key, _brand_svg(info))

    os.makedirs(os.path.dirname(SWIFT_OUT), exist_ok=True)
    all_names = set(BODIES) | set(LOGOS)
    lines = [
        '// 由 界面设计/gen_ios_icons.py 根据电脑版 app/icons.py 生成，请不要手改',
        'import SwiftUI',
        '',
        '/// 24×24 圆头细线图标与单色平台 Logo（和电脑版 / 安卓版同一套）',
        'enum LineIcons {',
    ]
    for name in BODIES:
        lines.append(f'    static let {_camel(name)} = "{name}"')
    lines.append('')
    lines.append('    // 平台 Logo（单色模板渲染，颜色由主题决定）')
    for key in LOGOS:
        lines.append(f'    static let {_camel(key)} = "{key}"')
    lines.append('')
    lines.append('    /// 新建分区时可以选的图标（和电脑版同一个图标库）')
    sec_list = ', '.join(f'"{n}"' for n in SECTION_ICONS)
    lines.append(f'    static let sectionIcons: [String] = [{sec_list}]')
    lines.append('')
    all_quoted = ', '.join(f'"{n}"' for n in list(BODIES) + list(LOGOS))
    lines.append(f'    static let knownNames: Set<String> = [{all_quoted}]')
    lines.append('')
    lines.append('    static func named(_ name: String?) -> String {')
    lines.append('        guard let name, knownNames.contains(name) else { return folder }')
    lines.append('        return name')
    lines.append('    }')
    lines.append('}')
    lines.append('')
    lines.append('struct LIcon: View {')
    lines.append('    let name: String')
    lines.append('    var tint: Color')
    lines.append('    var size: CGFloat = 20')
    lines.append('')
    lines.append('    init(_ name: String, tint: Color, size: CGFloat = 20) {')
    lines.append('        self.name = name')
    lines.append('        self.tint = tint')
    lines.append('        self.size = size')
    lines.append('    }')
    lines.append('')
    lines.append('    var body: some View {')
    lines.append('        Image(LineIcons.named(name))')
    lines.append('            .renderingMode(.template)')
    lines.append('            .resizable()')
    lines.append('            .aspectRatio(contentMode: .fit)')
    lines.append('            .foregroundStyle(tint)')
    lines.append('            .frame(width: size, height: size)')
    lines.append('    }')
    lines.append('}')
    lines.append('')
    assert all(n in all_names for n in SECTION_ICONS)
    with open(SWIFT_OUT, 'w', encoding='utf-8', newline='\n') as fp:
        fp.write('\n'.join(lines))
    print(f'generated {len(BODIES)} line icons + {len(LOGOS)} brand logos -> {ICONS_DIR} and {SWIFT_OUT}')


if __name__ == '__main__':
    main()
