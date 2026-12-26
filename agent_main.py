"""AI 助手的入口，打包成 LinkDownloaderMCP.exe，由 Codex、Claude Code 等 AI 工具启动。没有窗口，不碰软件正在用的数据。"""
import sys
from pathlib import Path


def main():
    if not getattr(sys, 'frozen', False):
        # -I 模式只加入程序目录，不从聊天会话的工作目录加载代码
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from link_agent.entry import dispatch
    from link_agent.runtime import default_runtime
    return dispatch(default_runtime(), sys.argv[1:])


if __name__ == '__main__':
    try:
        code = main()
    except Exception as exc:  # noqa: BLE001
        # 没有窗口的程序启动失败时，不弹出含本机路径的 Python 回溯窗口。自己写的原因（文件夹是链接、不在本机硬盘上）不含路径，照实说
        why = str(exc) if type(exc).__name__ == 'Problem' else 'Please reinstall the app and try again.'
        try:
            sys.stderr.buffer.write(f'Link Downloader could not start. {why}\n'.encode())
            sys.stderr.buffer.flush()
        except (AttributeError, ValueError, OSError):
            pass
        code = 1
    raise SystemExit(code)
