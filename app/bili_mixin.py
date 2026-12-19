"""B站登录状态、登录和退出、收藏夹。"""
import logging
import threading
import time
from PySide6.QtCore import QPoint
from . import bilibili, icons, ui
from .bili_dialog import BiliLoginDialog
from .theme import c

log = logging.getLogger('app')


class BiliMixin:
    def _bili_favorites(self):
        """头像菜单「我的 B站 收藏夹」：列出自己的收藏夹（含私密）、收藏的合集、稍后再看，勾选后批量解析下载"""
        if getattr(self, '_fav_loading', False):
            return
        self._fav_loading = True
        self.notify('正在读取你的 B站 收藏夹…')

        def work():
            from . import bili_lists
            try:
                col, err = bili_lists.my_collection(self.settings.proxy), ''
            except Exception as e:  # noqa: BLE001
                col, err = None, str(e)

            def done():
                self._fav_loading = False
                if err:
                    self.notify(f'读取收藏夹失败：{err}', 'error')
                else:
                    self._choose_episodes(col)
            self.bridge.ui_call.emit(done)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ B站登录
    def _check_bili(self):
        """查 B站登录状态（需要时自动续期）。启动时、每 4 小时、电脑醒来后各查一次；
        没连上 B站（网络不通）时不是干等下一个 4 小时，而是过一会儿自动再查，直到查到为止。"""
        self._bili_retry.stop()
        if not bilibili.is_logged_in():
            self._bili_fails = 0
            self._on_bili_status(None)
            return
        if self._bili_checking:
            return
        self._bili_checking = True
        gen = self._bili_gen

        def work():
            try:
                info = bilibili.ensure_fresh()      # 需要时自动续期登录
            except Exception as e:  # noqa: BLE001 - 网络问题时先当作已登录，稍后再查
                info = {'name': '', 'vip': False, 'vip_label': '', 'offline': True, 'error': str(e)[:300]}
            if info and info.get('refresh') == 'ok':
                self.bridge.log.emit('info', 'B站登录已自动续期')
            self.bridge.ui_call.emit(lambda: self._bili_checked(gen, info or {'expired': True}))
        threading.Thread(target=work, daemon=True).start()

    def _bili_checked(self, gen, info):
        self._bili_checking = False
        self._bili_checked_at = time.monotonic()
        if gen != self._bili_gen:
            return                  # 查的时候登录 / 退出过：这次的结果已经过时
        if info.get('offline'):
            self._bili_fails += 1
            if self._bili_fails == 1:
                log.info('查询 B站登录状态失败，稍后自动重试: %s', info.get('error') or '')
            self._bili_retry.start(1000 * (15, 30, 60, 120, 300, 600)[min(self._bili_fails, 6) - 1])
            prev = self.bili_account
            if prev and prev.get('name') and not prev.get('expired') and not prev.get('offline'):
                return              # 之前已经拿到过账号信息：这次没连上只是暂时的，界面照旧，后台接着重试
        else:
            self._bili_fails = 0
        self._on_bili_status(info)

    def _bili_recheck_soon(self):
        """左下角显示「连不上 B站」时，一有迹象表明网络通了（解析成功、切回窗口）就马上再查，不等定时重试"""
        info = self.bili_account
        if (info and info.get('offline') and not self._bili_checking
                and time.monotonic() - self._bili_checked_at > 10):
            self._check_bili()

    def _on_bili_status(self, info):
        self.bili_account = info
        self._update_account()
        if info and not info.get('expired') and not info.get('offline'):
            exp = bilibili.sessdata_expires()
            left = (exp - time.time()) / 86400 if exp else None
            if left is not None and left < 1.5:
                self.notify('B站登录快过期了，点左下角头像重新扫码即可续上', 'error')
        if self.settings_panel is not None:
            self.settings_panel.refresh_account()

    def _bili_clicked(self):
        info = self.bili_account
        logged = info and not info.get('expired')
        m = ui.popup_menu(self)
        m.addAction(icons.icon('tv', c('text2')), '长效登录（电视端扫码，约 180 天，推荐）', lambda: self._bili_login(True))
        m.addAction(icons.icon('tv', c('text2')), '网页扫码登录（约 7 天）', lambda: self._bili_login(False))
        if logged:
            m.addSeparator()
            m.addAction(icons.icon('log_out', c('text2')), '退出登录', self._bili_logout)
        src = self.bili_chip
        m.exec(src.mapToGlobal(QPoint(0, src.height() + 4)))

    def _bili_reset(self):
        """刚登录 / 退出：还在路上的检查结果作废，停掉重试"""
        self._bili_gen += 1
        self._bili_fails = 0
        self._bili_retry.stop()

    def _bili_login(self, long_term=True):
        dlg = BiliLoginDialog(self, long_term=long_term)
        if dlg.exec() and dlg.account is not None:
            self._bili_reset()
            self._on_bili_status(dlg.account)
            vip = dlg.account.get('vip')
            n = self._reparse_bilibili()
            msg = 'B站登录成功' + ('（大会员）' if vip else '（非大会员，1080P+ / 4K 仍需开通大会员）')
            if n:
                msg += f'，已重新解析 {n} 个 B站视频'
            self.notify(msg, 'ok')

    def _bili_logout(self):
        if not ui.confirm(self, '退出 B站登录？', '本机保存的 B站登录信息会被删除。', ok='退出登录', danger=True):
            return
        threading.Thread(target=bilibili.logout, daemon=True).start()
        self._bili_reset()
        self._on_bili_status(None)
        self.notify('已退出 B站登录')

    def _reparse_bilibili(self):
        n = 0
        for token, row in list(self.rows.items()):
            platform = row.video.platform if row.video else ''
            if platform.startswith('B站') or 'bilibili.com' in row.url or 'b23.tv' in row.url:
                self._start_parse(token)
                n += 1
        return n
