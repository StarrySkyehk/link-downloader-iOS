"""手动运行：用本机真的 Codex、Claude Code 连一遍助手。不启动模型轮次，不替客户端授权，不接入日常账号。

    python -m tools.agent_tests.clients --codex <codex.exe> --claude <claude.exe>
加 --exe <LinkDownloaderMCP.exe> 时改连打包好的程序，只核对发现、连接和共用设置，不下载。
"""
import argparse
import asyncio
import contextlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from link_agent.server import BLINK
from link_agent.workspace import SERVER, configure

from .fixture import NO_WINDOW, ROOT, isolated_env, open_app, sample_site, sandbox_runtime, streams

TOOLS = {'inspect_media', 'choose_download', 'start_download', 'get_status',
         'cancel_download', 'recent_downloads', 'retry_download'}
BUSY = ('queued', 'running', 'processing', 'publishing')


@contextlib.asynccontextmanager
async def process(env, cwd, *cmd):
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, env=env, stdin=-1, stdout=-1, stderr=-1,
                                                creationflags=NO_WINDOW, limit=4_000_000)
    errors = asyncio.create_task(proc.stderr.read())
    try:
        yield proc
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 9)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        await asyncio.wait_for(errors, 5)


class Codex:
    def __init__(self, proc):
        self.proc, self.rid, self.tid, self.actions = proc, 0, None, []

    def send(self, message):
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b'\n')

    def product_form(self, request, method, params):
        """只对本轮自制素材给出固定的选择。拒绝其他请求，包括授权。"""
        form = request['params']
        action = self.actions.pop(0) if self.actions else ''
        title = {'gallery': '颜色', '1080p': '自制风景', 'mp3': '自制风景', 'cancel': '自制风景'}.get(action)
        if not (request['method'] == 'mcpServer/elicitation/request' and method == 'mcpServer/tool/call'
                and params.get('tool') == 'choose_download' and form.get('serverName') == SERVER
                and form.get('threadId') == self.tid and form.get('mode') == 'form'
                and title and form['message'].startswith(f'作品《{title}》')):
            self.send(dict(id=request['id'], error=dict(code=-32601, message='unsupported')))
            raise RuntimeError('客户端出现不属于本轮测试的请求，已停止。')
        field = form['requestedSchema']['properties']['choice']
        multi = field['type'] == 'array'
        choices = field['items']['enum'] if multi else field['enum']
        assert '不下载' in choices[0]
        result = {'action': 'cancel'}
        if multi and action == 'gallery':
            result = dict(action='accept', content={'choice': [choices[1], choices[3]]})
        elif action != 'cancel':
            key = {'1080p': '1080P 视频 + 封面图片', 'mp3': 'MP3', 'gallery': '图片'}[action]
            content = {'choice': next(c for c in choices if key in c)}
            if action == 'gallery':
                content['numbers'] = '1,3'
            result = dict(action='accept', content=content)
        else:
            time.sleep(BLINK + .1)          # 人看见了才关的，不会一瞬间就回
        print('  表单', action, '多选' if multi else '单选')
        self.send(dict(id=request['id'], result=result))

    async def rpc(self, method, **params):
        self.rid += 1
        self.send(dict(method=method, id=self.rid, params=params))
        async with asyncio.timeout(65):
            while line := await self.proc.stdout.readline():
                msg = json.loads(line)
                if 'method' in msg:
                    if 'id' in msg:
                        self.product_form(msg, method, params)
                elif msg.get('id') == self.rid:
                    if 'error' in msg:
                        raise RuntimeError(f'客户端调用失败 {method} ({msg["error"].get("code")})')
                    return msg['result']
        raise RuntimeError('客户端连接提前结束。')

    async def discover(self, folder, **thread):
        await self.rpc('initialize', clientInfo={'name': 'link_downloader_qa', 'title': 'Local test', 'version': '1.0'},
                       capabilities={'experimentalApi': True})
        self.send({'method': 'initialized'})
        skills = await self.rpc('skills/list', cwds=[str(folder)], forceReload=True)
        assert any(s.get('name') == 'link-downloader' for ws in skills['data'] for s in ws['skills'])
        start = await self.rpc('thread/start', cwd=str(folder), ephemeral=True, **{'sandbox': 'read-only', **thread})
        self.tid = start['thread']['id']
        status = await self.rpc('mcpServerStatus/list', threadId=self.tid)
        return next((set(s.get('tools', {})) for s in status['data'] if s['name'] == SERVER), set())

    async def call(self, tool, **arguments):
        out = await self.rpc('mcpServer/tool/call', server=SERVER, threadId=self.tid, tool=tool, arguments=arguments)
        assert 'sample-secret' not in json.dumps(out)
        return out.get('structuredContent') or json.loads(out['content'][0]['text'])

    async def choose(self, doc, action):
        self.actions.append(action)
        job = await self.call('choose_download', inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
        assert not self.actions, (action, job.get('status'), job.get('code'))
        return job

    async def finish(self, job):
        async with asyncio.timeout(60):
            while job['status'] in BUSY:
                job = await self.call('get_status', job_id=job['job_id'], wait_seconds=2)
        assert job['status'] == 'completed', (job['status'], job.get('code'))
        return job, [Path(os.path.expandvars(f['path'])) for f in job['files']]


async def check_codex(exe, env, root, project, site, runtime):
    # 可能的模型连接预热只指到本机自制站点，不发送 turn/start 或真实模型消息。
    config = ('model_provider="test-local"\n[model_providers.test-local]\nname="Local only"\n'
              f'base_url="{site.origin}/v1"\nwire_api="responses"\nsupports_websockets=false\n')
    config_path = root/'codex/config.toml'
    config_path.write_text(config, 'utf-8')
    async with process(env, project, exe, 'app-server', '--stdio') as proc:
        print('Codex 在新目录发现技能，没信任前项目工具数', len(await Codex(proc).discover(project)))
    config_path.write_text(config + (project/'.codex/config.toml').read_text('utf-8'), 'utf-8')

    @contextlib.asynccontextmanager
    async def connect():
        async with process(env, project, exe, 'app-server', '--stdio') as proc:
            client = Codex(proc)
            assert await client.discover(project) == TOOLS
            yield client

    async with connect() as client:
        about = await client.call('get_status', job_id='connection')
        assert about['status'] == 'connected' and (await client.call('recent_downloads'))['jobs'] == []
        print('Codex 发现全部工具，助手版本', about['version'], '软件开着' if about['app_open'] else '软件没开',
              '用软件里的登录' if about['uses_saved_login'] else '不用登录')
        if not runtime:
            return
        doc = await client.call('inspect_media', text=site.origin + '/video')
        assert (await client.choose(doc, 'cancel'))['status'] == 'not_submitted' and not runtime.output.exists()
        _, (video, cover) = await client.finish(await client.choose(doc, '1080p'))
        assert streams(video)['streams'][0]['height'] == 1080 and cover.read_bytes() == site.media['/1.png']
        _, (audio,) = await client.finish(await client.choose(doc, 'mp3'))
        assert [t['codec_name'] for t in streams(audio)['streams']] == ['mp3']
        doc = await client.call('inspect_media', text=site.origin + '/pictures')
        _, images = await client.finish(await client.choose(doc, 'gallery'))
        assert [a.read_bytes() for a in images] == [site.media[f'/{i}.png'] for i in (1, 3)]
        print('Codex 取消、1080p 加封面、MP3、图集选图，成品核对通过')
    async with process(env, project, exe, 'app-server', '--stdio') as proc:
        client = Codex(proc)
        await client.discover(project, sandbox='danger-full-access', approvalPolicy='never')
        doc = await client.call('inspect_media', text=site.origin + '/video')
        where = dict(inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
        reply = await client.call('choose_download', **where)       # 不弹框，马上替用户回「拒绝」；弹了的话上面 product_form 会报错
        assert reply['status'] == 'awaiting_choice' and '没有给用户看到' in reply['message'], reply['status']
        (pick,) = next(picks for text, picks in reply['answers'].items() if text.startswith('720P 视频'))
        assert '1. 1080P 视频' in reply['reply'] and reply['answers'] == doc['answers']
        _, (video,) = await client.finish(await client.call('start_download', inspection_id=doc['inspection_id'], confirmed=True, **pick))
        assert streams(video)['streams'][0]['height'] == 720
        print('Codex 开着「完全访问」：选择表单弹不出来，改成把选项写在回答里，选好能下')
    for opened in (True, False):
        before = site.requests['/slow.mp4', False]
        with open_app(runtime) if opened else contextlib.nullcontext():
            async with connect() as client:
                doc = await client.call('inspect_media', text=site.origin + '/delay')
                option = next(o for o in doc['items'][0]['options'] if o['kind'] == 'video')
                job = await client.call('start_download', inspection_id=doc['inspection_id'], confirmed=True,
                                        item_id=doc['items'][0]['item_id'], option_id=option['option_id'])
                async with asyncio.timeout(10):
                    while job['status'] in ('queued', 'running') and not job['bytes_received']:
                        await asyncio.sleep(.2)
                        job = await client.call('get_status', job_id=job['job_id'])
                assert job['status'] == 'running' and job['run_by_app'] is opened, job['status']
            async with connect() as client:
                job = await client.call('get_status', job_id=job['job_id'])
                print('下载途中退出 Codex 再连上：', '软件开着' if opened else '软件没开', job['status'])
                interrupted = job['status'] == 'interrupted'
                assert not (opened and interrupted)
                if interrupted:
                    job = await client.call('retry_download', job_id=job['job_id'], attempt=job['attempt'], confirmed=True)
                job, (video,) = await client.finish(job)
                assert streams(video)['streams'][0]['height'] == 1080 and job['attempt'] == 1 + int(interrupted)
                assert site.requests['/slow.mp4', False] - before == job['attempt']


async def check_claude(exe, env, project, site):
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient     # 只有这里用，不在软件的依赖里

    env = dict(env, ANTHROPIC_BASE_URL=site.origin)
    listed = subprocess.run([exe, 'mcp', 'list'], env=env, cwd=project, capture_output=True,
                            timeout=20, creationflags=NO_WINDOW, check=True).stdout
    assert SERVER.encode() in listed
    print('Claude Code 发现了项目里的助手', '（等用户批准）' if b'Pending approval' in listed else '')
    options = ClaudeAgentOptions(cwd=str(project), cli_path=exe, tools=['Skill'], mcp_servers=project/'.mcp.json',
                                 strict_mcp_config=True, setting_sources=['project'],
                                 extra_args={'no-session-persistence': None, 'permission-prompts': 'none'})
    with patch.dict(os.environ, env, clear=True):
        async with asyncio.timeout(50), ClaudeSDKClient(options) as client:
            info = await client.get_server_info()
            assert any(s.get('name') == 'link-downloader' for s in info.get('commands', []))
            for _ in range(40):
                servers = (await client.get_mcp_status())['mcpServers']
                server = next((s for s in servers if s['name'] == SERVER), {})
                if server.get('status') in ('connected', 'failed'):
                    break
                await asyncio.sleep(.25)
            assert server.get('status') == 'connected', server.get('status')
            tools = {t['name']: t.get('annotations', {}) for t in server.get('tools', [])}
            assert set(tools) == TOOLS
            assert {k for k, v in tools.items() if v.get('readOnly')} == {'inspect_media', 'get_status', 'recent_downloads'}
            assert {k for k, v in tools.items() if v.get('destructive')} == {'cancel_download'}
            print('Claude Code', info.get('claude_code_version'), '发现技能和全部工具，读写标注核对通过')


async def run(args):
    with tempfile.TemporaryDirectory(prefix='ld client ', dir=ROOT.parent) as folder:
        root = Path(folder)
        project, env = root / '对话', isolated_env(root)
        with sample_site(root/'samples') as site:
            runtime = None if args.exe else sandbox_runtime(root/'test', site.server_port)
            configure(project, (str(args.exe.resolve(strict=True)),) if args.exe else runtime.command)
            if args.codex:
                await check_codex(args.codex, env, root, project, site, runtime)
            if args.claude:
                await check_claude(args.claude, env, project, site)
            assert not site.has_credentials


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--codex', help='本机 codex.exe')
    parser.add_argument('--claude', help='本机 Claude Code 的 claude.exe，另需安装 claude-agent-sdk')
    parser.add_argument('--exe', type=Path, help='打包好的 LinkDownloaderMCP.exe')
    args = parser.parse_args()
    if not (args.codex or args.claude) or not __debug__:
        parser.error('请指定要测试的客户端，且不要禁用断言。')
    asyncio.run(run(args))


if __name__ == '__main__':
    main()
