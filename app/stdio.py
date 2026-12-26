"""电脑版无控制台时的输出，以及不需要交互的子进程。"""
import io
import os
import subprocess
import threading


class _Discard(io.RawIOBase):
    def writable(self):
        return True

    def write(self, data):
        return len(data)


def null_output():
    try:
        return open(os.devnull, 'w', encoding='utf-8')
    except OSError:
        # print 和 sys.stderr.buffer.write 都能用，不把输出攒在内存或磁盘里。
        return io.TextIOWrapper(_Discard(), encoding='utf-8', errors='replace', write_through=True)


def _drain(pipe):
    with pipe:
        while pipe.read(65536):
            pass


def quiet_popen(args, *, stderr=subprocess.STDOUT, **kwargs):
    """只在打开空设备失败时换用管道。找不到程序等启动错误仍要交给调用方。"""
    try:
        device = open(os.devnull, 'r+b', buffering=0)
    except OSError:
        device = None
    if device is not None:
        with device:
            return subprocess.Popen(args, stdin=device, stdout=device, stderr=stderr, **kwargs)

    # 子进程读到 EOF。不能只接管道不读，浏览器或 ffmpeg 写满管道会卡住。
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, bufsize=0, **kwargs)
    proc.stdin.close()
    threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
    return proc
