"""Ordered reference handoff shared by local agents and the website."""
import hashlib
import json
import os
import zipfile
import threading
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from recipes import configured, field_values
from store import encoded, shot
from workspace import voice_references


VIEWS = {'portrait': '人像特写', 'front': '服装正面', 'side': '服装侧面', 'back': '服装背面', 'default': '参考图'}
PACKET_LOCK = threading.Lock()


def context(store, registry, project=None, shot_id=None, document=None):
    active = store.context()
    project, shot_id = project or active.get('project'), shot_id or active.get('shot')
    if not project or not shot_id:
        raise ValueError('请先在网站打开一个作品和镜头。')
    doc = document or store.project(project)
    value = shot(doc, shot_id)
    spec = configured(registry.get(value['recipe']), value)
    def describe(key, label, index=None):
        record = store.media(key)
        if record['project'] != project or record['kind'] != 'image':
            raise ValueError('引用图片必须属于当前作品。')
        asset = next((a for a in doc['assets'] if key in a['views'].values()
                      or any(c['media'] == key for c in a['candidates'])), None)
        view = next((v for v, mid in asset['views'].items() if mid == key), 'default') if asset else 'default'
        role = value.get('reference_roles', {}).get(key) or (
            ' · '.join([asset['title'], asset['type'], VIEWS.get(view, '参考图')]) if asset else record['title'])
        return {'index': index, 'label': label, 'media_id': key, 'title': record['title'], 'role': role,
                'path': record['path'], 'filename': Path(record['path']).name, 'url': '/media/' + key}
    pictures = [describe(key, f'Picture {i}', i) for i, key in enumerate(value['references'], 1)]
    anchors = [describe(value[key], label) for key, label in (('first_frame', '首帧锚定'), ('last_frame', '尾帧锚定')) if value.get(key)]
    audios = voice_references(store, doc, value, spec)
    params = field_values(spec, value.get('params', {}))
    basis = {'recipe': spec['id'], 'version': spec['version'], 'resolution': params.get('resolution'),
             'duration': params.get('duration'), 'pictures': [(p['media_id'], p['role']) for p in pictures],
             'anchors': [(p['label'], p['media_id']) for p in anchors], 'dependency': value.get('dependency')}
    if audios:
        basis['audios'] = [(a['media_id'], a['asset_id'], a['character'], a['picture']) for a in audios]
    signature = hashlib.sha256(encoded(basis).encode('utf-8')).hexdigest()
    packet = {'format': 'video-workbench.context/1', 'project_id': project, 'project_title': doc['title'],
              'shot_id': shot_id, 'shot_title': value['title'], 'reference_signature': signature,
              'request': value.get('ai_request', '') or value.get('notes', ''), 'script': doc['script'],
              'existing_prompt': value['prompt'], 'recipe': {k: spec.get(k) for k in ('id', 'name', 'version', 'adapter', 'output', 'capabilities')},
              'parameters': params, 'transition': value['transition'], 'pictures': pictures, 'anchors': anchors, 'audios': audios}
    packet['instructions'] = instructions(packet)
    return packet


def instructions(packet):
    roles = '\n'.join(f'{p["label"]}: {p["title"]}；用途：{p["role"]}' for p in packet['pictures']) or '没有参考图，请按需求创作。'
    anchors = '\n'.join(f'{p["label"]}: {p["title"]}；图片只作首末帧锚定，不占Picture编号。' for p in packet['anchors'])
    voices = '\n'.join(f'{a["label"]}: {a["character"]} 的声音参考，对应 Picture {a["picture"]}；只参考音色，不复述样本内容。' for a in packet.get('audios', []))
    result = {'format': 'video-workbench.prompt/1', 'project_id': packet['project_id'], 'shot_id': packet['shot_id'],
              'reference_signature': packet['reference_signature'], 'prompt': '完整的可执行视频提示词', 'negative': ''}
    h3 = packet['recipe'].get('adapter') == 'h3'
    return (f'请为视频制作工作台的镜头“{packet["shot_title"]}”写生视频提示词。\n'
            f'需求：{packet["request"] or "请结合剧本和所附图片组织这一段。"}\n'
            f'生成方案：{packet["recipe"]["name"]}；时长约{packet["parameters"].get("duration", "以参数为准")}秒；衔接方式：{packet["transition"]}。\n'
            f'参考图片的实际输入顺序如下，不要自行改号：\n{roles}\n{anchors}\n'
            + (f'角色声音参考的实际顺序：\n{voices}\n请明确说话角色与 Audio 编号的对应，台词只使用本镜要求；没有台词的角色保持不说话。\n' if voices else '')
            + '必须实际查看附件图片，不能仅凭文件名猜画面。不把身份图插入成视频画面，明确每张图约束什么。\n'
            + ('这是连续动作续接，前约0.917秒复现上段结尾的动作与声音，新动作和台词从重叠后开始，工作台自动移除重叠。保持上段实际姿态与机位，不重置为身份图姿态。\n' if h3 and packet['transition'] == 'continue' else '')
            + ('请按subject_definitions、retention_analysis、current_location、detailed_description、camera、overall_soundscape、visual_requirements组织提示词。清楚写出Picture编号、身份、服装、动作、机位和声音。中文台词原样保留，制作指令不作为台词。此方案无有效独立负向，排除要求写进正向。\n' if h3 else '')
            + f'剧本：\n{packet["script"]}\n'
            + '只返回以下格式的合法JSON，不加代码围栏。保留作品、镜头与参考签名，替换prompt与negative的内容：\n'
            + json.dumps(result, ensure_ascii=False, indent=2))


def assets(store, packet, include_bundle=False):
    with PACKET_LOCK:
        return _assets(store, packet, include_bundle)


def _assets(store, packet, include_bundle):
    folder = store.folder / 'ai-packets' / (packet['shot_id'] + '-' + packet['reference_signature'][:16])
    folder.mkdir(parents=True, exist_ok=True)
    sheet, bundle = folder / '参考图总览.png', folder / 'AI参考包.zip'
    entries = packet['pictures'] + packet['anchors']
    if len(entries) > 32:
        raise ValueError('参考图册一次最多包含32张图片。')
    if not sheet.exists():
        columns = min(3, max(1, len(entries)))
        rows = max(1, (len(entries) + columns - 1) // columns)
        tile_w, tile_h, header = 640, 520, 100
        board = Image.new('RGB', (columns * tile_w, rows * tile_h + header), '#f7f5f1')
        draw = ImageDraw.Draw(board)
        font_path = Path(os.environ.get('WINDIR', '')) / 'Fonts/msyh.ttc'
        font = ImageFont.truetype(str(font_path), 25) if font_path.exists() else ImageFont.load_default()
        heading = ImageFont.truetype(str(font_path), 34) if font_path.exists() else font
        draw.text((24, 14), packet['shot_title'][:40], fill='#292b2f', font=heading)
        draw.text((24, 61), '按Picture编号引用；首帧与尾帧不占编号', fill='#ad5546', font=font)
        for i, p in enumerate(entries):
            x, y = (i % columns) * tile_w, header + (i // columns) * tile_h
            draw.rounded_rectangle((x+8, y+8, x+tile_w-8, y+tile_h-8), radius=14, fill='white')
            draw.text((x+22, y+18), p['label'] + ' · ' + p['title'][:22], fill='#292b2f', font=font)
            with Image.open(p['path']) as original:
                picture = ImageOps.exif_transpose(original).convert('RGB')
                picture.thumbnail((tile_w-36, tile_h-116), Image.Resampling.LANCZOS)
                board.paste(picture, (x+(tile_w-picture.width)//2, y+62+(tile_h-116-picture.height)//2))
            draw.text((x+22, y+tile_h-44), p['role'][:24], fill='#857b6d', font=font)
        if not entries:
            draw.text((25, 140), '这个镜头没有使用参考图片。', fill='#857b6d', font=font)
        board.save(sheet)
    # Text changes do not change the reference signature; refresh the instructions.
    (folder / '给AI的说明.txt').write_text(packet['instructions'], encoding='utf-8')
    public = json.loads(json.dumps(packet))
    for p in public['pictures'] + public['anchors'] + public.get('audios', []):
        p.pop('path', None)
    (folder / 'context.json').write_text(json.dumps(public, ensure_ascii=False, indent=2), encoding='utf-8')
    if not include_bundle:
        return sheet, bundle
    temporary = bundle.with_suffix('.tmp')
    with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in (sheet, folder / '给AI的说明.txt', folder / 'context.json'):
            archive.write(path, path.name)
        for p in entries:
            name = f'Picture-{p["index"]:02}' if p['index'] else ('First-frame' if p['label'] == '首帧锚定' else 'Last-frame')
            archive.write(p['path'], name + Path(p['path']).suffix.lower())
        for a in packet.get('audios', []):
            archive.write(a['path'], f'Audio-{a["index"]:02}' + Path(a['path']).suffix.lower())
    temporary.replace(bundle)
    return sheet, bundle


def apply_prompt(store, registry, project, shot_id, package):
    current = context(store, registry, project, shot_id)
    if package.get('format') != 'video-workbench.prompt/1' or package.get('project_id') != project or package.get('shot_id') != shot_id:
        raise ValueError('AI结果不属于当前镜头，请使用这个镜头的参考说明重新生成。')
    if package.get('reference_signature') != current['reference_signature']:
        raise ValueError('参考图顺序、用途或方案已改变，请重新交给AI编写，避免提示词对应错图。')
    if not str(package.get('prompt', '')).strip():
        raise ValueError('AI结果没有视频提示词。')
    def update(doc):
        if context(store, registry, project, shot_id, document=doc)['reference_signature'] != current['reference_signature']:
            raise ValueError('参考图准备期间已变化，请重新交给AI编写。')
        value = shot(doc, shot_id)
        value.update(prompt=str(package['prompt']), negative=str(package.get('negative', '')),
                     prompt_reference_signature=current['reference_signature'], prompt_stale=False)
    return store.mutate(project, update)[0]
