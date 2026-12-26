"""各页面共用的小控件、图标和文件位置。"""
import os
import subprocess
import sys
import weakref
import shiboken6
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget
from . import icons, ui
from .config import ROOT
from .theme import c


COLUMN = 860        # 中间内容列的最大宽度


def reveal_in_explorer(path, inside=False):
    """在资源管理器里显示文件。inside：是文件夹就直接打开。已经不在了的，打开上面还在的那一层。
    一层都进不去（盘没插好、网络盘没连上）返回 False"""
    if os.path.isfile(path) or not inside and os.path.exists(path):
        subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
        return True
    while not os.path.isdir(path):
        if os.path.dirname(path) == path:
            return False
        path = os.path.dirname(path)
    os.startfile(path)
    return True


def app_icon_path():
    for base in (ROOT, getattr(sys, '_MEIPASS', ROOT)):
        p = os.path.join(base, 'app', 'icon.ico')
        if os.path.isfile(p):
            return p
    return ''


_themed_buttons = weakref.WeakKeyDictionary()     # 带图标的按钮 → (图标名, 颜色令牌)，换主题时重新着色


def set_btn_icon(btn, name, role):
    _themed_buttons[btn] = (name, role)
    btn.setIcon(icons.icon(name, c(role), 16))
    btn.setIconSize(QSize(16, 16))


def _refresh_btn_icons():
    for btn, (name, role) in list(_themed_buttons.items()):
        if shiboken6.isValid(btn):
            btn.setIcon(icons.icon(name, c(role), 16))


def button(text, slot=None, name='', tip='', icon=None, icon_role='text2'):
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(ui.plain_tip(tip))
    if slot:
        b.clicked.connect(slot)
    if icon:
        set_btn_icon(b, icon, {'primary': 'on_primary', 'accent': 'on_accent'}.get(name, icon_role))
    return b


def label(text='', name='', wrap=False):
    lab = QLabel()
    lab.setTextFormat(Qt.PlainText)
    lab.setText(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def wrapped_label(text, name, wrap=True):
    return label(text, name, wrap)


def selectable_label(text, name, wrap=True):
    lab = label(text, name, wrap)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


def restyle(w, name=None):
    if name is not None:
        w.setObjectName(name)
    w.style().unpolish(w)
    w.style().polish(w)


def clear_widget(name='clear'):
    w = QWidget()
    w.setObjectName(name)
    return w


def centered(inner, max_w=COLUMN, margins=(24, 0, 24, 0)):
    """把 inner 放在居中、有最大宽度的一列里。"""
    outer = clear_widget()
    h = QHBoxLayout(outer)
    h.setContentsMargins(*margins)
    h.setSpacing(0)
    inner.setMaximumWidth(max_w)
    h.addStretch(1)
    h.addWidget(inner, 100)
    h.addStretch(1)
    return outer


def scroll_area(content, bar='fluent'):
    """带平滑滚动和 Claude 款滚动条的滚动区（侧边栏、解析结果、历史、下载页、设置面板都用它，见 ui.FluentBar）。
    bar='fluent_center'：左边也留出滚动条那么宽，里面居中的一列和滚动区外面居中的东西对齐。"""
    sa = ui.SmoothScrollArea(bar=bar)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.viewport().setAutoFillBackground(False)
    sa.setWidget(content)
    sa.verticalScrollBar().setSingleStep(24)
    return sa
