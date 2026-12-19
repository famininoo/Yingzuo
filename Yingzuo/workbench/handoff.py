"""Take an immutable snapshot of adopted clip boundaries for the local post suite."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from store import take,uid


def to_post(store, project):
    home=Path(__file__).resolve().parent.parent
    if not (home/'post/__main__.py').is_file():
        raise ValueError('没有安装本地后期模块，请检查映作目录。')
    root=Path(os.environ.get('WORKBENCH_POST_ROOT') or home/'post-projects').resolve()
    port=int(os.environ.get('WORKBENCH_POST_PORT') or '18868')
    doc=store.project(project)
    clips=[]
    for s in doc['shots']:
        if not s.get('adopted'):
            continue
        if s.get('stale'):
            raise ValueError(f'请先复核“{s["title"]}”的上游变化。')
        candidate=take(s)
        source=store.media(candidate['media'])
        if source['project']!=project or source['kind']!='video' or not Path(source['path']).is_file():
            raise ValueError(f'“{s["title"]}”采用的视频不可用。')
        if source['metadata']['fps']!=24:
            raise ValueError(f'“{s["title"]}”不是 24 帧素材，请先转换。')
        info=candidate['snapshot']
        clips.append({'id':s.get('card_id',s['id']),'name':s['title'],'path':source['path'],
                      'start':round(s['trim_in']*24),'end':round(s['trim_out']*24) if s['trim_out'] is not None else None,
                      'card':{key:info[key] for key in ('seed','recipe','version') if key in info}})
    if not clips:
        raise ValueError('请先采用至少一个镜头。')
    folder='edit-'+uid()[:12]
    with TemporaryDirectory(dir=store.folder) as temp:
        p=Path(temp)/'manifest.json'
        p.write_text(json.dumps({'folder':folder,'title':doc['title'],'shots':clips},ensure_ascii=False),encoding='utf-8')
        proc=subprocess.run([sys.executable,'-B','-X','utf8','-m','post','import','--root',str(root),'--manifest',str(p)],
                            cwd=home,timeout=600,capture_output=True,encoding='utf-8',errors='replace',
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode or not (root/folder/'edit.json').is_file():
            raise ValueError('后期副本未完成。'+(proc.stderr or proc.stdout).strip()[-400:])
    return {'url':f'http://127.0.0.1:{port}/?project={folder}','folder':folder,'count':len(clips)}
