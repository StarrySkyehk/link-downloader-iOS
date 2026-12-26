"""串行处理本机队列。软件开着时由软件启动，没开时由 AI 工具连着的助手启动，做完队列就退出。"""
import contextlib
import hashlib
import http.client
import os
import shutil
import ssl
import time
from urllib.parse import urlsplit

from app import proc_job

from .desktop import app_open
from .media import CHANGED, MAX_IMAGE, check_image, render
from .network import ACCESS_DENIED, NETWORK, Network
from .output import Stage, move, owner
from .runtime import Problem, check_local
from .store import ACTIVE, Store, lookup, unseal

MAX_BYTES = 64 * 1024**3
RESERVE_BYTES = 32 * 1024**2
EXECUTOR_BUSY = 75  # 仅表示本次没拿到执行锁，与入口参数错误、解释器启动失败区分。
SLICE = 10 * 1024**2         # YouTube 一次要这么多，和 yt-dlp 一样
AGAIN = (1, 2, 4, 8, 15)     # 断了以后隔几秒再要一次，又收到东西了就重新数
CRAWL = 10, 80 * 1024        # 10 秒还收不到 80 KB，多半是这条连接卡住了，换一条
GONE = 10050, 10051, 10052, 10065    # 系统说网络没了、到不了。Python 不把这几个算作 ConnectionError
CUT = '媒体传输中断或大小不符，未保存不完整文件。'
# 解析时还能看，下的时候不给了，多半是放久了。只说「不让访问」会让人以为这个作品不能下
STALE = {401: '要求身份验证', 403: '被拒绝了'}


def slices(source):
    """这个文件分几次要，每次的 Range。YouTube 的整个一次要完会被限速，所以每次 10 MB。
    别的网站不这样做，有的见到 Range 反而出错。清单里自己写了区间的、不知道多大的，照旧一次要完。"""
    size = source.get('filesize') or 0
    if source.get('span') or size <= SLICE or not (urlsplit(source['url']).hostname or '').endswith('.googlevideo.com'):
        return [source.get('span', '')]
    return [f'bytes={at}-{min(at + SLICE, size) - 1}' for at in range(0, size, SLICE)]


def available_space(folder):
    return shutil.disk_usage(check_local(folder)).free


class Transfer:
    def __init__(self, store, key):
        self.store = store
        self.runtime = store.runtime
        self.key = key
        self.stage = None
        self.next_check = self.next_report = self.next_space_check = self.next_awake = self.next_beat = 0
        self.received = self.total = 0
        self.progress = None
        self.net = Network(self.runtime, check=self.check, limit=30000)
        self.deadline = time.monotonic() + 12 * 3600

    def require_space(self, needed=0):
        # 保留一点空间让 Windows 和任务账本仍能写入错误及回滚记录。
        if available_space(self.stage.work) < needed + RESERVE_BYTES:
            raise Problem('space', '下载盘可用空间不足。视频处理时需要同时存放源文件和成品，请腾出空间后重试。')
        self.next_space_check = time.monotonic() + 1

    def stopped(self):
        now = time.monotonic()
        if now > self.deadline:
            raise Problem('timeout', '本次下载超过 12 小时，已停止。')
        if now < self.next_check:
            return False
        self.next_check = now + .15
        if now >= self.next_awake:
            self.next_awake = now + 20
            proc_job.stay_awake()
        with self.store.db() as db:
            if lookup(db, self.key, state_only=True)['status'] == 'canceling':
                return True
        if now >= self.next_beat:       # 连接卡着、合并很久时没有进度可记，也要让别人知道还有人在管
            self.next_beat = now + 4
            self.store.update(self.key)
        if self.stage and now >= self.next_space_check:
            self.require_space()
        return False

    def check(self):
        if self.stopped():
            raise InterruptedError()

    def report(self, phase, progress=None, *, force=False):
        if progress is None and self.total:
            progress = min(89, self.received * 89 / self.total)
        if progress is not None:
            self.progress = round(max(self.progress or 0, progress), 1)
        if force or time.monotonic() >= self.next_report:
            self.next_report = time.monotonic() + .25
            self.store.update(self.key, bytes=self.received, total=self.total, phase=phase,
                              progress=self.progress)

    @contextlib.contextmanager
    def answer(self, source, span, playback):
        try:
            with self.net.open(source['url'], referer=source.get('referer', ''), span=span, playback=playback) as (response, _):
                yield response
        except Problem as exc:
            for status, what in STALE.items():
                if str(exc) == ACCESS_DENIED[status]:
                    raise Problem('access', f'下载地址{what}（HTTP {status}），多半是放久过期了。请把原链接重新解析一次再选。') from None
            raise

    def copy(self, source, dest, phase, limit=MAX_BYTES):
        self.check()
        playback = None
        if '_playback' in source:
            from .tiktok_media import Playback
            playback = Playback.restore(self.net, source['_playback'])
        count, digest, left = 0, hashlib.sha256(), source.get('head_size', 0)
        for span in slices(source):
            begun = count
            for block in self.blocks(source, span, playback, limit):
                if block is None:
                    dest.seek(begun - count, os.SEEK_CUR)
                    dest.truncate()
                    self.received -= count - begun
                    count = begun
                    if not begun:
                        digest, left = hashlib.sha256(), source.get('head_size', 0)
                    continue
                if not count:       # 解析时看过开头的那片作准，后面各片的第一个字节要和它一样：混进网页、报错文字的不能拼进去
                    if 'head_size' in source:
                        self.lead = block[:1]
                    elif block[:1] != self.lead:
                        raise Problem('changed', CHANGED)
                count += len(block)
                self.received += len(block)
                if count > limit or self.received > MAX_BYTES:
                    raise Problem('too_large', '本次下载超过允许的大小。')
                if left:
                    digest.update(block[:left])
                    left = max(0, left - len(block))
                    if not left and digest.hexdigest() != source['head_sha256']:
                        raise Problem('changed', CHANGED)
                dest.write(block)
                self.report(phase)
            if count == source.get('filesize'):
                break       # 不理会分段的网站，第一次就整个给了
        if left:
            raise Problem('incomplete', CUT)

    @staticmethod
    def take(response):
        try:
            return response.read1(128 * 1024)
        except OSError as exc:
            if exc.errno in GONE:       # 不接住会被当成磁盘出错
                raise ConnectionError() from None
            raise

    def blocks(self, source, span, playback, limit):
        """要这一段（空着就是整个文件），收到一块交一块。断了从断的地方接着要，掉一次线不能整个作废。
        网站不让从半路接着要的，收得不多就从头再来：先交一个 None，表示这一段前面交过的不算了。"""
        own = source.get('span')
        got = failed = redone = swapped = 0
        while True:
            if not got:
                start, _, last = span[6:].partition('-')
                start, end = int(start or 0), int(last) + 1 if last else source.get('filesize')
                total, etag = None if own else source.get('filesize'), source.get('etag')       # 清单里的一段，不知道整个多大
            had, ask = got, f'bytes={start + got}-{end - 1}' if got else span
            try:
                with self.answer(source, ask, playback) as response:
                    size, whole = response.getheader('Content-Length'), response.status == 200
                    part, _, of = response.getheader('Content-Range', '').partition('/')
                    if (etag and etag != response.getheader('ETag')
                            or (got or start or own if whole else part != 'bytes ' + ask[6:] or total and of != str(total))):
                        raise Problem('changed', CHANGED)
                    if size is not None and (not size.isdecimal() or len(size) > 15 or int(size) > limit):
                        raise Problem('too_large', '媒体超过单次允许的大小。')
                    if whole:
                        end = total or int(size or 0)
                    if size is not None and int(size) != end - start - got:
                        raise Problem('changed', CHANGED)
                    if size is not None and not self.total and int(size) > RESERVE_BYTES:
                        self.require_space(int(size))
                    total, etag = total or (end if whole else of), etag or response.getheader('ETag')
                    joins = not whole or response.getheader('Accept-Ranges', '').lower() == 'bytes'
                    mark, seen = time.monotonic(), got
                    while block := self.take(response):
                        got += len(block)
                        yield block
                        self.check()
                        if (now := time.monotonic()) > mark + CRAWL[0]:
                            if end and got - seen < CRAWL[1] and swapped < 3 and (joins or got <= SLICE):
                                swapped += 1        # 换过三条还这样，就是线路本来就慢，随它
                                break
                            mark, seen = now, got
                    if got > had and (not end or start + got == end):
                        return
                    raise Problem('incomplete', CUT)
            except (Problem, ConnectionError, TimeoutError, ssl.SSLError, http.client.HTTPException) as exc:
                if not isinstance(exc, Problem):
                    exc = Problem('incomplete', CUT) if got > had else Problem('network', NETWORK)
                line = exc.code in ('network', 'incomplete') or 'HTTP 5' in str(exc)
                failed = 1 if got - had >= 65536 else failed + 1
                if (failed > (len(AGAIN) if self.received else 2) if line
                        else not had or exc.code not in ('changed', 'range', 'http', 'encoding')):
                    raise exc from None
                if got and not (line and end):      # 接不上
                    if got > SLICE or redone == 3:
                        raise Problem('incomplete', CUT) from None
                    redone += 1
                    got = 0
                    yield None
                self.report('网络断了一下，正在接着下', force=True)
                until = time.monotonic() + AGAIN[min(failed, len(AGAIN)) - 1]
                while time.monotonic() < until:
                    self.check()
                    time.sleep(.05)

    def image(self, source, name):
        temp = self.stage.work / (name + '.bin')
        with self.stage.create(temp) as f:
            self.copy(source, f, '保存' + name, MAX_IMAGE)
        ext, meta = check_image(self.runtime, temp)
        path = self.stage.ready / f'{name}.{ext}'
        self.stage.remember(path, owner(temp.stat()))
        move(temp, path)
        self.stage.add(path, meta)

    def execute(self, plan):
        option = plan['option']
        streams = option.get('_streams') or []
        resources = [*streams, *(image for _, image in plan['images'])]
        if plan['cover']:
            resources.append(plan['cover'])
        if resources and all(s.get('filesize') for s in resources):
            self.total = sum(s['filesize'] for s in resources)
            if self.total > MAX_BYTES:
                raise Problem('too_large', '媒体超过单次允许的大小。')
        self.stage = Stage(self.store, self.key)
        try:
            self.require_space(self.total)
            if streams:
                paths = []
                for i, source in enumerate(streams):
                    path = self.stage.work / f'part-{i}.bin'
                    with self.stage.create(path) as f:
                        parts = source.get('parts') or [source]
                        for index, part in enumerate(parts, 1):
                            phase = '下载中' if len(parts) == 1 else f'下载第 {i+1} 路 · 分片 {index}/{len(parts)}'
                            self.copy(part, f, phase)
                            if not self.total and len(parts) > 1:
                                self.report(phase, (i + index / len(parts)) * 89 / len(streams))
                    paths.append(path)
                # 合并视频保留原编码，先为额外的一份成品核对空间。提取声音不按整部视频估算。
                if option['kind'] == 'video':
                    self.require_space(sum(check_local(p).stat().st_size for p in paths))
                self.progress = 90
                self.store.update(self.key, status='processing', phase='处理音视频', progress=self.progress,
                                  bytes=self.received, total=self.total)
                path, meta = render(self.runtime, paths, self.stage, option,
                                    lambda p: self.report('处理音视频', 90 + p * 8), self.stopped)
                self.stage.add(path, meta)
            if plan['cover']:
                self.image(plan['cover'], '封面')
            for ordinal, (index, image) in enumerate(plan['images'], 1):
                self.image(image, f'图片_{index:02d}')
                self.report('保存图片', 98 * ordinal / len(plan['images']), force=True)
            self.check()
            self.report('核对成品', 99, force=True)
            self.stage.publish(plan['title'])
        finally:
            self.stage.close()


def handle(store, row):
    key = row['id']
    failure = None
    try:
        if row['expires'] <= time.time():
            raise Problem('expired', '下载排队时间过长，请重新解析。')
        Transfer(store, key).execute(unseal(row['plan']))
    except InterruptedError:
        failure = Problem('canceled', '任务已取消。')
    except Problem as exc:
        failure = exc
    except (http.client.HTTPException, ConnectionError, TimeoutError):
        failure = Problem('network', NETWORK)
    except OSError:
        failure = Problem('disk', '无法读写下载目录，请检查本机剩余空间、路径和文件占用。')
    except Exception:
        failure = Problem('worker', '处理媒体时出现异常，未确认保存。请重新查询本机任务。')
    if failure:
        with store.db(True) as db:
            state = lookup(db, key, state_only=True)['status']
            if state == 'publishing':
                from .output import recover_publish
                recover_publish(db, lookup(db, key))
            elif state == 'canceling' or failure.code == 'canceled':
                db.execute("UPDATE jobs SET status='canceled',updated=?,phase='已取消',plan=NULL WHERE id=?",
                           (time.time(), key))
            elif state != 'completed':
                db.execute("UPDATE jobs SET status='failed',updated=?,code=?,message=?,phase='失败' WHERE id=?",
                           (time.time(), failure.code, str(failure), key))


def run_queue(runtime, by_app=False, resume=False):
    store = Store(runtime)
    deadline = time.monotonic() + 4
    while True:
        with store.execution_lock() as acquired:
            if acquired:
                return drain(store, by_app, resume)
        # 别的进程可能只是在短暂核对现场，等它放开。真有另一个执行器在干活，就不用再来一个。
        if time.monotonic() > deadline:
            return EXECUTOR_BUSY
        time.sleep(.1)
        resume = by_app     # 等到的是刚才还有人在下的队列（AI 工具正好关掉），软件接着下


def drain(store, by_app, resume=False):
    proc_job.install()
    store.recover_locked(resume, by_app)
    idle = time.monotonic()
    try:
        while True:
            with store.db(True) as db:
                # queued 状态下 updated 就是本次入队时间，重试排在已等待的任务之后。
                job = db.execute("SELECT id,expires,plan FROM jobs WHERE status='queued' "
                                 "ORDER BY updated,rowid LIMIT 1").fetchone()
                if job:
                    db.execute("UPDATE jobs SET status='running',updated=?,phase='准备下载' WHERE id=?",
                               (time.time(), job['id']))
                elif time.monotonic() - idle > 1:
                    db.execute('DELETE FROM runner')
                    return 0
            if job:
                handle(store, job)
                idle = time.monotonic()
            else:
                time.sleep(.25)
    finally:
        with store.db(True) as db:
            db.execute('DELETE FROM runner')


def handoff(store, key):
    """先持久化再接单，跨进程确认队列有消费者。软件开着就请软件下载，它没反应再自己启动一个。
    进程在启动中消失也留可查询的记录。"""
    proc = None
    begun = time.monotonic()
    patience = 5 if app_open(store.runtime.desktop, ask=True) else 0
    while (waited := time.monotonic() - begun) < patience + 8:
        with store.db() as db:
            state = lookup(db, key, state_only=True)['status']
            runner = db.execute('SELECT * FROM runner').fetchone()
        if state not in ACTIVE:
            break
        if runner:
            with store.execution_lock() as free:
                if not free:
                    break
                if waited >= patience or not store.left_to_app():
                    store.recover_locked()
                    continue
        if waited >= patience and (proc is None or proc.poll() is not None):
            if proc and proc.returncode != EXECUTOR_BUSY:
                break
            try:
                proc = store.runtime.start('drain')
            except OSError:
                break
        time.sleep(.08)
    with store.db(True) as db:
        if not db.execute('SELECT 1 FROM runner').fetchone():
            db.execute("UPDATE jobs SET status='interrupted',code='startup',phase='未接单',"
                       "message='后台下载进程未能启动。可以按任务号重试。' WHERE id=? AND status='queued'", (key,))
    return store.status(key)
