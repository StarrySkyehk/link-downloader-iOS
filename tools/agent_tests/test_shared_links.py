"""手机上分享、复制来的链接：先看它跳到哪个作品，再按电脑上的地址去读。网站的回应、登录都是编的，不连外网。"""
import json
import tempfile
from pathlib import Path
from unittest import TestCase, mock

from link_agent.inspect import Inspector
from link_agent.local_login import parse_rows
from link_agent.network import ACCESS_DENIED, LOGIN
from link_agent.runtime import Problem, Runtime
from link_agent.site_reader import NO_INFO, Reader
from link_agent.sites import DEAD, SERIES, SHARED, desktop_url, extractor_classes, site_name
from link_agent.tiktok_media import NAME as TICKET

from .test_site_session import Transport

BV = 'https://www.bilibili.com/video/BV1xx411c7mD/'
OPUS = 'https://www.bilibili.com/opus/123'
FEST = 'https://www.bilibili.com/festival/x?bvid=BV1xx411c7mD'
KS = 'https://www.kuaishou.com/short-video/3xabc'
XHS = f'https://www.xiaohongshu.com/discovery/item/{"a" * 24}?xsec_token=t'
POST = 'https://www.reddit.com/r/videos/comments/6rrwyj/title/'
TOKEN, ME = 'artificial_login_sample', '10000000001'


class Wire(Transport):
    """记下每次问的是哪个地址。准备好的回应用完了，一律当作没有这一页"""
    def __init__(self):
        super().__init__()
        self.asked = []

    def connection(self, u):
        self.asked.append(u.geturl())
        if not self.responses:
            self.queue(404)
        return self

    def jump(self, *targets):
        for target in targets:
            self.queue(302, [f'Location: {target}'])


class SharedLinks(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def start(self):
        inspector, wire = Inspector(Runtime(self.root / 'state', self.root / 'out', ())), Wire()
        inspector.net.connection = wire.connection
        return inspector, wire

    def test_address(self):
        for url, want in (
                ('https://m.bilibili.com/video/BV1xx411c7mD?p=2', BV + '?p=2'), (BV[:-1], BV), ('https://bilibili.com/video/BV1xx411c7mD', BV),
                ('http://M.bilibili.com/video/av170001', 'https://www.bilibili.com/video/av170001/'),
                (BV + f'?p=1&up_id={ME}&share_source=copy_web', BV + '?p=1'), (BV + '?p=1&p=2', BV + '?p=2'), (BV + '?p=x#reply1', BV), (BV + '?p=2x', BV), (BV + '?p=2%20', BV + '?p=2'),
                ('https://m.bilibili.com/video/BV1xx411c7mD&p=2', BV + '?p=2'), (BV + '?p=+2#x', BV + '?p=2'), (BV + 'index_2.html', BV), (BV[:-1] + '**', BV),
                (f'https://m.bilibili.com/opus/123?mid={ME}#reply1', OPUS), (f'https://t.bilibili.com/123?up_id={ME}', OPUS), ('https://m.bilibili.com/dynamic/123', OPUS),
                (f'https://www.bilibili.com/read/mobile?id=77&mid={ME}', 'https://www.bilibili.com/read/cv77'),
                (KS + f'?fid={ME}&cc=share', KS), (f'https://v.m.chenzhongtech.com/fw/photo/3xabc?fid={ME}', KS), ('https://m.gifshow.com/fw/photo/3xabc', KS),
                (f'https://v.m.chenzhongtech.com/fw/long-video/3xabc?fid={ME}&photoId=3xabc', KS),
                ('https://c.kuaishou.com/fw/photo/3xabc', KS), ('https://v.m.kuaishou.com/fw/photo/3xabc', KS), ('https://x.m.chenzhongtech.com/fw/photo/3xabc', KS),
                (XHS.replace('?', f'?appuid={ME}&type=video&') + '&xsec_source=app_share&share_id=1#x', XHS + '&xsec_source=app_share'),
                ('http://xhslink.com/o/Abc', 'https://xhslink.com/o/Abc'), ('http://b23.tv/Abc', 'https://b23.tv/Abc'),
                ('https://tiktok.com/@a/video/1', 'https://www.tiktok.com/@a/video/1'), ('https://www.tiktok.com/@/video/1', 'https://www.tiktok.com/@_/video/1'),
                ('https://www.youtube.com/watch?v=AAAAAAAAAAA&list=PLx&index=2', 'https://www.youtube.com/watch?v=AAAAAAAAAAA&index=2'),
                ('https://m.youtube.com/watch?list=PLx&v=AAAAAAAAAAA', 'https://m.youtube.com/watch?v=AAAAAAAAAAA'),
                ('https://youtu.be/AAAAAAAAAAA?list=PLx&si=x', 'https://youtu.be/AAAAAAAAAAA?si=x')):
            with self.subTest(url):
                self.assertEqual((desktop_url(url), desktop_url(want)), (want, want))
                self.assertTrue(SHARED.match(want) or any(ie.suitable(want) for ie in extractor_classes(site_name(want))))
        for url in ('https://live.bilibili.com/123', 'https://m.bilibili.com.example.org/video/BV1', 'https://example.org/https://m.bilibili.com/video/BV1',
                    'https://www.youtube.com/playlist?list=PLx', 'https://www.youtube.com/watch?list=PLx', 'https://www.youtube.com/embed/videoseries?list=PLx',
                    'https://example.org/watch?v=AAAAAAAAAAA&list=PLx', XHS):
            self.assertEqual(desktop_url(url), url)
        self.assertFalse(SHARED.match('https://v.redd.it/abc/DASH_720.mp4'))         # 这是视频文件本身

    def test_lands_on_the_work(self):
        for short, hops, want in (
                ('https://b23.tv/Abc', [BV[:-1] + f'?p=1&up_id={ME}'], BV + '?p=1'), ('http://bili2233.cn/Abc', ['https://m.bilibili.com/opus/123'], OPUS),
                ('https://b23.tv/Abc?p=2', [BV[:-1] + '?p=1&share=x'], BV + '?p=2'), ('https://b23.tv/Abc?p=2', [FEST], FEST),
                ('https://b23.tv/Abc?p=x', [BV[:-1] + '?p=1'], BV + '?p=1'),
                ('https://v.kuaishou.com/Abc', [f'https://v.m.chenzhongtech.com/fw/photo/3xabc?fid={ME}'], KS), ('https://www.kuaishou.com/f/X-1', [KS + '?fid=1'], KS),
                ('https://v.kuaishouapp.com/Abc', [KS], KS), ('https://v.kuaishou.com/Abc', ['http://v.kuaishouapp.com/Def', KS], KS),
                ('https://v.kuaishou.com/Abc', ['http://v.kuaishouapp.com/Def', 'https://www.kuaishou.com/f/X-1'], None),
                ('http://xhslink.com/o/Abc', [XHS.replace('https:', 'http:')], XHS), ('https://www.xhslink.com/o/Abc', [XHS], XHS), ('https://xhslink.cn/o/Abc', [XHS], XHS),
                ('https://redd.it/6rrwyj', ['https://www.reddit.com/comments/6rrwyj'], None),
                ('https://www.reddit.com/r/videos/s/Abc', [POST], None), ('https://reddit.com/u/name/s/Abc', [POST], None),
                ('https://www.reddit.com/user/name/s/Abc', [POST], None), ('https://old.reddit.com/r/videos/s/Abc', [POST], None),
                ('https://v.redd.it/abc123', ['https://www.reddit.com/video/abc123', POST], None),
                ('https://www.instagram.com/share/reel/Abc', ['https://www.instagram.com/reel/Abc/?igsh=1'], None),
                ('https://lite.tiktok.com/t/Abc/', ['https://www.tiktok.com/@a/video/1?_r=1'], None), ('https://m.tiktok.com/v/1.html', ['https://www.tiktok.com/@/video/1'], 'https://www.tiktok.com/@_/video/1')):
            inspector, wire = self.start()
            wire.jump(*hops)
            with self.subTest(short), mock.patch.object(Reader, 'read', side_effect=Problem('test', '')) as read:
                with self.assertRaises(Problem) as error:
                    inspector.link(short)
                self.assertEqual((error.exception.code, read.call_args.args[0]), ('test', want or hops[-1]))
                self.assertEqual(wire.asked, [url.replace('http:', 'https:') for url in (short, *hops[:-1])])          # 作品页是提取器自己去要的

    def test_where_it_cannot_go(self):
        """失效的（B站原地不动，快手、小红书跳到首页，也有的说没有这一页）说清楚；跳去别的网站的不跟着去"""
        for short, target in (('https://b23.tv/Abc', ''), ('https://b23.tv/Abc?p=2', ''), ('https://v.kuaishou.com/Abc', 'https://kuaishou.com/'), ('http://xhslink.com/o/Abc', 'http://www.xiaohongshu.com/'),
                              ('https://lite.tiktok.com/t/Abc/', 'https://www.tiktok.com/?_r=1'), ('https://v.kuaishou.com/Abc', 'https://www.kuaishou.com/?photoId=3xabc'),
                              ('https://v.kuaishou.com/Abc', 404), ('https://www.instagram.com/share/reel/Abc', 410)):
            inspector, wire = self.start()
            if isinstance(target, int):
                wire.queue(target)
            elif target:
                wire.jump(target)
            else:
                wire.queue(headers=['Content-Encoding: gzip'])          # B站的网页总是压缩的，不能去读它
            with self.subTest(short), self.assertRaises(Problem) as error:
                inspector.link(short)
            self.assertEqual((str(error.exception), len(wire.asked)), (DEAD, 1))
        inspector, wire = self.start()
        wire.jump('https://example.org/video/1')
        with self.assertRaises(Problem) as error:
            inspector.link('https://b23.tv/Abc')
        self.assertEqual((str(error.exception), len(wire.asked)), (NO_INFO, 1))

    def test_kuaishou_from_abroad(self):
        """开着代理、线路在国外时，快手的电脑网页连不上：接着去手机分享页。哪边都连不上的还说连不上"""
        photo = {'caption': '标题', 'photoId': '3xabc', 'mainMvUrls': [{'url': 'https://a.kwaicdn.com/v.mp4'}]}
        page = 'window.INIT_STATE = ' + json.dumps({'a': {'photo': photo}}) + ';'
        for phone in (True, False):
            inspector, wire = self.start()
            asked = []

            def connection(u, phone=phone, wire=wire, asked=asked):
                asked.append(u.hostname)
                if u.hostname == 'www.kuaishou.com' or not phone:
                    raise OSError('timed out')
                wire.queue(data=page.encode())
                return wire
            inspector.net.connection = connection
            with self.subTest(phone=phone), Reader(inspector, '快手') as reader:
                if phone:
                    self.assertEqual(reader.read(KS, extractor_classes('快手')[0])['title'], '标题')
                    self.assertEqual(asked, ['www.kuaishou.com', 'm.gifshow.com'])
                else:
                    with self.assertRaises(Problem) as error:
                        reader.read(KS, extractor_classes('快手')[0])
                    self.assertEqual((error.exception.code, asked), ('network', ['www.kuaishou.com'] + ['m.gifshow.com'] * 3))

    def test_page_we_do_not_know(self):
        """跳到的不是作品页，或者没有跳：提取器自己认得这种分享链接的，照原来的交给它，由它去找、去说为什么不行"""
        for target in ('https://www.kuaishou.com/profile/3xabc', 'https://share.example.org/fw/photo/3xabc', ''):
            inspector, wire = self.start()
            wire.jump(target) if target else wire.queue(data=b'<html></html>')
            with self.subTest(target), mock.patch.object(Reader, 'read', side_effect=Problem('test', '')) as read, self.assertRaises(Problem):
                inspector.link('https://v.kuaishou.com/Abc')
            self.assertEqual((read.call_args.args[0], len(wire.asked)), ('https://v.kuaishou.com/Abc', 1))

    def test_share_page_that_wants_a_login(self):
        """分享链接没有跳，给的是登录页、验证页：链接是好的，不能说成失效。这个网站别的链接也先不去要"""
        inspector, wire = self.start()
        for _ in range(4):
            wire.queue(data='<html><title>登录</title>请先登录</html>'.encode())
        share = 'https://www.instagram.com/share/reel/'
        with self.assertRaises(Problem) as error:
            inspector.inspect(f'{share}One {share}Two')
        self.assertEqual([LOGIN in str(error.exception), '未再请求' in str(error.exception), set(wire.asked)], [True, True, {share + 'One'}])

    def test_series_and_courses(self):
        """番剧、课程的网页里只有几分钟的试看，还拆成好几份：不能当成正片列出来"""
        play = 'https://www.bilibili.com/bangumi/play/ep1'
        for url, hops in ((play, []), ('https://m.bilibili.com/bangumi/play/ss1', []), ('https://www.bilibili.com/zh-Hans/bangumi/play/ep1', []),
                          ('https://www.bilibili.com/cheese/play/ep1', []), ('https://b23.tv/ep1', [play]), (BV, [play])):
            inspector, wire = self.start()
            wire.jump(*hops)
            wire.queue(data=b'<html></html>')
            with self.subTest(url), self.assertRaises(Problem) as error:
                inspector.link(url)
            self.assertEqual(str(error.exception), SERIES)

    def test_login_reaches_only_the_work_page(self):
        for site, name, short, target, page in (
                ('哔哩哔哩', '.bilibili.com SESSDATA', 'https://b23.tv/Abc', BV[:-1] + '?p=1&share=x', BV + '?p=1'), ('哔哩哔哩', '.bilibili.com SESSDATA', BV[:-1], '', BV),
                ('哔哩哔哩', '.bilibili.com SESSDATA', 'https://b23.tv/Abc', 'https://m.bilibili.com/opus/123', OPUS),
                ('哔哩哔哩', '.bilibili.com SESSDATA', 'https://t.bilibili.com/123', '', OPUS),
                ('快手', '.kuaishou.com kuaishou.server.web_st', 'https://v.kuaishou.com/Abc', KS + '?cc=share', KS),
                ('小红书', '.xiaohongshu.com web_session', 'http://xhslink.com/o/Abc', XHS, XHS)):
            inspector, wire = self.start()
            wire.jump(*filter(None, [target]))
            wire.queue(data=b'<html></html>')
            rows = parse_rows(self.login(name, TOKEN), site)
            with self.subTest(short, target=target), mock.patch('link_agent.local_login.site_login', return_value=rows), self.assertRaises(Problem):
                inspector.link(short)
            at = bool(target)
            self.assertEqual(wire.asked[at], page)
            self.assertIn(TOKEN, wire.sent[at].get('Cookie', ''))
            self.assertFalse(at and 'Cookie' in wire.sent[0])           # 分享链接自己不带登录
        inspector, wire = self.start()              # 分享链接是 http 的，路上可能被人改过，跳过去的作品页也不带
        wire.jump(KS)
        rows = parse_rows(self.login('.kuaishou.com kuaishou.server.web_st', TOKEN), '快手')
        with mock.patch('link_agent.local_login.site_login', return_value=rows), self.assertRaises(Problem):
            inspector.link('http://v.kuaishou.com/Abc')
        self.assertEqual(wire.asked[1], KS)
        self.assertNotIn(TOKEN, str(wire.sent))

    def test_target_that_carries_the_login(self):
        inspector, wire = self.start()
        inspector.net.protect(TOKEN)
        wire.jump(f'https://www.instagram.com/reel/Abc/?back={TOKEN}')
        with self.assertRaises(Problem) as error:
            inspector.link('https://www.instagram.com/share/reel/Abc')
        self.assertEqual((error.exception.code, len(wire.asked)), ('privacy', 1))
        self.assertNotIn(TOKEN, str(error.exception))

    @staticmethod
    def login(name, value):
        domain, name = name.split()
        return f'{domain}\tTRUE\t/\tTRUE\t0\t{name}\t{value}\n'.encode()

    def test_what_you_shared_yourself(self):
        """自己从手机上分享的，地址里有自己的账号编号。登录以后，一次发好几条也都要能解析"""
        bili, kuai = ('哔哩哔哩', '.bilibili.com SESSDATA', '.bilibili.com DedeUserID'), ('快手', '.kuaishou.com kuaishou.server.web_st', '.kuaishou.com userId')
        xhs = ('小红书', '.xiaohongshu.com web_session', '.xiaohongshu.com x-user-id-creator.xiaohongshu.com')
        for site, key, me, short, target, page in (
                (*bili, 'https://b23.tv/', f'{BV}?up_id={ME}&mid=x', BV),
                (*kuai, 'https://v.kuaishou.com/', f'{KS}?fid={ME}', KS), (*xhs, 'https://xhslink.com/o/', f'{XHS}&appuid={ME}', XHS),
                (*kuai, 'https://v.kuaishou.com/', f'https://v.m.chenzhongtech.com/fw/long-video/3xabc?fid={ME}&photoId=3xabc', KS)):
            inspector, wire = self.start()
            rows = parse_rows(self.login(key, TOKEN) + self.login(me, ME), site)
            replies = []

            def link(url, real=inspector.link):
                wire.responses.clear()
                wire.jump(target)
                wire.queue(data=b'<html></html>')
                start = len(wire.asked)
                try:
                    return real(url)
                finally:
                    replies.append(wire.asked[start:start + 2])
            with self.subTest(site), mock.patch('link_agent.local_login.site_login', return_value=rows), mock.patch.object(inspector, 'link', link):
                with self.assertRaises(Problem) as error:
                    inspector.inspect(f'{short}One {short}Two')
                self.assertEqual(replies, [[short + 'One', page], [short + 'Two', page]])
                self.assertNotIn('标识', str(error.exception))
                self.assertNotIn('敏感', str(error.exception))
        for one, two, pages in ((f'{BV}?up_id={ME}', f'https://m.bilibili.com/video/av170001?up_id={ME}', (BV, 'https://www.bilibili.com/video/av170001/')),
                                (f'{BV}?up_id={ME}', f'https://t.bilibili.com/123?up_id={ME}', (BV, OPUS))):         # 长的地址也一样
            inspector, wire = self.start()
            rows = parse_rows(self.login(bili[1], TOKEN) + self.login(bili[2], ME), bili[0])
            with self.subTest(two), mock.patch('link_agent.local_login.site_login', return_value=rows), self.assertRaises(Problem) as error:
                inspector.inspect(f'{one} {two}')
            self.assertNotIn('标识', str(error.exception))
            self.assertLessEqual(set(pages), set(wire.asked))
        song = f'https://www.bilibili.com/audio/au123?up_id={ME}'          # 没有换写法的地址，后面那串还在
        inspector, wire = self.start()
        wire.jump(song, song)
        with (mock.patch('link_agent.local_login.site_login', return_value=rows), mock.patch.object(Reader, 'read', side_effect=Problem('test', '')) as read,
              self.assertRaises(Problem)):
            inspector.inspect('https://b23.tv/One https://b23.tv/Two')
        self.assertEqual([call.args[0] for call in read.call_args_list], [song, song])

    def test_tiktok_page_without_a_name(self):
        """TikTok 的视频要带着作品页当场发的播放标记才给。网址里没有作者名字的，也要能用上"""
        file = 'https://v16-webapp-prime.us.tiktok.com/video/tos/a.mp4?x=1'
        work = dict(id='1', desc='x', author=dict(uniqueId='a', id='1'), createTime='1', video=dict(width=576, height=1024, duration=9, playAddr=file))
        data = json.dumps({'__DEFAULT_SCOPE__': {'webapp.video-detail': dict(statusCode=0, itemInfo=dict(itemStruct=work))}})
        page = f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{data}</script>'.encode()
        blank, named = 'https://www.tiktok.com/@/video/1', 'https://www.tiktok.com/@a/video/1'
        for url, hops, login in (
                ('https://m.tiktok.com/v/1.html', [blank], True), ('https://lite.tiktok.com/t/Abc/', [blank + '?_r=1'], True), ('https://vt.tiktok.com/Abc/', [blank + '?_r=1'], True),
                ('https://vm.tiktok.com/Abc/', [named], True), (blank, [], True), (named, [], True), ('https://www.tiktok.com/share/video/1/', [], True),
                ('https://www.tiktokv.com/share/video/1/', [], False), ('https://www.tiktok.com/embed/1', [], True)):
            for rows in ([], parse_rows(self.login('.tiktok.com sessionid', TOKEN), 'TikTok')):
                inspector, wire = self.start()
                wire.jump(*hops)
                if url.startswith(('https://vt.', 'https://vm.')):
                    wire.queue()                # yt-dlp 只问短链跳到哪，会把那一页也问一下
                wire.queue(headers=[f'Set-Cookie: {TICKET}=synthetic_visit; Domain=.tiktok.com; Path=/; Secure'], data=page)
                wire.queue(headers=['Content-Type: video/mp4'], data=b'\0\0\0\x18ftypisom' + b'A' * 4000)
                with (self.subTest(url, login=bool(rows)), mock.patch('link_agent.local_login.site_login', return_value=rows),
                      mock.patch('link_agent.inspect.probe_bytes', return_value=dict(vcodec='h264', acodec='aac', width=576, height=1024))):
                    inspector.link(url)
                    self.assertEqual((wire.asked[-1], wire.sent[-1].get('Cookie')), (file, TICKET + '=synthetic_visit'))
                    self.assertEqual([TOKEN in str(sent) for sent in wire.sent[-2:]], [bool(rows and login), False])
                    self.assertNotIn(TOKEN, str(wire.sent[:-2]))            # 登录只发给作品页，短链自己、视频文件都不带

    def test_other_refusals_keep_their_words(self):
        """只有 404、410 才算失效。网站说太频繁、不让访问的，照实说，不能叫人去重新复制"""
        for code in (403, 412, 429, 500):
            inspector, wire = self.start()
            wire.queue(code)
            with self.subTest(code), self.assertRaises(Problem) as error:
                inspector.link('https://v.kuaishou.com/Abc')
            self.assertEqual(str(error.exception), ACCESS_DENIED.get(code, '媒体服务器返回 HTTP 500，请尝试重新解析。'))

    def test_address_in_brackets(self):
        for text in ('[url]https://www.bilibili.com[/url]', 'https://[abc]/video/1', f'{BV} https://b23.tv[/url]'):
            inspector, wire = self.start()
            with self.subTest(text), self.assertRaises(Problem) as error:
                inspector.inspect(text)
            self.assertEqual((error.exception.code, wire.asked), ('blocked_url', []))

    def test_stop_asking_a_site_that_refuses(self):
        """网站不让访问了，同一条消息里它的别的链接就不再去要。别的网站照常"""
        for code, asked in ((412, 2), (429, 2), (403, 3)):
            inspector, _ = self.start()
            with self.subTest(code), mock.patch.object(inspector, 'link', side_effect=Problem('access', ACCESS_DENIED[code])) as link:
                with self.assertRaises(Problem):
                    inspector.inspect(f'https://b23.tv/One https://b23.tv/Two {KS}')
                self.assertEqual(link.call_count, asked)
