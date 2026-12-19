"""Durable task execution with explicit submissions and separate CPU exports."""
import copy
import os
import sys
import hashlib
import json
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from store import uid, shot, take, encoded
from recipes import COMFY, build, stage_image, configured, field_values
from workspace import register_video, candidate, timeline, retake_neighbors, voice_references
import media
from telemetry import Timing, ProgressSocket

COMFY_URL = (os.environ.get('COMFY_URL') or 'http://127.0.0.1:8188').rstrip('/')
_origin = urllib.parse.urlsplit(COMFY_URL)
if _origin.scheme != 'http' or _origin.hostname not in ('localhost', '127.0.0.1') or not _origin.port or _origin.username or _origin.path or _origin.query or _origin.fragment:
    raise ValueError('COMFY_URL 需要指向本机 HTTP 端口。')

TERMINAL = {'done', 'failed', 'cancelled'}


def request(path, body=None, timeout=8):
    data = None if body is None else encoded(body).encode('utf-8')
    req = urllib.request.Request(COMFY_URL + path, data=data,
                                 headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def signature(items):
    return hashlib.sha256(encoded([{k: i[k] for k in ('shot', 'take', 'in', 'out')} for i in items]).encode()).hexdigest()


def _digest(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def record_outcome(store, job, timing=None):
    """把一次任务的结局写进账本，并在任务目录留一份回执。

    只追加，不碰 document；写失败也不影响任务本身（调用方已把任务置为终态）。
    """
    payload, result = job['payload'], job['result'] or {}
    timing = timing or result.get('timing') or {}
    folder = store.folder / 'jobs' / job['id']
    try:
        if job['kind'] == 'export':
            items = payload.get('items') or []
            receipt = {'kind': 'export', 'job': job['id'], 'project': job['project'],
                       'mode': payload.get('mode'), 'size': payload.get('size'), 'seam': payload.get('seam'),
                       'signature': payload.get('signature'), 'media': result.get('media'),
                       'seconds': timing.get('seconds'), 'status': job['status'],
                       'created': job['created'], 'finished': job['updated']}
            record = {'id': job['id'], 'project': job['project'], 'shot': payload.get('seam') or '',
                      'kind': 'export', 'recipe': 'assemble', 'version': payload.get('mode'),
                      'adapter': 'ffmpeg', 'wall_seconds': timing.get('seconds'),
                      'duration': round(sum(float(i['out']) - float(i['in']) for i in items), 3) if items else None,
                      'status': job['status'], 'error': job['error'] or None,
                      'created': job['created'], 'finished': job['updated']}
            exports = store.folder / 'exports'
            exports.mkdir(parents=True, exist_ok=True)
            (exports / (job['id'] + '.timeline.json')).write_text(
                json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
            (exports / (job['id'] + '.receipt.json')).write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
        else:
            spec, settings = payload.get('recipe') or {}, payload.get('settings') or {}
            actual = payload.get('actual') or {}
            frozen_path = folder / 'frozen.json'
            receipt = {'kind': 'generation', 'job': job['id'], 'project': job['project'],
                       'shot': job['shot'], 'asset': payload.get('asset'),
                       'recipe': spec.get('id'), 'recipe_version': spec.get('version'),
                       'adapter': spec.get('adapter'), 'seed': settings.get('seed'),
                       'prompt_id': job.get('prompt_id'), 'actual': actual,
                       'media': result.get('media'), 'candidate': result.get('candidate'),
                       'status': job['status'], 'error': job['error'] or None,
                       'timing': timing, 'frozen_sha256': _digest(frozen_path),
                       'created': job['created'], 'finished': job['updated']}
            record = {'id': job['id'], 'project': job['project'], 'shot': job['shot'], 'kind': 'generation',
                      'recipe': spec.get('id'), 'version': spec.get('version'), 'adapter': spec.get('adapter'),
                      'model': spec.get('model') or spec.get('adapter'), 'seed': settings.get('seed'),
                      'width': actual.get('width'), 'height': actual.get('height'),
                      'frames': actual.get('generated_frames'), 'duration': actual.get('duration'),
                      'wall_seconds': timing.get('seconds'), 'engine_seconds': timing.get('seconds'),
                      'status': job['status'], 'error': job['error'] or None,
                      'created': job['created'], 'finished': job['updated']}
            if folder.is_dir():
                (folder / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
        store.metric_upsert(record)
        return receipt
    except Exception:
        # 回执与账本是旁路：坏了不能把已完成的生成拖成失败。
        return None


class Engine:
    def __init__(self, store, registry, *, start=True, offline=False):
        self.offline = offline
        self.store, self.registry = store, registry
        self._info = None
        self._info_time = 0
        self._info_retry_at = 0
        self._health_retry_at = 0
        self.stop = threading.Event()
        self.progress = {}
        self.timing = Timing(store)
        self._queue_lock = threading.RLock()
        self._queue_cache = None
        self._queue_time = 0
        self._external_seen = {}
        self._export_cancels = {}
        self._launch_lock = threading.Lock()
        self._engine_process = None
        if start:
            for kind in (('export',) if offline else ('generation', 'export')):
                threading.Thread(target=self.loop, args=(kind,), name='workbench-' + kind, daemon=True).start()
            if offline:
                return
            threading.Thread(target=self.warm, name='workbench-warm', daemon=True).start()

    def warm(self):
        """后台预热节点目录：引擎冷启动（几千个节点，要几十秒）时也不拖慢页面。

        页面只读缓存；缓存没填上就立刻返回「未连接」，等这里的重试把它填好。
        """
        while not self.stop.wait(15):
            try:
                self.info()
            except (OSError, ValueError):
                pass

    def info(self):
        """节点目录（5 MB 左右、冷启动要好几秒）。成功缓存 5 分钟，失败缓存 15 秒。

        以前只要缓存过期就同步重拉一次：引擎没起或正在冷启动时，每次打开作品都要卡满一个
        请求超时（实测 4 秒），页面看起来像死了一样。失败也记时间，是为了让``state()``
        在引擎掉线时立刻返回，而不是每个请求都等一遍超时。
        """
        if self.offline:
            return {}
        now = time.monotonic()
        if self._info is not None and now - self._info_time < 300:
            return self._info
        if now < self._info_retry_at:
            raise OSError('生成引擎暂不可用，稍后自动重试。')
        try:
            self._info = request('/object_info', timeout=5)
        except (OSError, ValueError):
            self._info_retry_at = now + 15
            raise
        self._info_time = now
        self._info_retry_at = 0
        return self._info

    def health(self):
        if self.offline:
            return {'offline': True, 'connected': False, 'running': 0, 'pending': 0, 'starting': False}
        now = time.monotonic()
        if now < self._health_retry_at:
            return {'connected': False, 'running': 0, 'pending': 0,
                    'starting': bool(self._engine_process and self._engine_process.poll() is None),
                    'retry_in': round(self._health_retry_at - now, 1)}
        try:
            queue = request('/queue', timeout=1.5)
            return {'connected': True, 'running': len(queue['queue_running']), 'pending': len(queue['queue_pending']), 'starting': False}
        except (OSError, ValueError):
            # 引擎没起时不每个请求都等一次超时：记 8 秒，期间页面立即返回「未连接」。
            self._health_retry_at = now + 8
            return {'connected': False, 'running': 0, 'pending': 0,
                    'starting': bool(self._engine_process and self._engine_process.poll() is None)}

    def queue(self):
        """All projects plus native canvas tasks, without exposing graphs or prompts."""
        with self._queue_lock:
            if self._queue_cache and time.monotonic() - self._queue_time < .8:
                return self._queue_cache
            now = time.time()
            if self.offline or time.monotonic() < self._health_retry_at:
                remote, connected = {'queue_running': [], 'queue_pending': []}, False
            else:
                try:
                    remote = request('/queue', timeout=1.5)
                    connected = True
                except (OSError, ValueError):
                    self._health_retry_at = time.monotonic() + 8
                    remote, connected = {'queue_running': [], 'queue_pending': []}, False
            jobs = list(reversed(self.store.jobs(active=True)))
            projects = {p['id']: p for p in self.store.projects()}
            known = {j['prompt_id']: j for j in jobs if j['prompt_id']}
            markers = {j['payload'].get('client_id'): j for j in jobs if j['kind'] == 'generation'}
            positions = {}
            external = []
            for status, entries in [('running', remote['queue_running']), ('pending', remote['queue_pending'])]:
                for entry in entries:
                    prompt_id = entry[1]
                    owner = known.get(prompt_id) or markers.get(entry[3].get('client_id'))
                    if owner:
                        positions[owner['id']] = status
                        if status == 'running':
                            self.timing.running(owner, now)
                        continue
                    observed = self._external_seen.setdefault(prompt_id, now) if status == 'running' else None
                    external.append({'id': prompt_id, 'source': 'canvas', 'status': status,
                        'kind': 'generation', 'project': None, 'project_title': 'ComfyUI / 其他本机任务',
                        'title': '画布任务', 'recipe': '外部工作流', 'can_cancel': False,
                        'timing': {'phase': '生成中（画布提交）' if status == 'running' else '等待生成引擎',
                                   'elapsed': now - observed if observed else None, 'observed': bool(observed),
                                   'remaining': None, 'range': None, 'samples': 0, 'basis': '外部任务未接入阶段计时'}})
            live_ids = {entry[1] for entry in remote['queue_running']}
            self._external_seen = {k: v for k, v in self._external_seen.items() if k in live_ids or not connected}
            items = []
            for job in jobs:
                doc = projects.get(job['project'], {})
                title = job['payload'].get('settings', {}).get('title', '参考图' if job['kind'] == 'generation' else '视频处理')
                status = positions.get(job['id']) or ('running' if job['status'] in ('generating', 'collecting', 'processing') else 'pending')
                timing = self.timing.snapshot(job, now)
                items.append({'id': job['id'], 'source': 'workbench', 'status': status,
                    'kind': job['kind'], 'state': job['status'], 'project': job['project'], 'project_title': doc.get('title', '作品'),
                    'shot': job['shot'], 'title': title, 'recipe': job['payload'].get('recipe', {}).get('name', '视频拼接'),
                    'batch': job['payload'].get('batch'), 'seed': job['payload'].get('settings', {}).get('seed'),
                    'error': job['error'], 'timing': timing,
                    'can_cancel': job['status'] not in ('submitting', 'unknown', 'collecting') and (connected or not job['prompt_id']),
                    'expected_seconds': self.timing.expected(job)})
            # GPU and CPU use separate lanes. A pending local draw waits behind all Comfy tasks.
            gpu_ahead = [i['timing'].get('remaining') if i['status'] == 'running' else i.get('expected_seconds')
                         for i in external + items if i['kind'] == 'generation' and (i['source'] == 'canvas' or i['status'] == 'running' or i.get('state') == 'engine_queued')]
            for item in items:
                if item['status'] == 'pending' and item['kind'] == 'generation' and item.get('state') == 'queued':
                    item['wait_seconds'] = sum(gpu_ahead) if gpu_ahead and all(v is not None for v in gpu_ahead) else (0 if not gpu_ahead else None)
                    gpu_ahead.append(item['expected_seconds'])
            items = external + items
            recent = [{'id': j['id'], 'title': j['payload'].get('settings', {}).get('title', '视频处理'),
                       'status': j['status'], 'error': j['error'], 'project_title': projects.get(j['project'], {}).get('title', '作品'),
                       'seconds': j['result'].get('timing', {}).get('seconds'), 'batch': j['payload'].get('batch')}
                      for j in self.store.jobs() if j['status'] in TERMINAL][:8]
            result = {'offline': self.offline, 'connected': connected, 'starting': bool(not connected and self._engine_process and self._engine_process.poll() is None),
                      'running': [i for i in items if i['status'] == 'running'],
                      'pending': [i for i in items if i['status'] == 'pending'], 'recent': recent, 'time': now}
            self._queue_cache, self._queue_time = result, time.monotonic()
            return result

    def cancel_prompt(self, prompt_id):
        # Installed ComfyUI checks the ID atomically with its running queue lock.
        # Never fall back to a global /interrupt, which could stop the next job.
        try:
            return request('/api/jobs/' + urllib.parse.quote(str(prompt_id), safe='') + '/cancel', {})
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise ValueError('当前引擎不支持按任务中断，请在ComfyUI处理；不会中断其他任务。') from error
            raise

    def cancel_queue(self, body):
        source, key = body.get('source'), body.get('id')
        if source == 'workbench':
            cancelled = self.cancel(key) is not False
        elif source == 'canvas' and isinstance(key, str) and 1 <= len(key) <= 100:
            cancelled = self.cancel_prompt(key).get('cancelled', False)
        else:
            raise ValueError('请选择队列中的具体任务。')
        with self._queue_lock:
            self._queue_cache = None
        return {'cancelled': cancelled}

    def start_engine(self):
        with self._launch_lock:
            # 点「启动引擎」时强制重新探一次：否则会读到刚才那次失败缓存，把「已经连上」误报成未响应。
            self._health_retry_at = 0
            if self.health()['connected']:
                return {'message': '生成引擎已经连接，可以直接使用。'}
            if self._engine_process and self._engine_process.poll() is None:
                return {'message': '引擎正在启动，连接成功后页面会自动更新。'}
            try:
                with socket.create_connection(('127.0.0.1', _origin.port), timeout=.3):
                    raise ValueError('本机生成服务尚未响应。请稍等片刻，不会重复启动。')
            except OSError:
                pass
            python = Path(os.environ.get('COMFY_PYTHON') or sys.executable)
            if not python.is_file() or not (COMFY / 'main.py').is_file():
                raise ValueError('没有找到本机生成引擎，请检查安装。')
            logs = self.store.folder / 'runtime'
            logs.mkdir(parents=True, exist_ok=True)
            with (logs / 'engine.stdout.log').open('ab') as stdout, (logs / 'engine.stderr.log').open('ab') as stderr:
                self._engine_process = subprocess.Popen(
                    [str(python), '-X', 'utf8', '-s', str(COMFY / 'main.py'), '--port', str(_origin.port), '--disable-auto-launch', '--offline', '--disable-assets'],
                    cwd=COMFY, stdout=stdout, stderr=stderr,
                    env={**os.environ,'ASTRA_FFMPEG':os.environ.get('ASTRA_FFMPEG') or str(media.FF)},
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return {'message': '引擎已开始启动，连接成功后页面会自动更新。'}

    def freeze(self, project, settings, *, seed=None, spec=None):
        if settings.get('resume_sampling'):
            if self.registry.portable:
                raise ValueError('便携版无法恢复外部断点，请用单任务方案。')
            from sampling import freeze_second_pass
            return freeze_second_pass(self, project, settings, seed)
        doc = self.store.project(project)
        spec = configured(spec or self.registry.get(settings['recipe']), settings)
        ready = self.registry.readiness(spec, self.info(), settings)
        if not self.offline and not ready['ready']:
            raise ValueError('生成方案尚未就绪：' + '、'.join(ready['missing_nodes'] + ready['missing_models']))
        settings = copy.deepcopy(settings)
        if settings.get('retake_anchors'):
            neighbors = retake_neighbors(doc, settings['id'])
            if [v['id'] if v else None for v in neighbors] != [v['shot'] for v in settings['retake_anchors']]:
                raise ValueError('重拍的前后镜头顺序已变，请再次准备“重拍（固定首末帧）”。')
        for bound in settings.get('retake_anchors', []):
            neighbor = shot(doc, bound['shot'], include_archived=True)
            record = self.store.media(take(neighbor)['media'])
            moment = neighbor['trim_out'] if bound['side'] == 'out' and neighbor['trim_out'] is not None else record['metadata']['duration'] if bound['side'] == 'out' else neighbor['trim_in']
            if neighbor['adopted'] != bound['take'] or moment != bound['time']:
                raise ValueError('重拍的前后采用版本或裁切点已变，请再次准备“重拍（固定首末帧）”。')
        settings['params'] = field_values(spec, settings.get('params', {}))
        if seed is None:
            seed = secrets.randbelow(2 ** 32) if settings.get('randomize', True) else int(settings.get('seed', 42))
        settings['seed'] = seed
        def image(key):
            if not key:
                return None
            record = self.store.media(key)
            if record['project'] != project or record['kind'] != 'image':
                raise ValueError('参考图必须来自当前作品的图片素材。')
            return self.stage(record['path'])
        references = [image(key) for key in settings.get('references', [])]
        settings.pop('voice_references', None)
        voices = voice_references(self.store, doc, settings, spec)
        if len(voices) > spec['capabilities'].get('audio_references', 0):
            raise ValueError('本镜最多使用 ' + str(spec['capabilities']['audio_references']) + ' 个角色声音参考，请减少人物参考。')
        if voices:
            settings['voice_references'] = copy.deepcopy(voices)
        audio_references = [{**v, 'file': self.stage(v['path'])} for v in voices]
        previous = None
        dependency = settings.get('dependency')
        if dependency and settings.get('transition') != 'cut':
            source = shot(doc, dependency['shot'], include_archived=True)
            if source['adopted'] != dependency['take']:
                raise ValueError('上段采用版本已变化，请从新的采用版本重新准备下一段。')
            chosen = take(source)
            if source['stale']:
                raise ValueError('上段依赖已变化，请先审阅上段并确认采用版本。')
            previous = copy.deepcopy(chosen)
            original = self.store.media(chosen['media'])
            previous['trimmed_tail'] = source['trim_out'] is not None and source['trim_out'] < original['metadata']['duration'] - 1 / original['metadata']['fps']
        key = uid()
        prefix = 'video_workbench/' + key + '/clip'
        first, last = image(settings.get('first_frame')), image(settings.get('last_frame'))
        graph, actual = build(self.registry, spec, settings, references, first, last, previous, prefix, audio_references)
        missing = sorted({n['class_type'] for n in graph.values()} - self.info().keys())
        if missing and not self.offline:
            raise ValueError('生成输入缺少节点：' + '、'.join(missing))
        frozen = {'key': key, 'recipe': spec, 'settings': settings, 'graph': graph, 'actual': actual,
                  'prefix': prefix, 'client_id': 'video-workbench-' + key, 'dependency': dependency}
        if spec['capabilities'].get('sampling_checkpoint'):
            from sampling import second_pass_plan
            from av_integrity import fingerprint
            frozen['second_pass'] = second_pass_plan(self.registry, frozen, references, first, last, previous, audio_references)
            if spec['id']=='h3-draft' and spec['version'] not in ('1.0','1.1','1.2','1.3','1.4','1.5'):
                frozen['second_pass']['fingerprint']=fingerprint(self.store,doc,settings,spec)
        return frozen

    def stage(self, path):
        if self.offline:
            if not Path(path).is_file():
                raise ValueError('参考文件不存在，请重新导入。')
            return 'preview/' + Path(path).name
        return stage_image(path)

    def generate(self, body):
        if self.offline:
            raise ValueError('离线审阅模式不提交生成任务。')
        project = body['project']
        request_key = str(body.get('request_key', ''))
        if not request_key or len(request_key) > 100:
            raise ValueError('生成请求编号缺失。')
        count = body.get('count', 1)
        if type(count) is not int or not 1 <= count <= 5:
            raise ValueError('抽卡次数请选择1至5的整数。')
        # Return a prior task before randomizing or creating another frozen request.
        existing = self.store.jobs_for_request(request_key)
        if existing:
            if any(j['project'] != project or j['shot'] != ('' if body.get('asset') else body['shot'])
                   or j['kind'] != 'generation' or j['payload'].get('asset') != body.get('asset') for j in existing):
                raise ValueError('请求编号已被其他操作使用。')
            return existing[0] if len(existing) == 1 else {'jobs': existing, 'batch': existing[0]['payload']['batch']}
        doc = self.store.project(project)
        if body.get('asset'):
            settings = body['settings']
            if self.registry.get(settings['recipe'])['kind'] != 'image':
                raise ValueError('参考图生成请选择生图方案。')
            if count != 1:
                raise ValueError('参考图生成一次制作一个候选。')
            asset = next((a for a in doc['assets'] if a['id'] == body['asset']), None)
            if not asset or asset.get('archived'):
                raise ValueError('素材定义不存在。')
            shot_id = ''
        else:
            settings = shot(doc, body['shot'])
            if self.registry.get(settings['recipe'])['kind'] != 'video':
                raise ValueError('视频制作请选择视频方案。')
            shot_id = settings['id']
        settings = copy.deepcopy(settings)
        spec = self.registry.get(settings['recipe'])
        if count > spec['capabilities'].get('batch_max', 1):
            raise ValueError('这个方案不支持所选连抽次数，请使用快速抽卡方案。')
        batch_id = uid() if not body.get('asset') and spec['capabilities'].get('batch_max', 1) > 1 else None
        seeds, payloads = [], []
        for index in range(count):
            if settings.get('randomize', True):
                seed = secrets.randbelow(2 ** 32)
                while seed in seeds:
                    seed = (seed + 1) % (2 ** 32)
            else:
                base_seed = int(settings.get('seed', 42))
                if not 0 <= base_seed < 2 ** 53:
                    raise ValueError('种子须为0至9007199254740991的整数。')
                seed = (base_seed + index) % (2 ** 53)
            seeds.append(seed)
            frozen = self.freeze(project, settings, seed=seed, spec=spec)
            frozen.update(asset=body.get('asset'), view=body.get('view', 'default'))
            if batch_id:
                frozen['batch'] = {'id': batch_id, 'index': index + 1, 'count': count, 'request_key': request_key}
            payloads.append(frozen)
        values = self.store.jobs_add(project, shot_id, 'generation', payloads, request_key)[0]
        with self._queue_lock:
            self._queue_cache = None
        return values[0] if len(values) == 1 else {'jobs': values, 'batch': values[0]['payload']['batch']}

    def export(self, project, *, mode='preview', size=None, seam=None, request_key=None, variant=None):
        if variant and (mode!='preview' or not seam):
            raise ValueError('临时切换候选仅限接缝预览。')
        items = timeline(self.store, project, seam, variant)
        if not items:
            raise ValueError('请先采用视频片段。')
        if mode == 'final' and any(i['stale'] for i in items):
            raise ValueError('有片段的上游采用版本已改变，请先审阅并重新采用，再导出正式成片。')
        if not size:
            size = [1280, 720] if mode == 'preview' else [max(i['metadata']['width'] for i in items), max(i['metadata']['height'] for i in items)]
        if len(size) != 2 or any(type(v) is not int or v < 128 or v > 4096 or v % 2 for v in size):
            raise ValueError('导出尺寸须为 128–4096 范围内的偶数。')
        fingerprint = signature(items)
        request_key = request_key or 'preview:' + project + ':' + fingerprint + ':' + str(seam)
        return self.store.job_add(project, seam or '', 'export',
              {'items': items, 'size': size, 'mode': mode, 'seam': seam, 'signature': fingerprint}, request_key)[0]

    def loop(self, kind):
        while not self.stop.wait(1):
            jobs = [j for j in reversed(self.store.jobs(active=True)) if j['kind'] == kind]
            if not jobs:
                continue
            job = jobs[0]
            try:
                self.run_generation(job) if kind == 'generation' else self.run_export(job)
            except Exception as error:
                if self.store.job(job['id'])['status'] not in ('cancelled', 'unknown'):
                    self.store.job_update(job['id'], status='failed', error=str(error))

    def reconcile(self, job):
        marker = job['payload']['client_id']
        queue = request('/queue')
        for entry in queue['queue_running'] + queue['queue_pending']:
            if entry[3].get('client_id') == marker:
                return entry[1]
        for pid, result in request('/history').items():
            prompt = result.get('prompt', [])
            if len(prompt) > 3 and prompt[3].get('client_id') == marker:
                return pid
        return None

    def run_generation(self, job):
        if self.store.job(job['id'])['status'] in TERMINAL:
            return
        with ProgressSocket(self.timing, job, self.stop, COMFY_URL):
            try:
                self._run_generation(job)
            except Exception as error:
                current = self.store.job(job['id'])
                if current['status'] not in ('cancelled', 'unknown'):
                    self.store.job_update(job['id'], status='failed', error=str(error))
                raise
            finally:
                current = self.store.job(job['id'])
                if current['status'] in TERMINAL:
                    timing = self.timing.finish(current)
                    if timing:
                        self.store.job_update(job['id'], result={**current['result'], 'timing': timing})
                    else:
                        timing = (current['result'] or {}).get('timing') or {}
                    record_outcome(self.store, self.store.job(job['id']), timing)

    def _run_generation(self, job):
        key, frozen = job['id'], job['payload']
        folder = self.store.folder / 'jobs' / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'frozen.json').write_text(json.dumps(frozen, ensure_ascii=False, indent=2), encoding='utf-8')
        pid = job['prompt_id']
        if not pid and job['status'] in ('submitting', 'unknown'):
            pid = self.reconcile(job)
            if not pid:
                self.store.job_update(key, status='unknown', error='提交结果未知，已停止重复提交。正在查询引擎队列和历史。')
                self.stop.wait(5)
                return
        if not pid:
            if not self.store.job_update(key, expected_status='queued', status='submitting'):
                return
            try:
                receipt = request('/prompt', {'prompt': frozen['graph'], 'client_id': frozen['client_id'],
                                              'extra_data': {'workbench_job': key}}, timeout=30)
                if 'prompt_id' not in receipt:
                    raise ValueError('工作流校验失败：' + encoded(receipt.get('node_errors', receipt)))
                pid = receipt['prompt_id']
            except urllib.error.HTTPError as error:
                raise ValueError('引擎拒绝提交：' + error.read().decode('utf-8', errors='replace')[-2000:]) from error
            except OSError:
                self.store.job_update(key, status='unknown', error='连接中断，正在核对是否已提交；不会重复生成。')
                return
        self.store.job_update(key, prompt_id=pid, status='engine_queued', error='')
        with self.timing.lock:
            self.timing.track(job)['prompt_id'] = pid
        while not self.stop.wait(2):
            if self.store.job(key)['status'] == 'cancelled':
                return
            try:
                history = request('/history/' + pid)
                if pid in history:
                    result = history[pid]
                    (folder / 'history.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
                    if result.get('status', {}).get('status_str') != 'success':
                        status = result.get('status', {})
                        failure = next((v for kind, v in reversed(status.get('messages', [])) if kind == 'execution_error'), {})
                        raise ValueError('生成失败：' + (failure.get('exception_message') or encoded(status))[:2000])
                    break
                queue = request('/queue')
                running = any(entry[1] == pid for entry in queue['queue_running'])
                if running:
                    self.timing.running(job)
                self.store.job_update(key, expected_status=('engine_queued', 'generating'), status='generating' if running else 'engine_queued')
            except (OSError, json.JSONDecodeError):
                self.progress[key] = {'message': '引擎暂时断开，保留任务等待恢复。'}
        else:
            return
        if not self.store.job_update(key, expected_status=('engine_queued', 'generating'), status='collecting'):
            return
        self.timing.collecting(job, result)
        kind = frozen['recipe']['kind']
        entries = []
        for output in result.get('outputs', {}).values():
            entries.extend(output.get('videos' if kind == 'video' else 'images', []))
        files = []
        output_root = (COMFY / 'output').resolve()
        for entry in entries:
            if entry.get('type') != 'output':
                continue
            path = (output_root / entry.get('subfolder', '') / entry['filename']).resolve()
            if not path.is_relative_to(output_root):
                raise ValueError('引擎返回的输出路径无效。')
            if path.is_file() and path.suffix.lower() in (('.mp4', '.webm', '.mov') if kind == 'video' else ('.png', '.jpg', '.webp')):
                files.append(path)
        if len(files) != 1:
            raise ValueError('生成结果不是唯一输出，请检查方案的输出收取规则。')
        doc = self.store.project(job['project'])
        title = shot(doc, job['shot'])['title'] if job['shot'] else next(a['title'] for a in doc['assets'] if a['id'] == frozen['asset'])
        snapshot = {'recipe': frozen['recipe']['id'], 'version': frozen['recipe']['version'],
                    'seed': frozen['settings']['seed'], 'prompt': frozen['settings']['prompt'],
                    'negative': frozen['settings'].get('negative', ''), 'references': frozen['settings'].get('references', []),
                    'params': frozen['settings'].get('params', {}), 'actual': frozen['actual']}
        for key_name in ('first_frame', 'last_frame', 'transition', 'dependency', 'resume_sampling', 'voice_references'):
            snapshot[key_name] = frozen['settings'].get(key_name)
        if frozen['settings'].get('retake_anchors'):
            snapshot['retake_anchors'] = frozen['settings']['retake_anchors']
        if frozen.get('batch'):
            snapshot['batch'] = frozen['batch']
        if kind == 'video':
            record = register_video(self.store, job['project'], files[0], title, folder / 'frames')
            if any(frozen['actual'].get(k) and record['metadata'][k] != frozen['actual'][k] for k in ('width', 'height')):
                raise ValueError('生成视频尺寸与所选参数不一致，请检查生成方案。')
            if frozen['actual'].get('duration') and abs(record['metadata']['duration'] - frozen['actual']['duration']) > 0.15:
                raise ValueError('生成视频时长与配方交付帧数不一致。')
            extra = {'compatibility': frozen['recipe'].get('compatibility')}
            if frozen['settings'].get('retake_anchors'):
                extra['dependency_shots'] = [v['shot'] for v in frozen['settings']['retake_anchors']]
            latent = output_root / (frozen['prefix'] + '_00001.safetensors')
            if frozen['recipe']['capabilities'].get('sampling_checkpoint'):
                from av_integrity import checkpoint_manifest,sha256
                state = (output_root / (frozen['prefix'] + '_sampling.safetensors')).resolve()
                if not state.is_relative_to(output_root) or not state.is_file():
                    raise ValueError('抽卡缺少可恢复的一采状态。')
                extra['sampling_checkpoint'] = {'path': state.relative_to(output_root).as_posix(),
                    'sha256': sha256(state)}
                if 'fingerprint' in frozen['second_pass']:
                    extra['sampling_checkpoint']['layout']=checkpoint_manifest(state,frozen['settings'])
            elif frozen['recipe']['capabilities'].get('motion_context'):
                if not latent.is_file():
                    raise ValueError('正式视频缺少完整续接数据。')
                extra.update(context_latent=latent.relative_to(output_root).as_posix(), clip_index=1)
            if frozen['dependency']:
                extra.update(dependency_shot=frozen['dependency']['shot'], dependency_take=frozen['dependency']['take'])
            candidate(self.store, job['project'], job['shot'], record, source='generated', snapshot=snapshot, candidate_id=key, extra=extra)
        else:
            record = self.store.media_add(job['project'], files[0], title, 'image', media.probe(files[0]))
            def attach(doc):
                asset = next(a for a in doc['assets'] if a['id'] == frozen['asset'])
                if not any(c['id'] == key for c in asset['candidates']):
                    asset['candidates'].append({'id': key, 'media': record['id'], 'view': frozen['view'], 'snapshot': snapshot})
            self.store.mutate(job['project'], attach)
        self.store.job_update(key, status='done', result={'media': record['id'], 'candidate': key})

    def run_export(self, job):
        payload, key = job['payload'], job['id']
        cancel = threading.Event()
        self._export_cancels[key] = cancel
        started = time.time()
        if not self.store.job_update(key, expected_status=job['status'], status='processing', result={'timing': {'started': started}}):
            self._export_cancels.pop(key, None)
            return
        target = self.store.folder / 'exports' / (key + '.mp4')
        try:
            metadata = media.assemble(payload['items'], target, payload['size'], preview=payload['mode'] == 'preview', cancel=cancel)
        finally:
            self._export_cancels.pop(key, None)
        if self.store.job(key)['status'] == 'cancelled':
            return
        record = self.store.media_add(job['project'], target, '接缝预览' if payload['seam'] else ('粗剪预览' if payload['mode'] == 'preview' else '正式成片'), 'video', metadata)
        self.store.job_update(key, status='done', result={'media': record['id'], 'signature': payload['signature'],
                              'timing': {'started': started, 'ended': time.time(), 'seconds': time.time() - started}})
        completed = self.store.job(key)
        self.timing.learn(completed, completed['result']['timing'])
        def attach(doc):
            if not any(e['job'] == key for e in doc['exports']):
                doc['exports'].append({'job': key, 'media': record['id'], 'mode': payload['mode'],
                                       'seam': payload['seam'], 'signature': payload['signature']})
        self.store.mutate(job['project'], attach)
        record_outcome(self.store, self.store.job(key))

    def cancel(self, key):
        job = self.store.job(key)
        if job['status'] in TERMINAL:
            return
        if not job['prompt_id'] and job['status'] == 'queued':
            if self.store.job_update(key, expected_status='queued', status='cancelled'):
                return
            return self.cancel(key)
        if job['kind'] == 'generation' and job['prompt_id']:
            if job['status'] == 'collecting':
                raise ValueError('结果已生成，正在收取媒体，请稍候。')
            receipt = self.cancel_prompt(job['prompt_id'])
            if not receipt.get('cancelled'):
                return False
        elif job['kind'] == 'export' and job['status'] == 'processing':
            cancel = self._export_cancels.get(key)
            if not cancel:
                raise ValueError('视频处理状态正在恢复，请稍后重试。')
            cancel.set()
        elif job['status'] in ('submitting', 'unknown'):
            raise ValueError('提交状态尚未确认，正在核对引擎；请稍后取消。')
        expected = ('engine_queued', 'generating') if job['kind'] == 'generation' else job['status']
        self.store.job_update(key, expected_status=expected, status='cancelled')

    def cancel_batch(self, project, shot_id, batch_id):
        jobs = self.store.batch_jobs(project, shot_id, batch_id)
        # Stop waiting draws first so the worker cannot start the next one.
        for job in sorted(jobs, key=lambda j: j['status'] != 'queued'):
            if job['status'] not in TERMINAL and job['status'] != 'collecting':
                self.cancel(job['id'])
        with self._queue_lock:
            self._queue_cache = None
        return {'cancelled': True}
