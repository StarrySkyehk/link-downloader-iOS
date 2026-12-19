"""写日志前把敏感内容打码（A6）。

解析失败时的原始报错会整段写进日志页和 logs\\app.log，里面可能有带签名参数的下载地址、Cookie；
日志页的「复制全部」又是专门让用户发给别人反馈问题用的。所以写之前：
- 常见的签名 / 令牌 / 登录 Cookie 的值换成 ***（参数名留着，方便看是哪一类地址）；
- 请求头里的 Cookie、Authorization 整行打码；
- 用户文件夹（C:\\Users\\名字）换成 %USERPROFILE%，不暴露 Windows 用户名。
"""
import faulthandler
import logging
import os


def redact(text):
    # 启动时先启用崩溃记录，此时还没选好解析内核，不能提前导入 core。
    from .core.redaction import redact as mask
    return mask(text)


class Formatter(logging.Formatter):
    """日志文件用的格式化器：整条记录（包括异常的调用栈）写出去之前打一遍码。"""

    def format(self, record):
        return redact(super().format(record))


_crash_file = None  # faulthandler 只记文件描述符，文件要一直保持打开


def enable_crash_log(data):
    global _crash_file
    if _crash_file is not None:
        return
    try:
        folder = os.path.join(data, 'logs')
        os.makedirs(folder, exist_ok=True)
        _crash_file = open(os.path.join(folder, 'crash.log'), 'ab', buffering=0)
        faulthandler.enable(file=_crash_file, all_threads=True)
    except (OSError, RuntimeError) as exc:
        logging.getLogger(__name__).info('无法启用崩溃日志：%s', type(exc).__name__)
