"""Portable, explicitly selected shot cards. A manifest never authorizes local disk reads."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path, PurePosixPath

import media
from recipes import field_values
from store import new_shot, shot, stamp, uid
from workspace import voice_references

FORMAT = 'video-workbench.cards/1'
LIMIT = 64 << 20
IMAGES = ('.png', '.jpg', '.jpeg', '.webp')
AUDIO = ('.wav', '.mp3', '.flac', '.m4a', '.ogg', '.aac')
PARAMS = ('duration', 'steps', 'steps_high', 'resolution')
CUES = re.compile(r'(?m)^[ \t]*(\d+(?:\.\d+)?)\s*[-–—~至]\s*(\d+(?:\.\d+)?)\s*(?:s|秒)[.：:\s]+([^\r\n]+)')
FIELDS = {'prompt':'提示词', 'negative':'负向', 'seed':'种子', 'duration':'时长', 'steps':'一采',
          'steps_high':'二采', 'resolution':'尺寸', 'refs':'图片顺序', 'audio':'声音顺序',
          'first':'首帧', 'last':'尾帧', 'title':'标题', 'notes':'备注', 'params':'高级参数',
          'line':'对应原文', 'randomize':'随机种子', 'recipe':'生成方案'}


def cues(prompt):
    return [{'start':float(a), 'end':float(b), 'action':text,
             'lines':re.findall(r'[“"]([^”"]+)[”"]', text)}
            for a,b,text in CUES.findall(prompt)]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative(name, suffixes=IMAGES + AUDIO):
    if not isinstance(name, str) or not name or len(name)>200 or re.search(r'[\\:*?"<>|\x00-\x1f]', name):
        raise ValueError('只接收包内相对路径，例如 images/one.png。')
    if any(p in ('', '.', '..') or p[-1] in ' .' or
           re.match(r'^(con|aux|prn|nul|com\d|lpt\d)(?:\.|$)', p, re.I) for p in name.split('/')):
        raise ValueError('文件路径不合法，请检查目录、保留名及相对路径。')
    if PurePosixPath(name).suffix.lower() not in suffixes:
        raise ValueError('文件类型不支持，请检查图片或声音后缀。')
    return name


def text(value, label, limit=40000, required=False):
    if not isinstance(value, str) or len(value)>limit or (required and not value.strip()):
        raise ValueError(f'{label}应为{"非空" if required else ""}文本，最多 {limit} 字。')
    return value


def load_request(body):
    if 'archive' in body:
        try:
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(body['archive'], validate=True))) as source:
                members = [m for m in source.infolist() if not m.is_dir()]
                if len(members)>501 or sum(m.file_size for m in members)>LIMIT:
                    raise ValueError('镜头包超过 64 MB 或文件过多。')
                files = {}
                for m in members:
                    name = m.filename
                    if name != 'cards.json':
                        relative(name)
                    if any(k.casefold()==name.casefold() for k in files):
                        raise ValueError('镜头包存在重名文件。')
                    if m.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED) or m.flag_bits & 1:
                        raise ValueError('请使用普通未加密 ZIP。')
                    files[name] = source.read(m)
            if 'cards.json' not in files:
                raise ValueError('ZIP 根目录找不到 cards.json。')
            package = json.loads(files.pop('cards.json').decode('utf-8-sig'))
        except (zipfile.BadZipFile, UnicodeError, RuntimeError) as exc:
            raise ValueError('无法读取 ZIP，请重新导出。') from exc
    else:
        package = body.get('package')
        encoded = body.get('files', {})
        if not isinstance(encoded, dict) or len(encoded)>500:
            raise ValueError('镜头包文件清单无效。')
        files = {relative(k): base64.b64decode(v, validate=True) for k,v in encoded.items()}
    if sum(map(len, files.values()))>LIMIT or len({p.casefold() for p in files})!=len(files):
        raise ValueError('文件超过 64 MB 或存在仅大小写不同的同名文件。')
    if not isinstance(package, dict) or package.get('format')!=FORMAT:
        raise ValueError(f'请使用 {FORMAT} 镜头包。')
    cards = package.get('cards')
    if not isinstance(cards,list) or not 1<=len(cards)<=100 or not all(isinstance(c,dict) for c in cards):
        raise ValueError('一次请导入 1 至 100 张镜头卡。')
    text(package.get('script',''),'剧本',100000)
    text(package.get('name'),'包名',80,True)
    ids = [text(c.get('id'),'镜头编号',64,True) for c in cards]
    if len(set(ids))!=len(ids):
        raise ValueError('同一包内镜头编号重复，请分别命名。')
    checks = package.get('sha256',{})
    if not isinstance(checks,dict):
        raise ValueError('文件校验表无效。')
    return package, files


def file_names(card):
    return list(dict.fromkeys([*card['refs'], *[card[k] for k in ('first','last') if card[k]],
                                *(a['file'] for a in card['audio'])]))


def normalize(raw, spec):
    unknown = set(raw) - FIELDS.keys() - {'id'}
    if unknown:
        raise ValueError('无法识别的字段 ' + '、'.join(sorted(unknown)))
    key=raw['id']
    if raw.get('recipe','h3-draft')!=spec['id'] or (spec['adapter']!='astra' and
            (spec['id']!='h3-draft' or not spec['capabilities'].get('sampling_checkpoint'))):
        raise ValueError('镜头包采用可续采的快速抽卡方案，请切换到支持该能力的版本。')
    params=raw.get('params',{})
    if not isinstance(params,dict) or set(params) - {f['id'] for f in spec['fields']} or set(params)&set(PARAMS):
        raise ValueError('高级参数无效，分辨率、时长和步数请写在卡上。')
    values={**params, **{k:raw[k] for k in PARAMS if k in raw}}
    if set(PARAMS)-values.keys():
        raise ValueError('请提供 duration、steps、steps_high 和 resolution。')
    settings=field_values(spec,values)
    if type(raw.get('seed')) is not int or not 0 <= raw['seed'] <= 2**53-1 or type(raw.get('randomize',False)) is not bool:
        raise ValueError('请填写准确种子和随机开关。')
    refs=raw.get('refs',[])
    if not isinstance(refs,list) or len(refs)>spec['capabilities'].get('references',0):
        raise ValueError('图片顺序不是列表或超出方案上限。')
    refs=[relative(p,IMAGES) for p in refs]
    audio=raw.get('audio',[])
    if not isinstance(audio,list) or len(audio)>spec['capabilities'].get('audio_references',0):
        raise ValueError('声音数量超出方案上限或顺序格式无效。')
    seen=set()
    for i,a in enumerate(audio,1):
        if not isinstance(a,dict) or set(a)!={'picture','character','file'}:
            raise ValueError(f'Audio {i} 需要 picture、character 和 file。')
        relative(a['file'],AUDIO)
        if type(a['picture']) is not int or not 1<=a['picture']<=len(refs):
            raise ValueError(f'Audio {i} 指向的 Picture 不存在。')
        role=text(a['character'],'角色',100,True).strip().casefold()
        if role in seen:
            raise ValueError(f'Audio {i} 角色同名，无法唯一对应。')
        seen.add(role)
    prompt=text(raw.get('prompt'),'提示词',80000,True)
    for kind,number in re.findall(r'<(Picture|Audio)\s+(\d+)>',prompt):
        if not 1<=int(number)<=len(refs if kind=='Picture' else audio):
            raise ValueError(f'提示词引用 {kind} {number} 超出范围。')
    return dict(id=key,title=text(raw.get('title',key),'标题',100,True),recipe=spec['id'],
                prompt=prompt,negative=text(raw.get('negative',''),'负向'),
                notes=text(raw.get('notes',''),'备注'),line=text(raw.get('line',''),'对应原文'),
                seed=raw['seed'],randomize=raw.get('randomize',False),refs=refs,audio=audio,
                first=relative(raw['first'],IMAGES) if raw.get('first') else None,
                last=relative(raw['last'],IMAGES) if raw.get('last') else None,
                params={k:v for k,v in settings.items() if k not in PARAMS},
                **{k:settings[k] for k in PARAMS})


def portable(store, doc, value, spec, sources):
    if (spec['adapter']!='astra' and value['recipe']!='h3-draft') or value.get('resume_sampling') or value.get('transition')=='continue':
        raise ValueError('请选择独立或固定首帧的小样卡。正式续采状态与连续声画依赖不随包转移。')
    def filename(key):
        if not key:
            return None
        record=store.media(key)
        path=Path(record['path'])
        if record['project']!=doc['id'] or record['metadata'].get('archived') or not path.is_file():
            raise ValueError('原素材不存在或已移到回收站。')
        name=relative(record['metadata'].get('card_path') or 'assets/'+key+path.suffix.lower())
        if name in sources and sources[name]!=path and digest(sources[name].read_bytes())!=digest(path.read_bytes()):
            raise ValueError('包内存在同名不同内容的文件，请分开导出。')
        sources[name]=path
        return name
    voices=voice_references(store,doc,value,spec)
    params=field_values(spec,value['params'])
    return dict(id=value.get('card_id',value['id']), title=value['title'], recipe=value['recipe'],
                prompt=value['prompt'], negative=value.get('negative',''), notes=value.get('notes',''),
                line=value.get('card_line',''), seed=value['seed'], randomize=value['randomize'],
                refs=[filename(k) for k in value['references']], first=filename(value.get('first_frame')),
                last=filename(value.get('last_frame')),
                audio=[{'file':filename(v['media_id']), 'picture':v['picture'], 'character':v['character']} for v in voices],
                params={k:v for k,v in params.items() if k not in PARAMS},
                **{k:params[k] for k in PARAMS})


def export(store, registry, project, ids, *, archive=False):
    doc=store.project(project)
    if not isinstance(ids,list) or not 1<=len(ids)<=100 or len(set(ids))!=len(ids):
        raise ValueError('请选择要导出的镜头。')
    selected=[shot(doc,k) for k in ids]
    names={v.get('card_name',doc['title']) for v in selected}
    if len(names)!=1:
        raise ValueError('请按原包名分别导出。')
    paths={}
    cards=[]
    for value in selected:
        spec=registry.get(value['recipe'])
        cards.append(normalize(portable(store,doc,value,spec,paths),spec))
    if len(set(c['id'] for c in cards))!=len(cards):
        raise ValueError('镜头编号重复，请分别导出。')
    if sum(p.stat().st_size for p in paths.values())>LIMIT:
        raise ValueError('所选素材超过 64 MB，请减少镜头数。')
    files={name:p.read_bytes() for name,p in paths.items()}
    if len({p.casefold() for p in files})!=len(files):
        raise ValueError('导出文件存在重名，请分别导出。')
    package={'format':FORMAT, 'name':names.pop(), 'script':selected[0].get('card_script',doc['script']),
             'cards':cards, 'sha256':{n:digest(b) for n,b in files.items()}}
    if not archive:
        return package
    manifest=json.dumps(package, ensure_ascii=False, indent=2).encode()
    if len(manifest)+sum(map(len,files.values()))>LIMIT:
        raise ValueError('清单与素材的总大小超过 64 MB，请分组导出。')
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as out:
        out.writestr('cards.json', manifest)
        for name,data in files.items():
            out.writestr(name,data)
    if len(buffer.getvalue())>LIMIT:
        raise ValueError('文件超过 64 MB，请减少镜头数。')
    return buffer.getvalue()


def roles(doc, name):
    return [a for a in doc['assets'] if not a.get('archived') and a['type'] not in ('声音','视频','镜头参考')
            and a['title'].strip().casefold()==name.strip().casefold()]


def assess(store, doc, registry, package, files):
    hashes={k:digest(v) for k,v in files.items()}
    scope=package['name']
    rows=[]
    for raw in package['cards']:
        key=raw['id']
        try:
            spec=registry.get(raw.get('recipe','h3-draft'))
            card=normalize(raw,spec)
            for name in file_names(card):
                if name not in files:
                    raise ValueError(f'缺少 {name}，请选取包含引用文件的目录或 ZIP。')
                expected=package.get('sha256',{}).get(name)
                if expected is not None and expected!=hashes[name]:
                    raise ValueError(f'{name} 内容与包内校验值不符。')
            for index,voice in enumerate(card['audio'],1):
                matches=roles(doc,voice['character'])
                if len(matches)>1:
                    raise ValueError(f'Audio {index} 的角色“{voice["character"]}”同名，请先在素材库区分。')
                if matches:
                    audio=matches[0].get('voice_media')
                    if not audio or digest(Path(store.media(audio)['path']).read_bytes())!=hashes[voice['file']]:
                        raise ValueError(f'Audio {index} 与素材库同名角色的声音不同，请先核对角色或改名。')
            current=[v for v in doc['shots'] if (v.get('card_name'),v.get('card_id'))==(scope,key)]
            if any((a['shot'].get('card_name'),a['shot'].get('card_id'))==(scope,key) for a in doc.get('archived_shots',[])):
                raise ValueError('同编号镜头已在回收站，请先恢复后核对。')
            if len(current)>1:
                raise ValueError('项目中存在多个同编号镜头，无法唯一匹配。')
            changes=[]
            if current:
                old=current[0]
                if old.get('retake_anchors') or old.get('dependency'):
                    raise ValueError('镜头正在绑定前后镜头。请解除依赖后再更新，避免替换取帧。')
                paths={}
                original=portable(store,doc,old,registry.get(old['recipe']),paths)
                changes=[{'label':label,'before':original[k],'after':card[k]} for k,label in FIELDS.items() if original[k]!=card[k]]
                for name,path in paths.items():
                    if name in file_names(card):
                        before=digest(path.read_bytes())
                        if before!=hashes[name]:
                            changes.append({'label':name+' · 文件内容','before':before[:12],'after':hashes[name][:12]})
                status='changed' if changes else 'same'
            else:
                status='new'
            rows.append({'id':key,'status':status,'card':card,'cues':cues(card['prompt']),
                         'changes':changes,'shot':current[0]['id'] if current else None,
                         'adopted':bool(current and current[0]['adopted'])})
        except (ValueError, OSError, TypeError, KeyError) as exc:
            rows.append({'id':key,'status':'error','error':str(exc)})
    token=digest(json.dumps([doc['id'],doc['revision'],package,hashes,rows],sort_keys=True,
                            ensure_ascii=False,allow_nan=False).encode())
    return {'token':token,'rows':rows,'name':scope,'script':package.get('script',''),
            'existing_script':doc['script'],'hashes':hashes}


def handle(store, registry, body, *, apply=False):
    project=body['project']
    package,files=load_request(body)
    doc=store.project(project)
    review=assess(store,doc,registry,package,files)
    if not apply:
        from PIL import Image
        images={}
        for name,data in files.items():
            if PurePosixPath(name).suffix.lower() not in IMAGES or name not in {
                p for r in review['rows'] if 'card' in r for p in file_names(r['card'])}:
                continue
            try:
                with Image.open(io.BytesIO(data)) as source:
                    if source.width*source.height>40_000_000:
                        raise ValueError('图片尺寸超过预览范围。')
                    source.thumbnail((320,180))
                    thumb=io.BytesIO()
                    source.convert('RGB').save(thumb,'JPEG',quality=83)
                    images[name]=base64.b64encode(thumb.getvalue()).decode()
            except (OSError,Image.DecompressionBombError) as exc:
                raise ValueError(f'无法显示 {name}，请检查图片内容。') from exc
        return {**review,'images':images}
    if review['token']!=body.get('token'):
        raise ValueError('作品、引用或镜头卡已变化，请重新预览差异。')
    selected=body.get('selected')
    if not isinstance(selected,list) or not selected or len(set(selected))!=len(selected):
        raise ValueError('请选择要接受的镜头卡。')
    rows=[row for row in review['rows'] if row['id'] in selected]
    if len(rows)!=len(selected) or any(r['status'] not in ('new','changed') for r in rows):
        raise ValueError('选中镜头存在错误或没有差异，请检查后再接受。')
    needed=list(dict.fromkeys(name for row in rows for name in file_names(row['card'])))
    # Materialise only accepted inputs and commit DB rows in the same transaction as the edits.
    records=[]
    by_name={}
    for record in store.media_list(project):
        metadata=record['metadata']
        name=metadata.get('card_path')
        if name in needed and not metadata.get('archived'):
            path=Path(record['path'])
            if path.is_file() and digest(path.read_bytes())==review['hashes'][name]:
                by_name[name]=record['id']
    made=[]
    try:
        for name in needed:
            if name in by_name:
                continue
            suffix=PurePosixPath(name).suffix.lower()
            key=uid()
            target=(store.folder/'cards'/(key+suffix)).resolve()
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open('xb') as fh:
                made.append(target)
                fh.write(files[name])
            kind='image' if suffix in IMAGES else 'audio'
            try:
                metadata=media.probe(target)
            except (OSError, ValueError) as exc:
                raise ValueError(f'{name} 无法作为{ "图片" if kind=="image" else "声音" }读取。') from exc
            if kind=='audio' and not .25<=metadata['duration']<=15:
                raise ValueError(f'{name} 请使用 0.25 至 15 秒的声音参考。')
            metadata.update(card_path=name,sha256=review['hashes'][name])
            records.append(dict(id=key,project=project,path=str(target),title=PurePosixPath(name).name,
                                kind=kind,metadata=metadata,created=stamp()))
            by_name[name]=key

        def commit(current):
            if current['revision']!=doc['revision']:
                raise ValueError('作品已变化，请重新预览。')
            if not current['script'].strip():
                current['script']=review['script']
            bound={}
            for record in records:
                key=record['id']
                current['assets'].append({'id':uid(),'title':record['title'],'type':'声音' if record['kind']=='audio' else '镜头参考',
                    'prompt':'','negative':'','views':{'default':key},'candidates':[{'id':uid(),'media':key,'view':'default'}]})
            for row in rows:
                c=row['card']
                if row['shot']:
                    value=shot(current,row['shot'])
                    if any(j['kind']=='generation' and j['shot']==value['id'] for j in store.jobs(project,active=True)):
                        raise ValueError('正在生成的镜头暂不能更新。')
                else:
                    value=new_shot()
                    first=current['shots'][0] if len(current['shots'])==1 else None
                    if first and first==new_shot('镜头 01',id=first['id']):
                        current['shots']=[value]
                    else:
                        current['shots'].append(value)
                pictures=[by_name[name] for name in c['refs']]
                audio=[]
                for v in c['audio']:
                    matches=roles(current,v['character'])
                    picture=pictures[v['picture']-1]
                    key=by_name[v['file']]
                    if matches:
                        role=matches[0]
                        if role['id'] in bound and bound[role['id']]!=key:
                            raise ValueError('所选镜头的同名角色对应不同声音，请单独核对。')
                    else:
                        role={'id':uid(),'title':v['character'],'type':'人物','prompt':'','negative':'',
                              'views':{'default':picture},'candidates':[],'voice_media':key}
                        current['assets'].append(role)
                    bound[role['id']]=key
                    audio.append({'asset':role['id'],'picture':v['picture'],'image':picture})
                value.update({k:c[k] for k in ['recipe','seed','randomize','title','prompt','negative','notes']})
                value.update(card_id=c['id'],card_name=review['name'],card_line=c['line'],card_script=review['script'],
                    card_audio=audio,references=pictures,first_frame=by_name.get(c['first']),last_frame=by_name.get(c['last']),
                    transition='reframe' if c['first'] else 'cut',dependency=None, prompt_stale=False,
                    params={**c['params'],**{k:c[k] for k in PARAMS}})
                for k in ('prompt_reference_signature','reference_reserve','anchor_reserve','reference_roles'):
                    value.pop(k,None)
                row['shot']=value['id']
            return [row['shot'] for row in rows]

        changed,ids=store.mutate(project,commit,media_records=records)
    except Exception:
        for target in made:
            target.unlink(missing_ok=True)
        raise
    return {'project':changed,'shots':ids,'shot':ids[0],'accepted':len(ids),'submitted':False}

