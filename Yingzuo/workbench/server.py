"""Local video production website, independent of the previous workbench."""
import argparse
import os
import gzip
import json
import mimetypes
import re
import secrets
import hmac
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from store import Store, new_shot, next_shot_title, shot, take, uid, encoded
from recipes import Recipes, profile
from engine import Engine, signature
from workspace import public_media, register_video, candidate, adoption, continuation, timeline, import_package, invalidate_dependents, switch_recipe, reject_batch, archive_candidate, archive_shot, retake_prepare
import media
import cards
from handoff import to_post
from workspace import cancel_retake
import ai_context
from trash import Trash, referenced_media as trash_referenced
from library import Library

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / 'web'
DEMO = ROOT.parent / 'post/example/bell.mp4'


class Application:
    def __init__(self, data=None, *, workers=True, offline=False):
        if profile()!='portable':
            from bootstrap import install
            install()
        self.request_gate = threading.Lock()
        self.writing = 0
        self.paused = False
        self.store = Store(data or ROOT / 'data')
        self.recipes = Recipes()
        self.engine = Engine(self.store, self.recipes, start=workers, offline=offline)
        self.trash = Trash(self.store.folder)
        self.library = Library(self.store.folder)

    def state(self, project=None):
        projects = self.store.projects()
        chosen = self.store.project(project) if project else None
        try:
            definitions = self.engine.info()
        except OSError:
            definitions = {}
        specs = [{**{k: v for k, v in r.items() if k not in ('graph', 'templates', 'bindings')},
                  'readiness': self.recipes.readiness(r, definitions)} for r in self.recipes.all()]
        jobs = self.store.jobs(project) if chosen else []
        public_jobs = [{k: j[k] for k in ('id', 'shot', 'kind', 'status', 'error', 'result', 'created', 'updated')} |
                       {'title': j['payload'].get('settings', {}).get('title', '参考图' if j['kind'] == 'generation' else '视频处理'),
                        'recipe': j['payload'].get('recipe', {}).get('name'),
                        'asset': j['payload'].get('asset'), 'batch': j['payload'].get('batch'), 'request_key': j['request_key'],
                        'seed': j['payload'].get('settings', {}).get('seed'),
                        'mode': j['payload'].get('mode'), 'seam': j['payload'].get('seam')}
                       for j in jobs]
        return {'profile': profile(), 'demo': DEMO.is_file(), 'editor_port': int(os.environ.get('WORKBENCH_POST_PORT','18868')), 'candidate_archive': True, 'projects': [{'id': p['id'], 'title': p['title'], 'description': p['description'],
                             'shots': len(p['shots']), 'adopted': sum(bool(s['adopted']) for s in p['shots']),
                             'assets': sum(not a.get('archived') for a in p['assets']), 'updated': p['updated'], 'example': p.get('example', False)} for p in projects],
                'project': chosen, 'media': [public_media(r) for r in self.store.media_list(project)] if chosen else [],
                'jobs': public_jobs, 'recipes': specs, 'engine': self.engine.health(),
                'timeline_signature': signature(timeline(self.store, project)) if chosen else None}

    def action(self, route, body):
        store = self.store
        if route in ('/api/engine/start', '/api/generate', '/api/jobs/cancel-batch') and self.engine.offline:
            raise ValueError('离线审阅模式不连接引擎，请使用检查输入或导入已有候选。')
        if route in ('/api/jobs/cancel', '/api/queue/cancel'):
            if route == '/api/queue/cancel' and body.get('source') != 'workbench':
                raise ValueError('请在提交任务的原工具中取消。')
            if self.engine.offline and store.job(body.get('job') or body.get('id'))['kind'] != 'export':
                raise ValueError('离线审阅模式只可取消本库导出。')
        if route in ('/api/cards/review','/api/cards/apply'):
            return cards.handle(store,self.recipes,body,apply=route.endswith('/apply'))
        if route == '/api/cards/export':
            return cards.export(store,self.recipes,body['project'],body['shots'])
        if route == '/api/cards/unbind':
            def unbind(doc):
                value=shot(doc,body['shot'])
                value.pop('card_audio',None)
                value['prompt_stale']=True
            return store.mutate(body['project'],unbind)[0]
        if route == '/api/library/save':
            return {'entry': self.library.save(store, body['project'], body['asset'], title=body.get('title'))}
        if route == '/api/library/import':
            asset = self.library.import_asset(store, body['project'], body['entry'], title=body.get('title'))
            return {'asset': asset, 'project': store.project(body['project'])}
        if route == '/api/library/delete':
            return self.library.delete(body['entry'], self.trash)
        if route == '/api/trash/send':
            project = body['project']
            doc = store.project(project)
            wanted = list(dict.fromkeys(body.get('media') or []))
            if not wanted:
                raise ValueError('请选择要清理的素材。')
            referenced = trash_referenced(doc)
            blocked = [k for k in wanted if k in referenced]
            if blocked:
                raise ValueError('这些素材仍被镜头或资产引用，先解除引用再清理。')
            records = [store.media(k) for k in wanted]
            entry = self.trash.send([r['path'] for r in records], reason=body.get('reason', '手动清理'),
                                    meta={'project': project, 'media': wanted})
            store.media_delete(wanted)
            return {'entry': entry, 'removed': len(records)}
        if route == '/api/trash/restore':
            entry = self.trash.restore(body['id'])
            return {'restored': entry['id'], 'files': len(entry['files'])}
        if route == '/api/trash/purge':
            return self.trash.purge(body.get('id'), older_than_days=body.get('days'))
        if route == '/api/engine/start':
            if profile()=='portable':
                raise ValueError('请在映作启动器中核对外部引擎。')
            return self.engine.start_engine()
        if route == '/api/context/select':
            shot(store.project(body['project']), body['shot'])
            return store.context({'project': body['project'], 'shot': body['shot']})
        if route == '/api/ai/apply':
            return ai_context.apply_prompt(store, self.recipes, body['project'], body['shot'], body['package'])
        if route == '/api/projects':
            return store.create(body['title'])
        if route == '/api/project/save':
            def save(doc):
                for field in ('title', 'description', 'script'):
                    if field in body:
                        text = str(body[field])[:100 if field == 'title' else 100000]
                        if field == 'title' and not text.strip():
                            raise ValueError('作品名称不能为空。')
                        doc[field] = text
            return store.mutate(body['project'], save)[0]
        if route == '/api/shot/add':
            def add(doc):
                item = new_shot(body.get('title', next_shot_title(doc)))
                if body.get('copy'):
                    original = shot(doc, body['copy'])
                    for key in ('prompt', 'negative', 'recipe', 'params', 'recipe_params', 'references', 'reference_reserve', 'reference_roles', 'first_frame', 'last_frame', 'anchor_reserve', 'seed', 'randomize', 'batch_count', 'notes', 'ai_request', 'card_audio'):
                        if key not in original:
                            continue
                        item[key] = original[key]
                    item['title'] = original['title'] + ' · 副本'
                doc['shots'].append(item)
                return item['id']
            document, key = store.mutate(body['project'], add)
            return {'project': document, 'shot': key}
        if route == '/api/shot/archive':
            document = archive_shot(store, body['project'], body['shot'], bool(body.get('restore', False)))
            try:
                self.engine.export(body['project'])
            except ValueError:
                pass
            return document
        if route == '/api/post/create':
            return to_post(store,body['project'])
        if route == '/api/shot/retake-cancel':
            return cancel_retake(store,body['project'],body['shot'])
        if route == '/api/shot/retake':
            return retake_prepare(store, self.recipes, body['project'], body['shot'])
        if route == '/api/shot/second-pass':
            if self.recipes.portable:
                raise ValueError('便携版使用独立小样或单任务高清方案。')
            from sampling import prepare_second_pass
            return prepare_second_pass(store, body['project'], body['shot'], body['take'])
        if route == '/api/shot/scheme':
            return switch_recipe(store, self.recipes, body['project'], body['shot'], body['recipe'])
        if route == '/api/shot/save':
            def save(doc):
                item = shot(doc, body['shot'])
                old_trim = (item['trim_in'], item['trim_out'])
                old_signature = item.get('prompt_reference_signature')
                values = body['values']
                allowed = {'title', 'prompt', 'negative', 'recipe', 'params', 'references', 'seed', 'randomize',
                           'first_frame', 'last_frame', 'transition', 'trim_in', 'trim_out', 'notes', 'ai_request', 'reference_roles', 'batch_count', 'dependency', 'retake_anchors'}
                if not isinstance(values, dict) or not values.keys() <= allowed:
                    raise ValueError('镜头设置格式无效。')
                if 'recipe' in values:
                    self.recipes.get(values['recipe'])
                if 'transition' in values and values['transition'] not in ('continue', 'reframe', 'cut'):
                    raise ValueError('衔接方式无效。')
                if values.get('dependency') is not None:
                    dependency = values['dependency']
                    if not isinstance(dependency, dict) or set(dependency) != {'shot', 'take'}:
                        raise ValueError('上段绑定格式无效。')
                    take(shot(doc, dependency['shot'], include_archived=True), dependency['take'])
                if 'retake_anchors' in values and not isinstance(values['retake_anchors'], list):
                    raise ValueError('首末帧重拍的绑定格式无效。')
                if 'batch_count' in values and (type(values['batch_count']) is not int or not 1 <= values['batch_count'] <= 5):
                    raise ValueError('抽卡次数请选择1至5的整数。')
                if 'title' in values:
                    values['title'] = str(values['title']).strip()[:100]
                    if not values['title']:
                        raise ValueError('镜头名称不能为空。')
                for key in ('trim_in', 'trim_out'):
                    if key in values and values[key] is not None:
                        values[key] = float(values[key])
                        if values[key] < 0:
                            raise ValueError('裁切时间不能为负数。')
                item.update(values)
                if 'prompt' in values:
                    item.pop('prompt_reference_signature', None)
                    item['prompt_stale'] = False
                elif old_signature and any(k in values for k in ('references', 'reference_roles', 'first_frame', 'last_frame', 'recipe', 'params')):
                    item['prompt_stale'] = ai_context.context(store, self.recipes, body['project'], item['id'], document=doc)['reference_signature'] != old_signature
                if item['adopted']:
                    record = store.media(take(item)['media'])
                    end = item['trim_out'] if item['trim_out'] is not None else record['metadata']['duration']
                    if not 0 <= item['trim_in'] < end <= record['metadata']['duration'] + 0.02:
                        raise ValueError('请填写视频时长以内的有效裁切区间。')
                    if old_trim != (item['trim_in'], item['trim_out']):
                        invalidate_dependents(doc, item['id'])
            return store.mutate(body['project'], save)[0]
        if route == '/api/shot/order':
            def order(doc):
                keys = body['order']
                if sorted(keys) != sorted(s['id'] for s in doc['shots']):
                    raise ValueError('镜头列表已变化，请刷新后重试。')
                index = {s['id']: s for s in doc['shots']}
                doc['shots'] = [index[k] for k in keys]
            document = store.mutate(body['project'], order)[0]
            try:
                self.engine.export(body['project'])
            except ValueError:
                pass
            return document
        if route == '/api/adopt':
            result = adoption(store, body['project'], body['shot'], body.get('take'))
            try:
                self.engine.export(body['project'])
            except ValueError:
                pass
            return result
        if route == '/api/candidate/from-media':
            record = store.media(body['media'])
            if record['project'] != body['project'] or record['kind'] != 'video':
                raise ValueError('请选择当前作品中的视频素材。')
            return candidate(store, body['project'], body['shot'], record)
        if route == '/api/candidate/archive':
            return archive_candidate(store, body['project'], body['shot'], body['take'], bool(body.get('archived', True)))
        if route == '/api/continue':
            document, key = continuation(store, body['project'], body['shot'], body.get('mode', 'continue'))
            return {'project': document, 'shot': key}
        if route == '/api/asset/add':
            def add(doc):
                title = str(body.get('title', '新素材')).strip()[:100]
                if not title:
                    raise ValueError('素材名称不能为空。')
                item = {'id': uid(), 'title': title, 'type': str(body.get('type', '其他'))[:40],
                        'prompt': body.get('prompt', ''), 'negative': body.get('negative', ''), 'views': {}, 'candidates': []}
                doc['assets'].append(item)
                return item['id']
            document, key = store.mutate(body['project'], add)
            return {'project': document, 'asset': key}
        if route == '/api/asset/voice':
            def bind(doc):
                asset = next((a for a in doc['assets'] if a['id'] == body['asset'] and not a.get('archived')), None)
                if not asset or asset['type'] in ('声音', '视频'):
                    raise ValueError('请选择当前作品中的角色素材。')
                key = body.get('media')
                if key:
                    record = store.media(key)
                    if record['project'] != body['project'] or record['kind'] != 'audio' or record['metadata'].get('archived'):
                        raise ValueError('请选择当前作品中可用的声音素材。')
                    if not .25 <= record['metadata']['duration'] <= 15:
                        raise ValueError('声音参考需要 0.25 至 15 秒的音频。')
                changed = asset.get('voice_media') != (key or None)
                asset['voice_media'] = key or None
                pictures = set(asset['views'].values()) | {c['media'] for c in asset['candidates']}
                for value in doc['shots']:
                    if changed and value.get('prompt_reference_signature') and pictures.intersection(value['references']):
                        value['prompt_stale'] = True
            return store.mutate(body['project'], bind)[0]
        if route == '/api/voice/extract':
            record = store.media(body['media'])
            if record['project'] != body['project'] or record['kind'] != 'video':
                raise ValueError('请选择当前作品中的视频片段。')
            title = str(body.get('title', '角色声音参考')).strip()[:100]
            if not title:
                raise ValueError('请填写声音素材名称。')
            asset_id = body.get('asset')
            if asset_id and not any(a['id'] == asset_id and not a.get('archived') and a['type'] not in ('声音', '视频')
                                    for a in store.project(body['project'])['assets']):
                raise ValueError('请选择当前作品中的角色素材。')
            target = store.folder / 'voices' / (uid() + '.wav')
            metadata = media.extract_voice(record['path'], target, body['start'], body['end'])
            metadata.update(source_media=record['id'], source_start=float(body['start']), source_end=float(body['end']))
            audio = store.media_add(body['project'], target, title, 'audio', metadata)
            def attach(doc):
                doc['assets'].append({'id': uid(), 'title': title, 'type': '声音', 'prompt': '', 'negative': '',
                    'views': {'default': audio['id']}, 'candidates': [{'id': uid(), 'media': audio['id'], 'view': 'default'}]})
            store.mutate(body['project'], attach)
            if asset_id:
                self.action('/api/asset/voice', {'project': body['project'], 'asset': asset_id, 'media': audio['id']})
            return public_media(audio)
        if route in ('/api/asset/save', '/api/asset/archive'):
            def edit(doc):
                asset = next((a for a in doc['assets'] if a['id'] == body['asset']), None)
                if not asset:
                    raise ValueError('素材不存在。')
                if route.endswith('/archive'):
                    asset['archived'] = bool(body.get('archived', True))
                else:
                    values = body['values']
                    if not isinstance(values, dict) or not values.keys() <= {'title', 'type', 'prompt', 'negative'}:
                        raise ValueError('素材设置格式无效。')
                    if 'title' in values:
                        values['title'] = str(values['title']).strip()[:100]
                        if not values['title']:
                            raise ValueError('素材名称不能为空。')
                    asset.update(values)
                    for value in doc['shots']:
                        if value.get('prompt_reference_signature'):
                            value['prompt_stale'] = ai_context.context(store, self.recipes, body['project'], value['id'], document=doc)['reference_signature'] != value['prompt_reference_signature']
            return store.mutate(body['project'], edit)[0]
        if route == '/api/media/save':
            return public_media(store.media_edit(body['project'], body['media'], title=body['title']))
        if route == '/api/media/archive':
            return public_media(store.media_edit(body['project'], body['media'], archived=body.get('archived', True)))
        if route == '/api/asset/adopt':
            def adopt(doc):
                asset = next((a for a in doc['assets'] if a['id'] == body['asset']), None)
                if not asset:
                    raise ValueError('素材不存在。')
                selected = next((c for c in asset['candidates'] if c['id'] == body['candidate']), None)
                if not selected:
                    raise ValueError('素材候选不存在。')
                view = body.get('view', selected.get('view', 'default'))
                asset['views'][view] = selected['media']
            return store.mutate(body['project'], adopt)[0]
        if route == '/api/preflight':
            settings = body.get('settings') or shot(store.project(body['project']), body['shot'])
            frozen = self.engine.freeze(body['project'], settings)
            return {'actual': frozen['actual'], 'seed': frozen['settings']['seed'], 'recipe': frozen['recipe']['name'],
                    'nodes': len(frozen['graph']), 'offline': self.engine.offline, 'submitted': False}
        if route == '/api/generate':
            return self.engine.generate(body)
        if route == '/api/jobs/cancel':
            self.engine.cancel(body['job'])
            return {'cancelled': True}
        if route == '/api/queue/cancel':
            return self.engine.cancel_queue(body)
        if route == '/api/jobs/cancel-batch':
            return self.engine.cancel_batch(body['project'], body['shot'], body['batch'])
        if route == '/api/candidates/reject-batch':
            result = reject_batch(store, body['project'], body['shot'], body['batch'])
            try:
                self.engine.export(body['project'])
            except ValueError:
                pass
            return result
        if route == '/api/export':
            return self.engine.export(body['project'], mode=body.get('mode', 'preview'), size=body.get('size'),
                                      seam=body.get('seam'), request_key=body.get('request_key'), variant=body.get('variant'))
        if route == '/api/import':
            document, key = import_package(store, body['project'], body['package'], registry=self.recipes)
            return {'project': document, 'shot': key}
        if route == '/api/schemes/install':
            if self.recipes.portable:
                raise ValueError('便携版仅启用随附的三种视频方案。')
            return self.recipes.install(body['package'], self.engine.info())
        if route == '/api/schemes/activate':
            return self.recipes.activate(body['id'], body['version'])
        if route == '/api/schemes/defaults':
            return self.recipes.set_defaults(body['id'], body.get('values'))
        raise ValueError('没有这个操作。')

class Handler(BaseHTTPRequestHandler):
    server_version = 'VideoWorkbench/1.0'

    @property
    def app(self):
        return self.server.app

    def log_message(self, format, *args):
        if '/api/state' not in str(args[0] if args else ''):
            super().log_message(format, *args)

    def json(self, value, status=200):
        data = encoded(value).encode('utf-8')
        # /api/state 单次就 1 MB 上下，前端每 3 秒轮一次；gzip 后约 1/8，浏览器透明解压。
        compress = len(data) > 65536 and 'gzip' in (self.headers.get('Accept-Encoding') or '')
        if compress:
            data = gzip.compress(data, 6)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        if compress:
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Vary', 'Accept-Encoding')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path == '/api/health':
                health={'ready':True,'service':'video-workbench','offline':self.app.engine.offline,'pid':os.getpid()}
                token=os.environ.get('YINGZUO_LAUNCH_TOKEN')
                if token:
                    marker=f"{self.server.server_port}/{os.getpid()}".encode()
                    health['owner']=hmac.digest(token.encode(),marker,'sha256').hex()
                self.json(health)
            elif parsed.path in ('/api/context', '/api/ai/reference-sheet', '/api/ai/reference-bundle'):
                packet = ai_context.context(self.app.store, self.app.recipes, query.get('project', [None])[0], query.get('shot', [None])[0])
                sheet, bundle = ai_context.assets(self.app.store, packet, include_bundle=parsed.path.endswith('reference-bundle'))
                if parsed.path == '/api/context':
                    arguments = urllib.parse.urlencode({'project': packet['project_id'], 'shot': packet['shot_id'], 'v': packet['reference_signature']})
                    self.json({**packet, 'sheet_path': str(sheet), 'sheet_url': '/api/ai/reference-sheet?' + arguments,
                               'bundle_url': '/api/ai/reference-bundle?' + arguments})
                else:
                    self.file(bundle if parsed.path.endswith('reference-bundle') else sheet, download=bool(query.get('download')), no_cache=True)
            elif parsed.path == '/api/state':
                self.json(self.app.state(query.get('project', [None])[0]))
            elif parsed.path == '/api/queue':
                self.json({**self.app.engine.queue(),'profile':profile()})
            elif parsed.path == '/api/demo':
                self.file(DEMO)
            elif parsed.path == '/api/metrics':
                limit = int(query.get('limit', ['200'])[0])
                self.json({'summary': self.app.store.metrics_summary(query.get('project', [None])[0]),
                           'recent': self.app.store.metrics(query.get('project', [None])[0], limit=limit)})
            elif parsed.path == '/api/trash':
                project = query.get('project', [None])[0]
                orphans = self.app.trash.orphans(self.app.store, project)
                self.json({'entries': self.app.trash.entries(), 'orphans': orphans,
                           'orphan_size': sum(v['size'] for v in orphans),
                           'size': sum(v['size'] for v in self.app.trash.entries())})
            elif parsed.path == '/api/library':
                self.json({'entries': self.app.library.entries()})
            elif parsed.path.startswith('/api/library/'):
                parts = parsed.path.split('/')
                if len(parts) < 5:
                    raise ValueError('库文件地址无效。')
                path = self.app.library.file(parts[3], parts[4])
                self.file(path, no_cache=True)
            elif parsed.path == '/api/cards/bundle':
                data=cards.export(self.app.store,self.app.recipes,query['project'][0],query['shot'],archive=True)
                self.send_response(200)
                self.send_header('Content-Type','application/zip')
                self.send_header('Content-Disposition','attachment; filename="cards.zip"')
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif parsed.path == '/api/project/export':
                doc = self.app.store.project(query['project'][0])
                self.json({'format': 'video-workbench.project/1', 'project': doc,
                           'media': [public_media(r) for r in self.app.store.media_list(doc['id'])]})
            elif parsed.path == '/api/production-template':
                self.json({'format': 'video-workbench.production/1', 'script': '在这里填写剧本。',
                    'description': '作品风格与目标。', 'assets': [{'title': '主角', 'type': '人物', 'prompt': '人物正向提示词', 'negative': '任务相关负向提示词'}],
                    'shots': [{'title': '镜头 01', 'prompt': '视频生成提示词', 'notes': '镜头意图与衔接要求',
                               'references': ['主角'], 'params': {'duration': 5.2 if profile()=='portable' else 10.1}}]})
            elif parsed.path == '/api/scheme-template':
                spec = self.app.recipes.get('image-z')
                self.json({'format': 'video-workbench.recipe/1', 'id': 'my-image', 'version': '1.0',
                    'name': '我的通用生图方案', 'kind': 'image', 'adapter': 'mapped',
                    'description': '可直接使用的接入示例，按需替换工作流与映射。',
                    'capabilities': {'references': 0, 'negative': True, 'first_frame': False, 'last_frame': False,
                                     'motion_context': False}, 'fields': spec['fields'],
                    'graph': self.app.recipes.graph(spec),
                    'bindings': {'positive': [['2', 'text']], 'negative': [['3', 'text']], 'seed': [['8', 'seed']],
                        'prefix': [['21', 'filename_prefix']], 'width': [['7', 'width']], 'height': [['7', 'height']],
                        'steps': [['8', 'steps']], 'cfg': [['8', 'cfg']]}})
            elif parsed.path.startswith('/media/'):
                record = self.app.store.media(parsed.path.split('/')[-1])
                self.file(Path(record['path']), download=bool(query.get('download')))
            else:
                relative = parsed.path.lstrip('/') or 'index.html'
                path = (PUBLIC / urllib.parse.unquote(relative)).resolve()
                if not path.is_relative_to(PUBLIC.resolve()):
                    self.send_error(403)
                    return
                self.file(path)
        except (ValueError, KeyError, OSError) as error:
            self.json({'error': str(error)}, 400)

    def do_POST(self):
        if self.path in ('/api/launcher/pause','/api/launcher/resume','/api/launcher/close'):
            token=os.environ.get('YINGZUO_LAUNCH_TOKEN')
            supplied=self.headers.get('X-Yingzuo-Session','')
            if (not token or self.headers.get('Origin') or not supplied.isascii()
                    or not secrets.compare_digest(token,supplied)):
                return self.json({'error':'仅允许本机启动器协调退出。'},403)
            with self.app.request_gate:
                if self.path.endswith('/close'):
                    if not self.app.paused:
                        return self.json({'error':'请先确认没有活动任务。'},409)
                    self.json({'pid':os.getpid(),'closing':True})
                    self.server.shutdown()
                    return
                if self.path.endswith('/resume'):
                    self.app.paused=False
                elif self.app.writing or self.app.store.jobs(active=True):
                    return self.json({'pid':os.getpid(),'paused':False,
                                      'message':'工作台正在保存、上传、生成或导出。请等任务结束后再停止。'})
                else:
                    self.app.paused=True
                return self.json({'pid':os.getpid(),'paused':self.app.paused})
        with self.app.request_gate:
            if self.app.paused:
                return self.json({'error':'工作台正在安全停止，请先回到启动器。'},409)
            self.app.writing+=1
        try:
            self.handle_action()
        finally:
            with self.app.request_gate:
                self.app.writing-=1

    def handle_action(self):
        route = urllib.parse.urlparse(self.path).path
        origin = self.headers.get('Origin')
        if (origin and origin != 'http://' + self.headers.get('Host', '')) or self.headers.get('X-Workbench') != '1':
            self.json({'error': '请从本机工作台执行此操作。'}, 403)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if route == '/api/upload':
                if not 0 < size <= 512 * 1024 * 1024:
                    raise ValueError('单个文件须小于 512 MB。')
                self.upload(size)
                return
            limit = 92 if route in ('/api/cards/review', '/api/cards/apply') else 4
            if not 0 < size <= limit * 1024 * 1024:
                raise ValueError(f'请求为空或超过 {limit} MB。')
            body = json.loads(self.rfile.read(size))
            self.json(self.app.action(route, body))
        except (ValueError, KeyError, TypeError, OSError) as error:
            self.json({'error': str(error)}, 400)
        except Exception as error:
            traceback.print_exc()
            self.json({'error': '操作失败：' + str(error)}, 500)

    def upload(self, size):
        project = self.headers['X-Project']
        self.app.store.project(project)
        title = urllib.parse.unquote(self.headers.get('X-File-Name', '素材'))
        suffix = Path(title).suffix.lower()
        audio_suffixes = ('.wav', '.mp3', '.flac', '.m4a', '.ogg', '.aac')
        if suffix not in ('.png', '.jpg', '.jpeg', '.webp', '.mp4', '.mov', '.webm') + audio_suffixes:
            raise ValueError('支持常见图片、视频，以及 WAV、MP3、FLAC、M4A、OGG、AAC 音频。')
        if suffix in audio_suffixes and self.headers.get('X-Purpose') == 'candidate':
            raise ValueError('镜头候选需要视频，音频请上传到素材库。')
        target = self.app.store.folder / 'uploads' / (uid() + suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
        remaining = size
        with target.open('wb') as stream:
            while remaining:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise ValueError('文件上传中断，请重试。')
                stream.write(chunk)
                remaining -= len(chunk)
        purpose = self.headers.get('X-Purpose', 'asset')
        if suffix in ('.mp4', '.mov', '.webm'):
            record = register_video(self.app.store, project, target, title,
                                     self.app.store.folder / 'frames' / uid())
            if purpose == 'candidate':
                candidate(self.app.store, project, self.headers['X-Shot'], record)
        elif suffix in audio_suffixes:
            info = media.probe(target)
            if not .25 <= info['duration'] <= 15:
                raise ValueError('声音参考需要 0.25 至 15 秒的音频；长视频可先提取一段对白。')
            record = self.app.store.media_add(project, target, title, 'audio', info)
        else:
            record = self.app.store.media_add(project, target, title, 'image', media.probe(target))
        if purpose == 'asset':
            asset_id = self.headers.get('X-Asset')
            view = self.headers.get('X-View', 'default')
            def attach(doc):
                asset = next((a for a in doc['assets'] if a['id'] == asset_id), None)
                if not asset:
                    asset = {'id': uid(), 'title': Path(title).stem, 'type': {'video': '视频', 'audio': '声音'}.get(record['kind'], '其他'),
                             'prompt': '', 'negative': '', 'views': {}, 'candidates': []}
                    doc['assets'].append(asset)
                asset['candidates'].append({'id': uid(), 'media': record['id'], 'view': view})
                asset['views'][view] = record['id']
            self.app.store.mutate(project, attach)
        self.json(public_media(record))

    def file(self, path, download=False, no_cache=False):
        if not path.is_file():
            self.send_error(404)
            return
        length = path.stat().st_size
        start, end, status = 0, length - 1, 200
        header = self.headers.get('Range')
        if header:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
            if not match:
                self.send_error(416)
                return
            if match[1]:
                start, end = int(match[1]), int(match[2]) if match[2] else end
            else:
                start = max(0, length - int(match[2]))
            end = min(end, length - 1)
            if start > end or start >= length:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{length}')
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header('Content-Type', mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Cache-Control', 'no-cache' if no_cache or path.is_relative_to(PUBLIC) else 'private, max-age=3600')
        if status == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{length}')
        if download:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(path.name))
        self.end_headers()
        try:
            with path.open('rb') as stream:
                stream.seek(start)
                left = end - start + 1
                while left:
                    chunk = stream.read(min(1024 * 256, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--data')
    parser.add_argument('--offline', action='store_true', help='离线审阅、结构预检和 CPU 剪辑，不连接生成引擎')
    args = parser.parse_args()
    application = Application(args.data, offline=args.offline)
    service = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    service.app = application
    print(f'视频制作工作台 http://127.0.0.1:{args.port}', flush=True)
    service.serve_forever()
