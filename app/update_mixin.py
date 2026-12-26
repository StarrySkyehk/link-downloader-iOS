"""解析内核、软件升级、更新后重启和重试。"""
import logging
import json
import os
import subprocess
import sys
import threading
import time
from PySide6.QtWidgets import QSystemTrayIcon
from . import APP_VERSION, core, core_update, proc_job, runtime_update, ui

log = logging.getLogger('app')


class UpdateMixin:
    # ------------------------------------------------------------ 解析内核更新
    def _check_core_update(self):
        """后台看解析内核（yt-dlp）有没有新版本。打包版默认直接下载好（重启后生效），源码版只提示。
        启动后查一次；解析失败、报错像是内核过期时再马上查一次。顺便每周检查一次 YouTube 组件（Deno）。"""
        s = self.settings
        self._core_checked = time.time()
        auto = s.auto_core_update and getattr(sys, 'frozen', False)
        channel, proxy = s.core_channel, (s.proxy or '').strip()

        def work():
            try:
                cur = core_update.current_version()
                if auto:
                    _old, new, updated = core_update.update_frozen(channel=channel)
                    if updated:
                        self.bridge.log.emit('info', f'解析内核新版本 {new} 已下载（当前 {cur}），重启软件后生效')
                        self.bridge.core_ready.emit(new)
                    else:
                        self.bridge.core_latest.emit()
                else:
                    new, _ = core_update.latest_version(channel=channel)
                    if cur != '未知' and core_update._norm(new) > core_update._norm(cur):
                        self.bridge.log.emit('info', f'解析内核有新版本 {new}（当前 {cur}）')
                        self.bridge.core_update.emit(new, cur)
                    elif cur != '未知':
                        self.bridge.core_latest.emit()
            except core_update.NeedsNewApp as e:
                self.bridge.log.emit('warning', str(e))
            except Exception as e:  # noqa: BLE001 - 检查失败不打扰，只记日志
                self.bridge.log.emit('info', f'检查解析内核更新失败：{e}')
            try:
                ver = runtime_update.check_update(proxy)
                if ver:
                    self.bridge.log.emit('info', f'YouTube 组件已更新到 Deno {ver}')
            except Exception as e:  # noqa: BLE001
                self.bridge.log.emit('info', f'检查 YouTube 组件更新失败：{e}')
        threading.Thread(target=work, daemon=True).start()

    def _on_core_update(self, new, cur):
        """有新内核，还没下载（源码版 / 关掉了自动更新）。"""
        self._core_new, self._core_latest = new, False
        if not self._rerender_outdated():
            self.notify(f'解析内核有新版本 {new}（当前 {cur}），可在 设置 → 解析内核 里一键更新')

    def _on_core_ready(self, new):
        """新内核已经在后台下载好。"""
        self._core_new, self._core_pending, self._core_latest = new, True, False
        retry = bool(self._rerender_outdated())
        self.notice.show_notice(f'解析内核已更新到 {new}，重启后生效', '立即重启',
                                lambda: self._update_core_and_retry() if retry else self._restart())
        self._place_toast()
        if self.settings_panel is not None:
            self.settings_panel.core_downloaded(new)

    def _on_core_latest(self):
        """查过了，内核已经是最新的：报错像内核过期的失败卡片改口「最新的内核也还解析不了」，不再叫人去更新"""
        if not self._core_latest:
            self._core_latest = True
            self._rerender_outdated()

    def _rerender_outdated(self):
        """报错像是内核过期的失败卡片：重画一下，换上「更新内核后重试」按钮。返回有几张。"""
        rows = [r for r in self.rows.values() if r.state == 'error' and r.outdated]
        for r in rows:
            self._render_result(r)
        return len(rows)

    def _update_core_and_retry(self):
        """失败卡片上的「更新内核后重试」：下载新内核 → 记下要重试的链接 → 重启 → 自动重新解析。"""
        if self._core_pending:
            self._restart(retry=True)
            return
        if self._core_updating:
            return
        self._core_updating = True
        self.notify('正在下载新的解析内核，完成后会自动重启并重新解析…')
        channel = self.settings.core_channel

        def work():
            try:
                if getattr(sys, 'frozen', False):
                    core_update.update_frozen(channel=channel)
                else:
                    cmd = [sys.executable.replace('pythonw.exe', 'python.exe'), '-m', 'pip', 'install', '-U',
                           '--disable-pip-version-check', *(['--pre'] if channel == 'nightly' else []),
                           'yt-dlp[default,curl-cffi]']
                    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=600,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    if r.returncode != 0:
                        raise RuntimeError((r.stdout + r.stderr)[-400:])
                self.bridge.core_retry.emit('')
            except Exception as e:  # noqa: BLE001
                self.bridge.core_retry.emit(str(e) or type(e).__name__)
        threading.Thread(target=work, daemon=True).start()

    def _on_core_retry(self, error):
        self._core_updating = False
        if error:
            self._append_log('warning', f'更新解析内核失败：{error}')
            self.notify(f'更新解析内核失败：{error[:120]}', 'error')
            return
        self._core_pending = True
        self._restart(retry=True)

    def _restart(self, retry=False):
        """重启软件（新内核生效）。retry：重启后自动重新解析那些报错像是内核过期的链接。"""
        from .gui import RETRY_PATH
        urls = [r.url for r in self.rows.values() if r.state == 'error' and r.outdated] if retry else []
        try:
            if urls:
                with open(RETRY_PATH, 'w', encoding='utf-8') as f:
                    json.dump(list(dict.fromkeys(urls)), f)
        except OSError:
            pass
        self._restart_pending = True
        self._really_quit = True
        self.close()
        if self._restart_pending:           # 还有任务没下完、用户选了先不退出
            self._restart_pending = False
            try:
                os.remove(RETRY_PATH)
            except OSError:
                pass

    def _spawn_self(self):
        """启动一个新的自己（紧接着本进程退出）。"""
        if self.instance is not None:
            self.instance.close()       # 先放开「只能开一个」的锁，不然新进程会以为自己是第二个实例，直接退出
        args = [sys.executable, *sys.argv[1:]] if getattr(sys, 'frozen', False) else [sys.executable, *sys.argv]
        try:
            with proc_job.detached():   # 不跟着本进程一起被结束
                subprocess.Popen(args, cwd=os.getcwd(), close_fds=True)
        except OSError as e:
            log.warning('重启失败: %s', e)

    def _resume_retry(self):
        """更新内核后重启：自动重新解析重启前失败的链接。"""
        from .gui import RETRY_PATH
        try:
            with open(RETRY_PATH, encoding='utf-8') as f:
                urls = json.load(f)
            os.remove(RETRY_PATH)
        except (OSError, ValueError):
            return
        urls = [u for u in urls if isinstance(u, str)][:200] if isinstance(urls, list) else []
        if urls and self._submit_urls(urls):
            self.notify(f'解析内核已更新到 {core_update.current_version(block=False)}，正在重新解析刚才失败的 {len(urls)} 个链接',
                        'ok')

    def _check_app_update(self, clean=True):
        """启动时（软件一直开着时每 12 小时）在后台看一下 GitHub 上有没有软件新版本；失败不打扰。
        查到了也不弹窗：只在侧边栏左下角出现一条「新版本 x.y.z · 查看」，点开才显示更新窗口。
        clean：顺便删掉用不上的旧安装包（只在启动时做：开着的软件可能正在下载新安装包）。"""
        from . import app_update, update_ui
        proxy = (self.settings.proxy or '').strip()
        self._app_checked = time.time()

        def work():
            if clean:
                update_ui.clean_downloads()
            try:
                rel = app_update.check('windows', proxy=proxy)
            except Exception as e:  # noqa: BLE001
                self.bridge.log.emit('info', f'检查软件新版本失败：{e}')
                return
            if rel and rel['version'] != self.settings.skip_app_version:
                self.bridge.log.emit('info', f'软件有新版本 {rel["version"]}（当前 {APP_VERSION}）')
                self.bridge.app_update.emit(rel)
        threading.Thread(target=work, daemon=True).start()

    def _on_app_update(self, rel):
        self._app_rel = rel
        self.update_hint.set_version(rel['version'])
        self.update_hint.setVisible(True)

    def show_update(self, rel=None):
        """打开更新窗口（点侧边栏的小条，或者在「设置 → 关于」里检查到新版本后点「查看更新」）。"""
        from . import update_ui
        rel = rel or self._app_rel
        if not rel:
            return
        if rel is not self._app_rel:
            self._on_app_update(rel)
        if self.settings_panel is not None and self.settings_panel.isVisible():
            self.settings_panel.close_panel()
        dlg = update_ui.UpdateDialog(self.centralWidget(), rel, (self.settings.proxy or '').strip(), self._update_busy_count)
        res = dlg.exec()
        if res == 'skip':
            self.settings.skip_app_version = rel['version']
            self._save_settings()
            self._app_rel = None
            self.update_hint.hide()
        elif res == 'install':
            self._install_update(dlg.installer, rel)

    def _talks(self):
        """还在抓评论的窗口，多半转到后台了"""
        return [d for d in self._comment_dialogs if d.running]

    def _update_busy_count(self):
        pc = self._pan_counts()
        active = sum(t.status in (core.RUNNING, core.MERGING, core.QUEUED) for t in self.manager.tasks) + len(self._talks())
        return active + pc['running'] + pc['queued'] + (self.cloud.pending() if self.cloud else 0) + self.ai.pending(everyone=True)

    def _install_update(self, path, rel):
        """退出前再确认任务、安装位置和文件内容。任何一步没通过都留在原版。"""
        from . import install_update, task_store
        if self._update_busy_count():
            ui.alert(self, '还有任务正在进行', '请等任务完成后再点下载并安装。已核对的安装包会保留。')
            return
        try:
            task_store.save(self.manager.tasks)
            self.settings.save()
            if self.cloud and not self.cloud.checkpoint():
                raise OSError('云盘队列保存失败')
        except Exception as e:  # noqa: BLE001
            ui.alert(self, '任务或设置没有保存好，已停止更新', str(e))
            return
        try:
            install_update.launch(path, rel['digest'])
        except Exception as e:  # noqa: BLE001
            ui.alert(self, '没有开始更新', f'{e}\n\n原版仍可使用，不会改装到别处。')
            return
        self._append_log('info', f'开始安装新版本 {rel["version"]}，软件即将退出')
        self._quit()

    def _tray_message(self, title, text, icon=QSystemTrayIcon.Information):
        if self.tray:
            self.tray.showMessage(title, text, icon, 5000)
