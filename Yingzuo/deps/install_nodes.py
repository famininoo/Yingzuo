"""Optional local command. The default only shows a plan; no model or pip downloads."""
import argparse
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import LOCK,PROFILES,install_output,sha256


def planned(root,profile):
    root=Path(root).expanduser().resolve()
    if not (root/'main.py').is_file() or not (root/'folder_paths.py').is_file():
        raise ValueError('请提供独立 ComfyUI 目录，里面应有 main.py 和 folder_paths.py。')
    parent=(root/'custom_nodes').resolve()
    if not parent.is_relative_to(root):
        raise ValueError('节点目录不在指定的独立引擎内。')
    for item in LOCK['sources']:
        if profile not in item['needed']:
            continue
        if (not re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+\.git',item['repository'])
                or not re.fullmatch('[0-9a-f]{40}',item['commit']) or not re.fullmatch(r'[\w-]+',item['folder'])):
            raise ValueError('节点清单格式无效。')
        dst=parent/item['folder']
        yield item,dst


def fetch(item,dst):
    if dst.exists():
        return False
    if not shutil.which('git'):
        raise ValueError('未找到 Git，请先安装 Git for Windows。')
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent,prefix='.incoming-') as tmp:
        new=Path(tmp)/'node'
        new.mkdir()
        def git(*args):
            return subprocess.check_output(['git','-C',str(new),'-c','core.autocrlf=false',*args],
                text=True,timeout=300,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).strip()
        git('init','--quiet')
        git('remote','add','origin',item['repository'])
        git('fetch','--no-tags','--depth=1','origin',item['commit'])
        git('checkout','--quiet','--detach','FETCH_HEAD')
        if git('rev-parse','HEAD')!=item['commit'] or not (new/'__init__.py').is_file():
            raise ValueError('获取的节点与锁定修订不符。')
        for sidecar in LOCK['auxiliary']:
            if sidecar['folder']==item['folder'] and sha256(new/sidecar['entry'])!=sidecar['sha256']:
                raise ValueError('附带文件与锁定清单不符。')
        if dst.exists():
            raise ValueError('目标目录已有其他内容，保留现状。')
        new.rename(dst)
    return True


def main():
    parser=argparse.ArgumentParser(description='规划节点安装。仅 --fetch 会联网获取锁定的 Git 源码。')
    parser.add_argument('--root',required=True,type=Path)
    parser.add_argument('--profile',choices=PROFILES,default='film')
    parser.add_argument('--fetch',action='store_true',help='明确选择后联网获取新节点，跳过所有已存在目录。')
    args=parser.parse_args()
    rows=list(planned(args.root,args.profile))
    for item,dst in rows:
        print(dst.name, '保留现有目录' if dst.exists() else '需要安装',item['repository'],item['commit'])
    if not args.fetch:
        print('仅列清单。需要安装时先阅读第三方条款，再选择 --fetch。')
        return
    for item,dst in rows:
        print(dst.name, '已安装' if fetch(item,dst) else '已跳过')
    print(install_output(args.root))
    print('请在独立引擎使用的 Python 环境中核对并安装 KJNodes 的 requirements.txt。')


if __name__=='__main__':
    main()
