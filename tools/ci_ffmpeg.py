"""只给 Windows 检查的空工作区准备工具。打包仍按 tools/ffmpeg.json 核对。"""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

VERSION = '9.1'
BUILD = f'ffmpeg-{VERSION}-essentials_build'
URL = f'https://github.com/GyanD/codexffmpeg/releases/download/{VERSION}/{BUILD}.zip'
SHA256 = 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'


def install(archive, folder):
    with archive.open('rb') as f:
        checksum = hashlib.file_digest(f, 'sha256').hexdigest()
    if checksum != SHA256:
        raise ValueError('测试用 FFmpeg 压缩包校验不符')
    print(URL, checksum, flush=True)
    folder.mkdir()  # 不覆盖本机已有目录
    with ZipFile(archive) as z:
        for name in ('ffmpeg', 'ffprobe'):
            exe = folder / (name + '.exe')
            with z.open(f'{BUILD}/bin/{exe.name}') as source, exe.open('xb') as out:
                shutil.copyfileobj(source, out)
            first = subprocess.check_output([exe, '-version'], timeout=30).decode('utf-8').splitlines()[0]
            print(first, flush=True)
            if not first.startswith(f'{name} version {VERSION}-'):
                raise ValueError(f'{name} 版本不符')


def main():
    folder = Path(__file__).resolve().parents[1] / 'ffmpeg'
    if folder.exists():
        raise FileExistsError('已存在 ffmpeg，请只在干净的测试副本使用')
    with tempfile.TemporaryDirectory() as d:
        archive = Path(d) / 'tools.zip'
        with urlopen(URL, timeout=120) as response, archive.open('xb') as out:
            shutil.copyfileobj(response, out)
        install(archive, folder)


if __name__ == '__main__':
    main()
