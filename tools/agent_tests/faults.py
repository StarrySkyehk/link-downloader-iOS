"""仅在测试入口显式启用，在本轮的下载进程中制造指定故障。"""
import os
from pathlib import Path


def install(base):
    from link_agent import worker
    worker.AGAIN = 0, 0         # 断了照样接着要，只是不用真等那么久
    marker = base / 'test-fault'
    if not marker.is_file():
        return
    kind = marker.read_text('ascii')
    if kind in ('disk-before', 'disk-after'):
        def available_space(folder):
            if marker.exists() and (kind == 'disk-before' or any(p.stat().st_size for p in folder.glob('part-*.bin'))):
                return 12
            return 1024**3
        worker.available_space = available_space
    if kind in ('render-crash', 'render-fail'):
        from app import ffmpeg_runner

        def abort_render(*args, render_path, **kwargs):
            Path(render_path).write_bytes(b'partial file from the fixture')
            if kind == 'render-crash':
                os._exit(71)
            raise RuntimeError('controlled failure')
        ffmpeg_runner.run_ffmpeg = abort_render
    if kind == 'published':
        from link_agent.store import Store
        original = Store.update

        def after_rename(self, job_id, **changes):
            if changes.get('status') == 'completed':
                os._exit(72)
            return original(self, job_id, **changes)
        Store.update = after_rename
