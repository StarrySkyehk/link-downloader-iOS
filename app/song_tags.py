"""把歌名、歌手、专辑、歌词写进歌曲文件（汽水音乐）。电脑版、手机版都用，AI 助手只用 of()，由 FFmpeg 写。

播放器的列表认的是写在文件里的这些，不看文件名：不写的话歌手是「未知」，把歌挪到别处、发给别人，歌词也丢了。
- 歌词带着时间（LRC 的写法）放进「歌词」那一栏，本地播放器大多能跟着滚动。另存的 .lrc 照旧看「字幕」开关，这里不管它开没开；
- 声音一个字节也不动。写好的另存一份再换上去：磁盘满了、格式认不出来，歌还是好的，只是没有这些；
- 分成一段一段的 M4A（每段一个 moof，里面写着声音在文件的哪里）：前面写进歌词，后面的都往后挪，mutagen 只改第一段里的位置，
  放几秒以后全是杂音。改成每一段都改（install）。yt-dlp 往歌里嵌封面用的也是它，一样会坏，所以一开始就换上。
"""
import io
import re

from . import fsutil

PREVIEW = '（试听片段）'             # 要会员的歌只有一段试听，名字后面都带着这个，免得当成整首
FAILED = '歌名和歌词没能写进文件里，不影响播放'
_MP4 = {'title': '\xa9nam', 'artist': '\xa9ART', 'album': '\xa9alb', 'lyrics': '\xa9lyr'}


def of(info):
    """解析结果 → 要写的 {title, artist, album, lyrics}，没有的不列。不是汽水音乐的歌是空的"""
    if (info or {}).get('extractor_key') != 'QishuiTrack':
        return {}
    title, name = info.get('title') or '', info.get('track')
    tracks = (info.get('subtitles') or {}).get('歌词') or [{}]
    out = {'title': name + PREVIEW * title.endswith(PREVIEW) if name else title, 'artist': info.get('artist'), 'album': info.get('album'),
           'lyrics': re.sub(r'^\[(?:ti|ar|al):.*\]\n', '', tracks[0].get('data') or '', flags=re.M)}       # 歌名这些有自己的位置
    return {k: s for k, v in out.items() if isinstance(v, str) and (s := re.sub(r'[\x00-\x09\x0b-\x1f]', '', v))}


def install():
    from mutagen.mp4 import MP4Tags
    table, track = MP4Tags._MP4Tags__update_offset_table, MP4Tags._MP4Tags__update_tfhd

    def update(self, fileobj, atoms, delta, offset):
        if not delta:
            return
        for atom in atoms.atoms:
            if atom.name == b'moov':
                for name, fmt in ((b'stco', '>%dI'), (b'co64', '>%dQ')):
                    for a in atom.findall(name, True):
                        table(self, fileobj, fmt, a, delta, offset)
            elif atom.name == b'moof':
                for a in atom.findall(b'tfhd', True):
                    track(self, fileobj, a, delta, offset)
    MP4Tags._MP4Tags__update_offsets = update


def write(path, tags):
    """写进 .m4a / .mp3。写不了就抛错，原来的文件不动"""
    with open(path, 'rb') as f:
        song = io.BytesIO(f.read())
    _put(song, tags)
    with fsutil.atomic_writer(path, binary=True, unique=True) as out:
        out.write(song.getbuffer())


def _put(song, tags):
    head = song.read(12)
    song.seek(0)
    if head[4:8] == b'ftyp':
        from mutagen.mp4 import MP4
        from . import extractors
        extractors.install_once('moof', install)        # 重开软件接着做的，这时候还没用过 yt-dlp
        file = MP4(song)
        if file.tags is None:
            file.add_tags()
        for key, value in tags.items():
            file.tags[_MP4[key]] = [value]
        song.seek(0)
        file.save(song)
        return
    if head[:3] != b'ID3' and not (head[:1] == b'\xff' and head[1] & 0xe0 == 0xe0):
        raise ValueError('不是 M4A 也不是 MP3')
    from mutagen.id3 import ID3, TALB, TIT2, TPE1, USLT
    file = ID3(song) if head[:3] == b'ID3' else ID3()       # 转 MP3 时写进去的封面在里面，留着
    for frame, key in ((TIT2, 'title'), (TPE1, 'artist'), (TALB, 'album')):
        if key in tags:
            file.setall(frame.__name__, [frame(encoding=1, text=[tags[key]])])
    if 'lyrics' in tags:
        file.setall('USLT', [USLT(encoding=1, lang='und', desc='', text=tags['lyrics'])])
    file.update_to_v23()
    song.seek(0)
    file.save(song, v2_version=3)       # 2.3 版老播放器、资源管理器都认
