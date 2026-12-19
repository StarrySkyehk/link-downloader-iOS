"""侧边栏的帐号按钮、宽度调整与前进后退。"""
from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QWidget
from . import icons, ui
from .theme import c


class _NavFilter(QObject):
    """鼠标侧键：后退 / 前进（在主窗口里，没有弹出菜单、对话框的时候）"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win

    def eventFilter(self, obj, ev):
        if (ev.type() == QEvent.MouseButtonPress and ev.button() in (Qt.BackButton, Qt.ForwardButton)
                and isinstance(obj, QWidget) and obj.window() is self.win
                and QApplication.activePopupWidget() is None and QApplication.activeModalWidget() is None):
            self.win.nav_step(-1 if ev.button() == Qt.BackButton else 1)
            return True
        return False


class AccountButton(ui._HoverButton):
    """侧边栏左下角：头像 + 名字 + B站状态，点击弹出菜单（像 Claude 的账号菜单）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(ui.side_h(52))
        self.avatar = ui.Avatar(32, self)
        self.avatar.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.name, self.sub = '', ''
        self.collapsed = False

    def set_info(self, name, sub, initial):
        self.name, self.sub = name, sub
        self.avatar.set_text(initial)
        self.setToolTip(ui.plain_tip(f'{name}\n{sub}'))
        self.update()

    def set_collapsed(self, on):
        self.collapsed = on
        self.resizeEvent(None)
        self.update()

    def resizeEvent(self, e):
        self.avatar.move((self.width() - 32) // 2 if self.collapsed else 8, 10)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._hov() or self.isDown():
            p.setPen(Qt.NoPen)
            p.setBrush(c('press' if self.isDown() else 'hover'))
            p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if self.collapsed:
            return
        x, w = 50, self.width() - 50 - 30
        f = ui.px_font(13, 600, area='side')
        f2 = ui.px_font(12, area='side')
        h1, h2 = QFontMetrics(f).height(), QFontMetrics(f2).height()      # 字号调大时两行一起往中间排
        top = (self.height() - h1 - h2 - 2) / 2
        p.setFont(f)
        p.setPen(c('text'))
        p.drawText(QRectF(x, top, w, h1), int(Qt.AlignLeft | Qt.AlignVCenter),
                   QFontMetrics(f).elidedText(self.name, Qt.ElideRight, w))
        p.setFont(f2)
        p.setPen(c('text3'))
        p.drawText(QRectF(x, top + h1 + 2, w, h2), int(Qt.AlignLeft | Qt.AlignVCenter),
                   QFontMetrics(f2).elidedText(self.sub, Qt.ElideRight, w))
        icons.paint(p, 'chevron_down', QRectF(self.width() - 26, 18, 16, 16), c('text3'))


class _SideGrip(QWidget):
    """侧边栏右边那条分界线上一条看不见的窄条：按住左右拖改侧边栏宽度，双击恢复默认宽度。"""

    def __init__(self, win, parent):
        super().__init__(parent)
        self.win = win
        self._drag = None
        self.setCursor(Qt.SizeHorCursor)
        self.setProperty('titlebarInteractive', True)     # 窗口顶部那一段也是拖分界线，不是拖窗口
        self.setToolTip('拖动调整侧边栏宽度（双击恢复默认）')
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.place()

    def place(self):
        sb = self.win.sidebar
        self.setGeometry(sb.x() + sb.width() - 3, 0, 7, self.parentWidget().height())
        self.raise_()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (e.globalPosition().x(), self.win.sidebar.width())

    def mouseMoveEvent(self, e):
        if self._drag:
            x0, w0 = self._drag
            self.win.set_side_width(w0 + e.globalPosition().x() - x0)

    def mouseReleaseEvent(self, e):
        if self._drag and e.button() == Qt.LeftButton:
            self._drag = None
            self.win.set_side_width(self.win.sidebar.width(), save=True)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.win.set_side_width(self.win.SIDE_W, save=True)
