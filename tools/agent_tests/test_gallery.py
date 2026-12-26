"""图集保留原始序号，缺失时不能用下一张顶替。"""
from mcp_types import ElicitResult

from .test_mcp import Harness


class Gallery(Harness):
    def gallery(self, *images):
        source = ''.join(f'<img src="/{image}">' for image in images)
        self.site.pages['/custom'] = f'<article>{source}</article>'
        self.addCleanup(self.site.pages.pop, '/custom')

    async def test_repeated_url_keeps_original_index(self):
        self.gallery('1.png', '1.png', '3.png')
        async with self.client() as client:
            doc = await self.inspect(client, '/custom')
            item, = doc['items']
            self.assertEqual(item['image_count'], 3)
            self.assertEqual(self.site.requests['/1.png', True], 1)
            self.assertEqual(self.site.requests['/1.png', False], 0)
            job = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[2, 3])
            paths = await self.finished(client, job)
            self.assertEqual([p.name for p in paths], ['图片_02.png', '图片_03.png'])
            self.assertEqual([p.read_bytes() for p in paths], [self.site.media['/1.png'], self.site.media['/3.png']])

    async def test_incomplete_set_omits_missing_but_never_renumbers(self):
        self.site.media['/lost.png'] = b'<html>No image returned</html>'
        self.addCleanup(self.site.media.pop, '/lost.png')
        self.gallery('1.png', 'lost.png', '3.png')

        async def choose(ctx, params):
            field = params.requested_schema['properties']['choice']
            self.assertEqual(field['items']['enum'], ['暂不下载', '第 1 张', '第 3 张'])
            return ElicitResult(action='accept', content={'choice': ['第 3 张']})

        async with self.client(elicitation_callback=choose) as client:
            doc = await self.inspect(client, '/custom')
            item, = doc['items']
            self.assertEqual(item['image_count'], 3)
            self.assertEqual(item.get('available_images'), [1, 3])
            self.assertTrue(doc['warnings'])
            choice = self.choice(doc, 'gallery')
            for indices in ([2], [1, 2, 3]):
                bad = await self.call(client, 'start_download', **choice, images=indices)
                self.assertEqual(bad.get('code'), 'images')
            self.assertFalse((self.root/'files').exists())
            job = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'], item_id=item['item_id'])
            path, = await self.finished(client, job)
            self.assertEqual(path.name, '图片_03.png')
            self.assertEqual(path.read_bytes(), self.site.media['/3.png'])
            self.assertEqual(self.site.requests['/1.png', False], 0)
            self.assertEqual(self.site.requests['/lost.png', False], 0)

    async def test_gallery_mutation_leaves_no_partial_delivery(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/pictures')
            old = self.site.media['/3.png']
            self.addCleanup(self.site.media.__setitem__, '/3.png', old)
            self.site.media['/3.png'] = self.site.media['/2.png']
            job = await self.call(client, 'start_download', **self.choice(doc, 'gallery'), images=[1, 3])
            result = await self.wait_job(client, job)
            self.assertEqual(result.get('code'), 'changed')
            self.assertFalse(result['can_retry'])
            self.assertFalse(list((self.root/'files').glob('**/*')))
            self.assertEqual(self.site.requests['/2.png', False], 0)

    async def test_no_real_image(self):
        self.gallery('empty', 'missing.png')
        async with self.client() as client:
            doc = await self.call(client, 'inspect_media', text=self.site.origin + '/custom')
            self.assertEqual(doc.get('code'), 'gallery', doc)
            self.assertFalse((self.root/'files').exists())
