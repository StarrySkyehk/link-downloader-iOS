"""离线、合成响应。检查标准请求行为和每一次跳转的信任边界。"""
import http.client
import io
import json
import socket
import threading
from pathlib import Path
from unittest import TestCase, mock

from yt_dlp.networking import Request, Response
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import ExtractorError

from app import bilibili
from link_agent import sites
from link_agent.inspect import Inspector
from link_agent.network import NO_MEDIA
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import Reader
from link_agent.sites import bili_quality, to_item

WATCH = 'https://www.youtube.com/watch?v=AAAAAAAAAAA'
X_POST = 'https://x.com/i/api/graphql/sample-id/TweetResultByRestId'


class Transport:
    def __init__(self):
        self.responses = []
        self.sent = []

    def queue(self, code=200, headers=(), data=b'{}'):
        lines = [f'HTTP/1.1 {code} Response', f'Content-Length: {len(data)}', *headers, '', '']
        self.responses.append('\r\n'.join(lines).encode() + data)

    def connection(self, u):
        return self

    def request(self, method, target, body, headers):
        self.sent.append(headers)

    def getresponse(self):
        reply = http.client.HTTPResponse(self)
        reply.begin()
        return reply

    def makefile(self, mode):
        return io.BytesIO(self.responses.pop(0))

    def close(self):
        pass


class Parts(TestCase):
    """B站一个网址里有好几 P，只列得出一 P：要说一声，不然用户以为全下完了"""

    def warnings(self, count, url, found=True, **login):
        pages = [dict(cid=1000 + i, page=i, part=f'第 {i} 讲', duration=9) for i in range(1, count + 1)]
        state = dict(videoData=dict(bvid='BV1xx411c7mD', aid=1, cid=1001, title='全套课程', pages=pages, owner=dict(name='x', mid=1), stat={}, duration=9))
        play = dict(code=0, data=dict(timelength=9000, accept_quality=[80], support_formats=[], dash=dict(
            video=[dict(id=80, base_url='https://a.bilivideo.com/v.m4s', codecs='avc1.640032', width=1920, height=1080, bandwidth=9, frame_rate='30')])))
        if not found:
            play = dict(code=-400, message='请求错误')

        def answer(_reader, req):
            asked = req if isinstance(req, str) else req.url
            key = dict(wbi_img=dict(img_url=f'https://i0.hdslb.com/{"a1" * 16}.png', sub_url=f'https://i0.hdslb.com/{"b2" * 16}.png'))
            body = json.dumps(dict(code=0, data=pages) if 'pagelist' in asked else play if 'playurl' in asked else dict(code=0, data=key))
            if '/video/' in asked:
                body = f'<title>x</title><script>window.__INITIAL_STATE__={json.dumps(state)};(function(){{}})</script>' + f'<script>window.__playinfo__={json.dumps(play)}</script>' * found
            return Response(io.BytesIO(body.encode()), asked, {'content-type': 'text/html'}, 200, 'OK')
        inspector = Inspector(Runtime(Path.cwd(), Path.cwd(), ()))
        with mock.patch.object(Reader, 'urlopen', answer), mock.patch.object(sites, 'to_item', (lambda _i, info, *_: info) if found else to_item):
            item, = sites.extract(inspector, url, **login)
        return item['id'], inspector.warnings

    def test_a_part_that_is_not_there(self):
        """原来在半路出错，只会说「解析未完成」。手机分享出来的都带着 p=1，那不是用户写的"""
        for part, said in ((9, '第 9 P'), (1, NO_MEDIA)):
            with self.subTest(part), self.assertRaises(Problem) as error:
                self.warnings(1, f'https://www.bilibili.com/video/BV1xx411c7mD/?p={part}', found=False)
            self.assertIn(said, str(error.exception))

    def test_other_parts_are_mentioned(self):
        page = 'https://www.bilibili.com/video/BV1xx411c7mD'
        self.assertEqual(self.warnings(1, page), ('BV1xx411c7mD', []))
        self.assertEqual(self.warnings(1, page + '?p=1'), ('BV1xx411c7mD_p1', []))      # 手机分享出来的都带着 p=1，不等于有好几 P
        for url, part in ((page, 1), (page + '/?p=1', 1), (page + '/?p=2', 2)):
            for login in ({}, dict(allow_login=True)):
                with self.subTest(url=url, login=login):
                    got, (note,) = self.warnings(3, url, **login)
                    self.assertEqual(got, f'BV1xx411c7mD_p{part}')
                    self.assertIn(f'这里只列了第 {part} P', note)


class Session(TestCase):
    def setUp(self):
        self.insp = Inspector(Runtime(Path.cwd(), Path.cwd(), ()))
        self.wire = Transport()
        self.insp.net.connection = self.wire.connection

    def test_no_cookie_from_input_and_per_reader_lifetime(self):
        self.wire.queue(302, ['Location: /watch?v=BBBBBBBBBBB',
                              'Set-Cookie: visit=from_site; Path=/; Secure; HttpOnly',
                              'Set-Cookie: bad=domain; Domain=.com; Path=/',
                              'Set-Cookie: bad=sibling; Domain=music.youtube.com; Path=/'])
        self.wire.queue()
        self.wire.queue()
        self.wire.queue()
        with Reader(self.insp, 'YouTube') as reader:
            response = reader.urlopen(Request(WATCH, headers={
                'Cookie': 'bad=from_input', 'Authorization': 'ignored', 'Proxy-Authorization': 'ignored'}))
            self.assertNotIn('Set-Cookie', response.headers)
            self.assertEqual(self.wire.sent[1].get('Cookie'), 'visit=from_site')
            self.assertNotIn('Authorization', self.wire.sent[0])
            self.assertNotIn('Proxy-Authorization', self.wire.sent[0])
            reader.urlopen('https://music.youtube.com/watch?v=BBBBBBBBBBB')
        with Reader(self.insp, 'YouTube') as second:
            second.urlopen(WATCH)
        for i in (0, 2, 3):
            self.assertNotIn('Cookie', self.wire.sent[i])

    def test_scoped_api_headers_discarded_on_redirect(self):
        self.wire.queue(302, ['Location: https://media.example.org/file',
                              'Set-Cookie: x=only_x; Domain=.x.com; Path=/'])
        self.wire.queue()
        self.wire.queue()
        self.wire.queue()
        headers = {'Authorization': 'sample', 'x-guest-token': 'synthetic'}
        with Reader(self.insp, 'X') as reader:
            reader.urlopen(Request(X_POST, headers=headers))
            reader.urlopen(Request('https://x.com/other', headers=headers))
        with self.insp.net.open(X_POST, headers={**headers, 'Cookie': 'a=b'}):
            pass
        self.assertEqual(self.wire.sent[0]['Authorization'], 'sample')
        self.assertEqual(self.wire.sent[0]['X-Guest-Token'], 'synthetic')
        for h in self.wire.sent[1:]:
            self.assertNotIn('Authorization', h)
            self.assertNotIn('X-Guest-Token', h)
        self.assertNotIn('Cookie', self.wire.sent[1])
        self.assertNotIn('Cookie', self.wire.sent[3])

    def test_https_has_default_authority_and_checked_socket(self):
        net = Inspector(self.insp.runtime).net
        address = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('1.1.1.1', 443))
        with mock.patch('socket.getaddrinfo', return_value=[address]) as dns, \
                mock.patch('socket.socket') as sock, mock.patch('ssl.create_default_context') as context:
            conn = net.connection(net.valid(WATCH))
            conn.request('GET', '/')
            sock.return_value.connect.assert_called_once_with(address[-1])
            secure = context.return_value.wrap_socket
            secure.assert_called_once_with(sock.return_value, server_hostname='www.youtube.com')
            self.assertIn(b'\r\nHost: www.youtube.com\r\n', secure.return_value.sendall.call_args.args[0])
            self.assertEqual(dns.call_count, 1)
            conn.close()

    def test_official_media_receives_no_account_or_query_on_each_hop(self):
        self.wire.queue(302, ['Location: https://external.example.org/asset'])
        self.wire.queue()
        page = 'https://www.tiktok.com/@test/video/123456'
        with self.insp.net.open('https://video.tiktokcdn.com/test.mp4', referer=page + '?private=abc',
                                headers={'Cookie': 'test=never'}):
            pass
        self.assertEqual(self.wire.sent[0]['Referer'], page)
        self.assertEqual(self.wire.sent[1]['Referer'], 'https://www.tiktok.com/')
        self.assertFalse(any('Cookie' in h for h in self.wire.sent))

    def test_site_limits_are_distinct_and_never_echo_the_response(self):
        with Reader(self.insp, '哔哩哔哩') as reader, mock.patch.object(reader, 'add_info_extractor'):
            for raw, code, hint in [('not available in your region', 'unavailable', '地区'),
                                    ('This video may be deleted or geo-restricted. You might want to try a VPN', 'unavailable', '删除'),
                                    ('HTTP Error 410', 'unavailable', '不可用'),
                                    ('members-only content', 'access', '会员'),
                                    ('please sign in', 'access', '登录'),
                                    ('captcha', 'access', '人工验证'),
                                    ('DRM protected', 'protected', '保护'),
                                    ('unknown', 'site', '无法判断')]:
                cls = mock.Mock()
                cls.return_value.extract.side_effect = ExtractorError(raw + ' sample-secret', expected=True)
                with self.assertRaises(Problem) as caught:
                    reader.read('https://www.bilibili.com/video/BV1234567890', cls)
                self.assertEqual(caught.exception.code, code)
                self.assertIn(hint, str(caught.exception))
                self.assertNotIn('sample-secret', str(caught.exception))

    @mock.patch.object(bilibili, '_settled', {})
    @mock.patch.object(bilibili, '_own_name', threading.Event())
    def test_rejection_status_is_not_a_generic_parser_error(self):
        """B站 说太频繁：报自己的名字再问一次，还不给就停，照实说"""
        for _ in range(2):
            self.wire.queue(412, data=b'ignore this secret response')
        with Reader(self.insp, '哔哩哔哩') as reader, self.assertRaises(Problem) as caught:
            reader.urlopen('https://www.bilibili.com/video/BV1234567890')
        self.assertEqual(caught.exception.code, 'access')
        self.assertIn('412', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))
        self.assertEqual([sent['User-Agent'] == bilibili.OWN_NAME for sent in self.wire.sent], [False, True])

    @mock.patch.object(bilibili, '_settled', {})
    @mock.patch.object(bilibili, '_own_name', threading.Event())
    def test_bilibili_from_abroad(self):
        """开着代理、线路在国外时，B站 不给自称浏览器的看：报自己的名字就给，以后一开始就报。别的网站不受影响"""
        self.wire.queue(412)
        for _ in range(3):
            self.wire.queue()
        with Reader(self.insp, '哔哩哔哩') as reader:
            for url in ('https://www.bilibili.com/video/BV1234567890', 'https://api.bilibili.com/x/web-interface/view'):
                self.assertEqual(reader.urlopen(url).status, 200)
        with Reader(self.insp, '小红书') as reader:
            reader.urlopen('https://www.xiaohongshu.com/explore/1')
        self.assertEqual([sent['User-Agent'] == bilibili.OWN_NAME for sent in self.wire.sent], [False, True, True, False])

    def test_long_not_found_page(self):
        """找不到的那一页再长，也是「找不到」，不是「页面过大」"""
        self.wire.queue(404, data=b'x' * (256 * 1024 + 1))
        with Reader(self.insp, '哔哩哔哩') as reader, self.assertRaises(HTTPError):
            reader.urlopen('https://www.bilibili.com/video/BV1234567890')

    def test_optional_media_denial_is_not_retried_or_confused_with_a_page(self):
        self.wire.queue(403)
        self.wire.queue(403)
        self.wire.queue(429)
        stream = Request('https://aweme.snssdk.com/aweme/v1/play/?ratio=1', headers={'Range': 'bytes=0-31'})
        with Reader(self.insp, '抖音') as reader:
            for _ in range(2):
                with self.assertRaises(HTTPError):
                    reader.urlopen(stream)
            self.assertEqual(len(self.wire.sent), 1)
            with self.assertRaises(Problem):
                reader.urlopen('https://www.douyin.com/video/123')
            with self.assertRaisesRegex(Problem, '429'):
                reader.urlopen(Request(stream.url + '2', headers=stream.headers))

    def test_bili_tiers_with_same_dimensions_and_no_invented_upgrade(self):
        formats = [dict(width=1920, height=1080, quality=tier, fps=60 if tier == 116 else 30,
                        url=f'https://test.bilivideo.com/{tier}', format='untrusted')
                   for tier in (80, 112, 116, 120)]
        def probe(url, ref):
            if url.endswith('120'):
                raise Problem('media', '不可用')
            return [dict(width=1920, height=1080, vcodec='h264', acodec='aac', ext='mp4',
                         fps=59.94 if url.endswith('116') else 30,
                         filesize=1234, protocol='https', url=url, referer=ref)]
        self.insp.read = probe
        item = to_item(self.insp, {'formats': formats}, '哔哩哔哩', 'https://www.bilibili.com/video/BV1234567890')
        labels = [o['quality_name'] for o in item['options'] if o['kind'] == 'video']
        self.assertEqual(labels, ['1080P 60帧', '1080P 高码率', '1080P'])
        stream = dict(width=1280, height=720, vcodec='h264')
        bili_quality(formats[1], stream)
        self.assertNotIn('quality', stream)
        bili_quality(dict(formats[3], width=1280, height=720), stream)
        self.assertNotIn('quality', stream)
        self.assertNotIn('format', stream)
        slow = dict(width=1920, height=1080, vcodec='h264', fps=30)
        bili_quality(formats[2], slow)
        self.assertNotIn('quality', slow)

    def test_actual_frame_rate_is_checked_without_trusting_the_title(self):
        from link_agent.media import frame_rate
        self.assertEqual(frame_rate({'avg_frame_rate': '60000/1001'}), 59.94)
        self.assertEqual(frame_rate({'avg_frame_rate': '0/0', 'r_frame_rate': '60/1'}), 60)
        self.assertEqual(frame_rate({'avg_frame_rate': 'N/A', 'r_frame_rate': '90000/1'}), 0)
