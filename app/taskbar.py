"""Windows 任务栏的软件图标上显示下载进度（系统的 ITaskbarList3 接口）。

只管画上去，画什么由主窗口算（gui.MainWindow._refresh_taskbar）。不是 Windows、离屏运行、精简系统没有这个接口、
资源管理器没开时什么都不做，不影响下载和界面。只在界面线程里用：COM 是 Qt 在那条线程上初始化的。
"""
import contextlib
import ctypes
import ctypes.wintypes as wt
import functools
import logging
import sys
import types
import uuid

from PySide6.QtGui import QGuiApplication

CLEAR, UNKNOWN, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8       # 系统的 TBPF_*。UNKNOWN 是来回流动的条
# 至少画到百分之几：0% 系统什么都不画，看着像没在下；黄的太短看不出颜色；红的不给长度就只有一条灰线
_LEAST = {NORMAL: 1, PAUSED: 10, ERROR: 100}

_CLSID = uuid.UUID('56fdf344-fd6d-11d0-958a-006097c9a090').bytes_le     # CLSID_TaskbarList
_IID = uuid.UUID('ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf').bytes_le       # IID_ITaskbarList3
if sys.platform == 'win32':         # 别的系统上的 ctypes 没有 WINFUNCTYPE、HRESULT
    _CREATED = ctypes.windll.user32.RegisterWindowMessageW('TaskbarButtonCreated')
    _create = ctypes.OleDLL('ole32').CoCreateInstance
    _create.argtypes = [ctypes.c_char_p, ctypes.c_void_p, wt.DWORD, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]

    def _method(slot, name, *args, result=ctypes.HRESULT):
        """接口里排第 slot 个的方法（先后见 shobjidl_core.h，0～2 是 IUnknown 的）。系统说失败时 ctypes 会报 OSError"""
        return ctypes.WINFUNCTYPE(result, *args)(slot, name)

    _release = _method(2, 'Release', result=ctypes.c_ulong)
    _init = _method(3, 'HrInit')
    _set_value = _method(9, 'SetProgressValue', wt.HWND, ctypes.c_ulonglong, ctypes.c_ulonglong)
    _set_state = _method(10, 'SetProgressState', wt.HWND, ctypes.c_int)


@contextlib.contextmanager
def connect():
    """系统的任务栏接口，用完就放掉。没有时报 OSError"""
    if QGuiApplication.platformName() != 'windows':         # 离屏运行时窗口句柄是 1、2 这样的小数字
        raise OSError('没有任务栏')
    this = ctypes.c_void_p()
    _create(_CLSID, None, 1, _IID, ctypes.byref(this))      # 1：CLSCTX_INPROC_SERVER
    try:
        _init(this)
        yield types.SimpleNamespace(SetProgressState=functools.partial(_set_state, this),
                                    SetProgressValue=functools.partial(_set_value, this))
    finally:
        _release(this)


class Taskbar:
    """一个窗口的任务栏图标"""

    def __init__(self, window):
        self._window = window
        self._shown = None          # 图标上现在是什么：(窗口句柄, 状态, 百分比)；什么都没有是 None，说不准是 ()
        self._told = False

    def show(self, state, percent=0):
        """状态、百分比（整数）或者窗口句柄变了才叫系统"""
        hwnd = int(self._window.winId())
        percent = max(percent, _LEAST[state]) if state in _LEAST else 0
        want = None if state == CLEAR else (hwnd, state, percent)
        if want == self._shown:
            return
        self._shown = want
        try:
            with connect() as bar:
                if state == UNKNOWN:        # 从暂停、出错直接换过来，有的系统不会动起来，要先清掉（微软的终端也是这样做的）
                    bar.SetProgressState(hwnd, CLEAR)
                bar.SetProgressState(hwnd, state)
                if percent:
                    bar.SetProgressValue(hwnd, percent, 100)
        except Exception as e:  # noqa: BLE001 - 没有任务栏就不显示
            if not self._told:
                self._told = True
                logging.getLogger(__name__).info('任务栏图标上显示不了进度：%s', e)

    def forget(self):
        """图标没了，或者换成了新的：下次一定重新画"""
        self._shown = ()

    def native_event(self, event_type, message):
        """系统说图标刚建好（窗口从托盘出来、资源管理器重启）时返回 True：原来的进度没了，要重新画"""
        if event_type != b'windows_generic_MSG' or wt.MSG.from_address(int(message)).message != _CREATED:
            return False
        self.forget()
        return True
