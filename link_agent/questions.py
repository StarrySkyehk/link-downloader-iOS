"""把能存的内容写成现成的选项，让用户直接点，不用记编号。

AI 工具自带提问框的：ask 是那个框的参数，原样传过去就行；answers 说每个选项对应哪几次 start_download。
各家的框不一样：Claude Code 一问 2 到 4 个选项，每个带一句说明；Codex 的选项只有一行字，个数不限。
没有提问框的用协议自带的表单（见 forms），选项是同一份。"""
import re
from collections import Counter
from typing import NamedTuple

CLAUDE, CODEX = 'claude-code', 'codex-mcp-client'       # 连上来时自报的名字
ROOM = {CLAUDE: 4}
PLENTY = 9              # 不限个数的也别太多，看不过来
MINOR = 30              # 视频里次一等的原音轨：表单里列，提问框里不占地方
STOP = '暂不下载'
WAIT_MS = 25 * 60_000   # 解析结果半小时过期，等到快过期为止

FIRST = ('用户已经说清要存哪一种的，不用问，直接用 start_download 提交。只想看信息的，列出来就停。'
         '其余情况，现在就让用户自己点：')
SUBMIT = ('收到回答后，把 answers 里同名那一项的每一组都交给 start_download（inspection_id 用这次的，confirmed 传 true），空的就是不下载。'
          '用户自己写的要求，对照 items 里的 options 提交，对不上再问。跳过、关掉都不下载，说一声就停。'
          '过期了就重新解析一次，同名的选项还在就直接提交，不用再问。')
STEPS = {
    CLAUDE: '调用 AskUserQuestion，参数原样传 ask，不改字、不编号。没有这个工具就调用 choose_download。',
    CODEX: ('调用 request_user_input_async，参数原样传 ask，不改字、不编号。这个问题必须等到回答：'
            f'问完马上调用一次 clock.sleep，duration_ms 传 {WAIT_MS}。先不要结束这一轮，也不要另外回话，这一轮一结束选项就消失了。'
            '等完还没有回答，就把 reply 原样作为这一轮的回答发出去，一字不改，前后不加话，用户回来还能点。'
            '没有这个提问工具就调用 choose_download。'),
}
OTHERS = '有能让用户点选项的提问工具就用它，问题和选项照抄 ask。没有就调用 choose_download 弹出选择表单。'
TYPED = '把 reply 原样作为这一轮的回答发出去，一字不改，前后不加别的话，然后等用户选。'


class Row(NamedTuple):
    rank: int       # 放不下时先留小的
    short: str      # 没放下的，问题里提一句时叫什么
    name: str
    detail: str
    pick: dict      # start_download 的参数


def _clock(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'


def _size(count):
    mega = max(count / 2**20, .1)
    return f'{mega / 1024:.1f} GB' if mega >= 1024 else f'{mega:.0f} MB' if mega >= 100 else f'{mega:.1f} MB'


def _detail(option, *notes):
    label, ext = option['label'], option['output_format'].upper()
    found = re.search(r'(?:约 )?[\d.]+ [KMG]B', label)      # 没给准数的，标签里可能有估出来的
    size = _size(option['source_bytes']) if option.get('source_bytes') else found[0] if found else ''
    if option['kind'] == 'video':
        codec = next((c for c in ('H.265', 'AV1') if c in label), '')       # 这两种有的电脑放不了
        notes = (*notes, ext if ext != 'MP4' else '', codec and codec + ' 编码')
    else:
        rate = re.search(r'\d+ kbps', label)
        notes = (*notes, ext, rate[0] if rate else '')
    return '，'.join(x for x in (*notes, size) if x)


def _tag(option):
    """1080p60 → 1080P 60 帧。B站的本来就是档位名"""
    tag = option['label'].partition(' · ')[0]
    return re.sub(r'(\d{3,4})p(\d*)', lambda m: f'{m[1]}P' + (f' {m[2]} 帧' if m[2] else ''), tag)


def rows(item, singles=False):
    """这个作品能怎么存，推荐的排第一。singles：图集再列几个「只要第几张」"""
    out = []

    def add(rank, short, name, detail, option, **more):
        if any(name == r.name for r in out):        # 同一种有好几个，把不同的地方写进名字里
            name, detail = f'{name}，{detail}', ''
        if all(name != r.name for r in out):
            out.append(Row(rank, short, name, detail, dict(item_id=item['item_id'], option_id=option['option_id'], **more)))

    pictures, videos, sounds, mp3, covers = ([o for o in item['options'] if o['kind'] == kind]
                                             for kind in ('gallery', 'video', 'audio', 'mp3', 'cover'))
    for o in pictures:
        count = item['image_count']
        usable = item.get('available_images') or list(range(1, count + 1))
        if count == 1:
            add(0, '', '保存这张图片', '只有这一张', o, images=[1])
            continue
        add(0, '', f'全部 {count} 张图片' if len(usable) == count else f'能下的 {len(usable)} 张图片', '按原来的顺序', o, images=usable)
        for i in usable[:3 if len(usable) <= 3 else 1] if singles and len(usable) > 1 else ():
            add(4 + i, '', f'只要第 {i} 张', '别的不存', o, images=[i])
    # 推荐的不用 HDR：普通屏幕放出来发灰，杜比视界还会偏色
    hdr = [o for o in videos if re.search('HDR|HLG|DV|杜比', _tag(o))]
    plain = [o for o in videos if o not in hdr]
    videos = plain[:1] + hdr + plain[1:]
    # 除了最高的，再留一个小一些的：4K 的给 1080P，不是 2K
    smaller = next((o for o in plain[1:] if 0 < o['quality'] <= 1080 and o['quality'] < plain[0]['quality']), None)
    for i, o in enumerate(videos):
        tag = _tag(o)
        name = tag if tag.endswith('视频') else tag + ' ' * tag[-1:].isascii() + '视频'
        note = '要能放 HDR 的屏幕' if o in hdr else '最高画质' if i == 0 and len(videos) > 1 else ''
        add(0 if i == 0 else 1 if o is smaller else 5 if o in hdr else 10 + i, tag,
            name + ('' if o['has_audio'] else '，没有声音'), _detail(o, note), o)
    only = '只要声音，' if out else ''
    tracks = [((MINOR if i else 20) if only else 10 * bool(i) + i, '原音轨', only + '原音轨', _detail(o), o) for i, o in enumerate(sounds)]
    tracks[0 if only else len(tracks):0] = [(2, 'MP3', only + '转成 MP3', '哪里都能放', o) for o in mp3]
    for track in tracks:
        add(*track)
    for o in covers:
        for main in (videos or sounds)[:1]:
            add(3, '带封面的', out[0].name + ' + 封面图片', '另外存一张封面', main, save_cover=True)
        add(21, '封面图片', '只要封面图片', '别的不存', o)
    return out


def _one(item, room):
    every = [r for r in rows(item, singles=True) if r.rank != MINOR]
    keep = sorted(sorted(range(len(every)), key=lambda i: every[i].rank)[:room])
    count = item['image_count']
    about = [item['platform'], f'{count} 张图片' if count > 1 else _clock(item['duration_seconds']) if item['duration_seconds'] else '']
    title = f'《{item["title"]}》（{"，".join(x for x in about if x)}）要保存哪一种？'
    if item.get('notice'):
        title = item['notice'] + '。' + title
    if count > 1:
        title += '只要其中几张的，直接写序号，比如 1、3。'
        if 'available_images' in item:
            title += '有的图片没能核实，下不了。'
    rest = Counter(r.short for i, r in enumerate(every) if r.short and i not in keep)
    if rest:
        names = '、'.join(k if n == 1 else f'{n} 种{k}' for k, n in rest.items())
        title += '没列出来的还有' + ' ' * names[0].isascii() + names + '，直接写就行。'
    return title, [(every[i].name, every[i].detail, [every[i].pick]) for i in keep]


def _many(items, room):
    links = [i.get('link_index', 1) for i in items]
    best = [rows(i)[0] for i in items]
    out, clips = [(f'全部 {len(items)} 个', '都存最高画质', [r.pick for r in best])], []
    for number, (item, r) in enumerate(zip(items, best), 1):
        where = f'第 {number} 个'
        if len(set(links)) > 1:         # 前面有链接没解析出来时，也要对得上用户发的顺序
            where = f'第 {item["link_index"]} 个链接' + (f'的第 {item["position"]} 个' if links.count(item['link_index']) > 1 else '')
        if 'notice' in item:
            clips.append(where)
        name = item['title'] if len(item['title']) <= 24 else item['title'][:24] + '…'
        out.append((f'{where}《{name}》', '，'.join(x for x in ('只有一段试听' * ('notice' in item), r.name, r.detail) if x), [r.pick]))
    title = f'找到 {len(items)} 个作品，要下载哪些？想要别的清晰度，或者只要声音，直接写，比如「第 2 个只要声音」。'
    if clips:           # 选项会列不全，点「全部」之前也要看得到
        title += f'{"、".join(clips)}是会员歌，只有一段试听。'
    if len(out) > room:
        title += f'下面没列全，一共 {len(items)} 个，后面的写序号。'
    return title, out[:room]


def line(name, detail):
    return f'{name}（{detail}）' if detail else name


def prepare(items, client):
    """给解析结果配上现成的提问。client 是客户端自报的名字，不认识的给通用的写法。
    ask 给提问工具，answers 说点了以后交什么，reply 是没有框可弹时直接写在回答里的。"""
    room = ROOM.get(client, PLENTY)
    title, options = _one(items[0], room) if len(items) == 1 else _many(items, room)
    if len(options) == 1:
        options.append((STOP, '什么也不存', []))
    lines = [line(name, detail) for name, detail, _ in options]
    answers = {name if client == CLAUDE else text: picks for text, (name, _, picks) in zip(lines, options)}
    reply = title + '\n\n' + '\n'.join(f'{i}. {text}' for i, text in enumerate(lines, 1))
    if client == CLAUDE:
        ask = dict(questions=[dict(question=title, header='保存内容', multiSelect=len(items) > 1,
                                   options=[dict(label=name, description=detail or name) for name, detail, _ in options])])
    elif client == CODEX:
        ask = dict(questions=[dict(title=title, options=lines)])
        # 桌面版认得外面这一层，会显示成能点的卡片，这一轮结束了也还在。别处看到的就是编号列表
        reply = f':::question_for_user\n{reply}\n:::'
    else:
        ask = dict(question=title, options=lines)
    return dict(ask=ask, answers=answers, reply=reply)


def next_step(client):
    return FIRST + STEPS.get(client, OTHERS) + SUBMIT
