"""只把已收进私有目录的普通文件交给本地媒体工具。强制解复用器，禁用网络协议。"""
import json
import math
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from app import ffmpeg_runner

from .runtime import NO_WINDOW, Problem

BAD_MEDIA = '收到的内容不是支持的完整媒体，或站点返回了网页。'
CHANGED = '资源、画质或音轨在解析后发生变化，已停止。请重新解析并选择。'
IMAGE_TYPES = {'jpg': 'mjpeg', 'png': 'png', 'webp': 'webp', 'gif': 'gif', 'avif': 'av1', 'heic': 'hevc'}
MAX_IMAGE = 32 * 1024**2


def demux(header):
    if header[4:8] in (b'ftyp', b'moov', b'free', b'mdat', b'styp'):
        return 'mov'
    if header.startswith(b'\x1a\x45\xdf\xa3'):
        return 'matroska'
    if len(header) >= 377 and header[0] == header[188] == header[376] == 0x47:
        return 'mpegts'
    if header.startswith(b'FLV'):
        return 'flv'
    if header.startswith(b'RIFF') and header[8:12] == b'WAVE':
        return 'wav'
    if header.startswith(b'OggS'):
        return 'ogg'
    if header.startswith(b'fLaC'):
        return 'flac'
    if header.startswith(b'ID3') or (len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224):
        return 'aac' if header[0] == 255 and header[1] & 6 == 0 else 'mp3'
    raise Problem('media', BAD_MEDIA)


def input_args(path, fmt=None):
    if not fmt:
        with path.open('rb') as f:
            fmt = demux(f.read(512))
    args = ['-protocol_whitelist', 'file', '-f', fmt]
    if fmt == 'mov':
        args += ['-enable_drefs', '0', '-use_absolute_path', '0']
    return [*args, '-i', str(path)]


def frame_rate(track):
    for field in ('avg_frame_rate', 'r_frame_rate'):
        try:
            value = float(Fraction(track.get(field) or '0'))
        except (ValueError, ZeroDivisionError, OverflowError, TypeError):
            continue
        if 0 < value <= 240:
            return round(value, 3)
    return 0


def probe(runtime, path, fmt=None):
    cmd = [runtime.binary('ffprobe'), '-v', 'error', '-max_alloc', '134217728',
           '-show_entries', 'stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate:'
                            'stream_disposition=attached_pic:format=duration',
           '-of', 'json', *input_args(path, fmt)]
    try:
        result = subprocess.run(cmd, capture_output=True, input=b'',
                                timeout=12, creationflags=NO_WINDOW)
        if result.returncode:
            raise Problem('media', BAD_MEDIA)
        data = json.loads(result.stdout)
        tracks = data['streams']
        video = next((s for s in tracks if s['codec_type'] == 'video'
                      and not s.get('disposition', {}).get('attached_pic')), {})
        audio = next((s for s in tracks if s['codec_type'] == 'audio'), {})
        duration = float(data.get('format', {}).get('duration') or 0)
        if not (video or audio) or not math.isfinite(duration) or duration < 0:
            raise Problem('media', BAD_MEDIA)
        if video and not (0 < video.get('width', 0) <= 16384 and 0 < video.get('height', 0) <= 16384):
            raise Problem('media', BAD_MEDIA)
        rate = frame_rate(video)
        return dict(width=video.get('width', 0), height=video.get('height', 0),
                    vcodec=video.get('codec_name', 'none'), acodec=audio.get('codec_name', 'none'),
                    duration=round(duration, 3), **({'fps': rate} if rate else {}))
    except subprocess.TimeoutExpired:
        raise Problem('timeout', '检查音视频轨道超时。') from None
    except (OSError, ValueError, KeyError, TypeError):
        raise Problem('media', BAD_MEDIA) from None


def sound_length(runtime, path):
    """声音那一轨自己有多长（秒）。MP4 写在轨道上，MKV、WebM 多半写在标签里，都没写就是 0"""
    cmd = [runtime.binary('ffprobe'), '-v', 'error', '-max_alloc', '134217728', '-select_streams', 'a:0',
           '-show_entries', 'stream=duration:stream_tags=DURATION', '-of', 'json', *input_args(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, input=b'', timeout=12, creationflags=NO_WINDOW).stdout
        track = json.loads(out)['streams'][0]
        if 'duration' in track:
            return float(track['duration'])
        hours, minutes, seconds = track['tags']['DURATION'].split(':')
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, subprocess.SubprocessError):
        return 0


def probe_bytes(runtime, data):
    with tempfile.NamedTemporaryFile(dir=runtime.home, suffix='.probe', delete_on_close=False) as f:
        f.write(data)
        f.close()
        return probe(runtime, Path(f.name))


def check_image(runtime, path):
    from app.core import sniff_ext

    with path.open('rb') as f:
        ext = sniff_ext(f.read(32))
    if ext not in IMAGE_TYPES:
        raise Problem('image', '网站未返回受支持的原图或封面。')
    fmt = 'mov' if ext in ('avif', 'heic') else 'image2pipe'
    meta = probe(runtime, path, fmt)
    if meta['vcodec'] != IMAGE_TYPES[ext] or meta['acodec'] != 'none':
        raise Problem('image', '图片内容与文件格式不符。')
    # 静态图片解复用器会填入默认帧率。不要把它当作视频帧率展示给用户。
    meta.pop('fps', None)
    if ext != 'gif':
        meta.pop('duration', None)
    # 仅能识别宽高的残缺 JPEG 也能通过探测。实际解码首帧到空输出，保留原文件字节。
    cmd = [runtime.binary('ffmpeg'), '-nostdin', '-hide_banner', '-v', 'error', '-xerror',
           '-abort_on', 'empty_output', '-threads', '1', '-max_alloc', '268435456',
           '-max_pixels', '64000000', '-err_detect', 'explode', *input_args(path, fmt),
           '-map', '0:v:0', '-frames:v', '1', '-f', 'null', '-']
    try:
        result = subprocess.run(cmd, timeout=15, input=b'', stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise Problem('timeout', '核对图片超时，未交付文件。') from None
    if result.returncode:
        raise Problem('image', '无法完整解码图片，已停止保存。')
    return ext, meta


def original_audio_ext(codec):
    if codec.startswith('pcm_'):
        return 'wav'
    return {'aac': 'm4a', 'alac': 'm4a', 'mp3': 'mp3', 'opus': 'opus', 'vorbis': 'ogg',
            'flac': 'flac'}.get(codec, 'mka')


def video_ext(vcodec, acodec):
    return ('mp4' if vcodec in ('h264', 'hevc', 'av1', 'mpeg4')
            and acodec in ('aac', 'none', 'alac', 'mp3', 'ac3', 'eac3') else 'mkv')


def render(runtime, paths, stage, option, progress, stopped):
    """原音轨只复制。视频根据编码选封装，不降画质、不以别的档位代替。"""
    sources = [probe(runtime, path) for path in paths]
    for expected, source in zip(option.get('_streams', []), sources):
        if any(expected.get(k) and expected[k] != source[k] for k in ('vcodec', 'acodec', 'width', 'height')):
            raise Problem('changed', CHANGED)
        if expected.get('quality') in (74, 116) and not 50 <= source.get('fps', 0) <= 65:
            raise Problem('changed', CHANGED)
        if expected.get('parts') and source['duration'] < expected['duration'] * .98 - .25:
            raise Problem('incomplete', '分片时长不足，已停止保存。')
    video, audio = sources[0], sources[-1]
    kind = option['kind']
    has_audio = audio['acodec'] != 'none'
    if (kind != 'video' or option['has_audio']) and not has_audio:
        raise Problem('no_audio', '源文件没有所选音轨，无法提取。')
    if kind == 'video':
        if video['vcodec'] == 'none' or any(option.get(k) and option[k] != video[k] for k in ('width', 'height')):
            raise Problem('changed', CHANGED)
        if has_audio != option['has_audio']:
            raise Problem('changed', CHANGED)
        ext = video_ext(video['vcodec'], audio['acodec'])
        mapping = ['-map', '0:V:0'] + (['-map', f'{len(paths)-1}:a:0'] if has_audio else [])
        codec = ['-c', 'copy']
    else:
        ext = 'mp3' if kind == 'mp3' else original_audio_ext(audio['acodec'])
        mapping = ['-map', '0:a:0', '-vn']
        convert = kind == 'mp3' and audio['acodec'] != 'mp3'
        codec = ['-c:a', 'libmp3lame', '-q:a', '0'] if convert else ['-c:a', 'copy']
    if option.get('output_format', ext) != ext:
        raise Problem('changed', CHANGED)
    name = {'video': '视频', 'audio': '原音轨', 'mp3': '音频'}[kind]
    dest = stage.ready / f'{name}.{ext}'
    # 一片一片的视频，各片的包编号常常各数各的，声音也会叠几十毫秒，播放没问题。-xerror 会把这种提醒当成失败
    inputs = [input_args(path) for path in paths]
    loose = any('mpegts' in args for args in inputs) or any(s.get('parts') for s in option.get('_streams', []))
    cmd = [str(runtime.binary('ffmpeg')), '-nostdin', '-hide_banner', '-v', 'error', *([] if loose else ['-xerror']),
           '-abort_on', 'empty_output', '-y', '-max_alloc', '268435456']
    for args in inputs:
        cmd += args
    cmd += [*mapping, '-map_metadata', '-1', '-map_chapters', '-1', *codec]
    for key, value in option.get('_tags', {}).items():
        cmd += ['-metadata', f'{key}={value}']
    if ext == 'mp3':
        cmd += ['-id3v2_version', '3']          # 2.3 版老播放器、资源管理器都认
    if ext in ('m4a', 'mp4'):
        cmd += ['-movflags', '+faststart', '-strict', 'unofficial']
    try:
        # 唯一允许写的目标是刚以 xb 独占创建并登记的空暂存文件。保留 Windows 句柄，
        # 防止转码期间被移走或替换。成品目录从不传给 FFmpeg。
        with stage.create(dest):
            ffmpeg_runner.run_ffmpeg(cmd, render_path=str(dest), duration=video['duration'],
                                     on_progress=progress, should_stop=stopped)
    except RuntimeError:
        raise Problem('conversion', 'FFmpeg 处理失败，请检查源文件是否完整及磁盘空间。') from None
    actual = probe(runtime, dest)
    if kind == 'video':
        if any(video[k] != actual[k] for k in ('vcodec', 'width', 'height')):
            raise Problem('changed', CHANGED)
        if option.get('_streams', [{}])[0].get('quality') in (74, 116) and not 50 <= actual.get('fps', 0) <= 65:
            raise Problem('changed', CHANGED)
    elif actual['vcodec'] != 'none':
        raise Problem('conversion', '成品仍有视频轨，已停止。')
    if actual['acodec'] != ('mp3' if kind == 'mp3' else audio['acodec']):
        raise Problem('changed', CHANGED)
    length = video['duration']
    if kind != 'video' and actual['duration'] < length * .98 - .25:
        length = sound_length(runtime, paths[-1])       # 只要声音：原来声音就比画面短的，不能算没下全
    if not actual['duration'] or actual['duration'] < length * .98 - .25:
        raise Problem('incomplete', '成品时长异常，已停止保存。')
    return dest, actual
