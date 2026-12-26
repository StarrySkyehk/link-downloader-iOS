"""仅测试进程。把虚构的站点作品请求转入自制素材，禁止连到真实平台。"""
import contextlib

from link_agent.network import Network
from link_agent.runtime import Problem

NOTE_ID = '1234567890abcdef12345678'
NOTE = f'https://www.xiaohongshu.com/explore/{NOTE_ID}'
DOUYIN = 'https://www.iesdouyin.com/share/video/987654321/'
KUAISHOU = 'https://www.kuaishou.com/short-video/test_media'
SHORT = 'https://v.douyin.com/test_media/'
XHS_SHORT = 'https://xhslink.com/a/test_media'
BILI_SHORT = 'https://b23.tv/test_media'
BILI = 'https://www.bilibili.com/opus/987654321'
SONG_SHORT = 'https://qishui.douyin.com/s/test_media/'
SONG = 'https://music.douyin.com/qishui/share/track?track_id=987654321&sec_sharer_id=sample-secret'
ROUTES = {DOUYIN: ('/douyin', DOUYIN), SHORT: ('/douyin', DOUYIN),
          XHS_SHORT: ('/xhs', NOTE), NOTE: ('/xhs', NOTE), KUAISHOU: ('/ks', KUAISHOU),
          BILI_SHORT: ('/bili-short', BILI), BILI: ('/bili', BILI), SONG_SHORT: ('/song', SONG),
          **{f'https://media.example.org/{i}.png': (f'/{i}.png', f'https://media.example.org/{i}.png')
             for i in (1, 2, 3)}}


def install(origin):
    open_real = Network.open

    @contextlib.contextmanager
    def open_sample(self, url, **kwargs):
        self.valid(url)
        if url in ROUTES:
            route, location = ROUTES[url]
            with open_real(self, origin + route, **kwargs) as (response, _):
                yield response, location
        elif url.startswith(origin + '/'):
            with open_real(self, url, **kwargs) as result:
                yield result
        else:
            raise Problem('test_site', '测试入口禁止对外联网。')

    Network.open = open_sample
