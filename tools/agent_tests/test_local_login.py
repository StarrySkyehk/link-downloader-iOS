"""所有凭据均为临时合成样本，测试不使用开发者的浏览器、桌面文件或日常的软件数据目录。"""
import os
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

from yt_dlp.networking import Request

from app import secure_store
from link_agent.inspect import Inspector
from link_agent.local_login import parse_rows, site_login
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import Reader
from link_agent.site_session import direct_site, login_route

from .fixture import app_login
from .test_site_session import Transport, WATCH, X_POST

TOKEN = 'artificial_login_sample'
YOUTUBE = f'#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\t{TOKEN}\r\n'.encode()
BILI = YOUTUBE.replace(b'youtube', b'bilibili').replace(b'SAPISID', b'SESSDATA')
X = YOUTUBE.replace(b'youtube', b'x').replace(b'SAPISID', b'auth_token')


class LocalLogin(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desktop = self.root / 'roaming' / 'VideoDownloader'
        self.rt = Runtime(self.root / 'state', self.root / 'out', (), desktop=self.desktop)

    def test_reject_accidental_secrets_before_network_or_model_reply(self):
        inspector = Inspector(self.rt)
        with mock.patch.object(inspector, 'link') as link:
            for prefix in [YOUTUBE.decode(), 'Cookie: example=' + TOKEN, 'Authorization: Bearer ' + TOKEN,
                           '只需要 MP3\nsessionid=' + TOKEN]:
                with self.assertRaises(Problem) as error:
                    inspector.inspect(prefix + '\n' + WATCH)
                self.assertEqual(error.exception.code, 'privacy')
                self.assertNotIn(TOKEN, str(error.exception))
            link.assert_not_called()

    def test_read_only_and_per_request_refresh(self):
        app_login(self.desktop, 'youtube.com', YOUTUBE, share=False)
        app_file = self.desktop / 'cookies' / 'site_youtube.com.bin'
        (self.desktop / 'bilibili.bin').write_bytes(secure_store.protect(BILI))
        (self.desktop / 'bilibili_meta.bin').write_bytes(b'never read')
        (self.desktop / 'cookies' / 'sample.txt').write_bytes(b'untouched')
        # 没打开开关时，连登录文件都不去读
        with mock.patch('link_agent.local_login.read_regular') as read:
            self.assertEqual(site_login(self.rt, 'YouTube'), [])
            self.assertEqual(site_login(Runtime(self.rt.home, self.rt.output, ()), 'YouTube'), [])
            read.assert_not_called()
        app_login(self.desktop)
        with mock.patch.dict(os.environ, APPDATA=str(self.desktop.parent)):
            self.rt.prepare()
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.desktop.rglob('*') if p.is_file()}
        self.assertEqual([c.value for c in site_login(self.rt, 'YouTube')], [TOKEN])
        self.assertTrue(site_login(self.rt, 'YouTube')[0].has_nonstandard_attr('HttpOnly'))
        self.assertEqual([c.name for c in site_login(self.rt, '哔哩哔哩')], ['SESSDATA'])
        self.assertEqual(site_login(self.rt, 'X'), [])
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                 for p in self.desktop.rglob('*') if p.is_file()})
        # 在软件里重新登录、退出登录、关掉开关，下一次解析马上按新的来
        app_file.write_bytes(secure_store.protect(YOUTUBE.replace(TOKEN.encode(), b'changed')))
        self.assertEqual(site_login(self.rt, 'YouTube')[0].value, 'changed')
        app_login(self.desktop, share=False)
        self.assertEqual(site_login(self.rt, 'YouTube'), [])
        app_login(self.desktop)
        app_file.unlink()
        self.assertEqual(site_login(self.rt, 'YouTube'), [])
        for blob in (secure_store.MAGIC_PLAIN + YOUTUBE, secure_store.MAGIC + b'not encrypted', b''):
            app_file.write_bytes(blob)
            with self.assertRaises(Problem) as cm:
                site_login(self.rt, 'YouTube')
            self.assertNotIn(TOKEN, str(cm.exception))

    def test_reject_expired_invalid_and_foreign_records(self):
        for bad in [b'', X, YOUTUBE.replace(b'youtube', b'google'),
                    YOUTUBE.replace(b'.youtube.com', b'.youtube.com.evil.invalid'),
                    YOUTUBE.replace(b'0\t', b'invalid\t'), YOUTUBE.replace(b'0\t', b'123\t'),
                    YOUTUBE.replace(b'SAPISID', b'visitor'), YOUTUBE.replace(b'TRUE', b'FALSE'),
                    YOUTUBE.replace(b'login', b'login;inject'), YOUTUBE.replace(b'/', b'x'),
                    YOUTUBE.replace(b'0\t', f'{int(time.time())-1}\t'.encode())]:
            with self.assertRaises(Problem):
                parse_rows(bad, 'YouTube')
            values = [c.value for c in parse_rows(bad.replace(b'artificial', b'other') + YOUTUBE, 'YouTube')]
            self.assertIn(TOKEN, values)                    # 只是那一条不用，不连累别的
            self.assertNotIn(';', ''.join(values))
        self.assertEqual(len(parse_rows(b'\xef\xbb\xbf' + YOUTUBE + X, 'YouTube')), 1)
        # 同一个名字有两条（分区的和普通的，存文件时分不出来）：和软件自己用的时候一样，以后面的为准
        self.assertEqual([c.value for c in parse_rows(YOUTUBE + YOUTUBE.replace(TOKEN.encode(), b'later'), 'YouTube')], ['later'])
        with self.assertRaises(Problem):
            parse_rows(YOUTUBE + b'damaged line\n', 'YouTube')
        nameless = b'.youtube.com\tTRUE\t/\tTRUE\t0\t\tunused\n'
        self.assertEqual(len(parse_rows(nameless + YOUTUBE, 'YouTube')), 1)
        with self.assertRaises(Problem):
            parse_rows(nameless, 'YouTube')

    def test_first_party_shortlink_never_shares_login_with_landing_domain(self):
        raw = YOUTUBE.replace(b'youtube', b'douyin').replace(b'SAPISID', b'sessionid')
        insp = Inspector(self.rt)
        wire = Transport()
        insp.net.connection = wire.connection
        wire.queue(302, ['Location: https://www.iesdouyin.com/share/video/123/'])
        wire.queue()
        wire.queue()
        with Reader(insp, '抖音') as reader:
            reader.session.authorize(insp.net, parse_rows(raw, '抖音'))
            reader.urlopen('https://v.douyin.com/abcDeF12/')
            reader.urlopen('https://v.douyin.com/abcDeF12/?next=untrusted')
        self.assertIn(TOKEN, wire.sent[0]['Cookie'])
        self.assertNotIn('Cookie', wire.sent[1])
        self.assertNotIn('Cookie', wire.sent[2])

    def test_guest_landing_cannot_replace_authorized_site_context(self):
        inspector = Inspector(self.rt)
        wire = Transport()
        inspector.net.connection = wire.connection
        short = 'https://xhslink.cn/o/artificial'
        page = 'https://www.xiaohongshu.com/explore/' + 'a'*24
        raw = YOUTUBE.replace(b'youtube', b'xiaohongshu').replace(b'SAPISID', b'web_session')
        raw += b'.xiaohongshu.com\tTRUE\t/\tTRUE\t0\tdevice\tpaired_synthetic_device\n'
        visitor = ['Set-Cookie: device=guest_device; Domain=.xiaohongshu.com; Path=/; Secure',
                   'Set-Cookie: guest_only=guest; Domain=.xiaohongshu.com; Path=/; Secure']
        authorized = ['Set-Cookie: device=updated_by_site; Domain=.xiaohongshu.com; Path=/; Secure']
        wire.queue(302, ['Location: ' + page])
        wire.queue(headers=visitor)
        wire.queue(headers=visitor)
        wire.queue(headers=authorized)
        wire.queue()
        with Reader(inspector, '小红书') as reader:
            reader.session.authorize(inspector.net, parse_rows(raw, '小红书'))
            reader.urlopen(short)
            reader.urlopen('https://www.xiaohongshu.com/account')
            reader.urlopen(page)
            reader.urlopen(page)
        for headers in wire.sent[:3]:
            self.assertNotIn('Cookie', headers)
        self.assertIn('device=paired_synthetic_device', wire.sent[3]['Cookie'])
        self.assertIn(TOKEN, wire.sent[3]['Cookie'])
        self.assertNotIn('guest', wire.sent[3]['Cookie'])
        self.assertIn('device=updated_by_site', wire.sent[4]['Cookie'])
        self.assertNotIn('guest', wire.sent[4]['Cookie'])

    def test_authorized_server_can_expire_current_session(self):
        inspector = Inspector(self.rt)
        wire = Transport()
        inspector.net.connection = wire.connection
        wire.queue(headers=['Set-Cookie: SAPISID=; Domain=.youtube.com; Path=/; Max-Age=0; Secure'])
        wire.queue()
        with Reader(inspector, 'YouTube') as reader:
            reader.session.authorize(inspector.net, parse_rows(YOUTUBE, 'YouTube'))
            reader.urlopen(WATCH)
            reader.urlopen(WATCH)
        self.assertIn(TOKEN, wire.sent[0]['Cookie'])
        self.assertNotIn('Cookie', wire.sent[1])

    def test_scope_and_redirects(self):
        insp = Inspector(self.rt)
        wire = Transport()
        insp.net.connection = wire.connection
        wire.queue(302, ['Location: https://www.youtube.com/account'])
        for _ in range(6):
            wire.queue()
        with Reader(insp, 'YouTube') as reader:
            reader.session.authorize(insp.net, parse_rows(YOUTUBE, 'YouTube'))
            reader.urlopen(WATCH)
            reader.urlopen('https://www.youtube.com/account')
            reader.urlopen(WATCH.replace('https:', 'http:'))
            reader.urlopen(WATCH.replace('www.', 'other.'))
            reader.urlopen('https://www.google.com/watch?v=AAAAAAAAAAA')
            reader.urlopen('https://video.googlevideo.com/playback')
        self.assertIn(TOKEN, wire.sent[0]['Cookie'])
        self.assertFalse(any('Cookie' in h for h in wire.sent[1:]))
        self.assertFalse(direct_site('YouTube', 'https://other.youtube.com/watch?v=AAAAAAAAAAA'))
        self.assertFalse(login_route('YouTube', insp.net.valid(WATCH), 'POST'))
        self.assertFalse(login_route('X', insp.net.valid(X_POST), 'POST'))

    def test_x_read_only_and_no_echo_on_redirect(self):
        insp = Inspector(self.rt)
        wire = Transport()
        insp.net.connection = wire.connection
        wire.queue(302, [f'Location: https://files.example.org/media?value={TOKEN}'])
        with Reader(insp, 'X') as reader:
            reader.session.authorize(insp.net, parse_rows(X, 'X'))
            with self.assertRaises(Problem) as caught:
                reader.urlopen(Request(X_POST, headers={'Cookie': 'ignored'}))
        self.assertEqual(caught.exception.code, 'privacy')
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(len(wire.sent), 1)
        self.assertEqual(wire.sent[0]['Cookie'], 'auth_token=' + TOKEN)

    def test_ordinary_values_are_not_mistaken_for_the_login(self):
        """机房地区、图床域名这些值也存在 Cookie 里，本来就会出现在视频、图片地址里。拦下来就什么都下不了"""
        net = Inspector(self.rt).net
        for site, name, value, url in (
                ('TikTok', 'tt-target-idc', 'useast2a', 'https://v16.tiktok.com/video/tos/useast2a/tos-useast2a-ve-0068c004/a/?a=1'),
                ('哔哩哔哩', 'bmg_src_def_domain', 'i0.hdslb.com', 'https://i0.hdslb.com/bfs/archive/sample.jpg'),
                ('哔哩哔哩', 'some_domain', 'upos-sz-mirrorcos.bilivideo.com', 'https://upos-sz-mirrorcos.bilivideo.com/1.m4s')):
            net.protect(value, site, name)
            self.assertEqual(net.valid(url).geturl(), url)
        for value in (TOKEN, 'sample%2Flogin%2Fvalue', '10000000001', '1.2.header.payload.Sign'):      # 登录凭据、账号编号照样拦
            net.protect(value, 'Instagram', 'any')
            with self.assertRaises(Problem) as error:
                net.valid('https://cdn.example.org/asset?x=' + value)
            self.assertEqual(error.exception.code, 'privacy')

    def test_bili_identifiers_are_only_allowed_in_the_two_bound_cdn_fields(self):
        net = Inspector(self.rt).net
        net.protect(TOKEN, '哔哩哔哩', 'SESSDATA')
        net.protect('123456789', '哔哩哔哩', 'DedeUserID')
        net.protect('sample-device', '哔哩哔哩', 'buvid3')
        base = 'https://media.bilivideo.com/content.m4s'
        valid = base + '?mid=123456789&buvid=sample-device'
        self.assertEqual(net.valid(valid).geturl(), valid)
        for invalid in (valid.replace('https:', 'http:'), valid.replace('.com/', '.com.bad.example/'),
                        valid.replace('mid=', 'other='), valid.replace('buvid=', 'mid='),
                        valid.replace('content', 'sample-device'), valid + '&x=sample%2Ddevice',
                        valid + '&mid=' + TOKEN, valid + '&buvid=' + TOKEN):
            with self.assertRaises(Problem):
                net.valid(invalid)
        for exposed in (valid, '123456789', 'sample-device', TOKEN):
            with self.assertRaises(Problem):
                net.check_private(exposed)
        worker = Inspector(self.rt).net
        wire = Transport()
        worker.connection = wire.connection
        wire.queue(302, ['Location: https://cdn.example.org/asset?mid=123456789'])
        with self.assertRaises(Problem), worker.open(valid, referer='https://www.bilibili.com/'):
            pass
        self.assertEqual(len(wire.sent), 1)
        self.assertNotIn('Cookie', wire.sent[0])
