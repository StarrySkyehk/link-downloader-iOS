"""同卷暂存，Windows 不覆盖的目录改名一次交付作品和附件。"""
import contextlib
import os
import secrets
import time
from pathlib import Path

from .desktop import downloads
from .runtime import Problem, check_local, real
from .store import INTERRUPTED, seal, unseal

# 刚写好的文件常被杀毒软件、搜索索引、同步盘短暂开着，Windows 这时不让改名。和软件自己下载时一样，共等十秒左右
WAITS = (.3, .7, 1.5, 3, 5)
LONGEST = 259       # Windows 上完整路径最多这么长
OCCUPIED = '文件已经下好，但一直被别的程序占着（多半是杀毒软件或同步盘），没能改成正式的文件夹名。先放在原处，可以直接用。'


def move(source, target):
    for wait in (*WAITS, None):
        try:
            return os.rename(source, target)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def identity(path):
    st = check_local(path).stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def owner(st):
    # 文件还在写时，大小和最后写入时间会变。Windows 创建时间不随写入改变。
    return [st.st_dev, st.st_ino, st.st_birthtime_ns]


def cleanup(work, expected, owned):
    if owner(check_local(work).stat()) != expected:
        return
    for name, stamp in owned.items():
        path = work / name
        if path.parent not in (work, work / 'ready'):
            continue
        with contextlib.suppress(FileNotFoundError):
            if owner(check_local(path).stat()) == stamp:
                path.unlink()
    for path in (work / 'ready', work):
        # 可能有用户后来放入的内容，只尝试移除空目录。
        with contextlib.suppress(OSError, Problem):
            check_local(path).rmdir()


def recover_staging(db):
    for key, sealed in db.execute('SELECT id,journal FROM staging').fetchall():
        try:
            info = unseal(sealed)
            work = Path(info['work'])
            if not work.name.startswith('.work-' + key[2:10] + '-'):
                continue
            if check_local(work).exists():
                cleanup(work, info['dir_id'], info['owned'])
            db.execute('DELETE FROM staging WHERE id=?', (key,))
        except (OSError, Problem):
            # 被占用或无法核对的现场保留，下次取得独占锁后再试。
            continue


def matches(folder, records):
    try:
        if not check_local(folder).is_dir():
            return False
        if set(p.name for p in folder.iterdir()) != {row['name'] for row in records}:
            return False
        return all(identity(folder / row['name']) == row['stamp'] for row in records)
    except (Problem, OSError):
        return False


def files(folder, records):
    return [dict(path=str(folder / r['name']), bytes=r['stamp'][2], _stamp=r['stamp'], **r['info'])
            for r in records]


def verify_files(records):
    """交付成功是历史事实，当前文件可能已被用户移走或更改。只核对本机身份和属性。"""
    for record in records:
        path = Path(record.pop('path'))
        stamp = record.pop('_stamp', None)
        record['availability'] = 'unverified'
        if not stamp or '..' in path.parts:
            continue
        # 对话可能经过远端模型。用资源管理器能直接识别的变量代替本机用户目录。
        home = next((h for h in (Path.home(), real(Path.home())) if path.is_relative_to(h)), None)
        record['path'] = str(Path('%USERPROFILE%') / path.relative_to(home) if home else path)
        try:
            record['availability'] = 'available' if identity(path) == stamp else 'changed'
        except FileNotFoundError:
            record['availability'] = 'missing'
        except (OSError, Problem):
            continue
    return records


def recover_publish(db, job):
    """移动已成功但事务还未回写时，用文件身份确认，不能凭同名冒认。"""
    try:
        pending = unseal(job['pending'])
        folder = Path(pending['folder'])
        records = pending['records']
        if not folder.is_absolute() or not records:
            raise ValueError()
    except (Problem, TypeError, KeyError, ValueError):
        # 单条回执无法解密，不能据此认领、删除或重下成品。放行队列中其他任务。
        db.execute("UPDATE jobs SET status='interrupted',code='missing_output',message=?,updated=?,"
                   "phase='待核对' WHERE id=?",
                   ('保存记录损坏，无法确认文件是否交付。请先核对下载目录。', time.time(), job['id']))
        return
    if matches(folder, records):
        db.execute("UPDATE jobs SET status='completed',result=?,pending=NULL,plan=NULL,updated=?,phase='完成' WHERE id=?",
                   (seal(files(folder, records)), time.time(), job['id']))
    else:
        # 不能确认是否交付时保留现场，并避免重试生成第二套文件。
        try:
            uncertain = check_local(folder).exists()
        except (OSError, Problem):
            uncertain = True
        code, message = ('missing_output', '保存时发生中断，原位置无法确认，请手动核对输出目录。') if uncertain else (
            'interrupted', INTERRUPTED)
        db.execute("UPDATE jobs SET status='interrupted',code=?,message=?,updated=?,phase='已中断' WHERE id=?",
                   (code, message, time.time(), job['id']))


class Stage:
    def __init__(self, store, job_id):
        self.store = store
        self.job_id = job_id
        self.owned = {}
        self.records = []
        self.output = check_local(downloads(store.runtime))
        if len(str(self.output)) > LONGEST - 59:
            raise Problem('output', '下载文件夹的路径太长了，Windows 存不进去。请在软件里换一个短一点的下载文件夹，再重试。')
        self.output.mkdir(parents=True, exist_ok=True)
        # 不用 mkdtemp：它在 Windows 上只给本人权限，成品会带着走，共享给电视或别的账户时就打不开。
        self.work = self.output / f'.work-{job_id[2:10]}-{secrets.token_hex(6)}'
        self.work.mkdir()
        self.ready = self.work / 'ready'
        self.ready.mkdir()
        self.dir_id = owner(self.work.stat())

    def remember(self, path, stamp):
        self.owned[str(path.relative_to(self.work))] = stamp
        self.save()

    def save(self):
        journal = dict(work=str(self.work), dir_id=self.dir_id, owned=self.owned)
        with self.store.db(True) as db:
            db.execute('INSERT OR REPLACE INTO staging VALUES(?,?)', (self.job_id, seal(journal)))

    @contextlib.contextmanager
    def create(self, path):
        with check_local(path).open('xb') as f:
            stamp = owner(os.fstat(f.fileno()))
            self.remember(path, stamp)
            yield f
            f.flush()
            os.fsync(f.fileno())
        if owner(check_local(path).stat()) != stamp:
            raise Problem('changed', '暂存文件被替换，已停止。')

    def add(self, path, info):
        stamp = identity(path)
        if path.parent != self.ready or not stamp[2]:
            raise Problem('output', '没有生成完整的文件。')
        self.remember(path, owner(path.stat()))
        self.records.append(dict(name=path.name, stamp=stamp, info=info))

    def publish(self, title):
        if not self.records or not matches(self.ready, self.records):
            raise Problem('changed', '暂存目录有变化，已停止保存。')
        # 下载文件夹很深时标题少写几个字，不然整个路径超长，文件存下了却打不开
        room = LONGEST - len(str(self.output)) - len('\\下载 -  (1000)\\') - max(len(row['name']) for row in self.records)
        for n in range(1, 1001):
            # 固定前缀防止 Windows 保留设备名。标题由 catalog 清理，不参与临时路径或命令。
            name = '下载 - ' + title[:min(52, room)].strip(' .') + (f' ({n})' if n > 1 else '')
            folder = check_local(self.output / name)
            if folder.exists():
                continue
            pending = seal(dict(folder=str(folder), records=self.records))
            self.store.update(self.job_id, status='publishing', phase='保存中', pending=pending)
            note = {}
            try:
                # Windows 下 rename 对已存在的文件和文件夹均失败。不要使用 replace。
                move(self.ready, folder)
            except FileExistsError:
                continue
            except PermissionError:
                # 成品是完整的，就在原处交付，不让用户重新下一遍。从现在起是用户的文件，收拾临时文件时不能再碰。
                folder, note = self.ready, dict(code='occupied', message=OCCUPIED)
                self.owned = {name: stamp for name, stamp in self.owned.items() if Path(name).parent.name != 'ready'}
                self.save()
            self.store.update(self.job_id, status='completed', phase='完成', progress=100, plan=None,
                              result=seal(files(folder, self.records)), pending=None, **note)
            return
        raise Problem('conflict', '同名作品过多，请整理下载目录。')

    def close(self):
        # 只清理当前任务亲手创建、且身份未变的文件。外部放入的文件、链接和未知目录一律保留。
        with contextlib.suppress(OSError, Problem):
            cleanup(self.work, self.dir_id, self.owned)
            with self.store.db(True) as db:
                db.execute('DELETE FROM staging WHERE id=?', (self.job_id,))
