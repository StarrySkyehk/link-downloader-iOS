"""同站播放、跨跳剥离与任务隐私。全部使用合成数据。"""
import json
from pathlib import Path
from unittest import TestCase, mock

from link_agent.catalog import public
from link_agent.entry import parse_timeout
from link_agent.inspect import Inspector
from link_agent.local_login import parse_rows
from link_agent.network import Network
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import Reader
from link_agent.sites import checked_formats, to_item
from link_agent.tiktok_media import NAME, Playback
from .test_site_session import Transport

PAGE = 'https://www.tiktok.com/@example/video/123456'
FILE = 'https://v16-webapp-prime.us.tiktok.com/video/tos/test.mp4?foo=1'
VISITOR = 'synthetic_temporary_visit'
LOGIN = 'test_account_for_page_only'
HEADER = f'Set-Cookie: {NAME}={VISITOR}; Domain=.tiktok.com; Path=/; Secure; HttpOnly'
SAMPLE = (f'.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\t{LOGIN}\n'
          f'.tiktok.com\tTRUE\t/\tTRUE\t0\t{NAME}\tignored_stale_data\n').encode()


class TikTokMedia(TestCase):
    def setUp(self):
        self.rt = Runtime(Path.cwd(), Path.cwd(), ())
        self.inspector = Inspector(self.rt)
        self.wire = Transport()
        self.inspector.net.connection = self.wire.connection

    def page(self, *headers, url=PAGE):
        self.wire.queue(headers=headers)
        with Reader(self.inspector, 'TikTok') as reader:
            cookies = parse_rows(SAMPLE, 'TikTok')
            self.assertEqual([c.name for c in cookies], ['sessionid'])
            reader.session.authorize(self.inspector.net, cookies)
            reader.urlopen(url)
            return reader.session.playback

    def test_local_sign_in_never_becomes_playback_and_no_ambient_cookie(self):
        for header in (None, HEADER.replace(VISITOR, LOGIN), HEADER.replace('Path=/', 'Path=/unrelated'),
                       HEADER.replace('.tiktok.com', '.com'), HEADER.replace(NAME, 'sessionid'),
                       HEADER + '; Max-Age=0', HEADER.replace('Domain=.tiktok.com; ', '')):
            with self.subTest(header=header):
                p = self.page(*([header] if header else []))
                self.assertIsNone(p.issue(FILE, PAGE))
        self.assertIsNone(self.page(HEADER, url='https://www.tiktok.com/').issue(FILE, PAGE))
        self.wire.queue()
        with self.inspector.net.open(FILE, referer=PAGE):
            pass
        self.assertNotIn('Cookie', self.wire.sent[-1])

    def test_scope_is_a_single_first_party_video_and_one_exact_target(self):
        p = self.page(HEADER, url=PAGE + '?share=not-forwarded')
        self.assertEqual(self.wire.sent[0]['Cookie'], 'sessionid=' + LOGIN)
        self.assertIsNone(p.issue(FILE, PAGE + '1'))
        for bad in (FILE.replace('https:', 'http:'), FILE.replace('/video/', '/login/'),
                    FILE.replace('.tiktok.com', '.example.org'), FILE.replace('.tiktok.com', '.tiktok.com.example.org'),
                    FILE.replace('/video/', '/video/%2e%2e/'), FILE.replace('v16-', 'user-')):
            self.assertIsNone(p.issue(bad, PAGE))
        ticket = p.issue(FILE, PAGE)
        valid = self.inspector.net.valid
        for target, page, method in ((FILE+'2', PAGE, 'GET'), (FILE, PAGE+'2', 'GET'), (FILE, PAGE, 'POST')):
            with self.assertRaisesRegex(Problem, '重新解析'):
                ticket.headers(valid(target), valid(page), method)
        with mock.patch('link_agent.tiktok_media.time.time', return_value=ticket.record['until']):
            with self.assertRaisesRegex(Problem, '过期'):
                ticket.headers(valid(FILE), valid(PAGE), 'GET')

    def test_signed_plan_exposes_nothing_and_worker_strips_on_redirect(self):
        ticket = self.page(HEADER).issue(FILE, PAGE)
        self.wire.queue(data=b'A' * 4000)
        with mock.patch('link_agent.inspect.probe_bytes', return_value=dict(vcodec='h264', acodec='aac')):
            stream, = self.inspector.read(FILE, PAGE, playback=ticket)
        offer = dict(options=[dict(kind='video', _streams=[stream])])
        self.assertEqual(public(offer), dict(options=[dict(kind='video')]))
        self.assertNotIn(VISITOR, json.dumps(offer))
        self.assertNotIn(LOGIN, json.dumps(offer))
        self.assertEqual(self.wire.sent[1]['Cookie'], NAME + '=' + VISITOR)
        worker = Network(self.rt)
        worker.connection = self.wire.connection
        self.wire.queue(302, ['Location: ' + FILE + '2'])
        self.wire.queue(302, ['Location: https://external.example.org/path'])
        self.wire.queue()
        with worker.open(FILE, referer=PAGE, playback=Playback.restore(worker, stream['_playback'])):
            pass
        self.assertEqual(self.wire.sent[2]['Cookie'], NAME + '=' + VISITOR)
        for h in self.wire.sent[3:]:
            self.assertNotIn('Cookie', h)
        with self.assertRaises(Problem):
            worker.valid(FILE + VISITOR)

    def test_ticket_goes_only_to_the_work_it_was_issued_for(self):
        ticket = self.page(HEADER)
        other = 'https://www.tiktok.com/@other/video/999'
        for number, ref in (('123456', PAGE), ('999', other), ('6', other)):
            self.inspector.read = mock.Mock(return_value=[dict(url=FILE, vcodec='h264', acodec='aac', width=720, height=1280)])
            to_item(self.inspector, dict(id=number, title='x', formats=[dict(width=720, height=1280, url=FILE)]), 'TikTok', other + '?x=1', ticket)
            call = self.inspector.read.call_args
            self.assertEqual((call.args[:2], 'playback' in call.kwargs), ((FILE, ref), ref == PAGE))

    def test_verify_once_per_identical_rendition_and_retry_only_an_alternative(self):
        self.assertEqual(parse_timeout(PAGE), 75)
        p = self.page(HEADER)
        self.inspector.read = mock.Mock(side_effect=[
            Problem('media', '不可读'), [dict(vcodec='h264', acodec='aac', width=720, height=1280)]])
        info = dict(formats=[dict(width=720, height=1280, url=FILE + str(i)) for i in range(5)])
        out = checked_formats(self.inspector, info, PAGE, p)
        self.assertEqual(len(out), 1)
        self.assertEqual(self.inspector.read.call_count, 2)
