"""跨进程账本。短期资源和成品路径只以当前 Windows 用户的 DPAPI 密文存储。"""
import contextlib
import hashlib
import json
import secrets
import sqlite3
import time

from app.secure_store import dpapi

from .catalog import public, select
from .desktop import app_open, downloads
from .runtime import Problem, check_local, check_member, execution_lock

OFFER_TTL = 30 * 60
JOB_TTL = 24 * 3600
HISTORY_TTL = 30 * 86400
QUEUE_LIMIT = 20
ABANDONED = 15      # 干活的进程隔几秒记一次时间（worker.Transfer.stopped）。这么多秒没动静，就不再等软件来接
ACTIVE = ('queued', 'running', 'processing', 'publishing', 'canceling')
INTERRUPTED = '执行进程已中断。请检查任务状态，确认后可按原选择重试。'
EXPIRED = '选择已过期或不属于这个本地助手。请重新解析，再核对作品和档位。'
# 客户端退出时通常会一起结束它启动的进程。软件接手的下载不受影响。
BY_CLIENT = '「链接解析下载器」没有打开，下载由当前 AI 工具启动的进程完成，退出 AI 工具时可能中断。'
# 轮询不把几兆字节的分片计划读进 Python，重试只需判断计划是否仍保留。
SUMMARY_FIELDS = ('id,created,status,updated,attempt,phase,bytes,total,progress,code,message,expires,'
                  'plan IS NOT NULL AS retry_plan')
SCHEMA = """
CREATE TABLE IF NOT EXISTS offers(id TEXT PRIMARY KEY, expires REAL NOT NULL, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, selection TEXT NOT NULL UNIQUE, status TEXT NOT NULL, created REAL NOT NULL,
    updated REAL NOT NULL, expires REAL NOT NULL, plan BLOB, attempt INTEGER NOT NULL DEFAULT 1,
    phase TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
    progress REAL, code TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '', result BLOB, pending BLOB);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(status, created);
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS staging(id TEXT PRIMARY KEY, journal BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS runner(id INTEGER PRIMARY KEY CHECK(id=1), by_app INTEGER NOT NULL);
"""


def seal(data):
    return dpapi(json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode(), True)


def unseal(data):
    try:
        return json.loads(dpapi(data, False))
    except (ValueError, OSError, TypeError):
        raise Problem('unreadable', '无法读取此 Windows 用户的本地任务，请重新解析。') from None


def lookup(db, job_id, *, state_only=False):
    fields = 'status' if state_only else SUMMARY_FIELDS + ',result,pending'
    job = db.execute(f'SELECT {fields} FROM jobs WHERE id=?', (job_id,)).fetchone()
    if job is None:
        raise Problem('unknown_job', '没有这个任务，请核对任务号或查询近期任务。')
    return job


def require_queue_slot(db):
    # 在同一个写事务内检查首次提交和重试。已提交请求的重放不占用空位。
    if db.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0] >= QUEUE_LIMIT:
        raise Problem('busy', '下载队列已满，请等待前面的任务完成。')


def summary(job, runner=None, *, files=False):
    state = job['status']
    doc = dict(job_id=job['id'], status=state, attempt=job['attempt'], phase=job['phase'],
               bytes_received=job['bytes'], total_bytes=job['total'] or None, percent=job['progress'],
               created_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(job['created'])))
    if job['message']:
        doc.update(message=job['message'], code=job['code'])
    if state in ACTIVE and runner:
        doc['run_by_app'] = runner['by_app']
        if not runner['safe']:
            doc['notice'] = BY_CLIENT + '断开后可用任务号查询。'
    if state == 'completed':
        doc.update(percent=100)
        if files:
            from .output import verify_files
            try:
                doc['files'] = verify_files(unseal(job['result']))
            except (Problem, TypeError, KeyError, ValueError):
                doc['files'] = []
            if not doc['files']:
                doc['notice'] = '交付已记录，但无法读出成品回执。请检查下载文件夹，不会自动重下。'
            elif any(f['availability'] != 'available' for f in doc['files']):
                doc['notice'] = '曾经交付成功，但原位置的文件已移动、更改或无法核对。不会自动重下或覆盖。'
    if state in ('interrupted', 'failed'):
        doc['can_retry'] = bool(job['retry_plan'] and job['expires'] > time.time() and
                                job['code'] not in ('changed', 'access', 'blocked_url', 'media', 'missing_output',
                                                    'unreadable'))
    return doc


class Store:
    def __init__(self, runtime):
        self.runtime = runtime
        self.path = check_local(runtime.home / 'agent.db')
        self.lock = check_local(runtime.home / 'executor.lock')
        # 两个新连接若同时从读锁升级以首次开启 WAL，SQLite 为避免死锁可能直接
        # 返回 BUSY。先关闭当前连接释放锁，再在原有等待上限内重做幂等建表。
        deadline = time.monotonic() + 6
        while True:
            try:
                with self.db(timeout=max(0, deadline - time.monotonic())) as db:
                    db.execute('PRAGMA journal_mode=WAL').fetchone()
                    db.executescript(SCHEMA)
                break
            except sqlite3.OperationalError as exc:
                if (getattr(exc, 'sqlite_errorcode', 0) & 0xff) != sqlite3.SQLITE_BUSY:
                    raise
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Problem('busy', '本机任务数据库仍被占用，请稍后重新连接。') from None
                time.sleep(min(.05, left))
        self.prune()

    @contextlib.contextmanager
    def db(self, write=False, *, timeout=6):
        check_local(self.path)
        for suffix in ('-wal', '-shm', '-journal'):
            check_member(self.path.with_name(self.path.name + suffix))
        with contextlib.closing(sqlite3.connect(self.path, isolation_level=None, timeout=timeout)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            with db:
                yield db

    def prune(self):
        now = time.time()
        with self.db(True) as db:
            db.execute('DELETE FROM offers WHERE expires<=?', (now,))
            db.execute("UPDATE jobs SET plan=NULL WHERE plan IS NOT NULL AND expires<=? AND status IN "
                       "('failed','interrupted','canceled','completed')", (now,))
            db.execute("DELETE FROM jobs WHERE updated<? AND status IN ('completed','failed','interrupted','canceled')",
                       (now - HISTORY_TTL,))

    def remember(self, catalog):
        self.reconcile()
        now = time.time()
        key = 'p_' + secrets.token_hex(12)
        with self.db(True) as db:
            db.execute('DELETE FROM offers WHERE expires<=?', (now,))
            if db.execute('SELECT count(*) FROM offers').fetchone()[0] >= 100:
                raise Problem('busy', '短期解析记录已满，请稍后再试。')
            db.execute('INSERT INTO offers VALUES(?,?,?)', (key, now + OFFER_TTL, seal(catalog)))
        opened = app_open(self.runtime.desktop)
        result = dict(status='ready', inspection_id=key, expires_in_seconds=OFFER_TTL,
                      app_open=opened, **public(catalog))
        if not opened:
            result['notice'] = BY_CLIENT + '下载大文件前建议先打开软件。'
        return result

    def offer(self, key, db=None):
        if db is None:
            with self.db() as connection:
                return self.offer(key, connection)
        row = db.execute('SELECT data FROM offers WHERE id=? AND expires>?', (key, time.time())).fetchone()
        if not row:
            raise Problem('expired', EXPIRED)
        return unseal(row[0])

    def enqueue(self, inspection_id, item_id, option_id, images, save_cover):
        # 请求重试先查原回执，即使解析记录恰好过期也不会重复入队。
        identity = [inspection_id, item_id, option_id, sorted(images) if images is not None else None, save_cover]
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        with self.db(True) as db:
            old = db.execute('SELECT id FROM jobs WHERE selection=?', (fingerprint,)).fetchone()
            if old:
                return old[0], False
            check_local(downloads(self.runtime))
            plan = select(self.offer(inspection_id, db), item_id, option_id, images, save_cover)
            require_queue_slot(db)
            now = time.time()
            key = 'd_' + secrets.token_hex(12)
            db.execute("INSERT INTO jobs(id,selection,status,created,updated,expires,plan) VALUES(?,?,'queued',?,?,?,?)",
                       (key, fingerprint, now, now, now + JOB_TTL, seal(plan)))
            choice = plan['option']
            receipt = {k: choice[k] for k in ('kind', 'height', 'width', 'has_audio') if k in choice}
            receipt.update(cover=bool(plan['cover']), image_count=len(plan['images']))
            if plan['images']:
                receipt['images'] = [number for number, _ in plan['images']]
            if plan['notice']:
                receipt['notice'] = plan['notice']
            db.execute('INSERT INTO receipts VALUES(?,?)', (key, seal(receipt)))
            return key, True

    def cancel(self, key):
        with self.db(True) as db:
            job = lookup(db, key)
            if job['status'] in ('queued', 'interrupted'):
                db.execute("UPDATE jobs SET status='canceled',plan=NULL,updated=?,message='',code='',phase='已取消' "
                           "WHERE id=?", (time.time(), key))
            elif job['status'] in ('running', 'processing'):
                db.execute("UPDATE jobs SET status='canceling',updated=?,phase='取消中' WHERE id=?", (time.time(), key))
            elif job['status'] in ('publishing', 'completed'):
                return dict(summary(job), notice='已进入保存阶段或已完成，取消不会删除文件。')
        return self.status(key)

    def retry(self, key, attempt):
        with self.db(True) as db:
            job = lookup(db, key)
            if job['attempt'] != attempt:
                return False
            if not summary(job).get('can_retry'):
                raise Problem('retry', '任务无法直接重试，请先查询状态。原选择失效时需要重新解析。')
            require_queue_slot(db)
            check_local(downloads(self.runtime))
            db.execute("UPDATE jobs SET status='queued',updated=?,attempt=attempt+1,code='',message='',"
                       "progress=NULL,phase='',bytes=0,total=0 WHERE id=?", (time.time(), key))
        return True

    def execution_lock(self):
        return execution_lock(self.lock)

    def recover_locked(self, resume=False, by_app=None):
        """resume：软件一直开着，看到干活的进程没了，过来接手。排队的照样排着。AI 工具关掉时连带停下的那个重新下，
        排在最前。软件自己启动的进程崩了，正在下的那个不再试，免得反复崩。
        by_app：恢复完就由自己来下，是不是软件派来的。和清掉旧的一起记上，中间不能有空当：
        别的 AI 工具正好这时看，会以为没人在下，把刚排上的记成「未能启动」（worker.handoff）。"""
        from .output import recover_publish, recover_staging
        now = time.time()
        with self.db(True) as db:
            last = db.execute('SELECT by_app FROM runner').fetchone()
            db.execute('DELETE FROM runner')
            if by_app is not None:
                db.execute('INSERT INTO runner(id,by_app) VALUES(1,?)', (by_app,))
            db.execute("UPDATE jobs SET status='canceled',plan=NULL,updated=?,phase='已取消' WHERE status='canceling'",
                       (now,))
            if resume and last and not last['by_app']:
                db.execute("UPDATE jobs SET status='queued',phase='',bytes=0,total=0,progress=NULL,updated="
                           "(SELECT coalesce(min(updated),?) FROM jobs WHERE status='queued')-1 "
                           "WHERE status IN ('running','processing')", (now,))
            db.execute("UPDATE jobs SET status='interrupted',code='interrupted',message=?,updated=?,phase='已中断' "
                       "WHERE status IN ('running','processing') OR (status='queued' AND updated<?)",
                       (INTERRUPTED, now, 0 if resume else now - 12))
            for job in db.execute("SELECT id,pending FROM jobs WHERE status='publishing'").fetchall():
                recover_publish(db, job)
            recover_staging(db)

    def reconcile(self, force=False):
        """只有持锁者能恢复现场。返回本次是否拿到过锁，启动子进程后仍需另行确认。force：软件自己要退出了，不会再来接。"""
        with self.execution_lock() as acquired:
            if acquired and (force or not self.left_to_app()):
                self.recover_locked()
            return acquired

    def left_to_app(self):
        """干活的进程刚没了，软件又开着：先不动，它几秒内会来接着下（app/ai_assistant.py 的 tick）。
        几个 AI 工具可以同时连着，这边查一下进度就抢先记成中断的话，软件就接不成了。"""
        with self.db() as db:
            last = db.execute("SELECT max(updated) FROM jobs WHERE EXISTS(SELECT 1 FROM runner) AND status IN "
                              "('running','processing','publishing','canceling')").fetchone()[0]
        return bool(last and 0 <= time.time() - last < ABANDONED and app_open(self.runtime.desktop))

    def runner(self, db):
        """谁在下。软件开着时，AI 工具自己在下的也不怕断：关掉它，软件会接着下。"""
        row = db.execute('SELECT by_app FROM runner').fetchone()
        if row:
            return dict(by_app=bool(row['by_app']), safe=bool(row['by_app']) or app_open(self.runtime.desktop))

    def status(self, key):
        self.reconcile()
        with self.db() as db:
            doc = summary(lookup(db, key), self.runner(db), files=True)
            return self.with_selection(db, doc)

    @staticmethod
    def with_selection(db, doc):
        if doc['status'] == 'queued':
            doc['jobs_ahead'] = db.execute(
                "SELECT count(*) FROM jobs AS a JOIN jobs AS b ON b.id=? WHERE "
                "a.status IN ('running','processing','publishing','canceling') OR "
                "(a.status='queued' AND (a.updated,a.rowid)<(b.updated,b.rowid))",
                (doc['job_id'],)).fetchone()[0]
        row = db.execute('SELECT data FROM receipts WHERE id=?', (doc['job_id'],)).fetchone()
        if row:
            with contextlib.suppress(Problem):
                doc['selection'] = unseal(row[0])
        return doc

    def recent(self):
        self.reconcile()
        self.prune()
        with self.db() as db:
            worker = self.runner(db)
            jobs = [self.with_selection(db, summary(job, worker))
                    for job in db.execute(f'SELECT {SUMMARY_FIELDS} FROM jobs ORDER BY created DESC,rowid DESC LIMIT 15')]
        return dict(status='ok', app_open=app_open(self.runtime.desktop), jobs=jobs)

    def update(self, key, **changes):
        changes['updated'] = time.time()
        with self.db(True) as db:
            stop = lookup(db, key, state_only=True)['status'] == 'canceling'
            if stop and changes.get('status') != 'canceled':
                raise InterruptedError()
            query = ', '.join(f'{name}=?' for name in changes)
            db.execute(f'UPDATE jobs SET {query} WHERE id=?', (*changes.values(), key))
