"""自制页面经过项目站点提取器和真正的 stdio 工具。所有外部网络由测试入口截断。"""
import gzip
import json

from mutagen.id3 import ID3
from mutagen.mp4 import MP4

from .fixture import app_login, streams
from .test_local_login import TOKEN, YOUTUBE
from .mock_sites import BILI_SHORT, KUAISHOU, NOTE, NOTE_ID, SHORT, SONG_SHORT, XHS_SHORT
from .test_mcp import Harness


class Sites(Harness):
    def setUp(self):
        super().setUp()
        addr = self.site.origin
        self.note = dict(title='自制相册', type='normal', imageList=[
            dict(urlDefault=f'{addr}/{i}.png', width=320, height=180) for i in (1, 2, 3)])
        self.douyin = dict(aweme_id='987654321', desc='自制分享视频', video=dict(
            height=2160, width=3840, play_addr=dict(url_list=[addr + '/low.mp4?sig=sample-secret']),
            cover=dict(url_list=[addr + '/2.png'])))
        self.ks = dict(caption='快手测试', photoUrl=addr + '/high.mp4', coverUrl=addr + '/1.png',
                       width=4000, height=2000)
        self.song = dict(track_id='987654321', url=addr + '/sound.m4a', trackName='自制歌曲', artistName='测试', duration=100,
                         previewStart=20, previewEnd=50, coverURL=addr + '/2.png', lyrics=dict(sentences=[
                             dict(startMs=21000, endMs=23000, text='第一句'), dict(startMs=29500, endMs=31000, text='a="1"; \\ 第二句')]))
        self.update()

    def update(self):
        def page(js, data):
            return '<html><script>window.' + js + '=' + json.dumps(data, ensure_ascii=False) + ';</script></html>'
        self.site.pages['/xhs'] = page('__INITIAL_STATE__', dict(note=dict(
            noteDetailMap={NOTE_ID: dict(note=self.note)})))
        self.site.pages['/douyin'] = page('_ROUTER_DATA', dict(loaderData={
            'post': dict(videoInfoRes=dict(item_list=[self.douyin]))}))
        self.site.pages['/ks'] = page('__APOLLO_STATE__', dict(defaultClient={
            'VisionVideoDetailPhoto:test_media': self.ks}))
        self.site.pages['/song'] = page('_ROUTER_DATA', dict(loaderData=dict(track_page=dict(audioWithLyricsOption=self.song))))
        pics = [dict(url=f'//media.example.org/{i}.png@480w.webp') for i in (1, 2, 3)]
        self.site.pages['/bili'] = page('__INITIAL_STATE__', dict(detail=dict(modules=[
            dict(module_top=dict(display=dict(album=dict(pics=pics)))),
            dict(module_content=dict(paragraphs=[dict(pic=dict(pics=pics))]))])))

    async def test_bilibili_gallery_and_explicit_all(self):
        # B站的网页说了不要压缩也照样发压缩的，短链后面就是这样一页
        self.site.media['/bili-page'] = gzip.compress(b'<html></html>')
        self.site.encodings['/bili-page'] = 'gzip'
        self.addCleanup(self.site.media.pop, '/bili-page')
        self.addCleanup(self.site.encodings.pop, '/bili-page')
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=BILI_SHORT)
            self.assertEqual(doc.get('status'), 'ready', doc)
            # 短链只看它跳到哪，不去下后面那一整页
            self.assertEqual((self.site.requests['/bili-short', False] + self.site.requests['/bili-short', True],
                              self.site.requests['/bili-page', False] + self.site.requests['/bili-page', True]), (1, 0))
            item, = doc['items']
            self.assertEqual((item['platform'], item['image_count']), ('哔哩哔哩', 3))
            choice = self.choice(doc, 'gallery')
            omitted = await self.call(client, 'start_download', **choice)
            self.assertEqual(omitted.get('code'), 'images')
            self.assertFalse((self.root / 'files').exists())
            job = await self.call(client, 'start_download', **choice, images=[1, 2, 3])
            self.assertEqual(len(await self.finished(client, job)), 3)

    async def test_site_cover_not_an_image(self):
        self.ks['coverUrl'] = self.site.origin + '/fake.mp4'
        self.update()
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=KUAISHOU)
            self.assertEqual(doc.get('status'), 'ready', doc)
            self.assertFalse(doc['items'][0]['cover_available'])

    async def test_site_requires_human(self):
        self.site.pages['/xhs'] = '<title>安全验证</title>'
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertEqual(doc.get('code'), 'access', doc)
            self.assertEqual(self.site.requests['/xhs', False], 1)

    async def test_short_video_and_cover(self):
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=f'自制分享 {SHORT} 复制查看！')
            self.assertEqual(doc.get('status'), 'ready', doc)
            item, = doc['items']
            self.assertEqual(item['platform'], '抖音')
            self.assertEqual([o['height'] for o in item['options'] if o['kind'] == 'video'], [720])
            job = await self.call(client, 'start_download', **self.choice(doc, cover=True))
            video, cover = await self.finished(client, job)
            self.assertEqual(streams(video)['streams'][0]['height'], 720)
            self.assertEqual(cover.read_bytes(), self.site.media['/2.png'])
            self.assertFalse(self.site.has_credentials)

    async def test_song_share(self):
        """汽水音乐用的是抖音的子域名，但不是抖音作品。标题里要说明只有试听片段，下不了的要说出原因"""
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=f'《自制歌曲》@汽水音乐 {SONG_SHORT}')
            self.assertEqual(doc.get('status'), 'ready', doc)
            item, = doc['items']
            self.assertEqual((item['platform'], item['title']), ('汽水音乐', '自制歌曲 - 测试(试听片段)'))
            self.assertNotIn('sample-secret', json.dumps(doc))
            self.assertIn('只有一段试听', item['notice'])
            self.assertTrue(json.dumps(doc['ask'], ensure_ascii=False).count(item['notice']), doc['ask'])
            job = await self.call(client, 'start_download', **self.choice(doc, 'mp3'))
            self.assertEqual(job['selection']['notice'], item['notice'])
            song, = await self.finished(client, job)
            self.assertEqual([s['codec_name'] for s in streams(song)['streams']], ['mp3'])
            tags = ID3(song)                # 文件就叫「音频」，是哪首歌写在里面
            self.assertEqual((tags.version[:2], tags['TIT2'].text, tags['TPE1'].text, tags.getall('USLT')[0].text),
                             ((2, 3), ['自制歌曲（试听片段）'], ['测试'], '[00:01.00]第一句\n[00:09.50]a="1"; \\ 第二句\n'))
            job = await self.call(client, 'start_download', **self.choice(doc, 'audio'))
            song, = await self.finished(client, job)
            tags = MP4(song).tags
            self.assertEqual((song.suffix, tags['\xa9nam'], tags['\xa9ART']), ('.m4a', ['自制歌曲（试听片段）'], ['测试']))
            self.assertIn('[00:09.50]a="1"; \\ 第二句', tags['\xa9lyr'][0])
            self.song.update(url='')
            self.update()
            doc = await self.call(client, 'inspect_media', text=SONG_SHORT)
            self.assertIn('听不了', doc.get('message', ''), doc)

    async def test_site_gallery(self):
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=XHS_SHORT)
            self.assertEqual(doc.get('status'), 'ready', doc)
            item, = doc['items']
            self.assertEqual((item['platform'], item['image_count']), ('小红书', 3))
            job = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[1, 3])
            paths = await self.finished(client, job)
            self.assertEqual([p.read_bytes() for p in paths],
                             [self.site.media[f'/{i}.png'] for i in (1, 3)])
            self.assertFalse(self.site.has_credentials)

    async def test_local_login_is_not_part_of_the_wire_or_download_job(self):
        raw = YOUTUBE.replace(b'youtube', b'xiaohongshu').replace(b'SAPISID', b'web_session')
        self.note['title'] = TOKEN
        self.update()
        async with self.client() as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            self.assertFalse(any('login' in t or 'cookie' in t for t in tools))
            app_login(self.runtime.desktop, 'xiaohongshu.com', raw)
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertNotIn(TOKEN, json.dumps(doc))
            self.assertEqual(doc['items'][0]['title'], '小红书 作品')
            start = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[2])
            saved, = await self.finished(client, start)
            self.assertEqual(saved.read_bytes(), self.site.media['/2.png'])
            self.assertNotIn(TOKEN, saved.name)
            self.assertNotIn(TOKEN, json.dumps(await self.call(client, 'recent_downloads')))
            self.assertNotIn(TOKEN.encode(), self.database.read_bytes())
            self.assertFalse(self.site.has_credentials)
            self.note['title'] = '自制图文'            # 标题里没有登录资料的照实写，不然下几个就分不清了
            self.update()
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertEqual(doc['items'][0]['title'], '自制图文')
            # 在软件里关掉开关，同一个服务进程下一次解析就不再用登录。
            app_login(self.runtime.desktop, share=False)
            self.note['title'] = '自制公开相册'
            self.update()
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertEqual(doc['items'][0]['title'], '自制公开相册')

    async def test_echoed_media_url_is_blocked_before_reading(self):
        app_login(self.runtime.desktop, 'xiaohongshu.com',
                  YOUTUBE.replace(b'youtube', b'xiaohongshu').replace(b'SAPISID', b'web_session'))
        self.note['imageList'][0]['urlDefault'] += '?echo=' + TOKEN
        self.update()
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertNotIn(TOKEN, json.dumps(doc))
            self.assertEqual(doc['status'], 'error')
            self.assertFalse((self.root / 'files').exists())
            self.assertFalse(self.site.has_credentials)

    async def test_two_platforms_and_codecs(self):
        self.note['type'] = 'video'
        self.note['video'] = dict(media=dict(stream=dict(h264=[
            dict(masterUrl=self.site.origin + '/silent.mp4', width=2048, height=1024, audioCodec='aac')])))
        self.update()
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=f'1 {NOTE}  2 {KUAISHOU}')
            self.assertEqual(doc.get('status'), 'ready', doc)
            self.assertEqual([i['platform'] for i in doc['items']], ['小红书', '快手'])
            first, second = doc['items']
            self.assertNotIn('mp3', [o['kind'] for o in first['options']])
            self.assertEqual(next(o['height'] for o in first['options'] if o['kind'] == 'video'), 360)
            self.assertEqual(next(o['height'] for o in second['options'] if o['kind'] == 'video'), 1080)

    async def test_unavailable_higher_stream_is_disclosed(self):
        self.note['type'] = 'video'
        self.note['video'] = dict(media=dict(stream=dict(h264=[
            dict(masterUrl=self.site.origin + '/fake.mp4', width=1920, height=1080, audioCodec='aac'),
            dict(masterUrl=self.site.origin + '/low.mp4', width=1280, height=720, audioCodec='aac')])))
        self.update()
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=NOTE)
            self.assertEqual(doc.get('status'), 'ready', doc)
            self.assertTrue(doc['warnings'])
            self.assertEqual([o['height'] for o in doc['items'][0]['options'] if o['kind'] == 'video'], [720])
            self.assertEqual(self.site.requests['/low.mp4', False], 0)

    async def test_mismatched_post_and_internal_image(self):
        self.douyin['aweme_id'] = '999'
        self.note['imageList'][1] = dict(urlDefault='http://127.0.0.1:1/private')
        self.update()
        async with self.client() as client:
            for link in [SHORT, NOTE]:
                doc = await self.call(client, 'inspect_media', text=link)
                self.assertEqual(doc['status'], 'error', doc)
                self.assertNotIn('items', doc)
            self.assertFalse(self.site.has_credentials)
