"""没有自带提问框的客户端用协议里的表单。没有预选下载项，选项和 questions 是同一份，返回值在服务端核对。"""
import re
from typing import Literal

from mcp.server.mcpserver import Elicit
from pydantic import ConfigDict, Field, create_model

from .questions import STOP, line, rows
from .runtime import Problem

ALL = '保存全部图片'
# 协议里表单的最外层没有标题。新版 Codex 见到多出来的字段就当用户关掉了表单，所以去掉 pydantic 自动加的
FORM = ConfigDict(json_schema_extra=lambda schema: schema.pop('title', None))


def gallery_menu(item):
    indices = item.get('available_images', range(1, item['image_count'] + 1))
    return {f'第 {i} 张': i for i in indices}


def choices(item):
    """选项 → start_download 的参数。图集只要其中几张的，表单里另有一格填序号"""
    return {STOP: None, **{line(r.name, r.detail): r.pick for r in rows(item)}}


def ask(ctx, item):
    caps = ctx.client_capabilities
    form = caps.elicitation if caps else None
    if not form or (form.form is None and form.url is not None):
        return None
    fields = {'choice': (Literal[tuple(choices(item))], Field(title='保存内容'))}
    count = item['image_count']
    partial = 'available_images' in item
    if 1 < count <= 24 and len(item['options']) == 1 and (ctx.protocol_version or '') >= '2025-11-25':
        entries = (STOP, *gallery_menu(item)) if partial else (STOP, *gallery_menu(item), ALL)
        hint = '仅列出已核实的原序号。' if partial else '选图片序号或单选“保存全部图片”。'
        fields = {'choice': (list[Literal[entries]], Field(title='图片（可多选）', max_length=count,
                             description=hint + '留空或勾选暂不下载时不保存。'))}
    elif count > 1:
        hint = '能下的有 ' + '、'.join(map(str, item['available_images'])) + '。' if partial else ''
        fields['numbers'] = (str, Field(default='', title='图片序号', max_length=420,
                                        description='只要其中几张的写在这里，比如 1、3。' + hint + '空着就是全部。'))
    schema = create_model('MediaSelection', __config__=FORM, **fields)
    note = item['notice'] + '。' if 'notice' in item else ''
    return Elicit(f'作品《{item["title"]}》。{note}选好提交就下载到本机，取消或选「暂不下载」不会下载。', schema)


def decode(item, data):
    if isinstance(data.choice, list):
        labels = data.choice
        if not labels or STOP in labels:
            return None
        menu = gallery_menu(item)
        if labels == [ALL] and 'available_images' not in item:
            indices = list(menu.values())
        elif len(set(labels)) != len(labels) or not all(label in menu for label in labels):
            raise Problem('images', '请选不重复的序号，或单独选择保存全部。')
        else:
            indices = [menu[label] for label in labels]
        return item['options'][0]['option_id'], indices, False
    pick = choices(item).get(data.choice)
    if not pick:
        return None
    indices, numbers = pick.get('images'), getattr(data, 'numbers', '').strip()
    if numbers:
        if indices is None:
            raise Problem('images', '所选内容不是图片，请检查序号。')
        if not re.fullmatch(r'[1-9][0-9]{0,2}(?:\s*[,，、]\s*[1-9][0-9]{0,2})*', numbers):
            raise Problem('images', '请填写逗号分隔的图片序号，比如 1、3。')
        indices = [int(x) for x in re.split('[,，、]', numbers)]
    return pick['option_id'], indices, pick.get('save_cover', False)
