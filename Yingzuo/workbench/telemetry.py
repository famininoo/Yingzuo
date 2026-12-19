"""Measured queue timing. No model calls; unknown phases never count as zero."""
import asyncio
import copy
import hashlib
import json
import statistics
import threading
import time
import urllib.parse
from datetime import datetime

def epoch(value):
    if not value:
        return None
    if isinstance(value, (int, float)):
        return value / 1000 if value > 10 ** 11 else value
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError):
        return None


def event_time(value):
    return value / 1000 if isinstance(value, (int, float)) else epoch(value)


def profile(payload):
    spec, settings = payload.get('recipe', {}), payload.get('settings', {})
    if not spec:
        if not payload.get('items'):
            return None
        value = {'kind': 'export', 'mode': payload.get('mode'), 'size': payload.get('size'),
                 'duration': round(sum(float(v['out']) - float(v['in']) for v in payload['items']), 2),
                 'inputs': [{'width': v.get('metadata', {}).get('width'), 'height': v.get('metadata', {}).get('height'),
                             'fps': v.get('metadata', {}).get('fps'), 'audio': v.get('metadata', {}).get('audio')} for v in payload['items']]}
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    value = {'recipe': spec.get('id'), 'version': spec.get('version'),
             'params': settings.get('params', {}), 'actual': payload.get('actual', {}),
             'references': len(settings.get('references', [])),
             'first': bool(settings.get('first_frame')), 'last': bool(settings.get('last_frame')),
             'transition': settings.get('transition', 'cut'), 'dependency': bool(payload.get('dependency'))}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def robust(values):
    """Recent median resists one slow step or unrelated past machine load."""
    values = [float(v) for v in values if isinstance(v, (int, float)) and v > 0]
    if not values:
        return None
    center = statistics.median(values[-12:])
    kept = [v for v in values[-12:] if center / 3 <= v <= center * 3]
    return statistics.median(kept or values[-12:])


def phase_name(node, graph):
    kind = graph.get(str(node), {}).get('class_type', '').lower()
    if 'selflift' in kind:
        return '正式采样与升分辨率'
    if 'sampl' in kind:
        return '视频采样' if 'minimax' in kind or 'video' in kind else '画面采样'
    if 'decode' in kind:
        return '解码画面 / 声音'
    if 'encode' in kind or 'conditioning' in kind:
        return '处理提示词 / 参考图'
    if 'load' in kind:
        return '加载模型 / 素材'
    if 'save' in kind or 'combine' in kind:
        return '编码与保存'
    if 'upscale' in kind or 'lift' in kind:
        return '升分辨率'
    return '准备与处理'


class Timing:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.live = {}
        self.samples = {}
        # Existing successful history contributes totals only, never invented stages.
        for job in reversed(store.jobs(limit=300)):
            if job['status'] != 'done':
                continue
            timing = job['result'].get('timing')
            if not timing:
                path = store.folder / 'jobs' / job['id'] / 'history.json'
                try:
                    history = json.loads(path.read_text(encoding='utf-8'))
                    timing = self.from_history(history)
                except (OSError, ValueError):
                    continue
            self.learn(job, timing)

    @staticmethod
    def from_history(history):
        times = {name: event_time(data.get('timestamp')) for name, data in history.get('status', {}).get('messages', [])
                 if isinstance(data, dict) and name in ('execution_start', 'execution_success')}
        start, end = times.get('execution_start'), times.get('execution_success')
        return {'started': start, 'ended': end, 'seconds': end - start, 'nodes': [], 'cached': None,
                'collection_seconds': None} if start and end and end > start else {}

    def track(self, job):
        with self.lock:
            if job['id'] not in self.live:
                self.live[job['id']] = {'started': job['result'].get('timing', {}).get('started'),
                    'graph': job['payload'].get('graph', {}), 'node': None, 'nodes': {},
                    'order': [], 'cached': None, 'ended': None, 'collection_started': None,
                    'prompt_id': job.get('prompt_id'), 'message': '',
                    'partial': bool(job['result'].get('timing', {}).get('started'))}
            return self.live[job['id']]

    def event(self, job, message, now=None):
        if self.store.job(job['id'])['status'] in ('done', 'failed', 'cancelled'):
            return
        now = now if now is not None else time.time()
        kind, data = message.get('type'), message.get('data', {})
        if not isinstance(data, dict):
            return
        persist_start = None
        with self.lock:
            state = self.track(job)
            if data.get('prompt_id') and state['prompt_id'] and data['prompt_id'] != state['prompt_id']:
                return
            if kind == 'execution_start':
                state['started'] = event_time(data.get('timestamp')) or now
                state['prompt_id'] = data.get('prompt_id')
                state['message'] = ''
                state['partial'] = False
                persist_start = state['started']
            elif kind == 'execution_cached':
                state['cached'] = list(map(str, data.get('nodes', [])))
            elif kind == 'executing' and data.get('node') is not None:
                self._start(state, str(data['node']), now)
            elif kind == 'progress':
                self._progress(state, str(data.get('node') or state['node']), data, now)
            elif kind == 'progress_state':
                for node_id, value in data.get('nodes', {}).items():
                    node_id = str(node_id)
                    if value.get('state') == 'running':
                        self._progress(state, node_id, value, now)
                    elif value.get('state') == 'finished' and node_id in state['nodes']:
                        self._finish(state, node_id, now)
            elif kind in ('execution_success', 'execution_error', 'execution_interrupted'):
                state['ended'] = event_time(data.get('timestamp')) or now
                if state['node']:
                    self._finish(state, state['node'], state['ended'])
        if persist_start:
            current = self.store.job(job['id'])
            self.store.job_update(job['id'], result={**current['result'], 'timing': {'started': persist_start}})

    def _start(self, state, node, now):
        if node not in state['graph']:
            return
        if state['node'] != node:
            if state['node']:
                self._finish(state, state['node'], now)
            state['node'] = node
        if node not in state['nodes']:
            definition = state['graph'].get(node, {})
            boundary = definition.get('inputs', {}).get('transition_step') if 'selflift' in definition.get('class_type', '').lower() else None
            state['nodes'][node] = {'id': node, 'started': now, 'ended': None, 'value': 0, 'max': 0,
                                  'updates': [], 'last_progress': None, 'boundary': boundary if type(boundary) is int else None,
                                  'low_ended': None}
            state['order'].append(node)

    def _finish(self, state, node, now):
        value = state['nodes'][node]
        if value['ended'] is None:
            value['ended'] = now

    def _progress(self, state, node, data, now):
        self._start(state, node, now)
        value = state['nodes'].get(node)
        if not value or value['ended']:
            return
        current, maximum = data.get('value', 0), data.get('max', 0)
        if not isinstance(current, (int, float)) or not isinstance(maximum, (int, float)) or maximum <= 0:
            return
        # SelfLift changes the sampling stage inside one node. Do not transfer its old rate.
        if current < value['value'] or maximum != value['max']:
            value['updates'] = []
        if current > value['value'] or maximum != value['max']:
            value['updates'].append([now, current])
            value['updates'] = value['updates'][-8:]
            value['last_progress'] = now
        value.update(value=current, max=maximum)
        if value['boundary'] and current >= value['boundary'] and not value['low_ended']:
            value['low_ended'] = now

    def running(self, job, now=None):
        now = now if now is not None else time.time()
        with self.lock:
            state = self.track(job)
            if not state['started']:
                state['started'] = now  # fallback explicitly marked as observed by the queue
                state['observed'] = True

    def collecting(self, job, history):
        with self.lock:
            state = self.track(job)
            measured = self.from_history(history)
            if measured:
                state.update(started=measured['started'], ended=measured['ended'], observed=False)
            if state['node']:
                self._finish(state, state['node'], state['ended'] or time.time())
            state['collection_started'] = time.time()

    def finish(self, job):
        with self.lock:
            state = self.live.get(job['id'])
            if not state or not state['started']:
                return {}
            end = time.time()
            nodes = []
            for node_id in state['order']:
                value = state['nodes'][node_id]
                if value['ended']:
                    nodes.append({'id': node_id, 'seconds': max(0, value['ended'] - value['started']),
                                  'low_seconds': value['low_ended'] - value['started'] if value['low_ended'] else None,
                                  'tail': max(0, value['ended'] - value['last_progress']) if value['last_progress'] else 0})
            result = {'started': state['started'], 'ended': end, 'seconds': max(0, end - state['started']),
                      'nodes': [] if state.get('partial') else nodes, 'cached': state['cached'], 'observed': state.get('observed', False),
                      'collection_seconds': end - state['collection_started'] if state['collection_started'] else None}
            self.live.pop(job['id'], None)
        if job['status'] == 'done':
            self.learn(job, result)
        return result

    def learn(self, job, timing):
        key = profile(job['payload'])
        if not key or not timing or not timing.get('seconds') or timing.get('observed'):
            return
        with self.lock:
            values = self.samples.setdefault(key, [])
            values.append(copy.deepcopy(timing))
            del values[:-12]

    def history(self, job, state=None):
        values = self.samples.get(profile(job['payload']), [])
        if state and state.get('cached') is not None:
            loaders = {k for k, v in state['graph'].items() if 'load' in v.get('class_type', '').lower()}
            warm = bool(loaders) and loaders <= set(state['cached'])
            matched = [v for v in values if v.get('cached') is not None and
                       (bool(loaders) and loaders <= set(v['cached'])) == warm]
            if matched:
                return matched
        return values

    def expected(self, job):
        with self.lock:
            samples = self.history(job)
            return robust([v['seconds'] for v in samples])

    def snapshot(self, job, now=None):
        now = now if now is not None else time.time()
        with self.lock:
            state = copy.deepcopy(self.live.get(job['id']))
            samples = copy.deepcopy(self.history(job, state))
        started = state.get('started') if state else job['result'].get('timing', {}).get('started')
        elapsed = max(0, now - started) if started else None
        result = {'elapsed': elapsed, 'observed': bool(state and state.get('observed')), 'phase': '等待生成引擎',
                  'value': None, 'max': None, 'remaining': None, 'range': None, 'phase_remaining': None,
                  'samples': len(samples), 'basis': '正在学习本方案耗时'}
        if job['status'] == 'collecting':
            result['phase'] = '收取视频 / 提取首末帧'
        elif job['status'] == 'processing':
            result['phase'] = '拼接与编码视频'
        elif job['status'] in ('submitting', 'unknown'):
            result['phase'] = '核对提交状态' if job['status'] == 'unknown' else '提交到生成引擎'
        elif started:
            result['phase'] = '加载与处理'
        node = state['nodes'].get(state['node']) if state and state['node'] else None
        node_remaining = None
        stalled = False
        if node and job['status'] != 'collecting':
            result['phase'] = phase_name(state['node'], state['graph'])
            result.update(value=node['value'] if node['max'] > 1 else None, max=node['max'] if node['max'] > 1 else None)
            # First step includes model transfer/warmup. Only successive increments establish a speed.
            updates = node['updates']
            boundary = node.get('boundary')
            high = boundary and node['value'] >= boundary
            phase_end = node['max']
            if boundary:
                result['phase'] = '2采 · 升分辨率' if high else '1采 · 构图与动作'
                result.update(value=max(0, node['value'] - boundary) if high else node['value'],
                              max=node['max'] - boundary if high else boundary)
                updates = [u for u in updates if u[1] > boundary] if high else [u for u in updates if u[1] <= boundary]
                phase_end = node['max'] if high else boundary
            rates = [(b[0] - a[0]) / (b[1] - a[1]) for a, b in zip(updates, updates[1:]) if b[1] > a[1]]
            rate = robust(rates)
            if rate and phase_end > 1 and node['value'] < phase_end:
                node_remaining = max(0, rate * (phase_end - node['value']) - (now - updates[-1][0]))
                # A stalled step must not keep counting down to zero.
                if now - updates[-1][0] > rate * 2:
                    node_remaining = None
                    stalled = True
                    result['basis'] = '本步骤耗时超出最近速度，重新估计中'
                else:
                    result['phase_remaining'] = node_remaining
        predictions = []
        if elapsed is not None and samples and not stalled:
            for sample in samples:
                order = [v['id'] for v in sample.get('nodes', [])]
                if job['status'] == 'collecting' and sample.get('collection_seconds') is not None and state:
                    predictions.append(max(0, sample['collection_seconds'] - (now - state['collection_started'])))
                elif node and state['node'] in order:
                    index = order.index(state['node'])
                    current = sample['nodes'][index]
                    own = (node_remaining + current.get('tail', 0)) if node_remaining is not None else max(0, current['seconds'] - (now - node['started']))
                    if node.get('boundary') and node['value'] < node['boundary']:
                        # The first-stage speed never predicts the much slower second stage.
                        if node_remaining is not None and current.get('low_seconds') is not None:
                            own = node_remaining + max(0, current['seconds'] - current['low_seconds'])
                        else:
                            own = max(0, current['seconds'] - (now - node['started']))
                    done = {k for k, v in state['nodes'].items() if v['ended']} | set(state['cached'] or [])
                    future = sum(v['seconds'] for v in sample['nodes'][index + 1:] if v['id'] not in done)
                    predictions.append(own + future + (sample.get('collection_seconds') or 0))
                else:
                    predictions.append(max(0, sample['seconds'] - elapsed))
            remaining = robust(predictions)
            if remaining is not None and remaining >= 2:
                spread = max(remaining * (.25 if len(samples) >= 3 else .5), (max(predictions) - min(predictions)) / 2, 3)
                result.update(remaining=remaining, range=[max(0, remaining - spread), remaining + spread],
                              basis=('实测步速 + 后续阶段历史' if node_remaining is not None and any(state['node'] in [n['id'] for n in v.get('nodes', [])] for v in samples) else '同方案历史耗时') + f' · {len(samples)} 次')
            else:
                result['basis'] = '已超过历史预计耗时，重新估计中'
        return result


class ProgressSocket:
    """Listen only on the workbench-owned client ID; never displace canvas clients."""
    def __init__(self, timing, job, engine_stop, base_url):
        self.timing, self.job, self.engine_stop = timing, job, engine_stop
        self.url = base_url.replace('http://', 'ws://').replace('https://', 'wss://') + '/ws?clientId=' + urllib.parse.quote(job['payload']['client_id'])
        self.stop, self.ready = threading.Event(), threading.Event()

    def __enter__(self):
        self.timing.track(self.job)
        threading.Thread(target=self._run, name='workbench-progress', daemon=True).start()
        self.ready.wait(1.5)
        return self

    def __exit__(self, *args):
        self.stop.set()

    def _run(self):
        try:
            asyncio.run(self._listen())
        except Exception:
            self.ready.set()  # Event telemetry is optional; submission/reconciliation remains durable.

    async def _listen(self):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=1.5)) as session:
            while not self.stop.is_set() and not self.engine_stop.is_set():
                try:
                    async with session.ws_connect(self.url, heartbeat=20, max_msg_size=4 * 1024 * 1024) as socket:
                        self.ready.set()
                        while not self.stop.is_set() and not self.engine_stop.is_set():
                            try:
                                message = await socket.receive(timeout=.5)
                            except asyncio.TimeoutError:
                                continue
                            if message.type == aiohttp.WSMsgType.TEXT:
                                self.timing.event(self.job, json.loads(message.data))
                            elif message.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                                break
                except (OSError, ValueError, asyncio.TimeoutError, aiohttp.ClientError):
                    self.ready.set()
                for _ in range(10):
                    if self.stop.is_set() or self.engine_stop.is_set():
                        return
                    await asyncio.sleep(.2)
