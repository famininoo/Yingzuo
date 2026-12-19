"""Read-only compatibility checks for the portable, single-job H3 routes."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

from .scripts import h3graph

HOME=Path(__file__).resolve().parent
LOCK=json.loads((HOME/'nodes-lock.json').read_text(encoding='utf-8'))
MODELS=json.loads((HOME/'model-lock.json').read_text(encoding='utf-8'))
PROFILES=tuple(h3graph.MODES)


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for data in iter(lambda:source.read(4<<20), b''):
            digest.update(data)
    return digest.hexdigest()


def install_output(comfy_root):
    """Copy the first-party exporter only. No automatic updates or replacements."""
    root=Path(comfy_root).resolve()
    if not (root/'main.py').is_file() or not (root/'folder_paths.py').is_file():
        raise ValueError('请指向包含 main.py 和 folder_paths.py 的 ComfyUI 根目录。')
    item=LOCK['bundled'][0]
    src=HOME/'nodes'/item['folder']/item['entry']
    if sha256(src)!=item['sha256']:
        raise ValueError('随附输出节点已改变，请核对安装包。')
    target=(root/'custom_nodes'/item['folder']/item['entry']).resolve()
    if not target.is_relative_to(root):
        raise ValueError('输出节点安装目录超出指定的 ComfyUI 范围。')
    if target.is_file() and sha256(target)==item['sha256']:
        return '已安装相同的输出节点。'
    if target.parent.exists():
        raise ValueError('同名节点目录已存在，未写入。请先自行检查版本。')
    target.parent.mkdir(parents=True)
    with target.open('xb') as out:
        out.write(src.read_bytes())
    return '输出节点已放入指定目录。下次启动该引擎后，再检查实际加载的节点。'


def _paths(root, warnings):
    result={}
    config=root/'extra_model_paths.yaml'
    if not config.is_file():
        return result
    try:
        source=config.read_text(encoding='utf-8-sig')
        try:
            document=json.loads(source)
        except ValueError:
            import yaml
            document=yaml.safe_load(source)
        for group in (document or {}).values():
            if not group:
                continue
            base=root/Path(os.path.expandvars(str(group.get('base_path','')))).expanduser()
            for key,value in group.items():
                if key in ('base_path','is_default','custom_nodes'):
                    continue
                for line in str(value).splitlines():
                    path=base/line
                    if line and not str(path).startswith(('//','\\\\')):
                        result.setdefault(key,[]).append(path)
    except Exception:
        warnings.append('未能读取 extra_model_paths.yaml。可安装 PyYAML 后重试，或使用标准 models 子目录。')
    return result


def _location(root,item,extra):
    relative=Path(item['local'])
    choices=[root/relative]
    key=relative.parent.name
    choices.extend(p/item['filename'] for p in extra.get(key,[]))
    if key in ('text_encoders','diffusion_models'):
        alt='clip' if key=='text_encoders' else 'unet'
        choices.append(root/'models'/alt/item['filename'])
        choices.extend(p/item['filename'] for p in extra.get(alt,[]))
    return next((p for p in choices if p.is_file()),None)


def _json(origin, route):
    endpoint=urllib.parse.urlsplit(origin)
    if (endpoint.scheme!='http' or endpoint.hostname not in ('localhost','127.0.0.1')
            or not endpoint.port or endpoint.username or endpoint.password
            or endpoint.query or endpoint.fragment or endpoint.path not in ('','/')):
        raise ValueError('仅接受本机 HTTP 地址及端口。')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            raise ValueError('不跟随本机服务的重定向。')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(origin.rstrip('/')+route,timeout=20) as response:
        return json.load(response)


def _revision(path):
    if not (path/'.git').exists() or not shutil.which('git'):
        return ''
    try:
        return subprocess.check_output(['git','--no-optional-locks','-C',str(path),'rev-parse','HEAD'],
            text=True,timeout=5,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def check(comfy_root,comfy_url='http://127.0.0.1:8188',*,online=True,verify_hashes=False,profile='film'):
    if profile not in PROFILES:
        raise ValueError('请选择 draft、film 或 uhd。')
    root=Path(comfy_root).expanduser().resolve()
    errors,warnings,models,nodes=[],[],[],[]
    if not (root/'main.py').is_file() or not (root/'folder_paths.py').is_file():
        errors.append('未找到 ComfyUI 程序。请选择包含 main.py 和 folder_paths.py 的目录。')
    extra=_paths(root,warnings)
    for item in MODELS:
        if item['id'] not in h3graph.weights(profile):
            continue
        name=item['filename']
        path=_location(root,item,extra)
        state='missing'
        if not path:
            errors.append('缺少模型 '+item['local'])
        elif path.stat().st_size!=item['bytes']:
            state='size-mismatch'
            errors.append('模型大小不符，请检查是否下载完整或为错误版本。'+name)
        elif verify_hashes:
            state='hash-ok' if sha256(path)==item['sha256'] else 'hash-mismatch'
            if state=='hash-mismatch':
                errors.append('模型 SHA256 不一致，请核对来源。'+name)
        else:
            state='size-ok'
        models.append({'id':item['id'],'filename':name,'status':state,'bytes':item['bytes'],'local':item['local']})
    if not verify_hashes:
        warnings.append('权重仅查文件名与大小，未重算全部 SHA256。')
    for item in [*LOCK['sources'],*LOCK['bundled']]:
        if profile not in item['needed']:
            continue
        folder=root/'custom_nodes'/item['folder']
        path=folder/'__init__.py'
        status='present'
        if not path.is_file():
            status='missing'
            errors.append('缺少节点目录 custom_nodes/'+item['folder']+'。')
        elif 'sha256' in item:
            status='hash-ok' if sha256(path)==item['sha256'] else 'hash-mismatch'
            if status=='hash-mismatch':
                errors.append('随附输出节点版本不同，请核对 AstraH3Stream。')
        else:
            revision=_revision(folder)
            if revision and revision!=item['commit']:
                warnings.append(item['folder']+' 版本与锁文件不同，请单独复核。')
                status='different-revision'
            elif revision:
                status='head-matches'
            else:
                status='revision-unverified'
        nodes.append({'folder':item['folder'],'status':status})
    for item in LOCK['auxiliary']:
        if profile not in item['needed']:
            continue
        path=root/'custom_nodes'/item['folder']/item['entry']
        if not path.is_file() or path.stat().st_size!=item['bytes'] or sha256(path)!=item['sha256']:
            errors.append('请完整安装 '+item['folder']+'，附带文件缺失或不符。'+item['entry'])
    if any(n['status']=='revision-unverified' for n in nodes):
        warnings.append('部分节点没有可读取的 Git 版本，需按锁文件核对。')
    revision=_revision(root)
    if revision!=LOCK['core']['commit']:
        warnings.append('引擎版本尚未与锁文件提交核对一致。')
    if online:
        try:
            objects=_json(comfy_url,'/object_info')
            graph=h3graph.api_graph({'frames':124,'seed':42,'prompt':'结构核对'},profile,'yingzuo/check',
                {'images':[],'first':None,'last':None,'audio_refs':[]})
            issues=h3graph.validate_layout(graph,objects)
            errors.extend(issues)
            for key in ('LoadAudio','LoadImage','MiniMaxH3AddGuide'):
                if key not in objects:
                    errors.append('缺少引用节点 '+key)
        except (OSError, TypeError, ValueError, AttributeError, KeyError) as exc:
            errors.append('本机引擎接口检查失败，请确认端口、启动日志和节点清单。'+str(exc)[:130])
    else:
        warnings.append('仅查本地文件，尚未检查运行中的节点和输入。')
    return {'ready':not errors,'errors':errors,'warnings':warnings,'models':models,'nodes':nodes,
            'profile':profile,'online':online,'hashes':verify_hashes,'submitted':False}
