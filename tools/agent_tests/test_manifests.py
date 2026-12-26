"""用 FFmpeg 自制完整分片、音画分离和字节区间素材。"""
import re

from .fixture import ffmpeg, streams
from .test_mcp import Harness


class Manifests(Harness):
    async def test_many_dash_variants_preserve_separate_audio(self):
        # 模拟编码选择很多、最后一个 AdaptationSet 才是声音的点播页。使用同一套自制分片。
        manifest = self.site.media['/video.mpd']
        rep = re.search(rb'<Representation id="0".*?</Representation>', manifest, re.S)[0]
        variants = b''.join(rep.replace(b'id="0"', f'id="{i}"'.encode()).replace(b'$RepresentationID$', b'0')
                            for i in range(2, 15))
        self.site.media['/many.mpd'] = manifest.replace(rep, variants)
        async with self.client() as client:
            doc = await self.inspect(client, '/many.mpd')
            item, = doc['items']
            video, = [o for o in item['options'] if o['kind'] == 'video']
            self.assertTrue(video['has_audio'])
            self.assertTrue(doc['warnings'])
            self.assertIn('audio', [o['kind'] for o in item['options']])
            job = await self.call(client, 'start_download', **self.choice(doc))
            saved, = await self.finished(client, job)
            self.assertEqual([s['codec_name'] for s in streams(saved)['streams']], ['h264', 'aac'])

    async def test_shared_sound_is_read_once(self):
        """几档画面共用一条声音：一起核对时声音也只读一次，选项的次序和清单里一样"""
        folder = self.base/'samples'
        ffmpeg(folder, '-i', 'silent.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
               '-hls_playlist_type', 'vod', 'small.m3u8')
        self.site.media.update({'/' + p.name: p.read_bytes() for p in folder.glob('small*')})
        self.site.media['/shared.m3u8'] = self.site.media['/separate.m3u8'] + b''.join(
            b'#EXT-X-STREAM-INF:BANDWIDTH=180000,RESOLUTION=640x360,AUDIO="a"\n%s\n' % name for name in (b'small.m3u8', b'small.m3u8?2', b'small.m3u8?3'))
        before = self.site.requests['/sound.m3u8', False]
        async with self.client() as client:
            doc = await self.inspect(client, '/shared.m3u8')
        self.assertFalse(doc['warnings'])
        options = doc['items'][0]['options']
        self.assertEqual({(o['height'], o['has_audio']) for o in options if o['kind'] == 'video'}, {(720, True), (360, True)})
        self.assertEqual(options[0]['height'], 720)
        self.assertEqual(self.site.requests['/sound.m3u8', False] - before, 1)

    async def test_inaccessible_hls_variant_disclosed(self):
        failed = b'#EXT-X-STREAM-INF:BANDWIDTH=4100000,RESOLUTION=1920x1080\nmissing.m3u8\n'
        master = self.site.media['/master.m3u8']
        self.site.media['/partial.m3u8'] = master.replace(b'#EXTM3U\n', b'#EXTM3U\n' + failed)
        async with self.client() as client:
            doc = await self.inspect(client, '/partial.m3u8')
            self.assertTrue(doc['warnings'])
            self.assertEqual([o['height'] for o in doc['items'][0]['options'] if o['kind'] == 'video'], [720])
            self.assertFalse((self.root/'files').exists())
            job = await self.call(client, 'start_download', **self.choice(doc, height=720))
            saved, = await self.finished(client, job)
            self.assertEqual(streams(saved)['streams'][0]['height'], 720)

    async def test_hls_alternate_not_used_after_selection(self):
        folder = self.base/'samples'
        ffmpeg(folder, '-i', 'silent.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '1',
               '-hls_playlist_type', 'vod', 'small.m3u8')
        self.site.media.update({'/' + p.name: p.read_bytes() for p in folder.glob('small*')})
        self.site.media['/choice.m3u8'] = (self.site.media['/master.m3u8'] +
            b'#EXT-X-STREAM-INF:BANDWIDTH=180000,RESOLUTION=640x360\nsmall.m3u8\n')
        async with self.client() as client:
            doc = await self.inspect(client, '/choice.m3u8')
            self.assertFalse(doc['warnings'])
            self.assertEqual({o['height']: o['has_audio'] for o in doc['items'][0]['options']
                              if o['kind'] == 'video'}, {720: True, 360: False})
            segment = self.site.media.pop('/stream1.ts')
            try:
                job = await self.call(client, 'start_download', **self.choice(doc, height=720))
                self.assertEqual((await self.wait_job(client, job))['status'], 'failed')
            finally:
                self.site.media['/stream1.ts'] = segment
            self.assertEqual(self.site.requests['/choice.m3u8', True], 1)
            self.assertEqual(self.site.requests['/choice.m3u8', False], 0)
            self.assertEqual(self.site.requests['/small0.ts', False], 0)
            self.assertFalse(list((self.root/'files').glob('**/*')))

    async def test_hls_partial_results_do_not_hide_protection_or_access(self):
        async with self.client() as client:
            for src, code in (('encrypted.m3u8', 'protected'), ('internal.m3u8', 'blocked_url'),
                              ('locked', 'access'), ('live.m3u8', 'live')):
                with self.subTest(src=src):
                    self.site.media['/unsafe-list.m3u8'] = (self.site.media['/master.m3u8'] +
                        f'#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080\n{src}\n'.encode())
                    reply = await self.call(client, 'inspect_media', text=self.site.origin + '/unsafe-list.m3u8')
                    self.assertEqual(reply.get('code'), code, reply)
            self.assertFalse((self.root/'files').exists())
            self.assertEqual(self.site.requests['/unused.key', False], 0)

    async def test_hls_dash_and_ranges(self):
        async with self.client() as client:
            for url in ('/mix', '/master.m3u8', '/ranged.m3u8', '/video.mpd', '/separate.m3u8'):
                with self.subTest(url=url):
                    offer = await self.inspect(client, url)
                    choice = self.choice(offer, height=720)
                    job = await self.call(client, 'start_download', **choice)
                    video, = await self.finished(client, job)
                    info = streams(video)
                    self.assertEqual([s['codec_name'] for s in info['streams']], ['h264', 'aac'])
                    self.assertGreaterEqual(float(info['format']['duration']), 1.9)
                    self.assertLess(float(info['format']['duration']), 2.25)
            self.assertEqual(self.site.requests['/ranged.ts', False], 0)

    async def test_segments_that_do_not_line_up(self):
        """每片的包编号各自从 0 数（ffmpeg -f segment 切出来的都这样）：能播，也要能下全。中间一片换成报错文字的，不能少一片还算完成"""
        folder = self.base/'samples'
        ffmpeg(folder, '-i', 'low.mp4', '-c', 'copy', '-f', 'segment', '-segment_time', '0.9', '-segment_format', 'mpegts',
               '-segment_list', 'cut.m3u8', 'cut%d.ts')
        self.site.media.update({'/' + p.name: p.read_bytes() for p in folder.glob('cut*')})
        async with self.client() as client:
            for kind in ('video', 'mp3'):
                with self.subTest(kind=kind):
                    doc = await self.inspect(client, '/cut.m3u8')
                    job = await self.call(client, 'start_download', **self.choice(doc, kind))
                    saved, = await self.finished(client, job)
                    self.assertGreaterEqual(float(streams(saved)['format']['duration']), 1.95)
            self.site.media['/joined.ts'] = self.site.media['/cut0.ts'] + self.site.media['/cut1.ts']      # 直链本身就是拼出来的
            job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/joined.ts')))
            await self.finished(client, job)
            for page in (b'<html>Too many requests</html>', b'{"code":429}', b'rate limit'):
                with self.subTest(page=page):
                    doc = await self.inspect(client, '/cut.m3u8')
                    part = self.site.media['/cut1.ts']
                    self.site.media['/cut1.ts'] = page * 9
                    try:
                        job = await self.wait_job(client, await self.call(client, 'start_download', **self.choice(doc)))
                    finally:
                        self.site.media['/cut1.ts'] = part
                    self.assertEqual((job['status'], job['code']), ('failed', 'changed'))

    async def test_playlist_that_says_it_is_not_encrypted(self):
        """METHOD=NONE 就是没加密，照样能下。后面又写了密钥的，还是要停"""
        plain = self.site.media['/stream.m3u8']
        for name, line in (('/open.m3u8', b'#EXT-X-KEY:METHOD=NONE\n'), ('/half.m3u8', b'#EXT-X-KEY:METHOD=NONE\n#EXT-X-KEY:METHOD=AES-128,URI="unused.key"\n')):
            self.site.media[name] = plain.replace(b'#EXTINF', line + b'#EXTINF', 1)
        async with self.client() as client:
            job = await self.call(client, 'start_download', **self.choice(await self.inspect(client, '/open.m3u8')))
            await self.finished(client, job)
            reply = await self.call(client, 'inspect_media', text=self.site.origin + '/half.m3u8')
            self.assertEqual(reply.get('code'), 'protected', reply)
            self.assertEqual(self.site.requests['/unused.key', False], 0)

    async def test_manifest_boundaries(self):
        async with self.client() as client:
            for url, code in [('/live.m3u8', 'live'), ('/encrypted.m3u8', 'protected'),
                              ('/internal.m3u8', 'blocked_url'), ('/unknown-group.m3u8', 'manifest')]:
                with self.subTest(url=url):
                    doc = await self.call(client, 'inspect_media', text=self.site.origin + url)
                    self.assertEqual(doc.get('code'), code, doc)
            self.assertEqual(self.site.requests['/unused.key', False], 0)
            self.assertFalse((self.root / 'files').exists())

    async def test_separate_audio(self):
        async with self.client() as client:
            for route in ('/video.mpd', '/separate.m3u8'):
                with self.subTest(route=route):
                    offer = await self.inspect(client, route)
                    job = await self.call(client, 'start_download', **self.choice(offer, 'audio'))
                    sound, = await self.finished(client, job)
                    self.assertEqual([s['codec_name'] for s in streams(sound)['streams']], ['aac'])

    async def test_missing_segment_is_not_success(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/mix')
            segment = self.site.media.pop('/stream1.ts')
            try:
                job = await self.call(client, 'start_download', **self.choice(doc))
                status = await self.wait_job(client, job)
                self.assertEqual(status['status'], 'failed')
                self.assertFalse(any((self.root / 'files').glob('**/*.mp4')))
            finally:
                self.site.media['/stream1.ts'] = segment
