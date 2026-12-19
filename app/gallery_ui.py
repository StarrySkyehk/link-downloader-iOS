"""图文帖：卡片上的一排小缩略图 + 选图片的网格（只下勾选的几张）。

缩略图用各平台的小图地址（extractors.gallery_info 里的 thumb），滚到哪加载到哪：格子第一次画出来时才去下载。"""
import logging
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from . import icons, ui
from .theme import c

THUMB_PX = 256            # 缩略图边长（实际像素，界面上按 2 倍屏显示 128）
MAX_THUMBS = 400
MAX_BYTES = 25 << 20
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/131.0.0.0 Safari/537.36')


def _square(img, side):
    """居中裁成正方形再缩放"""
    s = min(img.width(), img.height())
    img = img.copy((img.width() - s) // 2, (img.height() - s) // 2, s, s)
    return img.scaled(side, side, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


class GalleryImages(QObject):
    """后台下载图文的小图（正方形缩略图）和大图（预览用）。主线程只做 QImage→QPixmap"""
    loaded = Signal(str)            # 地址（缩略图或大图）
    _done = Signal(str, object)

    def __init__(self, get_proxy, parent=None):
        super().__init__(parent)
        self.get_proxy = get_proxy
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='gallery')
        self.thumbs = OrderedDict()
        self.big = OrderedDict()
        self.failed = set()
        self._pending = set()
        self._lock = threading.Lock()
        self._done.connect(self._on_done)

    def thumb(self, url):
        pm = self.thumbs.get(url)
        if pm is not None:
            self.thumbs.move_to_end(url)
        return pm

    def image(self, url):
        return self.big.get(url)

    def request(self, url, headers=None, big=False):
        key = ('B' if big else 'T') + url
        if not url or key in self._pending or url in self.failed or \
                (self.big if big else self.thumbs).get(url) is not None:
            return
        self._pending.add(key)
        self.pool.submit(self._fetch, url, headers or {}, big)

    def _fetch(self, url, headers, big):
        import requests
        proxy = (self.get_proxy() or '').strip()
        h = {'User-Agent': UA, **{k: v for k, v in (headers or {}).items() if k.lower() != 'cookie'}}
        try:
            with requests.get(url, headers=h, timeout=20, stream=True,
                              proxies={'http': proxy, 'https': proxy} if proxy else None) as r:
                r.raise_for_status()
                chunks, size = [], 0
                for chunk in r.iter_content(256 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError('图片太大')
                    chunks.append(chunk)
            img = QImage.fromData(b''.join(chunks))
            if img.isNull():
                raise ValueError('无法识别的图片格式')
            if not big:
                img = _square(img, THUMB_PX)
            self._done.emit(('B' if big else 'T') + url, img)
        except Exception as fallback:  # noqa: BLE001 - 缩略图失败只显示占位
            logging.getLogger(__name__).info('获取图文缩略图失败：%s', type(fallback).__name__)
            self._done.emit(('B' if big else 'T') + url, None)

    def _on_done(self, key, img):
        self._pending.discard(key)
        big, url = key[0] == 'B', key[1:]
        if img is None:
            self.failed.add(url)
        else:
            pm = QPixmap.fromImage(img)
            if not big:
                pm.setDevicePixelRatio(2.0)
            store = self.big if big else self.thumbs
            store[url] = pm
            while len(store) > (12 if big else MAX_THUMBS):
                store.popitem(last=False)
        self.loaded.emit(url)


def _rounded(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _paint_thumb(p, rect, pm, radius=8):
    """把正方形缩略图画进 rect（没加载好时画浅灰底）"""
    p.save()
    p.setClipPath(_rounded(rect, radius))
    if pm is not None:
        p.drawPixmap(rect.toRect(), pm)
    else:
        p.fillRect(rect, c('subtle'))
    p.restore()


# ---------------------------------------------------------------- 卡片上的一排小缩略图

class GalleryStrip(ui._HoverButton):
    """卡片上：前 6 张小图 +「+34」+「已选 7 / 40 张」；点一下打开选图片的网格"""
    SIDE = 40
    SHOW = 6

    def __init__(self, items, loader, pick=None, parent=None):
        super().__init__(parent)
        self.items, self.loader, self.pick = items, loader, pick
        self.setFixedHeight(self.SIDE)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip('点一下选择要下载哪几张（默认全部）')
        loader.loaded.connect(self._loaded)

    def _loaded(self, url):
        if any(it['thumb'] == url for it in self.items[:self.SHOW]):
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        x, s, gap, n = 0, self.SIDE, 5, len(self.items)
        text = f'已选 {len(self.pick)} / {n} 张 · 改选' if self.pick is not None else f'选择图片（默认全部 {n} 张）'
        # 窗口窄时少放几张小图，后面的文字要完整（「+11」也占一格）
        room = int((self.width() - 6 - ui.px_metrics(12).horizontalAdvance(text)) // (s + gap))
        fit = min(self.SHOW, n)
        if fit + (n > fit) > room:
            fit = max(1, min(fit, room - 1))
        shown = self.items[:fit]
        for it in shown:
            pm = self.loader.thumb(it['thumb'])
            if pm is None:
                self.loader.request(it['thumb'], it['headers'])
            r = QRectF(x, 0, s, s)
            _paint_thumb(p, r, pm, 7)
            if self.pick is not None and it['i'] not in self.pick:      # 没选的：盖一层半透明
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 150) if c('bg').lightness() > 128 else QColor(0, 0, 0, 150))
                p.drawPath(_rounded(r, 7))
            x += s + gap
        p.setFont(ui.px_font(12))
        rest = len(self.items) - len(shown)
        if rest > 0:
            r = QRectF(x, 0, s, s)
            p.setPen(Qt.NoPen)
            p.setBrush(c('subtle'))
            p.drawRoundedRect(r, 7, 7)
            p.setPen(c('text2'))
            p.drawText(r, int(Qt.AlignCenter), f'+{rest}')
            x += s + gap
        p.setPen(c('text' if self._hov() else 'text2'))
        p.drawText(QRectF(x + 6, 0, self.width() - x - 6, s), int(Qt.AlignVCenter | Qt.AlignLeft), text)


# ---------------------------------------------------------------- 选图片的网格

class _Tile(ui._HoverButton):
    SIDE = 124

    def __init__(self, item, picker):
        super().__init__()
        self.item, self.picker = item, picker
        self.setFixedSize(self.SIDE, self.SIDE)
        self.setToolTip(f'第 {item["i"]} 张' + (' · 有实况视频' if item['live'] else '') +
                        (f' · {item["width"]}×{item["height"]}' if item['width'] else '') + '\n单击勾选，双击看大图')

    def mouseDoubleClickEvent(self, e):
        self.picker.preview(self.item['i'])

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        it = self.item
        on = it['i'] in self.picker.chosen
        pm = self.picker.loader.thumb(it['thumb'])
        if pm is None:
            self.picker.loader.request(it['thumb'], it['headers'])       # 画到了才去下载：滚到哪加载到哪
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        _paint_thumb(p, r, pm, 10)
        if not on:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 140) if c('bg').lightness() > 128 else QColor(0, 0, 0, 140))
            p.drawPath(_rounded(r, 10))
        if on or self._hov():
            p.setPen(QPen(c('accent') if on else c('border_focus'), 2.5 if on else 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 9, 9)
        # 右上角的勾选圈
        cr = QRectF(r.right() - 28, r.top() + 6, 22, 22)
        p.setPen(QPen(QColor(255, 255, 255), 1.6))
        p.setBrush(c('accent') if on else QColor(0, 0, 0, 70))
        p.drawEllipse(cr)
        if on:
            icons.paint(p, 'check', cr.adjusted(4, 4, -4, -4), QColor(255, 255, 255), 2.4)
        # 左下角序号、左上角「实况」
        p.setFont(ui.px_font(11, QFont.DemiBold))
        for text, rect in ((f'{it["i"]:02d}', QRectF(r.left() + 6, r.bottom() - 22, 30, 17)),
                           ('实况' if it['live'] else '', QRectF(r.left() + 6, r.top() + 7, 32, 17))):
            if not text:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QColor(255, 255, 255))
            p.drawText(rect, int(Qt.AlignCenter), text)


class GalleryPicker(ui.Overlay):
    """勾选要下载的图片：全选 / 全不选 / 反选，单击勾选、双击看大图；确定后 on_done(勾选的序号元组) 并开始下载"""
    COLS = 6

    def __init__(self, host, win, title, items, loader, pick, on_done):
        rows = (len(items) + self.COLS - 1) // self.COLS
        super().__init__(host, self.COLS * (_Tile.SIDE + 8) + 66, min(700, 210 + rows * (_Tile.SIDE + 8)))
        self.win, self.title, self.items, self.loader, self.on_done = win, title, items, loader, on_done
        self.chosen = set(pick) if pick else {it['i'] for it in items}
        v = QVBoxLayout(self.panel)
        v.setContentsMargins(26, 20, 20, 16)
        v.setSpacing(0)
        head = QHBoxLayout()
        t = QLabel('选择要下载的图片')
        t.setObjectName('panelTitle')
        head.addWidget(t)
        head.addStretch(1)
        x = ui.IconButton('x', '关闭（Esc）', size=32, icon_size=17)
        x.clicked.connect(self.close_panel)
        head.addWidget(x)
        v.addLayout(head)
        sub = QLabel()
        sub.setTextFormat(Qt.PlainText)
        sub.setText(title)
        sub.setObjectName('meta')
        v.addWidget(sub)
        v.addSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        for text, slot in (('全选', self._all), ('全不选', self._none), ('反选', self._invert)):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, f=slot: f())
            bar.addWidget(b)
        bar.addSpacing(8)
        self.count = QLabel()
        self.count.setObjectName('metaStrong')
        bar.addWidget(self.count)
        bar.addStretch(1)
        v.addLayout(bar)
        v.addSpacing(10)
        body = QWidget()
        body.setObjectName('clear')
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 6, 0)
        grid.setSpacing(8)
        grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)       # 图少的时候靠左上排，不要撑开
        self.tiles = []
        for k, it in enumerate(items):
            tile = _Tile(it, self)
            tile.clicked.connect(lambda _=False, i=it['i']: self._flip(i))
            grid.addWidget(tile, k // self.COLS, k % self.COLS)
            self.tiles.append(tile)
        grid.setRowStretch(len(items) // self.COLS + 1, 1)
        from .ui_kit import scroll_area
        v.addWidget(scroll_area(body), 1)
        v.addSpacing(12)
        foot = QHBoxLayout()
        hint = QLabel('单击勾选，双击看大图。只下勾选的几张，文件名保留原来的序号（标题_07.jpg），以后补下别的不会重名')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        foot.addWidget(hint, 1)
        cancel = QPushButton('取消')
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.close_panel)
        foot.addWidget(cancel)
        self.ok = QPushButton()
        self.ok.setObjectName('primary')
        self.ok.setCursor(Qt.PointingHandCursor)
        self.ok.clicked.connect(self._confirm)
        foot.addWidget(self.ok)
        v.addLayout(foot)
        loader.loaded.connect(self._loaded)
        self._refresh()

    def _loaded(self, url):
        for t in self.tiles:
            if t.item['thumb'] == url:
                t.update()

    def _flip(self, i):
        self.chosen ^= {i}
        self._refresh()

    def _all(self):
        self.chosen = {it['i'] for it in self.items}
        self._refresh()

    def _none(self):
        self.chosen = set()
        self._refresh()

    def _invert(self):
        self.chosen = {it['i'] for it in self.items} - self.chosen
        self._refresh()

    def _refresh(self):
        n = len(self.chosen)
        lives = sum(1 for it in self.items if it['i'] in self.chosen and it['live'])
        self.count.setText(f'已选 {n} / {len(self.items)} 张' + (f'（{lives} 张带实况）' if lives else ''))
        self.ok.setText(f'下载选中的 {n} 张' if n else '先勾选图片')
        self.ok.setEnabled(n > 0)
        for t in self.tiles:
            t.update()

    def _confirm(self):
        pick = tuple(sorted(self.chosen))
        self.close_panel()
        self.on_done(None if len(pick) == len(self.items) else pick)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_A and e.modifiers() & Qt.ControlModifier:
            self._all()
        else:
            super().keyPressEvent(e)

    def preview(self, i):
        old = getattr(self, '_preview', None)
        if old is not None:
            old.deleteLater()
        self._preview = ImagePreview(self.host, self, i)
        self._preview.open()


class ImagePreview(ui.Overlay):
    """看大图：← → 换一张，空格勾选 / 取消，Esc 关闭"""

    def __init__(self, host, picker, i):
        super().__init__(host, 980, 760)
        self.picker, self.i = picker, i
        v = QVBoxLayout(self.panel)
        v.setContentsMargins(18, 14, 14, 14)
        v.setSpacing(8)
        head = QHBoxLayout()
        self.caption = QLabel()
        self.caption.setObjectName('metaStrong')
        head.addWidget(self.caption, 1)
        x = ui.IconButton('x', '关闭（Esc）', size=30, icon_size=16)
        x.clicked.connect(self.close_panel)
        head.addWidget(x)
        v.addLayout(head)
        self.pic = QLabel('正在加载大图…')
        self.pic.setObjectName('hint')
        self.pic.setAlignment(Qt.AlignCenter)
        self.pic.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        v.addWidget(self.pic, 1)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.prev = QPushButton('上一张')
        self.prev.clicked.connect(lambda _=False: self.go(-1))
        self.next = QPushButton('下一张')
        self.next.clicked.connect(lambda _=False: self.go(1))
        self.check = QPushButton()
        self.check.clicked.connect(lambda _=False: self._toggle())
        for b in (self.prev, self.next):
            b.setCursor(Qt.PointingHandCursor)
            bar.addWidget(b)
        bar.addStretch(1)
        self.check.setCursor(Qt.PointingHandCursor)
        bar.addWidget(self.check)
        v.addLayout(bar)
        picker.loader.loaded.connect(self._loaded)
        self._show()

    def _item(self):
        return next(it for it in self.picker.items if it['i'] == self.i)

    def go(self, d):
        idx = [it['i'] for it in self.picker.items]
        k = idx.index(self.i) + d
        if 0 <= k < len(idx):
            self.i = idx[k]
            self._show()

    def _toggle(self):
        self.picker._flip(self.i)
        self._show()

    def _show(self):
        it = self._item()
        n = len(self.picker.items)
        self.caption.setText(f'第 {it["i"]} / {n} 张' + (f' · {it["width"]}×{it["height"]}' if it['width'] else '') +
                             (' · 有实况视频（下载时选「图片 + 实况视频」才会一起下）' if it['live'] else ''))
        on = it['i'] in self.picker.chosen
        self.check.setText('取消勾选' if on else '勾选这张')
        self.check.setObjectName('' if on else 'primary')
        self.check.style().unpolish(self.check)
        self.check.style().polish(self.check)
        idx = [x['i'] for x in self.picker.items]
        self.prev.setEnabled(idx.index(self.i) > 0)
        self.next.setEnabled(idx.index(self.i) < len(idx) - 1)
        pm = self.picker.loader.image(it['url'])
        if pm is None:
            if it['url'] in self.picker.loader.failed:
                self.pic.setPixmap(QPixmap())
                self.pic.setText('大图加载失败')
            else:
                self.pic.setPixmap(QPixmap())
                self.pic.setText('正在加载大图…')
                self.picker.loader.request(it['url'], it['headers'], big=True)
            return
        self._fit(pm)

    def _fit(self, pm):
        dpr = self.devicePixelRatioF()
        w, h = max(100, self.pic.width()), max(100, self.pic.height())
        pm = pm.scaled(int(w * dpr), int(h * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.pic.setPixmap(pm)

    def _loaded(self, url):
        if url == self._item()['url']:
            self._show()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        pm = self.picker.loader.image(self._item()['url'])
        if pm is not None:
            self._fit(pm)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Left:
            self.go(-1)
        elif k == Qt.Key_Right:
            self.go(1)
        elif k == Qt.Key_Space:
            self._toggle()
        else:
            super().keyPressEvent(e)


def open_picker(win, token):
    """卡片上点了小缩略图：打开网格，确定后记下勾选并开始下载"""
    row = win.rows.get(token)
    if not row or not row.video:
        return
    from . import core
    items = core.gallery_items(row.video.info)

    def done(pick):
        row.pick = pick
        cur = row.combo.currentData() if row.combo is not None else None
        if cur is None or cur.kind != 'gallery':        # 卡片上停在「仅音频」：勾选了图片，就是要下图片
            row.picked = next((o.format for o in row.video.options if o.kind == 'gallery'), None)
        win._render_result(row)
        win._download_row(token)
    old = getattr(win, '_gallery_picker', None)
    if old is not None:
        old.deleteLater()
    win._gallery_picker = GalleryPicker(win.central, win, row.video.title, items, win.gallery_images, row.pick, done)
    win._gallery_picker.open()
