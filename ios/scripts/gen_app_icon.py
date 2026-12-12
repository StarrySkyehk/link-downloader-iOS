"""生成 iOS AppIcon.appiconset（1024×1024 不透明 RGB PNG，无 Alpha 通道，符合 Apple 规范）。

直接沿用 图标设计/星芒落点/draw_icon.py 的「星芒落点」几何参数，用 Pillow 超采样抗锯齿绘制浅色 / 深色图标。
"""
import json
import math
import os

from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT_DIR = os.path.join(ROOT, 'ios', 'LinkDownloader', 'Resources', 'Assets.xcassets', 'AppIcon.appiconset')

# 与 图标设计/星芒落点/draw_icon.py 完全一致的几何比例
LENGTHS = [0.300, 0.214, 0.270, 0.206, 0.188, None, 0.180, 0.274, 0.202, 0.288]
CY = 0.415
W_BASE = 0.092
W_TIP = 0.068
HUB = 0.094
STEM_W = 0.080
HEAD_TOP = 0.222
HEAD_TIP = 0.342
HEAD_HALF = 0.112
TRAY_Y = 0.386
TRAY_H = 0.040
TRAY_W = 0.262


def _rounded_triangle_pts(pts, radius, steps=12):
    out = []
    n = len(pts)
    for i in range(n):
        prev, cur, nxt = pts[i - 1], pts[i], pts[(i + 1) % n]
        v1 = (prev[0] - cur[0], prev[1] - cur[1])
        l1 = math.hypot(*v1)
        v1 = (v1[0] / l1, v1[1] / l1)
        v2 = (nxt[0] - cur[0], nxt[1] - cur[1])
        l2 = math.hypot(*v2)
        v2 = (v2[0] / l2, v2[1] / l2)
        ang = math.acos(max(-1.0, min(1.0, v1[0] * v2[0] + v1[1] * v2[1])))
        d = radius / math.tan(ang / 2)
        a = (cur[0] + v1[0] * d, cur[1] + v1[1] * d)
        b = (cur[0] + v2[0] * d, cur[1] + v2[1] * d)
        for s in range(steps + 1):
            t = s / steps
            u = 1 - t
            x = u * u * a[0] + 2 * u * t * cur[0] + t * t * b[0]
            y = u * u * a[1] + 2 * u * t * cur[1] + t * t * b[1]
            out.append((x, y))
    return out


def _draw_ray(draw, cx, cy, ang_deg, length, w_base, w_tip, fill):
    rad = math.radians(ang_deg)
    ca, sa = math.cos(rad), math.sin(rad)

    def xform(x, y):
        return (cx + x * ca - y * sa, cy + x * sa + y * ca)

    r = w_tip / 2
    tip_x = length - r
    pts = [xform(0, -w_base / 2)]
    for i in range(17):
        a = -math.pi / 2 + math.pi * i / 16
        pts.append(xform(tip_x + r * math.cos(a), r * math.sin(a)))
    pts.append(xform(0, w_base / 2))
    draw.polygon(pts, fill=fill)


def _draw_capsule(draw, x0, y0, x1, y1, r, fill):
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=fill)


def _render_variant(bg_top, bg_bot, orange, tray_col, shadow_alpha, out_path):
    size = 1024
    ss = 2
    S = size * ss
    T = S * 0.80
    ox = (S - T) / 2
    oy = (S - T) / 2
    cx = ox + 0.5 * T
    cy = oy + CY * T

    # 1. 不透明渐变背景
    bg = Image.new('RGB', (S, S))
    px = bg.load()
    for y in range(S):
        t = y / (S - 1)
        r = int(bg_top[0] + (bg_bot[0] - bg_top[0]) * t)
        g = int(bg_top[1] + (bg_bot[1] - bg_top[1]) * t)
        b = int(bg_top[2] + (bg_bot[2] - bg_top[2]) * t)
        for x in range(S):
            px[x, y] = (r, g, b)

    # 2. 前景层（用于生成柔和投影 + 主体叠加）
    fg = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)
    for i, length in enumerate(LENGTHS):
        if not length:
            continue
        _draw_ray(d, cx, cy, -90 + 36 * i, length * T, W_BASE * T, W_TIP * T, orange + (255,))
    hr = HUB * T
    d.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=orange + (255,))
    sw = STEM_W * T
    _draw_capsule(d, cx - sw / 2, cy, cx + sw / 2, cy + (HEAD_TOP + 0.02) * T, sw / 2, orange + (255,))
    hy, hx = cy + HEAD_TOP * T, HEAD_HALF * T
    tri = _rounded_triangle_pts([(cx - hx, hy), (cx + hx, hy), (cx, cy + HEAD_TIP * T)], 0.026 * T)
    d.polygon(tri, fill=orange + (255,))

    tw, th = TRAY_W * T, TRAY_H * T
    ty = cy + TRAY_Y * T
    _draw_capsule(d, cx - tw / 2, ty, cx + tw / 2, ty + th, th / 2, tray_col + (255,))

    if shadow_alpha > 0:
        alpha = fg.getchannel('A')
        shadow = Image.new('RGBA', (S, S), (20, 16, 12, 0))
        shadow.putalpha(alpha.point(lambda a: int(a * shadow_alpha / 255)))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14 * ss))
        base = bg.convert('RGBA')
        offset = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        offset.paste(shadow, (0, 8 * ss))
        base = Image.alpha_composite(base, offset)
        base = Image.alpha_composite(base, fg)
        final = base.convert('RGB')
    else:
        base = Image.alpha_composite(bg.convert('RGBA'), fg)
        final = base.convert('RGB')

    final = final.resize((size, size), Image.Resampling.LANCZOS)
    assert final.mode == 'RGB', f'Expected opaque RGB icon, got {final.mode}'
    final.save(out_path, 'PNG', optimize=True)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    _render_variant(
        bg_top=(0xFA, 0xF9, 0xF5),
        bg_bot=(0xEF, 0xEB, 0xE0),
        orange=(0xD9, 0x77, 0x57),
        tray_col=(0x4A, 0x49, 0x45),
        shadow_alpha=36,
        out_path=os.path.join(OUT_DIR, 'AppIcon-Light.png'),
    )
    _render_variant(
        bg_top=(0x24, 0x24, 0x22),
        bg_bot=(0x16, 0x16, 0x15),
        orange=(0xD9, 0x77, 0x57),
        tray_col=(0x9E, 0x9C, 0x94),
        shadow_alpha=56,
        out_path=os.path.join(OUT_DIR, 'AppIcon-Dark.png'),
    )
    with open(os.path.join(OUT_DIR, 'Contents.json'), 'w', encoding='utf-8', newline='\n') as fp:
        json.dump({
            'images': [
                {
                    'filename': 'AppIcon-Light.png',
                    'idiom': 'universal',
                    'platform': 'ios',
                    'size': '1024x1024',
                },
                {
                    'appearances': [
                        {
                            'appearance': 'luminosity',
                            'value': 'dark',
                        }
                    ],
                    'filename': 'AppIcon-Dark.png',
                    'idiom': 'universal',
                    'platform': 'ios',
                    'size': '1024x1024',
                },
            ],
            'info': {
                'author': 'xcode',
                'version': 1,
            },
        }, fp, indent=2)
        fp.write('\n')
    print(f'wrote opaque AppIcon assets -> {OUT_DIR}')


if __name__ == '__main__':
    main()
