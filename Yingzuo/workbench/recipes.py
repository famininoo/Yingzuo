"""Versioned recipes: input contracts, graphs, collection and compatibility."""
import copy
import os
import hashlib
import json
import math
import re
import shutil
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMFY = Path(os.environ.get('COMFY_ROOT') or ROOT.parent / 'ComfyUI').expanduser().resolve()


def profile():
    value=os.environ.get('WORKBENCH_PROFILE') or ('studio' if (ROOT/'schemes').is_dir() else 'portable')
    if value not in ('portable','studio'):
        raise ValueError('WORKBENCH_PROFILE 请选择 portable 或 studio。')
    return value


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


class Recipes:
    def __init__(self, folder=None):
        self.portable = not folder and profile()=='portable'
        self.folder = Path(folder or ROOT / ('portable' if self.portable else 'schemes'))
        self.lock = threading.RLock()

    def all(self):
        values = self.versions()
        active_path = self.folder / '_active.json'
        active = read(active_path) if active_path.exists() else {}
        groups = {}
        for value in values:
            groups.setdefault(value['id'], []).append(value)
        result = []
        for key, versions in groups.items():
            selected = next((v for v in versions if v['version'] == active.get(key)), versions[-1])
            result.append({**self.with_defaults(selected), 'versions': [v['version'] for v in versions]})
        return result

    def with_defaults(self, spec):
        path = self.folder / '_defaults.json'
        values = read(path) if path.exists() else {}
        spec = copy.deepcopy(spec)
        # Batch draws belong to the workbench scheduler; frozen graphs stay unchanged.
        spec['capabilities'].setdefault('batch_max', 5 if spec['id'] == 'h3-draft' else 1)
        if spec['id']=='h3-draft' and spec['adapter']=='astra':
            spec['preview_targets']={'640':{'recipe':'h3-2k','resolution':'1080p','label':'1080p'}}
        elif spec['id'] == 'h3-draft':
            spec['preview_targets'] = {'640': {'recipe': 'h3-2k', 'resolution': '2k', 'label': '2K'},
                                       '960': {'recipe': 'h3-4k', 'resolution': '4k', 'label': '4K'}}
            if spec['capabilities'].get('sampling_checkpoint'):
                spec['preview_targets']['768'] = {'recipe': 'h3-2k', 'resolution': '2k', 'label': '2K'}
            for field in spec.get('fields', []):
                if field['id'] == 'resolution':
                    labels = {'640': '640 × 368（成片2K）', '960': '960 × 544（成片4K）',
                              '768': '768 × 432（成片2K）' if spec['capabilities'].get('sampling_checkpoint') else '768 × 432（中间预览档）'}
                    for option in field['options']:
                        option['label'] = labels.get(option['value'], option['label'])
                    field['help'] = ('抽卡只输出低清预览；选中后按这一档的原计划继续二采，修改尺寸需重新抽卡。'
                                     if spec['capabilities'].get('sampling_checkpoint') else
                                     '括号用于选择对应正式方案；抽卡输出仍是低分辨率预览，转正式生成可重新调尺寸。')
        overrides = values.get(spec['id'] + '@' + spec['version'], {})
        for field in spec.get('fields', []):
            if field['id'] in overrides:
                field['default'] = overrides[field['id']]
        spec['custom_defaults'] = bool(overrides)
        return configured(spec, {}) if spec.get('resolutions') else spec

    def set_defaults(self, key, values):
        spec = self.get(key)
        if values is not None:
            if not isinstance(values, dict) or not values.keys() <= {f['id'] for f in spec.get('fields', [])}:
                raise ValueError('默认参数包含未声明字段。')
            values = field_values(spec, values)
            configured(spec, {'params': values})
        with self.lock:
            path = self.folder / '_defaults.json'
            current = read(path) if path.exists() else {}
            slot = key + '@' + spec['version']
            if values is None:
                current.pop(slot, None)
            else:
                current[slot] = values
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(current, ensure_ascii=False), encoding='utf-8')
            temporary.replace(path)
        return self.get(key)

    def versions(self, key=None):
        values = [read(p) for p in sorted(self.folder.glob('*.json'))
                  if not p.name.endswith('.graph.json') and not p.name.startswith('_')]
        return [v for v in values if (not key or v['id']==key) and (not self.portable or v['adapter']=='astra')]

    def get(self, key, version=None):
        values = [r for r in (self.versions(key) if version else self.all())
                  if r['id'] == key and (not version or r['version'] == version)]
        if not values:
            raise ValueError('生成方案不存在，请选择已安装方案。')
        return self.with_defaults(values[-1]) if version else values[-1]

    def activate(self, key, version):
        self.get(key, version)
        with self.lock:
            path = self.folder / '_active.json'
            values = read(path) if path.exists() else {}
            values[key] = version
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(values, ensure_ascii=False), encoding='utf-8')
            temporary.replace(path)
        return self.get(key)

    def install(self, package, info):
        if package.get('format') != 'video-workbench.recipe/1':
            raise ValueError('请导入 video-workbench.recipe/1 格式的生成方案包。')
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', package.get('id', '')):
            raise ValueError('方案编号须为 2–64 位英文小写、数字或短横线。')
        if not re.fullmatch(r'[a-zA-Z0-9._-]{1,32}', package.get('version', '')):
            raise ValueError('方案版本无效。')
        if package.get('adapter') != 'mapped' or package.get('kind') not in ('image', 'video'):
            raise ValueError('导入包使用 mapped 适配器，并声明 image 或 video 类型。')
        graph = package.get('graph')
        if not isinstance(graph, dict) or not graph:
            raise ValueError('方案需要可执行的 API 格式工作流。')
        if any(not isinstance(node, dict) or not isinstance(node.get('inputs'), dict)
               or not isinstance(node.get('class_type'), str) for node in graph.values()):
            raise ValueError('工作流节点须包含 class_type 与 inputs。')
        caps = package.get('capabilities')
        if not isinstance(caps, dict) or type(caps.get('references', 0)) is not int or caps.get('references', 0) < 0:
            raise ValueError('方案需要声明能力，参考图数量须为非负整数。')
        if type(caps.get('batch_max', 1)) is not int or not 1 <= caps.get('batch_max', 1) <= 5:
            raise ValueError('连抽上限须为1至5的整数。')
        if caps.get('batch_max', 1) > 1 and package['kind'] != 'video':
            raise ValueError('连抽能力目前用于视频方案。')
        if caps.get('motion_context'):
            raise ValueError('完整声画续接需要专用适配器，通用映射方案请将 motion_context 设为 false。')
        if caps.get('audio_references'):
            raise ValueError('角色声音参考目前需要 H3 专用适配器，通用映射方案不能声明 audio_references。')
        reference_input = package.get('reference_input')
        if caps.get('references') and not reference_input:
            raise ValueError('支持参考图的方案需要 reference_input 映射。')
        if reference_input:
            if (not isinstance(reference_input, dict) or str(reference_input.get('node')) not in graph
                    or not isinstance(reference_input.get('prefix'), str) or not reference_input['prefix']
                    or type(reference_input.get('start', 0)) is not int or reference_input.get('start', 0) < 0):
                raise ValueError('参考图映射的 node、prefix 或 start 无效。')
            if 'LoadImage' not in info:
                raise ValueError('参考图需要 LoadImage 节点。')
        missing = sorted({n.get('class_type', '') for n in graph.values()} - info.keys())
        if missing:
            raise ValueError('缺少节点：' + '、'.join(missing))
        for field in package.get('fields', []):
            if not re.fullmatch(r'[a-zA-Z0-9_]{1,40}', field.get('id', '')):
                raise ValueError('参数编号无效。')
            if field.get('type') not in ('number', 'select', 'boolean', 'text'):
                raise ValueError('不支持的参数控件。')
        for entries in package.get('bindings', {}).values():
            if not isinstance(entries, list):
                raise ValueError('输入映射须为节点和输入名的列表。')
            for node, name in entries:
                if str(node) not in graph or name not in graph[str(node)]['inputs']:
                    raise ValueError('输入映射没有对应节点输入。')
        for role, entries in package.get('image_bindings', {}).items():
            if role not in ('first_frame', 'last_frame') or not caps.get(role) or not isinstance(entries, list) or not entries:
                raise ValueError('首末帧映射需要匹配的能力声明与输入列表。')
            for node, name in entries:
                if str(node) not in graph or name not in graph[str(node)]['inputs']:
                    raise ValueError('首末帧映射没有对应节点输入。')
        if any(caps.get(role) and not package.get('image_bindings', {}).get(role)
               for role in ('first_frame', 'last_frame')):
            raise ValueError('支持首末帧的方案需要 image_bindings 映射。')
        filename = self.folder / (package['id'] + '--' + package['version'] + '.json')
        if filename.exists():
            raise ValueError('这个版本已安装。更新方案请使用新版本号。')
        self.folder.mkdir(parents=True, exist_ok=True)
        filename.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding='utf-8')
        return self.activate(package['id'], package['version'])

    def graph(self, spec, continuation=False):
        if spec['adapter']=='astra':
            from portable_h3 import build as build_portable
            return build_portable(spec,field_values(spec,{}),0,'预检')[0]
        if spec['adapter'] == 'mapped':
            return copy.deepcopy(spec['graph'])
        if spec['adapter'] == 'image':
            return image_graph(spec)
        name = spec['templates']['continuation' if continuation else 'cut']
        return read(self.folder / name)

    def readiness(self, spec, info, settings=None):
        graph = self.graph(spec)
        add_mysticxxx_lora(graph, spec, field_values(spec, (settings or {}).get('params', {})))
        missing = sorted({n['class_type'] for n in graph.values()} - info.keys())
        models = []
        selectors = {'unet_name', 'clip_name', 'vae_name', 'lora_name', 'upscaler_model', 'quality_base', 'ckpt_name'}
        for node in graph.values():
            schema = info.get(node['class_type'], {}).get('input', {}).get('required', {})
            for name, value in node['inputs'].items():
                definition = schema.get(name, [])
                if name in selectors and isinstance(value, str) and definition and isinstance(definition[0], list):
                    if value not in definition[0]:
                        models.append(value)
        return {'ready': not missing and not models, 'missing_nodes': missing,
                'missing_models': sorted(set(models)), 'message': '可提交 · 画质由你审阅' if not missing and not models else '缺少依赖'}


def image_graph(spec):
    p = spec['model']
    graph = {
        '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': p['unet'], 'weight_dtype': 'default'}},
        '2': {'class_type': 'CLIPTextEncode', 'inputs': {'clip': ['4', 0], 'text': ''}},
        '3': {'class_type': 'CLIPTextEncode', 'inputs': {'clip': ['4', 0], 'text': ''}},
        '4': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': p['clip'], 'type': p['clip_type'], 'device': 'default'}},
        '5': {'class_type': 'VAELoader', 'inputs': {'vae_name': p['vae']}},
        '7': {'class_type': 'EmptySD3LatentImage' if p['architecture'] == 'z_image' else 'EmptyLatentImage',
              'inputs': {'width': 1024, 'height': 1024, 'batch_size': 1}},
        '8': {'class_type': 'KSampler', 'inputs': {'model': ['1', 0], 'positive': ['2', 0], 'negative': ['3', 0],
              'latent_image': ['7', 0], 'seed': 42, 'steps': p['steps'], 'cfg': p['cfg'],
              'sampler_name': 'euler', 'scheduler': 'simple', 'denoise': 1.0}},
        '18': {'class_type': 'VAEDecode', 'inputs': {'samples': ['8', 0], 'vae': ['5', 0]}},
        '21': {'class_type': 'SaveImage', 'inputs': {'images': ['18', 0], 'filename_prefix': 'video_workbench/image'}}
    }
    if p['architecture'] == 'z_image':
        graph['6'] = {'class_type': 'ModelSamplingAuraFlow', 'inputs': {'model': ['1', 0], 'shift': 3.0}}
        graph['8']['inputs']['model'] = ['6', 0]
    if p['architecture'] == 'qwen':
        del graph['3']
        graph['2'] = {'class_type': 'TextEncodeQwenImage21', 'inputs': {
            'clip': ['4', 0], 'prompt': '', 'negative_prompt': '', 'resolution': 1024, 'vae': ['5', 0]}}
        graph['6'] = {'class_type': 'QwenImage21Cache', 'inputs': {'model': ['1', 0], 'device': 'auto', 'dtype': 'default'}}
        graph['8']['inputs']['model'] = ['6', 0]
        graph['8']['inputs']['negative'] = ['2', 1]
    return graph


def field_values(spec, params):
    values = {}
    for field in spec.get('fields', []):
        value = params.get(field['id'], field.get('default'))
        if field['type'] == 'number':
            value = float(value)
            if not math.isfinite(value) or not field.get('min', -math.inf) <= value <= field.get('max', math.inf):
                raise ValueError(field['label'] + '超出方案支持范围。')
            if field.get('integer'):
                if not value.is_integer():
                    raise ValueError(field['label'] + '须为整数。')
                value = int(value)
        elif field['type'] == 'select' and value not in [o['value'] for o in field['options']]:
            raise ValueError(field['label'] + '选项无效。')
        elif field['type'] == 'boolean' and type(value) is not bool:
            raise ValueError(field['label'] + '需要开关值。')
        values[field['id']] = value
    return values


def configured(spec, settings):
    spec = copy.deepcopy(spec)
    values = field_values(spec, settings.get('params', {}))
    if spec.get('resolutions'):
        selected = values['resolution']
        preset = spec['resolutions'][selected]
        spec['output'] = {**spec['output'], 'width': preset['width'], 'height': preset['height']}
        spec['generation_size'] = [preset['base_width'], preset['base_height']]
        if spec['capabilities'].get('motion_context'):
            spec['compatibility'] = f'h3-av-{preset["base_width"]}x{preset["base_height"]}-24-v1'
        if spec.get('resolution_templates'):
            spec['templates'] = spec['resolution_templates'][selected]
        if spec.get('sampling_stage') == 'first':
            spec['lowres_scale'] = preset['lowres_scale']
            spec['second_pass'] = {'recipe': preset['target_recipe'], 'resolution': preset['target_resolution']}
    if 'w_min' in values and values['w_min'] > values['w_max']:
        raise ValueError('纠正强度下限不能大于上限。')
    return spec


def add_mysticxxx_lora(graph, spec, values):
    if spec.get('adapter') == 'h3' and spec.get('mysticxxx_lora') and values.get('lora_mystic_on'):
        graph['810'] = {'class_type': 'MiniMaxH3TurboLoRA', 'inputs': {
            'model': graph['6']['inputs']['model'], **spec['mysticxxx_lora']}}
        graph['6']['inputs']['model'] = ['810', 0]


def build(registry, spec, settings, references, first_frame, last_frame, previous, prefix, audio_references=None):
    """Only declared input changes; no creative rewriting or implicit fallback."""
    spec = configured(spec, settings)
    values = field_values(spec, settings.get('params', {}))
    prompt = str(settings.get('prompt', '')).strip()
    if not prompt:
        raise ValueError('请先写好这一段的提示词。')
    caps = spec['capabilities']
    audio_references = audio_references or []
    if len(audio_references) > caps.get('audio_references', 0):
        raise ValueError('当前方案最多支持 ' + str(caps.get('audio_references', 0)) + ' 个角色声音参考。')
    if len(references) > caps.get('references', 0):
        raise ValueError('所选方案最多支持 ' + str(caps.get('references', 0)) + ' 张参考图。')
    continuation = settings.get('transition') == 'continue'
    if continuation:
        if not caps.get('motion_context'):
            raise ValueError('这个方案不支持连续声画续接，请选择正式视频方案或切换为独立镜头。')
        if not previous or not previous.get('context_latent'):
            raise ValueError('上段缺少正式续接数据。可先生成并采用正式片段，或选择用末帧换机位。')
        if previous.get('compatibility') != spec.get('compatibility'):
            raise ValueError('上段与当前方案的续接数据不兼容。请选择匹配的方案，或使用末帧换机位。')
        if previous.get('trimmed_tail'):
            raise ValueError('上段末尾已裁切，完整续接数据与当前切点不一致。请改用末帧换机位。')
    if spec['adapter']=='astra':
        from portable_h3 import build as build_portable
        seed=settings['seed']
        if type(seed) is not int or not 0<=seed<2**53:
            raise ValueError('种子超出支持范围。')
        return build_portable(spec,values,seed,prompt,references,first_frame,last_frame,audio_references,prefix)
    graph = registry.graph(spec, continuation)
    seed = settings['seed']
    if type(seed) is not int or not 0 <= seed <= 2 ** 53 - 1:
        raise ValueError('种子须为 0 到 9007199254740991 之间的整数。')
    for node in graph.values():
        if 'filename_prefix' in node['inputs']:
            node['inputs']['filename_prefix'] = prefix + ('_' + node['class_type'] if node['class_type'] in ('SaveText', 'SaveLatent') else '')
    if spec['adapter'] == 'h3':
        inputs = graph['7']['inputs']
        inputs['prompt'] = prompt
        if spec.get('generation_size'):
            inputs['width'], inputs['height'] = spec['generation_size']
            graph['150']['inputs']['crop_height'] = spec['output']['height']
        if 'ref_image_size' in values:
            inputs['ref_image_size'] = values['ref_image_size']
        if 'cfg' in values:
            graph['13']['inputs']['cfg'] = values['cfg']
            graph['6']['inputs'].update(shift_video=values['shift_video'], shift_audio=values['shift_audio'])
            graph['5']['inputs']['strength'] = values['lora_strength']
        if 'steps' in values:
            graph['10']['inputs']['steps'] = values['steps']
            if spec.get('sampling_stage') == 'first':
                graph['10']['inputs']['steps'] += values['steps_high']
                graph['13']['inputs'].update(transition_step=values['steps'], lowres_scale=spec['lowres_scale'])
        if 'steps_low' in values:
            graph['10']['inputs']['steps'] = values['steps_low'] + values['steps_high']
            graph['13']['inputs']['transition_step'] = values['steps_low']
            for field in ('lowres_scale', 'rho', 'w_min', 'w_max', 'highres_tiling'):
                graph['13']['inputs'][field] = values[field]
        add_mysticxxx_lora(graph, spec, values)
        for key in list(inputs):
            if key.startswith(('ref_images.', 'ref_audios.', 'ref_videos.', 'ref_video_audios.')):
                del inputs[key]
        # Clear demonstration references/anchors, then create only actual inputs.
        for key in list(graph):
            if graph[key]['class_type'] in ('LoadImage', 'LoadAudio'):
                del graph[key]
        for i, image in enumerate(references):
            key = str(800 + i)
            graph[key] = {'class_type': 'LoadImage', 'inputs': {'image': image}}
            inputs[f'ref_images.ref_image_{i}'] = [key, 0]
        for i, audio in enumerate(audio_references):
            key = str(840 + i)
            graph[key] = {'class_type': 'LoadAudio', 'inputs': {'audio': audio['file']}}
            inputs[f'ref_audios.ref_audio_{i}'] = [key, 0]
        if audio_references:
            inputs['audio_vae'] = ['4', 0]
            bindings = '\n'.join(f'<Audio {i+1}> is the voice timbre reference for the character in <Picture {a["picture"]}> ({a["character"]}).'
                                 for i, a in enumerate(audio_references))
            inputs['prompt'] = prompt + '\n\nVoice reference bindings (instructions, not dialogue):\n' + bindings + '\nUse these references only for voice identity and timbre. Speak only the dialogue specified for this shot; do not repeat the reference recording or introduce speech for silent characters.'
        overlap = 22 if continuation else 0
        frames = max(124, round((values['duration'] * 24 + overlap - 5) / 17) * 17 + 5)
        inputs['length'] = frames
        sample = graph['13']['inputs']
        sample['seed' if 'seed' in sample else 'noise_seed'] = seed
        if 'policy_epoch' in graph.get('160', {}).get('inputs', {}):
            graph['160']['inputs']['policy_epoch'] = seed
        graph['150']['inputs']['trim_start'] = overlap
        positive = ['121', 0] if continuation else ['7', 0]
        for guide_id in ('32', '44'):
            graph.pop(guide_id, None)
        # Preserve 4K memory barriers while rewiring the upstream conditioning.
        if first_frame:
            if not caps.get('first_frame'):
                raise ValueError('当前方案不支持首帧锚定。')
            graph['820'] = {'class_type': 'LoadImage', 'inputs': {'image': first_frame}}
            graph['32'] = {'class_type': 'MiniMaxH3AddGuide', 'inputs': {
                'positive': positive, 'latent': ['7', 1], 'vae': ['3', 0], 'audio_vae': ['4', 0],
                'image': ['820', 0], 'frame_idx': overlap}}
            positive = ['32', 0]
        if last_frame:
            if not caps.get('last_frame'):
                raise ValueError('当前方案不支持尾帧锚定。')
            graph['821'] = {'class_type': 'LoadImage', 'inputs': {'image': last_frame}}
            graph['44'] = {'class_type': 'MiniMaxH3AddGuide', 'inputs': {
                'positive': positive, 'latent': ['7', 1], 'vae': ['3', 0], 'audio_vae': ['4', 0],
                'image': ['821', 0], 'frame_idx': -1}}
            positive = ['44', 0]
        if '172' in graph:
            graph['172']['inputs']['any_input'] = positive
            sample['positive'] = ['172', 0]
        else:
            sample['positive'] = positive
        if continuation:
            graph['120']['inputs']['latent_path'] = previous['context_latent']
            graph['120']['inputs']['clip_index'] = previous.get('clip_index', 1)
        if '130' in graph:
            graph['130']['inputs']['clip_index'] = 1
        actual = {'duration': (frames - overlap) / 24, 'generated_frames': frames, 'overlap': overlap,
                  'width': spec['output']['width'], 'height': spec['output']['height'],
                  'steps': graph['10']['inputs']['steps'], 'compatibility': spec.get('compatibility')}
        if spec.get('sampling_stage') == 'first':
            actual.update(steps=values['steps'], planned_steps=graph['10']['inputs']['steps'], sampling_stage='first')
    elif spec['adapter'] == 'image':
        p = spec['model']
        if first_frame or last_frame:
            raise ValueError('生图方案请使用参考图区。')
        graph['7']['inputs'].update(width=int(values['width']), height=int(values['height']))
        if p['architecture'] == 'qwen':
            graph['2']['inputs'].update(prompt=prompt, negative_prompt=settings.get('negative', ''))
            for i, image in enumerate(references, 1):
                key = str(800 + i)
                graph[key] = {'class_type': 'LoadImage', 'inputs': {'image': image}}
                graph['2']['inputs'][f'images.image_{i}'] = [key, 0]
        else:
            graph['2']['inputs']['text'] = prompt
            graph['3']['inputs']['text'] = settings.get('negative', '')
        graph['8']['inputs'].update(seed=seed, steps=int(values['steps']), cfg=float(values['cfg']))
        actual = {'width': int(values['width']), 'height': int(values['height'])}
    else:
        reference_input = spec.get('reference_input')
        if references and not reference_input:
            raise ValueError('此方案没有声明参考图输入映射。')
        if reference_input:
            target = graph[str(reference_input['node'])]['inputs']
            for key in list(target):
                if key.startswith(reference_input['prefix']):
                    del target[key]
            for i, image in enumerate(references, reference_input.get('start', 0)):
                node = str(800 + i)
                while node in graph:
                    node = str(int(node) + 1)
                graph[node] = {'class_type': 'LoadImage', 'inputs': {'image': image}}
                target[reference_input['prefix'] + str(i)] = [node, 0]
        anchors = {'first_frame': first_frame, 'last_frame': last_frame}
        for role, entries in spec.get('image_bindings', {}).items():
            if role not in anchors or not anchors[role]:
                raise ValueError('此方案需要' + ('首帧' if role == 'first_frame' else '尾帧') + '图片。')
            for node, name in entries:
                graph[str(node)]['inputs'][name] = anchors[role]
        if any(image and role not in spec.get('image_bindings', {}) for role, image in anchors.items()):
            raise ValueError('此方案没有声明首末帧输入映射。')
        fields = {**values, 'positive': prompt, 'negative': settings.get('negative', ''), 'seed': seed, 'prefix': prefix}
        for field, entries in spec.get('bindings', {}).items():
            if field not in fields:
                raise ValueError('未知映射参数：' + field)
            for node, name in entries:
                graph[str(node)]['inputs'][name] = fields[field]
        actual = {}
    # Ensure no stale link to a removed demo input remains.
    for node in graph.values():
        for value in node['inputs'].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int):
                if value[0] not in graph:
                    raise ValueError('生成方案有未连接的依赖，请检查适配器。')
    return graph, actual


def stage_image(path):
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    relative = Path('video_workbench') / (digest + path.suffix.lower())
    target = COMFY / 'input' / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        shutil.copy2(path, target)
    if hashlib.sha256(target.read_bytes()).hexdigest()!=digest:
        raise ValueError('引擎侧参考文件不一致，请检查输入目录。')
    return relative.as_posix()
