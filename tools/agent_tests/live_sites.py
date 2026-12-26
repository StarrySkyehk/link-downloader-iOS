"""手动运行：在隔离的临时账户里，用真实的公开链接核对解析和成品。从标准输入读链接，每行一个，最多五个。不用任何登录。

    python -m tools.agent_tests.live_sites --pick 1280x720+cover mp3 images=1,3 list < 链接.txt
加 --exe <LinkDownloaderMCP.exe> 时核对打包好的程序。只取 32 MB 以内的小样本，输出不带链接和标题。
"""
import argparse
import asyncio
import re
import sys
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

from .fixture import ROOT, isolated_env, reported_path, streams

LIMIT = 32 * 1024**2


def select(item, pick):
    fields = {}
    if match := re.fullmatch(r'(\d{2,4})x(\d{2,4})(\+cover)?', pick):
        options = [o for o in item['options'] if o['kind'] == 'video'
                   and (o.get('width'), o.get('height')) == (int(match[1]), int(match[2]))]
        fields['save_cover'] = bool(match[3])
    elif match := re.fullmatch(r'images=(\d{1,3}(?:,\d{1,3}){0,2})', pick):
        fields['images'] = list(map(int, match[1].split(',')))
        options = [o for o in item['options'] if o['kind'] == 'gallery']
    else:
        options = [o for o in item['options'] if o['kind'] == pick]
    option, = options                    # 同一个尺寸有好几档时不替测试的人决定
    assert option['kind'] == 'gallery' or 0 < option.get('source_bytes', 0) <= LIMIT, '样本太大或大小未知'
    return option, fields


def check(root, receipts, option, fields):
    assert len(receipts) == (len(fields.get('images', [])) or 1 + int(bool(fields.get('save_cover'))))
    for index, receipt in enumerate(receipts):
        tracks = streams(reported_path(root, receipt))['streams']
        kinds = [t['codec_type'] for t in tracks]
        if option['kind'] == 'gallery' or index:
            assert kinds == ['video']
        elif option['kind'] == 'video':
            assert ('audio' in kinds) == option['has_audio']
            assert all(tracks[kinds.index('video')][key] == option[key] for key in ('width', 'height'))
        else:
            assert kinds == ['audio']
        print('  成品', receipt['bytes'], [(t['codec_name'], t.get('width'), t.get('height')) for t in tracks])


async def run(command, root, links, picks):
    params = StdioServerParameters(command=command[0], args=list(command[1:]), cwd=root, env=isolated_env(root))
    async with Client(params, read_timeout_seconds=158) as client:
        async def call(tool, **args):
            result = await client.call_tool(tool, args)
            assert not any(s in result.model_dump_json() for s in
                           ('https://', 'http://', 'Authorization:', 'Set-Cookie', 'Cookie:', 'Traceback'))
            return result.structured_content

        print('助手版本', (await call('get_status', job_id='connection'))['version'])
        doc = await call('inspect_media', text='\n'.join(links))
        for issue in doc.get('link_errors', []) or ([doc] if doc['status'] == 'error' else []):
            print('没解析出来：第', issue.get('link_index', 1), '个', issue['code'], issue['message'])
        for warning in doc.get('warnings', []):
            print('提示：', warning)
        for item in doc.get('items', []):
            pick = picks[item['link_index'] - 1]
            print(item['platform'], '标题', len(item['title']), '字，图片', item['image_count'],
                  [(o['kind'], o.get('width'), o.get('height'), o.get('source_bytes')) for o in item['options']])
            if pick == 'list':
                continue
            option, fields = select(item, pick)
            job = await call('start_download', inspection_id=doc['inspection_id'], item_id=item['item_id'],
                             option_id=option['option_id'], confirmed=True, **fields)
            async with asyncio.timeout(160):
                while job['status'] in ('queued', 'running', 'processing', 'publishing', 'canceling'):
                    job = await call('get_status', job_id=job['job_id'], wait_seconds=3)
            assert job['status'] == 'completed', (job['status'], job.get('code'), job.get('message'))
            check(root, job['files'], option, fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--exe', type=Path, help='打包好的 LinkDownloaderMCP.exe，不给就用源码')
    parser.add_argument('--pick', nargs='+', help='按链接顺序指定 list、1280x720、1280x720+cover、mp3、audio 或 images=1,3')
    args = parser.parse_args()
    links = [line.strip() for line in sys.stdin.buffer.read(16000).decode('utf-8-sig').splitlines() if line.strip()]
    picks = args.pick or ['list'] * len(links)
    if not __debug__ or not 1 <= len(links) <= 5 or len(picks) != len(links):
        parser.error('请从标准输入传一到五个公开作品链接，每行一个，--pick 和链接一一对应。')
    command = ((str(args.exe.resolve(strict=True)),) if args.exe else
               (sys.executable, '-I', '-B', '-X', 'utf8', str(ROOT/'agent_main.py')))
    with tempfile.TemporaryDirectory(prefix='ld 真实网站 ', dir=ROOT.parent, ignore_cleanup_errors=True) as folder:
        asyncio.run(run(command, Path(folder), links, picks))


if __name__ == '__main__':
    main()
