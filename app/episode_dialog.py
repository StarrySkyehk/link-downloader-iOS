"""选集窗口：从合集 / 分P / 播放列表里勾选要下载的视频。

B站 UP 主主页、「我的收藏夹」这类有好几个列表的（col['sources']），顶部多一个下拉框切换列表：
切换时在后台读取（loader(col, key) → entries），在不同列表里勾选的视频会累积起来一起加入解析。
B站 合集里有分P的那几集（entries 带 'group'）：先放一行组名（第几集 + 标题），下面是这一集的各个分P；点组名整集勾选 / 取消。
"""
import threading
from collections import Counter

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from .ui import Combo, Modal


def _dur(sec):
    if not sec:
        return ''
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


GROUP = Qt.UserRole + 1         # 分P属于第几集（组名那一行也有）；组名那一行的 Qt.UserRole 是 None


class EpisodeDialog(Modal):
    _loaded = Signal(object, object, str)
    _page = Signal(object, object, str)

    def __init__(self, col, existing_urls=(), parent=None, loader=None, post_loader=None):
        super().__init__(parent)
        self.col = col
        self.loader = loader
        self._post_loader = post_loader
        self._reading = None
        self._page.connect(self._on_page)
        self.finished.connect(self._dismiss)
        self.auto_download = False
        self.selected = []
        self.picked = {}                # url → (第几个列表, 在列表里第几个, entry)：勾选过的（跨列表累积）
        self.existing = set(existing_urls)
        self.entries = col['entries']
        self._loading = None
        self._loaded.connect(self._on_loaded)
        cur = col.get('current', -1)
        self.setWindowTitle('选集')
        self.resize(680, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        self.head = QLabel()
        self.head.setObjectName('sectionTitle')
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.PlainText)
        v.addWidget(self.head)
        self.sources = None
        if len(col.get('sources') or []) > 1:
            self.sources = Combo()
            for src in col['sources']:
                n = src.get('count')
                self.sources.addItem(f'{src["label"]}' + (f'（{n}）' if n else ''), src['key'])
            idx = self.sources.findData(col.get('source'))
            self.sources.setCurrentIndex(max(0, idx))
            self.sources.setToolTip('换一个列表：在不同列表里勾选的视频会一起加入解析')
            self.sources.currentIndexChanged.connect(self._switch)
            v.addWidget(self.sources)
        self.posts = None
        if col.get('posts'):
            bar = QHBoxLayout()
            self.posts = QLabel()
            self.posts.setWordWrap(True)
            self.posts.setTextFormat(Qt.PlainText)
            bar.addWidget(self.posts, 1)
            self.more = QPushButton('继续读')
            self.all_posts = QPushButton('读取剩余全部')
            self.stop = QPushButton('停止读取')
            self.more.clicked.connect(lambda: self._read_posts(False))
            self.all_posts.clicked.connect(lambda: self._read_posts(True))
            self.stop.clicked.connect(self._stop)
            for b in (self.more, self.all_posts, self.stop):
                b.setObjectName('small')
                bar.addWidget(b)
            v.addLayout(bar)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索标题…')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        v.addWidget(self.search)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.after_btn = None
        for text, slot in (('全选', lambda: self._set_all(True)), ('全不选', lambda: self._set_all(False)),
                           ('反选', self._invert), ('当前之后全部', self._after_current)):
            b = QPushButton(text)
            b.setObjectName('small')
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            if text == '当前之后全部':
                self.after_btn = b
                b.setEnabled(cur >= 0)
            bar.addWidget(b)
        bar.addStretch(1)
        self.count = QLabel()
        self.count.setObjectName('meta')
        bar.addWidget(self.count)
        v.addLayout(bar)

        self.list = QListWidget()
        self._thumbs = getattr(parent, 'thumbs', None) if col['kind'] == '抖音主页' else None
        if self._thumbs:
            self.list.setIconSize(QSize(42, 46))
            self.list.verticalScrollBar().valueChanged.connect(self._covers)
            self._thumbs.loaded.connect(self._covers)
        self.list.setUniformItemSizes(True)
        self.list.itemChanged.connect(self._item_changed)
        self.list.itemDoubleClicked.connect(self._toggle)
        self.list.itemClicked.connect(self._group_clicked)
        v.addWidget(self.list, 1)

        foot = QHBoxLayout()
        self.auto = QCheckBox('解析完自动下载（按输入框下方「清晰度」的设置）')
        if self.posts is not None:
            self.auto.setToolTip(self.auto.text())
            self.auto.setText('解析完自动下载')
            self.after_btn.hide()  # 主页没有当前正在看的那一集
        self.auto.setChecked(True)
        foot.addWidget(self.auto)
        foot.addStretch(1)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton('加入解析')
        self.ok.setObjectName('primary')
        self.ok.clicked.connect(self._accept)
        for b in (cancel, self.ok):
            b.setCursor(Qt.PointingHandCursor)
            foot.addWidget(b)
        v.addLayout(foot)
        self._fill(self.entries, cur)

    # ------------------------------------------------------------ 列表
    def _source(self):
        key = self.col.get('source')
        return next((s for s in self.col.get('sources') or [] if s['key'] == key), None)

    def _set_head(self, loading=False):
        col = self.col
        src = self._source()
        if src is not None and self.sources is not None:
            text = f'{col["kind"]}：{col.get("title") or "未命名"}　·　{src["label"]}'
        else:
            text = f'{col["kind"]}：{col.get("title") or "未命名"}'
        if self._is_posts():
            self._post_status()
            self.head.setText(text[:100])
            return
        if self.posts is not None:
            self._post_status()
        if loading:
            text += '　（正在读取…）'
        else:
            bad = sum(1 for e in self.entries if e.get('invalid'))
            eps = col.get('episodes')
            if eps and any(e.get('group') for e in self.entries):
                text += f'　（{eps} 集，展开分P后共 {len(self.entries)} 个视频' + (f'，{bad} 个已失效' if bad else '') + '）'
            else:
                text += f'　（共 {len(self.entries)} 个视频' + (f'，{bad} 个已失效' if bad else '') + '）'
        self.head.setText(text)

    def _fill(self, entries, cur=-1, start=0):
        self.entries = entries
        self.list.blockSignals(True)
        if not start:
            self.list.clear()
        width = len(str(max([len(entries)] + [e.get('no') or 0 for e in entries])))
        rows = {}
        parts = Counter(e.get('no') for e in entries if e.get('group'))        # 第几集 → 几个分P
        bold = QFont(self.list.font())
        bold.setBold(True)
        for i, e in enumerate(entries[start:], start):
            group = e.get('group')
            if group and (i == 0 or entries[i - 1].get('group') != group or entries[i - 1].get('no') != e.get('no')):
                head = QListWidgetItem(f'{e.get("no") or 0:0{width}d}　{group}　（{parts[e.get("no")]} 个分P，点这里整集勾选）')
                head.setFont(bold)
                head.setFlags(Qt.ItemIsEnabled)
                head.setData(Qt.UserRole, None)
                head.setData(GROUP, e.get('no'))
                self.list.addItem(head)
            mark = '　·　当前' if i == cur else ''
            bad = e.get('invalid')
            num = '　　' if group else f'{e.get("no") or i + 1:0{width}d}　'
            if self.col['kind'] == '短剧':
                num = ''  # 有可靠集号时标题已包含，缺集号时不能拿列表位置代替
            text = f'{num}{e["title"]}' + (f'　·　{_dur(e.get("duration"))}' if e.get('duration') else '') \
                + ('　·　已失效' if bad else '') + mark
            if self.col['kind'] == '抖音主页':
                meta = ['图文' if e.get('image') else '视频', e.get('date'), _dur(e.get('duration'))]
                text = f'{num}{e["title"]}\n' + '  ·  '.join(s for s in meta if s)
            item = QListWidgetItem(text)
            if self._thumbs:
                item.setSizeHint(QSize(0, 56))
                item.setToolTip(e['title'])
            item.setData(GROUP, e.get('no') if group else None)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if e['url'] in self.picked else Qt.Unchecked)
            item.setData(Qt.UserRole, i)
            if e['url'] in self.existing or i == cur:
                # 已在解析列表里（包括当前这个）：不重复添加
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip('已经在解析结果里了')
            elif bad:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip('这个视频已经失效（被删除或下架），没法下载')
            self.list.addItem(item)
            rows[i] = self.list.count() - 1
        self.list.blockSignals(False)
        if cur in rows:
            self.list.scrollToItem(self.list.item(rows[cur]), QListWidget.PositionAtCenter)
        if self.after_btn is not None:
            self.after_btn.setEnabled(cur >= 0)
        self._filter(self.search.text(), start)
        self._set_head()
        self._update_count()

    def _covers(self, *_):
        if not self._thumbs or not self.isVisible():
            return
        first = self.list.indexAt(self.list.viewport().rect().topLeft()).row()
        for i in range(max(0, first), self.list.count()):
            item = self.list.item(i)
            if item.isHidden():
                continue
            if self.list.visualItemRect(item).top() > self.list.viewport().height():
                break
            url = self.entries[i].get('thumbnail')
            if url and item.icon().isNull():
                pixmap = self._thumbs.get(url)
                if pixmap:
                    item.setIcon(QIcon(pixmap))
                else:
                    self._thumbs.request(url, 'https://www.douyin.com/')

    def _is_posts(self):
        return self.posts is not None and not self._loading and self.col.get('source', '').startswith(('up:', 'douyin:'))

    def _post_status(self, message=''):
        cursor = self.col['posts']
        on = self._is_posts()
        self.posts.setVisible(on)
        busy = self._reading is not None
        for button in (self.more, self.all_posts):
            button.setVisible(on and not busy and bool(cursor['next']))
        self.stop.setVisible(on and busy)
        total = cursor['total']
        note = message or ('正在读取…' if busy else cursor['note'])
        self.posts.setText(f'已读 {len(self.entries)}' + (f' / {total}' if total else '') + (f' · {note}' if note else ''))

    def _stop(self):
        self._reading = None
        self._post_status('已停止')

    def _dismiss(self, _result):
        self._reading = self._loading = None

    def _read_posts(self, read_all):
        if not self._is_posts() or self._reading or not self.col['posts']['next']:
            return
        self._reading = object()
        self._post_status()
        self._next_page(self._reading, read_all)

    def _next_page(self, token, read_all):
        if token is not self._reading:
            return
        source, state = self._source(), self.col['posts']
        seen = {e['url'] for e in self.entries}
        load = self._post_loader

        def work():
            try:
                rows, cursor = load(source, state, seen)
                result, error = (rows, cursor, read_all), ''
            except Exception as e:  # noqa: BLE001
                result, error = None, str(e) or '读取失败，请重试'
            try:
                self._page.emit(token, result, error)
            except RuntimeError:
                pass   # 已关闭
        threading.Thread(target=work, daemon=True).start()

    def _on_page(self, token, result, error):
        if token is not self._reading:
            return
        if error:
            self._reading = None
            self._post_status(error)
            return
        rows, cursor, read_all = result
        start = len(self.entries)
        self.entries.extend(rows)
        self.col['posts'] = cursor
        self._source().update(loaded=len(self.entries), count=cursor['total'])
        if read_all and cursor['next']:
            delay = 4000 if self.col['kind'] == '抖音主页' else 500
            QTimer.singleShot(delay, self, lambda: self._next_page(token, True))
        else:
            self._reading = None
        self._fill(self.entries, start=start)

    def _switch(self, idx):
        key = self.sources.itemData(idx)
        if key is None or self.loader is None or key == self.col.get('source') and self._loading is None:
            return
        self._reading = None
        token = self._loading = object()
        self.list.setEnabled(False)
        self._set_head(loading=True)
        # switch 会修改字典。旧请求只能写入自己的副本，快速切换 A → B → A 也不会串页。
        snapshot = dict(self.col, sources=[dict(s) for s in self.col['sources']])
        loader = self.loader

        def work():
            try:
                entries, error = loader(snapshot, key), ''
            except Exception as e:  # noqa: BLE001
                entries, error = None, str(e) or e.__class__.__name__
            try:
                self._loaded.emit(token, (key, entries), error)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_loaded(self, token, result, error):
        if token is not self._loading:
            return
        key, entries = result
        self._loading = None
        self.list.setEnabled(True)
        if error:
            self.sources.blockSignals(True)
            self.sources.setCurrentIndex(self.sources.findData(self.col.get('source')))
            self.sources.blockSignals(False)
            self._set_head()
            self.head.setText(f'读取失败：{error}')
            return
        self.col.update(source=key, entries=entries)
        src = self._source()
        if src is not None and self.sources is not None:
            src['loaded'] = len(entries)
            i = self.sources.findData(key)
            if i >= 0:
                self.sources.setItemText(i, f'{src["label"]}（{src.get("count") or len(entries)}）')
        self._fill(entries)

    def _items(self, visible_only=True):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) is None or not (it.flags() & Qt.ItemIsEnabled):       # 组名那一行、不能选的
                continue
            if visible_only and it.isHidden():
                continue
            yield it

    def _sync(self, it):
        i = it.data(Qt.UserRole)
        e = self.entries[i]
        if it.checkState() == Qt.Checked:
            self.picked[e['url']] = (0 if self.sources is None else self.sources.currentIndex(), i, e)
        else:
            self.picked.pop(e['url'], None)

    def _item_changed(self, it):
        self._sync(it)
        self._update_count()

    def _bulk(self, fn, visible_only=True):
        self.list.blockSignals(True)
        for it in self._items(visible_only):
            it.setCheckState(fn(it))
            self._sync(it)
        self.list.blockSignals(False)
        self._update_count()

    def _set_all(self, on):
        self._bulk(lambda it: Qt.Checked if on else Qt.Unchecked)

    def _invert(self):
        self._bulk(lambda it: Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def _after_current(self):
        cur = self.col.get('current', -1)
        self._bulk(lambda it: Qt.Checked if it.data(Qt.UserRole) > cur else Qt.Unchecked, visible_only=False)

    def _toggle(self, it):
        if it.data(Qt.UserRole) is not None and it.flags() & Qt.ItemIsEnabled:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def _group_clicked(self, it):
        """点组名：这一集（看得见的）分P全勾上；已经全勾了就全取消"""
        if it.data(Qt.UserRole) is not None:
            return
        key = it.data(GROUP)
        kids = [x for x in self._items() if x.data(GROUP) == key]
        on = any(x.checkState() != Qt.Checked for x in kids)
        self.list.blockSignals(True)
        for x in kids:
            x.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self._sync(x)
        self.list.blockSignals(False)
        self._update_count()

    def _filter(self, text, start=0):
        """按标题搜。组名对上时整集都显示；组里有对上的分P时也显示组名"""
        if self._thumbs:
            QTimer.singleShot(0, self, self._covers)
        text = text.strip().lower()
        items = [self.list.item(i) for i in range(start, self.list.count())]
        i = 0
        while i < len(items):
            it = items[i]
            if it.data(Qt.UserRole) is None:            # 组名
                j = i + 1
                while j < len(items) and items[j].data(Qt.UserRole) is not None and items[j].data(GROUP) == it.data(GROUP):
                    j += 1
                head_hit = not text or text in it.text().lower()
                shown = False
                for k in range(i + 1, j):
                    show = head_hit or text in items[k].text().lower()
                    items[k].setHidden(not show)
                    shown = shown or show
                it.setHidden(not shown)
                i = j
            else:
                it.setHidden(bool(text) and text not in it.text().lower())
                i += 1

    def _checked(self):
        # 按列表里的顺序，不管勾的先后（解析、下载都照这个顺序来）
        return [e for _, _, e in sorted(self.picked.values(), key=lambda p: p[:2])]

    def _update_count(self):
        sel = self._checked()
        total = sum(e.get('duration') or 0 for e in sel)
        self.count.setText(f'已选 {len(sel)} 个' + (f'，共 {_dur(total)}' if total else ''))
        self.ok.setText(f'加入解析（{len(sel)}）' if sel else '加入解析')
        self.ok.setEnabled(bool(sel))

    def _accept(self):
        self.selected = self._checked()
        self.auto_download = self.auto.isChecked()
        self.accept()
