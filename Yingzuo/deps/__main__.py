import argparse
import json
from . import check,install_output,PROFILES

parser=argparse.ArgumentParser(description='映作本机依赖检查，不提交生成任务。')
parser.add_argument('--root',required=True)
parser.add_argument('--url',default='http://127.0.0.1:8188')
parser.add_argument('--profile',choices=PROFILES,default='film')
parser.add_argument('--offline',action='store_true')
parser.add_argument('--verify-hashes',action='store_true')
parser.add_argument('--install-output',action='store_true',help='只将随附输出节点安装到明确指定的根目录。')
args=parser.parse_args()
if args.install_output:
    print(install_output(args.root))
else:
    result=check(args.root,args.url,online=not args.offline,verify_hashes=args.verify_hashes,profile=args.profile)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['ready'] else 1)
