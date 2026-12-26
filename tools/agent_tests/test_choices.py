"""给 AI 工具自带提问框的现成选项，协议表单的多选、没有默认值和旧协议降级。"""
import asyncio
import itertools
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mcp import Client
from mcp_types import ElicitResult, Implementation

from link_agent import forms, questions, server
from link_agent.server import BLINK
from link_agent.store import Store

from .fixture import streams
from .test_mcp import Harness


def work(*options, **more):
    """一个作品。options：(种类, 标签, 其他)"""
    names = itertools.count(1)
    return dict(dict(item_id='m1', title='合成', platform='网页', duration_seconds=65.4, cover_available=False, image_count=0), **more,
                options=[dict(dict(option_id=f'o{next(names)}', kind=kind, label=label, output_format='mp4', has_audio=True, quality=0), **extra)
                         for kind, label, extra in options])


def video(tag, size, quality, **more):
    return 'video', f'{tag} · MP4 · 16×9 · {more.pop("codec", "H.264")} · {size}', dict(quality=quality, **more)


SOUND = [('audio', f'原音轨 · AAC · M4A · {rate} kbps · 不重新编码', dict(output_format='m4a', source_bytes=rate * 2**14)) for rate in (192, 128)]
MP3, COVER = ('mp3', '转成 MP3 · 仅声音', dict(output_format='mp3')), ('cover', '只保存封面', {})


class Questions(TestCase):
    """选项写得对不对、够不够清楚，点了以后对应的是不是那一个"""

    def rows(self, item):
        return [(r.name, r.detail, r.pick['option_id']) for r in questions.rows(item)]

    def test_video(self):
        item = work(video('1080p60', '40.0 MB', 1080, source_bytes=300 * 2**20), video('720p', '7.7 MB', 720, codec='AV1'),
                    video('480p', '约 3.1 MB', 480, has_audio=False, output_format='webm'), *SOUND, MP3, COVER, cover_available=True)
        self.assertEqual(self.rows(item), [
            ('1080P 60 帧视频', '最高画质，300 MB', 'o1'), ('720P 视频', 'AV1 编码，7.7 MB', 'o2'),
            ('480P 视频，没有声音', 'WEBM，约 3.1 MB', 'o3'), ('只要声音，转成 MP3', '哪里都能放', 'o6'),
            ('只要声音，原音轨', 'M4A，192 kbps，3.0 MB', 'o4'), ('只要声音，原音轨，M4A，128 kbps，2.0 MB', '', 'o5'),
            ('1080P 60 帧视频 + 封面图片', '另外存一张封面', 'o1'), ('只要封面图片', '别的不存', 'o7')])
        doc = questions.prepare([item], questions.CLAUDE)
        reply = doc['reply']
        ask, = doc['ask']['questions']
        self.assertEqual(ask['question'], '《合成》（网页，1:05）要保存哪一种？没列出来的还有 480P、原音轨、封面图片，直接写就行。')
        self.assertEqual([o['label'] for o in ask['options']], ['1080P 60 帧视频', '720P 视频', '只要声音，转成 MP3', '1080P 60 帧视频 + 封面图片'])
        self.assertIs(ask['multiSelect'], False)
        self.assertEqual(doc['answers']['1080P 60 帧视频 + 封面图片'], [dict(item_id='m1', option_id='o1', save_cover=True)])
        doc = questions.prepare([item], questions.CODEX)
        ask, = doc['ask']['questions']
        self.assertEqual(set(ask), {'title', 'options'})
        self.assertEqual(ask['title'], '《合成》（网页，1:05）要保存哪一种？')
        self.assertEqual(ask['options'][:2], ['1080P 60 帧视频（最高画质，300 MB）', '720P 视频（AV1 编码，7.7 MB）'])
        self.assertEqual([o for o in ask['options'] if '原音轨' in o], ['只要声音，原音轨（M4A，192 kbps，3.0 MB）'])      # 次一等的不占地方
        self.assertEqual(ask['options'], list(doc['answers']))
        listed = [f'{i}. {text}' for i, text in enumerate(ask['options'], 1)]
        self.assertEqual(doc['reply'].splitlines(), [':::question_for_user', ask['title'], '', *listed, ':::'])
        self.assertTrue(reply.startswith('《合成》') and ':::' not in reply)

    def test_hdr_is_offered_but_not_first(self):
        """普通屏幕放 HDR 发灰，杜比视界会偏色：排第一的、带封面的都用普通的那个"""
        item = work(video('杜比视界 4K', '900 MB', 2160, codec='H.265'), video('HDR 真彩 4K', '800 MB', 2160), video('4K 超高清 120帧', '700 MB', 2160),
                    video('1080P 高码率', '40 MB', 1080), video('1080P', '18 MB', 1080), COVER, cover_available=True)
        names = [name for name, _, _ in self.rows(item)]
        self.assertEqual(names[:4], ['4K 超高清 120帧视频', '杜比视界 4K 视频', 'HDR 真彩 4K 视频', '1080P 高码率视频'])
        self.assertEqual(names[-2], '4K 超高清 120帧视频 + 封面图片')
        self.assertIn('要能放 HDR 的屏幕', self.rows(item)[1][1])
        short = [o['label'] for o in questions.prepare([item], questions.CLAUDE)['ask']['questions'][0]['options']]
        self.assertEqual(short, ['4K 超高清 120帧视频', '杜比视界 4K 视频', '1080P 高码率视频', '4K 超高清 120帧视频 + 封面图片'])
        only = work(video('1080p HDR', '18 MB', 1080))
        self.assertEqual(self.rows(only), [('1080P HDR 视频', '要能放 HDR 的屏幕，18 MB', 'o1')])

    def test_sound_only(self):
        item = work(SOUND[0], MP3, COVER, cover_available=True)
        self.assertEqual([(n, o) for n, _, o in self.rows(item)],
                         [('原音轨', 'o1'), ('转成 MP3', 'o2'), ('原音轨 + 封面图片', 'o1'), ('只要封面图片', 'o3')])
        two = questions.prepare([work(*SOUND, MP3)], questions.CODEX)
        self.assertEqual(list(two['answers']), ['原音轨（M4A，192 kbps，3.0 MB）', '原音轨，M4A，128 kbps，2.0 MB', '转成 MP3（哪里都能放）'])

    def test_pictures(self):
        gallery = ('gallery', '图片', {})
        doc = questions.prepare([work(gallery, *SOUND[:1], MP3, image_count=9)], questions.CLAUDE)
        ask, = doc['ask']['questions']
        self.assertIn('9 张图片', ask['question'])
        self.assertIn('写序号', ask['question'])
        self.assertEqual(doc['answers']['全部 9 张图片'], [dict(item_id='m1', option_id='o1', images=list(range(1, 10)))])
        self.assertEqual(list(doc['answers'])[1:], ['只要第 1 张', '只要声音，转成 MP3', '只要声音，原音轨'])
        doc = questions.prepare([work(gallery, image_count=3, available_images=[1, 3])], questions.CODEX)
        self.assertEqual([p['images'] for p, in doc['answers'].values()], [[1, 3], [1], [3]])
        self.assertIn('没能核实', doc['ask']['questions'][0]['title'])
        for images in (dict(image_count=1), dict(image_count=5, available_images=[4])):
            doc = questions.prepare([work(gallery, **images)], questions.CLAUDE)      # 一问至少两个选项
            picture, stop = doc['answers'].values()
            self.assertEqual((picture[0]['images'], stop), (images.get('available_images', [1]), []))
        self.assertEqual(list(forms.choices(work(gallery, *SOUND[:1], image_count=5, available_images=[4]))),
                         ['暂不下载', '能下的 1 张图片（按原来的顺序）', '只要声音，原音轨（M4A，192 kbps，3.0 MB）'])

    def test_several_works(self):
        """几个作品一次问完。链接有没解析出来的，序号还是用户发的顺序"""
        works = [work(video('720p', '7 MB', 720), item_id=f'm{i}', title='很长的标题' * 6, link_index=link, position=pos)
                 for i, link, pos in ((1, 1, 1), (2, 3, 1), (3, 3, 2))]
        doc = questions.prepare(works, questions.CLAUDE)
        ask, = doc['ask']['questions']
        self.assertIs(ask['multiSelect'], True)
        self.assertEqual([k.partition('《')[0] for k in doc['answers']], ['全部 3 个', '第 1 个链接', '第 3 个链接的第 1 个', '第 3 个链接的第 2 个'])
        self.assertEqual([p['item_id'] for p in doc['answers']['全部 3 个']], ['m1', 'm2', 'm3'])
        self.assertTrue(all(len(k) < 50 for k in doc['answers']))
        many = [dict(works[0], item_id=f'm{i}', link_index=1) for i in range(12)]
        for client, room in ((questions.CLAUDE, 4), (questions.CODEX, 9), ('other', 9)):
            doc = questions.prepare(many, client)
            self.assertEqual(len(doc['answers']), room)
            self.assertEqual(len(next(iter(doc['answers'].values()))), 12)
            title = doc['ask'].get('question') or next(iter(doc['ask']['questions'][0].values()))
            self.assertIn('一共 12 个', title)

    def test_preview_only_song_is_named_up_front(self):
        """会员歌只有一段试听：排在后面、选项里列不到的，问题里也要点名，不能点了「全部」才知道"""
        song = dict(work(*SOUND, MP3), notice='只有一段试听：1:00（整首 3:20）')
        for client in (questions.CLAUDE, questions.CODEX, 'other'):
            asked = questions.prepare([work(*SOUND, MP3)] * 9 + [song], client)['ask']
            self.assertIn('第 10 个是会员歌，只有一段试听', str(asked))
            self.assertIn(song['notice'], str(questions.prepare([song], client)['ask']))
            self.assertNotIn('试听', str(questions.prepare([work(*SOUND, MP3)] * 9, client)))

    def test_same_looking_choices_stay_apart(self):
        item = work(video('720p', '7.7 MB', 720), video('720p', '9.9 MB', 720), video('720p', '9.9 MB', 720))
        names = [name for name, _, _ in self.rows(item)]
        self.assertEqual(names, ['720P 视频', '720P 视频，9.9 MB'])


class Compatibility(TestCase):
    def test_legacy_fallback_all(self):
        item = dict(options=[dict(kind='gallery', option_id='one', label='图片')], image_count=100, item_id='m1',
                    title='合成', cover_available=False)
        _, pictures = forms.choices(item)
        self.assertEqual(forms.decode(item, SimpleNamespace(choice=pictures, numbers='')), ('one', list(range(1, 101)), False))
        self.assertEqual(forms.decode(item, SimpleNamespace(choice=pictures, numbers='3、1')), ('one', [3, 1], False))
        self.assertIsNone(forms.decode(item, SimpleNamespace(choice=questions.STOP, numbers='1')))


class Choices(Harness):
    def named(self, name, **kwargs):
        return self.client(client_info=Implementation(name=name, version='1'), **kwargs)

    async def click(self, client, doc, label):
        """用户点了某个选项：answers 里同名那一项的每一组都交上去"""
        picks = next(picks for text, picks in doc['answers'].items() if text.partition('（')[0] == label)
        return [await self.finished(client, await self.call(client, 'start_download', inspection_id=doc['inspection_id'], confirmed=True, **pick))
                for pick in picks]

    async def test_click_in_the_tools_own_question_box(self):
        """AI 工具自带提问框：参数照抄 ask，点了哪个就按 answers 提交，存下来的就是点的那个"""
        for name, tool, label in ((questions.CODEX, 'request_user_input_async', '720P 视频'),
                                  (questions.CLAUDE, 'AskUserQuestion', '1080P 视频 + 封面图片')):
            for mode in ('legacy', '2026-07-28'):
                with self.subTest(name=name, mode=mode):
                    async with self.named(name, mode=mode) as client:
                        doc = await self.inspect(client, '/video')
                        self.assertIn(tool, doc['next_step'])
                        self.assertEqual('reply' in doc, name == questions.CODEX)       # 它的框会自己消失，另外给一份能一直点的
                        ask, = doc['ask']['questions']
                        self.assertIn('《自制风景》', ask.get('title') or ask['question'])
                        self.assertEqual([o if isinstance(o, str) else o['label'] for o in ask['options']], list(doc['answers']))
                        (video, *cover), = await self.click(client, doc, label)
                        self.assertEqual(streams(video)['streams'][0]['height'], int(label[:-1].partition('P')[0]))
                        self.assertEqual([c.read_bytes() for c in cover], [self.site.media['/1.png']] * ('封面' in label))

    async def test_several_works_in_one_click(self):
        async with self.named(questions.CLAUDE) as client:
            doc = await self.inspect(client, '/two')
            (scene,), (silent,) = await self.click(client, doc, '全部 2 个')
            self.assertEqual([streams(p)['streams'][0]['height'] for p in (scene, silent)], [1080, 360])
            self.assertNotEqual(scene.parent, silent.parent)
            second = next(text for text in doc['answers'] if text.startswith('第 2 个'))
            again, = doc['answers'][second]
            job = await self.call(client, 'start_download', inspection_id=doc['inspection_id'], confirmed=True, **again)
            self.assertTrue(job['duplicate'])           # 又勾了「全部」又勾了其中一个，不会下两遍

    async def test_form_offers_the_same_choices(self):
        """没有自带提问框的 AI 工具：表单里列的和提问框里的是同一份，第一项是「暂不下载」，没有默认值"""
        menus = []

        async def answer(ctx, params):
            field = params.requested_schema['properties']['choice']
            self.assertNotIn('default', field)
            menus.append(field['enum'])
            return ElicitResult(action='accept', content={'choice': field['enum'][0]})

        async with self.client(elicitation_callback=answer) as client:
            offer = await self.inspect(client, '/video')
            item, = offer['items']
            self.assertIn('choose_download', offer['next_step'])
            args = dict(inspection_id=offer['inspection_id'], item_id=item['item_id'])
            reply = await self.call(client, 'choose_download', **args)
            self.assertEqual(reply['status'], 'not_submitted')
            self.assertEqual(reply['reason'], 'no_download')
            self.assertIn('暂不下载', reply['message'])
            self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
        (stop, *entries), = menus
        self.assertEqual(stop, questions.STOP)
        self.assertEqual(entries, offer['ask']['options'])
        self.assertEqual(entries, list(offer['answers']))
        self.assertEqual({pick['option_id'] for pick, in offer['answers'].values()}, {o['option_id'] for o in item['options']})
        async with self.client(mode='legacy') as plain:
            fallback = await self.call(plain, 'choose_download', **args)
            self.assertEqual(fallback['status'], 'awaiting_choice')
            self.assertEqual(fallback['answers'], offer['answers'])
            self.assertEqual(fallback['reply'].splitlines()[2:], [f'{i}. {text}' for i, text in enumerate(entries, 1)])
            self.assertFalse((self.root/'files').exists())

    async def test_declined_form(self):
        async def decline(ctx, params):
            await asyncio.sleep(BLINK + .1)         # 人看见了，点了关闭
            return ElicitResult(action='decline')

        async with self.client(mode='legacy', elicitation_callback=decline) as client:
            offer = await self.inspect(client, '/two')
            silent, = offer['items'][1]['options']
            self.assertIn('无音轨', silent['label'])
            reply = await self.call(client, 'choose_download', inspection_id=offer['inspection_id'],
                                    item_id=offer['items'][1]['item_id'])
            self.assertEqual(reply['status'], 'not_submitted')
            self.assertEqual(reply['reason'], 'form_closed')
            self.assertIn('直接回复', reply['message'])
            self.assertEqual(reply['choices'], [r.name for r in questions.rows(offer['items'][1])])        # 手机上的表单可能看不到选项
            self.assertIn('视频，没有声音', reply['choices'][0])
            self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])

    async def test_form_refused_before_anyone_could_see_it(self):
        """Codex 开着「完全访问」时不弹选择表单，马上替用户回「拒绝」。原来就当用户不想下，停在那里；
        现在把选项写在回答里，选一个就能下。人自己关掉的照旧算不下（两种协议都一样）"""
        waits = []

        async def answer(ctx, params):
            wait, action = waits.pop(0)
            await asyncio.sleep(wait)
            return ElicitResult(action=action)

        for mode in ('legacy', '2026-07-28'):
            with self.subTest(mode=mode):
                async with self.named(questions.CODEX, mode=mode, elicitation_callback=answer) as client:
                    offer = await self.inspect(client, '/video')
                    item, = offer['items']
                    args = dict(inspection_id=offer['inspection_id'], item_id=item['item_id'])
                    waits[:] = [(0, 'decline'), (BLINK + .1, 'cancel'), (0, 'cancel')]
                    for expected in ('awaiting_choice', 'not_submitted', 'awaiting_choice'):
                        reply = await self.call(client, 'choose_download', **args)
                        self.assertEqual(reply['status'], expected, reply)
                    self.assertEqual(reply['answers'], offer['answers'])
                    self.assertIn('没有给用户看到', reply['message'])
                    self.assertIn('reply', reply['message'])
                    self.assertTrue(reply['reply'].startswith(':::question_for_user\n《自制风景》'))
                    self.assertEqual((await self.call(client, 'recent_downloads'))['jobs'], [])
                    self.assertFalse((self.root/'files').exists())

    async def test_offer_expires_while_selecting(self):
        async def answer(ctx, params):
            label = next(v for v in params.requested_schema['properties']['choice']['enum'] if '1080P' in v)
            self.execute('UPDATE offers SET expires=0')
            return ElicitResult(action='accept', content={'choice': label})

        for mode in ('legacy', '2026-07-28'):
            with self.subTest(mode=mode):
                async with self.client(mode=mode, elicitation_callback=answer) as client:
                    doc = await self.inspect(client)
                    outcome = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                              item_id=doc['items'][0]['item_id'])
                    self.assertEqual(outcome.get('code'), 'expired', outcome)
                    self.assertFalse((await self.call(client, 'recent_downloads'))['jobs'])
                    self.assertFalse((self.root/'files').exists())

    async def test_form_left_open_for_a_while(self):
        """选择框放了十几分钟再选：解析结果写的是 30 分钟有效，都要算数。过了 30 分钟，两种协议都用中文说过期"""
        real, ahead = time.time, 0

        async def answer(ctx, params):
            nonlocal ahead
            ahead = minutes * 60
            label = next(v for v in params.requested_schema['properties']['choice']['enum'] if '1080P' in v)
            return ElicitResult(action='accept', content={'choice': label})

        for mode in ('legacy', '2026-07-28'):
            for minutes, expected in ((11, None), (29, None), (31, 'expired')):
                with self.subTest(mode=mode, minutes=minutes):
                    ahead = 0
                    async with self.client() as client:
                        doc = await self.inspect(client)
                    with patch('time.time', lambda: real() + ahead), patch.object(server, 'handoff', lambda store, key: store.status(key)):
                        async with Client(server.make_server(Store(self.runtime)), mode=mode, elicitation_callback=answer) as client:
                            reply = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
                    self.assertEqual(reply.get('code'), expected, reply)

    async def test_conversation_closes_with_unanswered_form(self):
        showing = asyncio.Event()

        async def unanswered(ctx, params):
            showing.set()
            await asyncio.Event().wait()

        async with self.client(mode='legacy', elicitation_callback=unanswered) as client:
            doc = await self.inspect(client)
            request = asyncio.create_task(self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                                    item_id=doc['items'][0]['item_id']))
            await asyncio.wait_for(showing.wait(), timeout=8)
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
        async with self.client() as restored:
            self.assertFalse((await self.call(restored, 'recent_downloads'))['jobs'])
            self.assertEqual(self.site.requests['/high.mp4', False], 0)
            self.assertFalse((self.root/'files').exists())

    async def test_client_returns_a_choice_outside_the_list(self):
        async def invalid(ctx, params):
            return ElicitResult(action='accept', content={'choice': 'sample-secret'})

        async with self.client(mode='legacy', elicitation_callback=invalid) as client:
            doc = await self.inspect(client)
            async with asyncio.timeout(14):
                reply = await self.call(client, 'choose_download', inspection_id=doc['inspection_id'],
                                        item_id=doc['items'][0]['item_id'])
            self.assertIn(reply['status'], ['error', 'not_submitted'])
            self.assertFalse((await self.call(client, 'recent_downloads'))['jobs'])
            self.assertFalse((self.root/'files').exists())

    async def test_multiple_images_no_default(self):
        actions = ['none', 'first', 'subset', 'all']

        async def select(ctx, params):
            schema = params.requested_schema['properties']['choice']
            self.assertEqual(schema.get('type'), 'array')
            self.assertNotIn('default', schema)
            values = schema['items']['enum']
            self.assertIn('暂不下载', values[0])
            action = actions.pop(0)
            picked = {'none': [], 'first': [values[0]], 'subset': [values[1], values[3]],
                      'all': [next(v for v in values if '全部' in v)]}
            return ElicitResult(action='accept', content={'choice': picked[action]})

        async with self.client(elicitation_callback=select) as client:
            doc = await self.inspect(client, '/pictures')
            args = dict(inspection_id=doc['inspection_id'], item_id=doc['items'][0]['item_id'])
            for _ in range(2):
                self.assertEqual((await self.call(client, 'choose_download', **args))['status'], 'not_submitted')
            self.assertFalse((self.root/'files').exists())
            for indexes in [[1, 3], [1, 2, 3]]:
                paths = await self.finished(client, await self.call(client, 'choose_download', **args))
                self.assertEqual([p.read_bytes() for p in paths], [self.site.media[f'/{n}.png'] for n in indexes])
                direct = self.choice(doc, 'gallery')
                again = await self.call(client, 'start_download', **direct, images=indexes)
                self.assertTrue(again['duplicate'])
            self.assertFalse(actions)

    async def test_cancel_during_wait_on_same_client(self):
        async with self.client() as client:
            doc = await self.inspect(client, '/delay')
            job = await self.call(client, 'start_download', **self.choice(doc))
            await self.wait_some_bytes(client, job)
            wait = asyncio.create_task(self.call(client, 'get_status', job_id=job['job_id'], wait_seconds=20))
            await asyncio.sleep(.2)
            async with asyncio.timeout(5):
                stop = await self.call(client, 'cancel_download', job_id=job['job_id'])
                self.assertIn(stop['status'], ('canceling', 'canceled'))
                self.assertEqual((await wait)['status'], 'canceled')
            self.assertFalse(list((self.root/'files').glob('**/*')))
