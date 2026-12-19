"""Build or verify the portable source bundle. Only the listed files may be included."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
PREFIX = 'Yingzuo/'
FILES = tuple(sorted([
    'README.md','开始使用.md','许可与来源.md','LICENSE','launch.py','start.html','settings.example.json',
    'Start.cmd','Setup.cmd','requirements.txt','build_bundle.py',
    *('workbench/'+name+'.py' for name in (
        'server','store','recipes','portable_h3','engine','media','workspace','library','trash',
        'ai_context','telemetry','cards','handoff')),
    *('workbench/web/'+name for name in (
        'index.html','library.html','app.js','cards.css','cards.js','editing.js','first.js',
        'pilot.json','queue.js','review.js','style.css','ui.js')),
    *('workbench/portable/'+name+'--2.0.json' for name in ('h3-draft','h3-2k','h3-4k')),
    *('post/'+name for name in (
        '__init__.py','__main__.py','model.py','render.py','server.py','README.md',
        'web/index.html','web/app.js','web/style.css','example/bell.mp4','example/LICENSE.txt',
        'test_post.py','启动后期.cmd')),
    *('deps/'+name for name in (
        '__init__.py','__main__.py','install_nodes.py','model-lock.json','nodes-lock.json',
        'README.md','Starter-LICENSE.txt','scripts/h3graph.py','nodes/AstraH3Stream/__init__.py')),
]))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def collect():
    if len(set(name.casefold() for name in FILES))!=len(FILES):
        raise ValueError('发行清单有重名。')
    data={}
    for name in FILES:
        path=ROOT/name
        if not path.is_file() or path.resolve()!=path:
            raise ValueError('文件缺少或被链接替代。'+name)
        raw=path.read_bytes()
        if name.endswith('.cmd'):
            raw=raw.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
        if name.endswith('.json'):
            json.loads(raw)
        if name.endswith('.py'):
            compile(raw,name,'exec')
        data[name]=raw
    return data


def manifest(data):
    return {name:sha(raw) for name,raw in data.items()}


def write_bundle(path,data):
    if tuple(sorted(data))!=FILES:
        raise ValueError('源文件与白名单不一致。')
    values={**data,'files.json':(json.dumps(manifest(data),ensure_ascii=False,indent=2)+'\n').encode()}
    with zipfile.ZipFile(path,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=7) as out:
        for name,raw in values.items():
            info=zipfile.ZipInfo(PREFIX+name,date_time=(1980,1,1,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            out.writestr(info,raw,compress_type=zipfile.ZIP_DEFLATED,compresslevel=7)
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() or archive.namelist()!=[PREFIX+n for n in values]:
            raise ValueError('ZIP 目录或 CRC 校验失败。')
        if any(raw!=archive.read(PREFIX+name) for name,raw in values.items()):
            raise ValueError('压缩后文件内容不一致。')


def main():
    parser=argparse.ArgumentParser(description='只核对或构建发行清单列出的源码。')
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--check',action='store_true')
    group.add_argument('--output',type=Path)
    args=parser.parse_args()
    try:
        files=collect()
        if args.check:
            expected=json.loads((ROOT/'files.json').read_text(encoding='utf-8'))
            found=manifest(files)
            if expected!=found:
                changed=sorted(name for name in expected.keys()|found.keys() if expected.get(name)!=found.get(name))
                raise ValueError('以下文件与清单不同。'+'、'.join(changed))
            print(f'通过，{len(files)} 份发行文件。')
        else:
            write_bundle(args.output,files)
            print(args.output,sha(args.output.read_bytes()))
    except (OSError,ValueError,zipfile.BadZipFile) as error:
        parser.exit(1,str(error)+'\n')


if __name__=='__main__':
    main()
