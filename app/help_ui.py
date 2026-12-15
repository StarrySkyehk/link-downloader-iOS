"""新手帮助（设置 →「新手帮助」）和第一次打开时的引导。文字都在 help_guide.py（和手机版、使用文档/新手帮助.md 共用）。"""
import html
import re

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from . import help_guide, icons, ui
from .theme import c

PLATFORM = 'pc'


def rich(text):
    """正文 → Qt 富文本：**加粗**、换行；「· 」「1. 」开头的行缩进，换行后的字和第一行的字对齐"""
    out = []
    for line in text.split('\n'):
        h = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', html.escape(line.strip()))
        left, first = (16, -9) if line.startswith('· ') else (22, -16) if re.match(r'\d+\. ', line) else (22, 0) if line.startswith('   ') else (0, 0)
        out.append(f'<p style="margin: 0 0 6px {left}px; text-indent: {first}px; line-height: 145%;">{h}</p>')
    return ''.join(out)


def _label(text, name, wrap=True):
    lab = QLabel(text)
    lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def _btn(text, slot, name=''):
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda _=False: slot())
    return b


def copy_qq(notify):
    QGuiApplication.clipboard().setText(help_guide.QQ_GROUP)
    notify(f'已复制 QQ 群号 {help_guide.QQ_GROUP}，打开 QQ →「加好友 / 群」里粘贴搜索', 'ok')


class _Fold(ui._HoverButton):
    """一条帮助的标题行：点一下展开 / 收起正文"""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.open = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(ui.px_metrics(14).height() + 22)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._hov():
            p.setPen(Qt.NoPen)
            p.setBrush(c('hover'))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setFont(ui.px_font(14, QFont.DemiBold if self.open else None))
        p.setPen(c('text'))
        r = QRectF(10, 0, self.width() - 44, self.height())
        p.drawText(r, int(Qt.AlignVCenter | Qt.AlignLeft),
                   p.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(r.width())))
        icons.paint(p, 'chevron_down' if self.open else 'chevron_right',
                    QRectF(self.width() - 28, (self.height() - 14) / 2, 14, 14), c('text3'), 1.9)


class _Item(QWidget):
    def __init__(self, title, text):
        super().__init__()
        self.setObjectName('clear')
        self.title, self.text = title, text
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.head = _Fold(title)
        self.head.clicked.connect(lambda: self.set_open(not self.head.open))
        v.addWidget(self.head)
        self.body = _label(rich(text), 'dialogText')
        self.body.setTextFormat(Qt.RichText)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.setContentsMargins(10, 2, 16, 14)
        self.body.hide()
        v.addWidget(self.body)

    def set_open(self, on):
        self.head.open = on
        self.head.update()
        self.body.setVisible(on)


class HelpPage:
    """设置面板里的「新手帮助」页：最上面 QQ 群，下面搜索框，再下面几组可展开的条目（help_guide.groups）"""

    def __init__(self, panel, lay):
        self.panel = panel
        win = panel.win
        lay.addSpacing(4)
        card = ui.Card(radius=12, fill='subtle', border='')
        h = QHBoxLayout(card)
        h.setContentsMargins(16, 12, 12, 12)
        h.setSpacing(10)
        qq = _label(f'{help_guide.QQ_TEXT}。', 'dialogText')
        qq.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(qq, 1)
        h.addWidget(_btn('复制群号', lambda: copy_qq(win.notify), 'primary'))
        lay.addWidget(card)
        lay.addSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName('search')
        self.search.setPlaceholderText('搜索帮助：登录、代理、字幕、限速、找不到文件、验证码…')
        self.search.setClearButtonEnabled(True)
        row.addWidget(self.search, 1)
        row.addWidget(_btn('再看一遍新手引导', lambda: (panel.close_panel(), show_tour(win, force=True))))
        lay.addLayout(row)
        self.groups = []
        for title, entries in help_guide.groups(PLATFORM):
            lay.addSpacing(18)
            head = _label(title, 'sectionTitle', wrap=False)
            lay.addWidget(head)
            lay.addSpacing(4)
            items = []
            for t, text in entries:
                it = _Item(t, text)
                lay.addWidget(it)
                items.append(it)
            self.groups.append((head, items))
        self.empty = _label('没有找到相关的帮助。换个词试试，或者加 QQ 群 ' + help_guide.QQ_GROUP + ' 问问。', 'rowDesc')
        self.empty.hide()
        lay.addSpacing(8)
        lay.addWidget(self.empty)
        self.timer = QTimer(self.search)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda _: self.timer.start())

    def filter(self):
        q = self.search.text().strip()
        any_hit = False
        for head, items in self.groups:
            hits = 0
            for it in items:
                ok = help_guide.matches(it.title, it.text, q)
                it.setVisible(ok)
                it.set_open(bool(q) and ok)
                hits += ok
            head.setVisible(hits > 0)
            any_hit = any_hit or hits > 0
        self.empty.setVisible(not any_hit)


def show_entry(win, title):
    """解析失败的卡片上点「看详细步骤」：只弹出对应的那一条，看完关掉还在原来的地方"""
    dlg = ui.Dialog(win.central, title, width=620)
    body = _label(rich(help_guide.find(title, PLATFORM)), 'dialogText')
    body.setTextFormat(Qt.RichText)
    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
    body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    area = ui.SmoothScrollArea()            # 窗口矮的时候能滚动
    area.setWidgetResizable(True)
    area.setWidget(body)
    # 620 宽的对话框减去左右边距和滚动条，就是正文的宽度
    high = body.heightForWidth(min(620, win.central.width() - 48) - 2 * 26 - 14) + 4
    area.setFixedHeight(min(high, max(160, win.central.height() - 260)))
    dlg.body.addWidget(area)
    dlg.add_button('所有帮助', 'all', 'link', left=True)
    dlg.add_button('知道了', 'ok', 'primary')
    if dlg.exec() == 'all':
        win._open_settings('help')


# ---------------------------------------------------------------- 第一次打开时的引导

class TourPanel(ui.Overlay):
    """3～4 页的新手引导：可以跳过，设置 →「新手帮助」里能再看"""

    def __init__(self, host, win):
        super().__init__(host, 600, 0)
        self.win = win
        self.pages = help_guide.items(help_guide.TOUR, PLATFORM)
        self.i = 0
        v = QVBoxLayout(self.panel)
        v.setContentsMargins(30, 24, 30, 20)
        v.setSpacing(0)
        top = QHBoxLayout()
        self.step = _label('', 'meta', wrap=False)
        top.addWidget(self.step)
        top.addStretch(1)
        x = ui.IconButton('x', '关闭（Esc）', size=30, icon_size=16)
        x.clicked.connect(self.close_panel)
        top.addWidget(x)
        v.addLayout(top)
        v.addSpacing(6)
        self.title = _label('', 'pageTitle')
        v.addWidget(self.title)
        v.addSpacing(12)
        self.body = _label('', 'dialogText')
        self.body.setTextFormat(Qt.RichText)
        self.body.setMinimumHeight(ui.px_metrics(13).height() * 10)
        self.body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        v.addWidget(self.body)
        v.addSpacing(18)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.skip = _btn('跳过', self.close_panel, 'ghost')
        bar.addWidget(self.skip)
        bar.addStretch(1)
        self.prev = _btn('上一步', lambda: self.go(self.i - 1))
        self.next = _btn('下一步', lambda: self.go(self.i + 1) if self.i + 1 < len(self.pages) else self.close_panel(),
                         'primary')
        bar.addWidget(self.prev)
        bar.addWidget(self.next)
        v.addLayout(bar)
        self.closed.connect(self._done)
        self.go(0)

    def go(self, i):
        self.i = max(0, min(i, len(self.pages) - 1))
        t, text = self.pages[self.i]
        self.step.setText(f'新手引导 · {self.i + 1} / {len(self.pages)}')
        self.title.setText(t)
        self.body.setText(rich(text))
        self.prev.setVisible(self.i > 0)
        last = self.i == len(self.pages) - 1
        self.next.setText('开始使用' if last else '下一步')
        self.skip.setVisible(not last)
        if self.isVisible():
            self._layout()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter):
            self.next.click()
        elif e.key() == Qt.Key_Left and self.i > 0:
            self.go(self.i - 1)
        else:
            super().keyPressEvent(e)

    def _done(self):
        s = self.win.settings
        if not s.tour_shown:
            s.tour_shown = True
            s.save()


def show_tour(win, force=False):
    """第一次打开时调用（force=True：从帮助页「再看一遍」）"""
    if not force and win.settings.tour_shown:
        return
    old = getattr(win, '_tour', None)
    if old is not None:
        old.deleteLater()
    win._tour = TourPanel(win.central, win)
    win._tour.open()
