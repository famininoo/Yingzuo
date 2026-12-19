"""Human production actions; no legacy stages or fixed clip/shot mapping."""
import copy
import json
from pathlib import Path
from store import new_shot, next_shot_title, shot, take, uid, stamp
import media
from recipes import field_values


def public_media(record):
    return {k: v for k, v in record.items() if k != 'path'} | {'url': '/media/' + record['id']}


def voice_references(store, doc, settings, spec):
    """One voice per referenced character, ordered by its first Picture."""
    if not spec['capabilities'].get('audio_references'):
        return []
    result, seen = [], set()
    pictures = settings.get('references', [])
    if 'card_audio' in settings:
        pairs = []
        for binding in settings['card_audio']:
            index = binding['picture']
            if not 1<=index<=len(pictures) or pictures[index-1]!=binding['image']:
                raise ValueError(f'镜头卡声音对应的 Picture {index} 已变化，请恢复图片顺序或改用素材库声音。')
            asset = next((a for a in doc['assets'] if a['id']==binding['asset'] and not a.get('archived')), None)
            if not asset or not asset.get('voice_media'):
                raise ValueError(f'镜头卡的 Picture {index} 已失去声音绑定，请核对。')
            pairs.append((index,asset))
    else:
        pairs = [(i, next((a for a in doc['assets'] if a.get('voice_media') and (
            key in a['views'].values() or any(c['media']==key for c in a['candidates']))),None))
            for i,key in enumerate(pictures,1)]
    for index, asset in pairs:
        if not asset or asset['id'] in seen:
            continue
        seen.add(asset['id'])
        record = store.media(asset['voice_media'])
        if record['project'] != doc['id'] or record['kind'] != 'audio' or record['metadata'].get('archived'):
            raise ValueError('角色“' + asset['title'] + '”的声音参考不可用，请重新绑定或移除。')
        result.append({'index': len(result)+1, 'label': 'Audio ' + str(len(result)+1),
            'asset_id': asset['id'], 'character': asset['title'], 'picture': index,
            'media_id': record['id'], 'title': record['title'], 'path': record['path'],
            'url': '/media/' + record['id'], 'duration': record['metadata']['duration']})
    return result


def switch_recipe(store, registry, project, shot_id, recipe_id):
    spec = registry.get(recipe_id)
    if spec['kind'] != 'video':
        raise ValueError('镜头制作请选择视频方案。')
    def switch(doc):
        value = shot(doc, shot_id)
        if value['recipe'] == recipe_id:
            return []
        value.pop('resume_sampling', None)
        old = registry.get(value['recipe'])
        profiles = value.setdefault('recipe_params', {})
        profiles[old['id']] = {f['id']: value['params'].get(f['id'], f.get('default')) for f in old.get('fields', [])}
        source = profiles.get(recipe_id, profiles[old['id']])
        params, reset = {}, []
        for field in spec.get('fields', []):
            try:
                params.update(field_values({'fields': [field]}, source))
            except (ValueError, TypeError):
                params[field['id']] = field.get('default')
                reset.append(field['label'])
        if recipe_id == 'h3-draft' and spec['capabilities'].get('sampling_checkpoint') and value.get('transition') == 'continue':
            dependency = value.get('dependency')
            if dependency:
                previous = take(shot(doc, dependency['shot'], include_archived=True), dependency['take'])
                preset = spec.get('resolutions', {}).get(params.get('resolution'), {})
                matches = lambda p: previous.get('compatibility') == f'h3-av-{p.get("base_width")}x{p.get("base_height")}-24-v1'
                if not matches(preset):
                    match = next((key for key, p in spec.get('resolutions', {}).items() if matches(p)), None)
                    if match:
                        params['resolution'] = match
        value.update(recipe=recipe_id, params=params)
        # Unsupported inputs stay available when the user switches back.
        refs = value['references'] + value.get('reference_reserve', [])
        cap = spec['capabilities'].get('references', 0)
        value['references'], value['reference_reserve'] = refs[:cap], refs[cap:]
        reserve = value.setdefault('anchor_reserve', {})
        for anchor in ('first_frame', 'last_frame'):
            if not spec['capabilities'].get(anchor):
                if value.get(anchor):
                    reserve[anchor] = value[anchor]
                value[anchor] = None
            elif not value.get(anchor):
                value[anchor] = reserve.pop(anchor, None)
        if value.get('prompt_reference_signature'):
            from ai_context import context
            value['prompt_stale'] = context(store, registry, project, shot_id, document=doc)['reference_signature'] != value['prompt_reference_signature']
        return reset
    document, reset = store.mutate(project, switch)
    return {'project': document, 'adjusted': reset}


def register_video(store, project, path, title, folder):
    info, first, last, thumb = media.frames(path, folder)
    first_record = store.media_add(project, first, title + ' · 首帧', 'image', media.probe(first))
    last_record = store.media_add(project, last, title + ' · 末帧', 'image', media.probe(last))
    thumbnail = store.media_add(project, thumb, title + ' · 预览', 'image', media.probe(thumb))
    info.update(first=first_record['id'], last=last_record['id'], thumbnail=thumbnail['id'])
    return store.media_add(project, path, title, 'video', info)


def candidate(store, project, shot_id, record, *, source='import', snapshot=None, candidate_id=None, extra=None):
    item = {'id': candidate_id or uid(), 'media': record['id'], 'source': source, 'snapshot': snapshot or {}, **(extra or {})}
    def action(doc):
        value = shot(doc, shot_id)
        if item.get('snapshot', {}).get('batch', {}).get('id') in value.get('rejected_batches', []):
            item['rejected'] = True
        if not any(t['id'] == item['id'] for t in value['takes']):
            value['takes'].append(item)
    store.mutate(project, action)
    return item


def invalidate_dependents(doc, shot_id):
    changed = {shot_id}
    for _ in doc['shots']:
        for other in doc['shots']:
            if other['id'] in changed or not other['adopted']:
                continue
            dependencies = set(take(other).get('dependency_shots', [])) | {take(other).get('dependency_shot')}
            if dependencies & changed:
                other['stale'] = True
                changed.add(other['id'])


def adoption(store, project, shot_id, candidate_id):
    def action(doc):
        value = shot(doc, shot_id)
        if candidate_id is not None:
            chosen = take(value, candidate_id)
            if chosen.get('archived'):
                raise ValueError('请先从候选回收站恢复这一版。')
            chosen.pop('rejected', None)
        if value['adopted'] == candidate_id:
            value['stale'] = False
            return
        value.setdefault('adoption_history', []).append(value['adopted'])
        value['adopted'] = candidate_id
        value['trim_in'], value['trim_out'], value['stale'] = 0, None, False
        # Only dependent adopted takes become stale, including transitive chains.
        invalidate_dependents(doc, shot_id)
    return store.mutate(project, action)[0]


def archive_candidate(store, project, shot_id, candidate_id, archived=True):
    with store.lock:
        if archived and any(j['payload'].get('settings', {}).get('resume_sampling', {}).get('take') == candidate_id
                            for j in store.jobs(project, active=True)):
            raise ValueError('这一版正在用于二采，请等待任务结束后删除。')
        def action(doc):
            value = shot(doc, shot_id)
            chosen = take(value, candidate_id)
            if archived and value['adopted'] == candidate_id:
                raise ValueError('请先撤销采用，再删除这一版。')
            if archived and value.get('resume_sampling', {}).get('take') == candidate_id:
                raise ValueError('请先取消选中卡的二采，再删除这一版。')
            chosen['archived'] = archived
        return store.mutate(project, action)[0]


def reject_batch(store, project, shot_id, batch_id):
    jobs = store.batch_jobs(project, shot_id, batch_id)
    if any(j['status'] not in ('done', 'failed', 'cancelled') for j in jobs):
        raise ValueError('这轮还没结束，请先停止剩余连抽，或等候选完成。')
    def reject(doc):
        value = shot(doc, shot_id)
        if batch_id not in value.setdefault('rejected_batches', []):
            value['rejected_batches'].append(batch_id)
        rejected = [t for t in value['takes'] if t.get('snapshot', {}).get('batch', {}).get('id') == batch_id]
        for chosen in rejected:
            chosen['rejected'] = True
        if value['adopted'] in {t['id'] for t in rejected}:
            value.setdefault('adoption_history', []).append(value['adopted'])
            value['adopted'] = None
            value['trim_in'], value['trim_out'], value['stale'] = 0, None, False
            invalidate_dependents(doc, shot_id)
        return len(rejected)
    document, count = store.mutate(project, reject)
    return {'project': document, 'rejected': count}


def continuation(store, project, shot_id, mode='continue'):
    if mode not in ('continue', 'reframe', 'cut'):
        raise ValueError('请选择下一镜的首帧与声画衔接方式。')
    original_snapshot = shot(store.project(project), shot_id)
    chosen_snapshot = take(original_snapshot)
    record = store.media(chosen_snapshot['media'])
    if record['kind'] != 'video':
        raise ValueError('续接需要采用的视频。')
    endpoint_id = record['metadata'].get('last')
    # CPU work and media insertion must happen before the project transaction.
    if mode != 'cut' and original_snapshot['trim_out'] is not None:
        out = float(original_snapshot['trim_out'])
        if out < record['metadata']['duration'] - 1 / record['metadata']['fps']:
            _, _, last, _ = media.frames(record['path'], store.folder / 'frames' / uid(), end=out)
            endpoint = store.media_add(project, last, '采用区间末帧', 'image', media.probe(last))
            endpoint_id = endpoint['id']
    def action(doc):
        original = shot(doc, shot_id)
        chosen = take(original)
        if chosen['id'] != chosen_snapshot['id'] or original['trim_out'] != original_snapshot['trim_out']:
            raise ValueError('准备期间采用版本或裁切点已变化，请重新准备下一段。')
        index = doc['shots'].index(original)
        next_value = new_shot(next_shot_title(doc),
            recipe=original['recipe'], params=copy.deepcopy(original['params']),
            references=copy.deepcopy(original['references']) if mode != 'cut' else [],
            first_frame=endpoint_id if mode != 'cut' else None,
            transition=mode, dependency={'shot': original['id'], 'take': chosen['id']} if mode != 'cut' else None)
        existing = doc['shots'][index + 1] if index + 1 < len(doc['shots']) else None
        defaults = new_shot()
        untouched = existing and all(existing.get(k, v) == v for k, v in defaults.items() if k not in ('id', 'title')) and not any(
            existing.get(k) for k in ('notes', 'ai_request', 'reference_reserve', 'anchor_reserve', 'recipe_params', 'adoption_history', 'rejected_batches', 'reference_roles', 'reference_requests', 'prompt_reference_signature')) and existing.get('batch_count', 1) == 1
        if untouched and not any(j['shot'] == existing['id'] for j in store.jobs(project, active=True)):
            next_value.update(id=existing['id'], title=existing['title'])
            doc['shots'][index + 1] = next_value
        else:
            doc['shots'].insert(index + 1, next_value)
        return next_value['id']
    return store.mutate(project, action)


def archive_shot(store, project, shot_id, restore=False):
    with store.lock:
        if not restore and any(j['shot'] == shot_id and j['kind'] == 'generation' for j in store.jobs(project, active=True)):
            raise ValueError('这个镜头还有生成任务，请先在右上角取消，或等待任务结束后删除。')
        def action(doc):
            archived = doc.setdefault('archived_shots', [])
            if restore:
                entry = next((v for v in archived if v['shot']['id'] == shot_id), None)
                if not entry:
                    raise ValueError('回收站中没有这个镜头。')
                archived.remove(entry)
                doc['shots'].insert(min(entry['index'], len(doc['shots'])), entry['shot'])
            else:
                value = shot(doc, shot_id)
                index = doc['shots'].index(value)
                doc['shots'].remove(value)
                archived.append({'shot': value, 'index': index, 'archived': stamp()})
            return shot_id
        return store.mutate(project, action)[0]


def retake_neighbors(doc, shot_id):
    index = doc['shots'].index(shot(doc, shot_id))
    def nonempty(value):
        return any(value.get(key) for key in ('prompt', 'negative', 'notes', 'ai_request', 'references',
                   'first_frame', 'last_frame', 'dependency', 'takes', 'adopted'))
    previous = next((v for v in reversed(doc['shots'][:index]) if nonempty(v)), None)
    following = next((v for v in doc['shots'][index + 1:] if nonempty(v)), None)
    return previous, following


def retake_prepare(store, registry, project, shot_id):
    """Bind the adopted neighboring cut points; preserve the original adoption."""
    doc = store.project(project)
    value = shot(doc, shot_id)
    previous, following = retake_neighbors(doc, shot_id)
    if not previous or not following:
        raise ValueError('固定首末帧重拍需要前后都有已采用的镜头。')
    if not previous['adopted'] or not following['adopted']:
        raise ValueError('请先采用前后镜头各一个候选，再固定首末帧重拍。')
    caps = registry.get(value['recipe'])['capabilities']
    if not caps.get('first_frame') or not caps.get('last_frame'):
        raise ValueError('当前方案不支持首末帧，请选择支持固定首末帧的方案。')
    bounds, images = [], []
    for neighbor, side in ((previous, 'out'), (following, 'in')):
        chosen = take(neighbor)
        record = store.media(chosen['media'])
        if record['kind'] != 'video':
            raise ValueError('固定首末帧重拍需要前后镜头采用的是视频。')
        moment = neighbor['trim_out'] if side == 'out' and neighbor['trim_out'] is not None else record['metadata']['duration'] if side == 'out' else neighbor['trim_in']
        image_id = record['metadata'].get('last' if side == 'out' else 'first')
        needs_frame = (side == 'out' and moment < record['metadata']['duration'] - 1 / record['metadata']['fps']) or (side == 'in' and moment > 0)
        if needs_frame or not image_id:
            folder = store.folder / 'frames' / uid()
            if side == 'out':
                _, _, path, _ = media.frames(record['path'], folder, end=moment)
            else:
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / 'cut-first.png'
                media.run(['-y', '-i', record['path'], '-ss', str(moment), '-frames:v', 1, path])
            image_id = store.media_add(project, path, neighbor['title'] + (' · 采用末帧' if side == 'out' else ' · 采用首帧'), 'image', media.probe(path))['id']
        images.append(image_id)
        bounds.append({'shot': neighbor['id'], 'take': chosen['id'], 'side': side, 'time': moment})
    def apply(doc):
        current = shot(doc, shot_id)
        neighbors = retake_neighbors(doc, shot_id)
        if [v['id'] if v else None for v in neighbors] != [v['shot'] for v in bounds]:
            raise ValueError('前后镜头顺序已变化，请重新准备重拍。')
        for bound in bounds:
            neighbor = shot(doc, bound['shot'])
            record = store.media(take(neighbor)['media'])
            moment = neighbor['trim_out'] if bound['side'] == 'out' and neighbor['trim_out'] is not None else record['metadata']['duration'] if bound['side'] == 'out' else neighbor['trim_in']
            if neighbor['adopted'] != bound['take'] or moment != bound['time']:
                raise ValueError('前后采用版本或裁切点已变化，请重新准备重拍。')
        if current.get('resume_sampling'):
            raise ValueError('请先取消二采，再准备重拍。')
        current.setdefault('before_retake', {key:current.get(key) for key in (
            'first_frame','last_frame','dependency','transition','retake_anchors','prompt_reference_signature','prompt_stale')})
        current.update(first_frame=images[0], last_frame=images[1], transition='reframe', dependency=None, retake_anchors=bounds)
        current.pop('prompt_reference_signature', None)
        current['prompt_stale'] = False
    return store.mutate(project, apply)[0]


def cancel_retake(store, project, shot_id):
    def restore(doc):
        value=shot(doc,shot_id)
        if value.get('resume_sampling'):
            raise ValueError('请先取消二采。')
        before=value.pop('before_retake',None)
        if not before:
            raise ValueError('没有待撤销的重拍准备。')
        for key,previous in before.items():
            if previous is None and key in ('retake_anchors','prompt_reference_signature','prompt_stale'):
                value.pop(key,None)
            else:
                value[key]=previous
    return store.mutate(project,restore)[0]


def timeline(store, project, seam=None, variant=None):
    doc = store.project(project)
    items = []
    for value in doc['shots']:
        if not value['adopted']:
            continue
        selected = take(value)
        record = store.media(selected['media'])
        if record['kind'] != 'video':
            continue
        items.append({'shot': value['id'], 'take': selected['id'], 'path': record['path'], 'media': record['id'],
            'metadata': record['metadata'], 'in': float(value['trim_in']),
            'out': float(value['trim_out'] if value['trim_out'] is not None else record['metadata']['duration']),
            'stale': value['stale']})
    if seam:
        i = next((i for i, v in enumerate(items) if v['shot'] == seam), None)
        if i is None or i == 0:
            raise ValueError('请选中已有前段的采用片段。')
        items = copy.deepcopy(items[i - 1:i + 1])
        if variant and variant!=items[1]['take']:
            value=shot(doc,seam)
            choice=take(value,variant)
            if choice.get('archived') or choice.get('rejected'):
                raise ValueError('候选已移除，请先恢复。')
            source=store.media(choice['media'])
            if source['project']!=project or source['kind']!='video':
                raise ValueError('请使用本镜的视频候选。')
            end=min(source['metadata']['duration'],items[1]['out'])
            if items[1]['in']>=end:
                raise ValueError('备选视频短于原入点，请先调整入点。')
            items[1].update(take=variant,path=source['path'],media=source['id'],metadata=source['metadata'],out=end)
        items[0]['in'] = max(items[0]['in'], items[0]['out'] - 2)
        items[1]['out'] = min(items[1]['out'], items[1]['in'] + 2)
    return items


def import_package(store, project, package, registry=None):
    if not isinstance(package, dict) or not isinstance(package.get('shots'), list) or not package['shots']:
        raise ValueError('制作包需要非空 shots 镜头列表。可从“导入”下载示例格式。')
    if len(package['shots']) > 500:
        raise ValueError('一次最多导入 500 个镜头。')
    def action(doc):
        incoming = []
        for i, item in enumerate(package['shots'], 1):
            if not isinstance(item, dict):
                raise ValueError('镜头格式错误。')
            requests = item.get('references', [])
            if not isinstance(requests, list) or any(not isinstance(name, str) for name in requests):
                raise ValueError('references 请使用素材名称的字符串列表。')
            value = new_shot(str(item.get('title', f'镜头 {i:02}'))[:100],
                prompt=str(item.get('prompt', '')), negative=str(item.get('negative', '')),
                recipe=item.get('recipe', 'h3-draft'), params=item.get('params', {'duration': 5.2 if getattr(registry,'portable',False) else 10.1}),
                notes=str(item.get('notes', '')), reference_requests=requests)
            if registry:
                spec = registry.get(value['recipe'])
                if spec['kind'] != 'video':
                    raise ValueError('镜头请选择视频生成方案。')
                resolved = []
                for name in requests:
                    matches = [a for a in doc['assets'] if not a.get('archived') and a['title'] == name]
                    if len(matches) != 1:
                        break
                    views = matches[0]['views']
                    key = views.get('default') or views.get('portrait') or next(iter(views.values()), None)
                    if not key:
                        break
                    record = store.media(key)
                    if record['project'] != project or record['kind'] != 'image' or record['metadata'].get('archived'):
                        break
                    resolved.append(key)
                # Partial matches could shift Picture numbers; bind only a complete list.
                if len(resolved) == len(requests) and len(resolved) <= spec['capabilities'].get('references', 0):
                    value['references'] = resolved
            incoming.append(value)
        # A completely empty starter can be replaced; existing work is always appended.
        defaults = new_shot('镜头 01')
        starter = doc['shots'][0]
        untouched = all(starter.get(k) == defaults.get(k) for k in ('title', 'prompt', 'negative', 'recipe', 'params',
                        'seed', 'randomize', 'references', 'first_frame', 'last_frame', 'dependency', 'takes', 'adopted')) and starter.get('batch_count', 1) == 1
        untouched = untouched and not any(starter.get(k) for k in ('notes', 'ai_request', 'reference_roles', 'recipe_params', 'reference_reserve', 'anchor_reserve'))
        if len(doc['shots']) == 1 and untouched:
            doc['shots'] = incoming
        else:
            doc['shots'].extend(incoming)
        if package.get('script'):
            doc['script'] = str(package['script'])
        if package.get('description'):
            doc['description'] = str(package['description'])
        for item in package.get('assets', []):
            if not isinstance(item, dict):
                raise ValueError('素材定义格式错误。')
            doc['assets'].append({'id': uid(), 'title': str(item.get('title', '新素材'))[:100],
                'type': str(item.get('type', '其他')), 'prompt': str(item.get('prompt', '')),
                'negative': str(item.get('negative', '')), 'views': {}, 'candidates': []})
        return incoming[0]['id']
    return store.mutate(project, action)
