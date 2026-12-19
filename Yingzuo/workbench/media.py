"""Local media operations and bounded CPU exports, independent of any model."""
import json
import math
import re
import subprocess
import time
import os
import shutil
from pathlib import Path
from PIL import Image

def find_ffmpeg():
    configured = os.environ.get('WORKBENCH_FFMPEG')
    if configured:
        return Path(configured).expanduser().resolve()
    try:
        import imageio_ffmpeg
        return Path(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError):
        return Path(shutil.which('ffmpeg') or 'ffmpeg')


FF = find_ffmpeg()


def run(args, timeout=600, *, cancel=None):
    command = [str(FF), '-hide_banner', '-nostdin', *map(str, args)]
    if cancel is not None:
        started = time.monotonic()
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8', errors='replace',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            while True:
                if cancel.is_set() or time.monotonic() - started > timeout:
                    process.kill()
                    process.communicate()
                    raise ValueError('视频处理已中断。' if cancel.is_set() else '视频处理超时。')
                try:
                    stdout, stderr = process.communicate(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
            result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    else:
        result = subprocess.run(command,
                            capture_output=True, timeout=timeout, encoding='utf-8', errors='replace',
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError('媒体处理失败：' + result.stderr[-1800:])
    return result


def probe(path):
    path = Path(path)
    if path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            return {'width': image.width, 'height': image.height, 'duration': 0, 'fps': 0, 'audio': False}
    result = subprocess.run([str(FF), '-hide_banner', '-nostdin', '-i', str(path)],
                            capture_output=True, encoding='utf-8', errors='replace',
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    text = result.stderr
    duration = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', text)
    video = next((line for line in text.splitlines() if 'Video:' in line), '')
    size = re.search(r'(?<!\w)(\d{2,5})x(\d{2,5})(?!\w)', video)
    fps = re.search(r'(\d+(?:\.\d+)?) fps', video)
    if duration and 'Audio:' in text and path.suffix.lower() in ('.wav', '.mp3', '.flac', '.m4a', '.ogg', '.aac'):
        seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])
        return {'duration': seconds, 'audio': True, 'width': 0, 'height': 0, 'fps': 0}
    if not duration or not size or not fps:
        raise ValueError('无法识别视频，请使用常见的 MP4 或 MOV 文件。')
    seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])
    return {'width': int(size[1]), 'height': int(size[2]), 'duration': seconds,
            'fps': float(fps[1]), 'audio': 'Audio:' in text}


def extract_voice(path, target, start, end):
    info = probe(path)
    start, end = float(start), float(end)
    if not info['audio']:
        raise ValueError('这个片段没有音轨，请选择有角色对白的视频。')
    if not all(math.isfinite(v) for v in (start, end)) or not 0 <= start < end <= info['duration']:
        raise ValueError('请选择片段时长以内的有效声音区间。')
    if not .25 <= end - start <= 15:
        raise ValueError('声音参考请选择 0.25 至 15 秒，建议选 3 至 10 秒的单人对白。')
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    run(['-y', '-ss', start, '-i', path, '-t', end-start, '-map', '0:a:0', '-vn',
         '-ar', '32000', '-ac', '2', '-c:a', 'pcm_s16le', target], timeout=60)
    return probe(target)


def frames(path, folder, *, end=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    info = probe(path)
    first, last = folder / 'first.png', folder / 'last.png'
    run(['-y', '-i', path, '-frames:v', 1, first])
    if end is None:
        # ffmpeg's displayed duration is rounded; keep the last decoded frame.
        run(['-y', '-sseof', '-1', '-i', path, '-an', '-update', '1', '-fps_mode', 'passthrough', last])
    else:
        final_index = max(0, int(round(end * info['fps'])) - 1)
        run(['-y', '-i', path, '-vf', f'select=eq(n\\,{final_index})', '-fps_mode', 'passthrough', '-frames:v', '1', last])
    if not last.exists():
        raise ValueError('未能提取片段末帧。')
    thumb = folder / 'thumbnail.jpg'
    run(['-y', '-i', first, '-vf', 'scale=640:-2', '-frames:v', 1, thumb])
    return info, first, last, thumb


def assemble(items, target, size, *, preview=False, cancel=None):
    if not items:
        raise ValueError('请先采用至少一个片段。')
    width, height = size
    args, filters, concat = ['-y'], [], []
    for i, item in enumerate(items):
        args += ['-i', item['path']]
        start, end = float(item['in']), float(item['out'])
        if not 0 <= start < end <= item['metadata']['duration'] + 0.05:
            raise ValueError('裁切区间超出片段时长。')
        filters.append(f'[{i}:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,'
                       f'fps=24,scale={width}:{height}:force_original_aspect_ratio=decrease,'
                       f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]')
        if item['metadata']['audio']:
            filters.append(f'[{i}:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,'
                           f'aresample=48000,aformat=channel_layouts=stereo[a{i}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={end-start},asetpts=PTS-STARTPTS[a{i}]')
        concat.append(f'[v{i}][a{i}]')
    filters.append(''.join(concat) + f'concat=n={len(items)}:v=1:a=1[v][a]')
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    run(args + ['-filter_complex_threads', '2', '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[a]',
                '-c:v', 'libx264', '-threads', '4', '-preset', 'veryfast' if preview else 'fast',
                '-crf', '25' if preview else '18', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', target],
        timeout=7200, cancel=cancel)
    info = probe(target)
    expected = sum(float(i['out']) - float(i['in']) for i in items)
    if abs(info['duration'] - expected) > 0.25 + len(items) / 24:
        raise ValueError('导出时长校验失败，请保留日志并重新检查片段区间。')
    return {**info, 'expected_duration': expected, 'preview': preview}
