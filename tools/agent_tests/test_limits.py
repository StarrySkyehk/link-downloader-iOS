"""核对读取上限、压缩文档、截断响应和重试。仅使用本机样本。"""
import gzip
import io
import json
import threading
import time
import zlib
from unittest import TestCase

from link_agent import entry
from link_agent.network import Network
from link_agent.runtime import Problem, Runtime
from link_agent.segments import segment, together

from .fixture import ROOT, VIDEO, streams
from .test_mcp import Harness


class Limits(TestCase):
    def test_parser_pipe_is_bounded_before_writing(self):
        subject = {'items': ['大' * 80]}
        self.assertEqual(json.loads(entry.encode_result(subject, 512)), subject)
        with self.assertRaises(Problem) as caught:
            entry.encode_result(subject, 110)
        self.assertEqual(caught.exception.code, 'too_large')

    def test_inspection_budget_spans_requests(self):
        net = Network(Runtime(ROOT, ROOT, ()), read_budget=5)
        self.assertEqual(net.read(io.BytesIO(b'abcde'), 3, prefix=True), b'abc')
        with self.assertRaises(Problem) as caught:
            net.read(io.BytesIO(b'123'), 3)
        self.assertEqual(caught.exception.code, 'too_large')

    def test_segment_expansion_is_bounded(self):
        net = Network(Runtime(ROOT, ROOT, ()))
        net.plan_remaining = 200
        base = 'https://example.org/' + 'a' * 80 + '/'
        first = segment(net, base, 'chunk-1.ts', 'https://example.org/')
        self.assertTrue(first['url'].startswith(base))
        with self.assertRaises(Problem) as caught:
            segment(net, base, 'chunk-2.ts', 'https://example.org/')
        self.assertEqual(caught.exception.code, 'too_large')

    def test_reads_three_at_a_time(self):
        """清单里的各档一起核对，最多三个：离得远的网站，一个一个问要等二十多秒，太慢的还会超时。次序不变；被网站拒绝就不再往下问"""
        lock, busy, peak, asked = threading.Lock(), [0], [0], []

        def work(item):
            name, error = item
            with lock:
                asked.append(name)
                busy[0] += 1
                peak[0] = max(peak[0], busy[0])
            time.sleep(.02 if error else .1 - name * .008)      # 后面的先回来
            with lock:
                busy[0] -= 1
            if error:
                raise error if isinstance(error, Exception) else Problem(error, '不行')
            return name

        self.assertEqual(together(work, [(i, None) for i in range(9)]), [(i, None) for i in range(9)])
        self.assertEqual(peak[0], 3)
        done = together(work, [(0, None), (1, 'http'), (2, None), (3, 'network'), (4, None)], ('http', 'network'))
        self.assertEqual([(value, exc and exc.code) for value, exc in done],
                         [(0, None), (None, 'http'), (2, None), (None, 'network'), (4, None)])
        for error, kind in (('access', Problem), (ValueError('清单坏了'), ValueError)):
            with self.subTest(error=error):
                asked.clear()
                with self.assertRaises(kind):
                    together(work, [(0, None), (1, error), *((i, None) for i in range(2, 9))], ('http',))
                self.assertLessEqual(len(asked), 4)             # 出错时已经在问的让它问完，没开始的不问了
        with self.assertRaises(Problem) as caught:              # 前后都出错，报前面那个
            together(work, [(0, None), (1, 'protected'), (2, 'access')])
        self.assertEqual(caught.exception.code, 'protected')


class Responses(Harness):
    def compressed(self, name, data, encoding='gzip'):
        self.site.media[name] = data
        self.site.encodings[name] = encoding
        self.addCleanup(self.site.media.pop, name)
        self.addCleanup(self.site.encodings.pop, name)

    async def test_compressed_metadata(self):
        # 模拟站点无视 identity 并对压缩后的表示执行区间请求。
        self.compressed('/compressed', gzip.compress(VIDEO.encode()))
        self.compressed('/deflate', zlib.compress(VIDEO.encode()), 'deflate')
        self.compressed('/compressed.m3u8', gzip.compress(self.site.media['/stream.m3u8']))
        # 有的存储服务在这里写的不是压缩方式，内容并没有压缩
        self.compressed('/labelled.mp4', self.site.media['/low.mp4'], 'aws-chunked')
        self.compressed('/labelled', gzip.compress(VIDEO.encode()), 'aws-chunked, x-gzip')
        async with self.client() as client:
            for route in ('/compressed', '/deflate', '/compressed.m3u8', '/labelled.mp4', '/labelled'):
                with self.subTest(route=route):
                    doc = await self.inspect(client, route)
                    self.assertTrue(self.choice(doc, height=720))
            self.assertFalse((self.root/'files').exists())

    async def test_reject_bad_encoding_and_ranges(self):
        self.compressed('/corrupt', gzip.compress(VIDEO.encode())[:-4])
        self.compressed('/huge', gzip.compress(b'x' * (3 * 1024 * 1024 + 10)))
        self.compressed('/data.mp4', gzip.compress(self.site.media['/silent.mp4']))
        self.compressed('/twice', gzip.compress(gzip.compress(VIDEO.encode())), 'gzip, gzip')
        self.site.wrong_range.add('/low.mp4')
        self.addCleanup(self.site.wrong_range.discard, '/low.mp4')
        async with self.client() as client:
            for route, code in [('/corrupt', 'encoding'), ('/huge', 'too_large'),
                                ('/data.mp4', 'encoding'), ('/twice', 'encoding'), ('/low.mp4', 'range')]:
                with self.subTest(route=route):
                    result = await self.call(client, 'inspect_media', text=self.site.origin + route)
                    self.assertEqual(result.get('code'), code, result)
        self.assertFalse((self.root/'files').exists())

    async def test_access_change_is_specific_and_not_retried(self):
        async with self.client() as client:
            self.addCleanup(self.site.reject_full.clear)
            for code, meaning in ((401, '身份验证'), (403, '拒绝'), (407, '代理'), (429, '频率'), (451, '限制')):
                with self.subTest(code=code):
                    # 解析能读到视频与封面，保存封面时却被站点拒绝，不能交付无封面的视频。
                    offer = await self.inspect(client)
                    self.site.reject_full['/1.png'] = code
                    args = self.choice(offer, height=720, cover=True)
                    first = await self.call(client, 'start_download', **args)
                    job = await self.wait_job(client, first)
                    self.assertEqual((job['status'], job['code']), ('failed', 'access'))
                    self.assertIn(f'HTTP {code}', job['message'])
                    self.assertIn(meaning, job['message'])
                    self.assertFalse(job['can_retry'])
                    again = await self.call(client, 'start_download', **args)
                    self.assertTrue(again['duplicate'])
                    self.assertEqual(again['job_id'], first['job_id'])
                    self.assertEqual(list((self.root/'files').glob('**/*')), [])
            self.assertEqual(self.site.requests['/1.png', False], 5)

    async def test_incomplete_response_retries_once(self):
        async with self.client() as client:
            offer = await self.inspect(client, '/low.mp4')
            self.site.short.add('/low.mp4')
            self.addCleanup(self.site.short.discard, '/low.mp4')
            job = await self.call(client, 'start_download', **self.choice(offer))
            outcome = await self.wait_job(client, job)
            self.assertEqual(outcome['status'], 'failed')
            self.assertIn(outcome['code'], ('network', 'incomplete'))
            self.assertTrue(outcome['can_retry'])
            self.assertEqual(list((self.root/'files').glob('**/*')), [])
            self.site.short.discard('/low.mp4')
            retry = dict(job_id=job['job_id'], attempt=1, confirmed=True)
            done = await self.call(client, 'retry_download', **retry)
            path, = await self.finished(client, done)
            self.assertEqual(streams(path)['streams'][0]['height'], 720)
            again = await self.call(client, 'retry_download', **retry)
            self.assertEqual(again['attempt'], 2)
            self.assertEqual(again['status'], 'completed')
            self.assertEqual(self.site.requests['/low.mp4', False], 2)
            self.assertEqual(len(list((self.root/'files').glob('**/*.mp4'))), 1)
