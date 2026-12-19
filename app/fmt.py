"""电脑版的时长、速度和相对时间。"""
import datetime
import time
from . import core


def fmt_duration(sec):
    if not sec:
        return ''
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def fmt_speed(bps):
    return f'{core.fmt_size(bps)}/s' if bps else ''


def fmt_ago(ts):
    d = time.time() - ts
    if d < 60:
        return '刚刚'
    if d < 3600:
        return f'{int(d // 60)} 分钟前'
    then = datetime.datetime.fromtimestamp(ts)
    days = (datetime.date.today() - then.date()).days
    if days == 0:
        return f'{int(d // 3600)} 小时前'
    if days == 1:
        return f'昨天 {then:%H:%M}'
    if days < 7:
        return f'{days} 天前'
    return f'{then:%Y-%m-%d}' if then.year != datetime.date.today().year else f'{then:%m-%d}'
