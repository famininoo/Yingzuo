"""Portable launcher. Loopback only. Never launches ComfyUI or installs software."""
import argparse
import contextlib
import http.client
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
CFG = ROOT / 'settings.local.json'
EXAMPLE = ROOT / 'settings.example.json'
PORTS = ('entry', 'studio', 'editor', 'engine')
PROFILES = ('draft', 'film', 'uhd')
EDITABLE = frozenset(('comfy_root', 'engine', 'profile'))
DEFAULTS = dict(entry=18665, studio=18666, editor=18667, engine=8188, comfy_root='runtime/ComfyUI',
                profile='film', ffmpeg='', ffprobe='')
HIDDEN = getattr(sp, 'CREATE_NO_WINDOW', 0)
CHILD_FLAGS = HIDDEN | getattr(sp, 'CREATE_NEW_PROCESS_GROUP', 0)
SESSION = secrets.token_hex(32)
processes = {}
mode = None
lock = threading.RLock()
config_notice = ''
runtime_ports = {}
closing=False


def local(port):
    return 'http://127.0.0.1:' + str(port)


def path_value(raw):
    """Input is always a directory name, never a command, shell fragment or URL."""
    if not isinstance(raw, str) or len(raw)>1024 or any(ord(c)<32 for c in raw):
        raise ValueError('请输入本机 ComfyUI 文件夹路径。')
    raw = raw.strip()
    if len(raw)>1 and raw[0]+raw[-1] in ('""', "''", '“”'):
        raw = raw[1:-1].strip()
    if not raw or raw.startswith(('\\','//')) or '://' in raw or any(c in raw for c in '<>"|?*'):
        raise ValueError('请粘贴本机目录，不要填网址、网络共享或命令。')
    path = Path(raw)
    if (path.drive and not path.is_absolute()) or ':' in raw[len(path.drive):] or '..' in path.parts:
        raise ValueError('请使用本机完整路径，或映作目录里的相对路径。')
    if os.name=='nt':
        import ctypes
        if path.root and not path.drive:
            raise ValueError('绝对路径应包含盘符。')
        if path.drive and ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==4:
            raise ValueError('请使用本机磁盘上的引擎。')
    return path


def valid_config(data):
    if not isinstance(data,dict) or not data.keys()<=DEFAULTS.keys():
        raise ValueError('配置含有不支持的字段。')
    values = {**DEFAULTS,**data}
    path_value(values['comfy_root'])
    if values['profile'] not in PROFILES:
        raise ValueError('请选择独立小样、1080p 或 4K。')
    for key in PORTS:
        if type(values[key]) is not int or not 1024<=values[key]<=65535:
            raise ValueError('端口请填写 1024 到 65535 的整数。')
    if len({values[k] for k in PORTS})!=len(PORTS):
        raise ValueError('端口不能相同。请避开启动器、工作台和后期台使用的端口。')
    for name in ('ffmpeg','ffprobe'):
        raw=values[name]
        if raw and path_value(raw).name.lower() not in (name,name+'.exe'):
            raise ValueError('请检查 '+name+' 文件名。')
    return values


def getconfig():
    global config_notice
    config_notice=''
    for path in (CFG,EXAMPLE):
        if not path.exists():
            continue
        try:
            if path.is_symlink() or path.stat().st_size>32768:
                raise ValueError('配置文件异常。')
            return valid_config(json.loads(path.read_text('utf-8-sig')))
        except (OSError,ValueError,TypeError):
            config_notice='原设置无法读取，已使用默认值。已有文件不变，重新保存时才会替换本地设置。'
    return DEFAULTS.copy()


CFGDATA = getconfig()


def resolve_engine(raw, required):
    value=path_value(raw)
    try:
        absolute=(ROOT/value).resolve()
        if str(absolute).startswith(('\\\\','//')):
            raise ValueError('只接受本机磁盘上的引擎目录。')
        if absolute.name.lower()=='main.py' and absolute.is_file():
            absolute=absolute.parent
        for candidate in (absolute,absolute/'ComfyUI'):
            if (candidate/'main.py').is_file() and (candidate/'folder_paths.py').is_file():
                return candidate.resolve()
    except (OSError,RuntimeError) as error:
        raise ValueError('读取目录失败，请检查路径和访问权限。') from error
    if required:
        raise ValueError('没有找到 main.py 和 folder_paths.py。请选 ComfyUI 文件夹或它所在的便携包目录。')
    return absolute


def fullroot():
    return resolve_engine(CFGDATA['comfy_root'],False)


def candidates():
    paths=[CFGDATA['comfy_root'],os.environ.get('COMFY_ROOT',''),ROOT/'runtime/ComfyUI',
           ROOT/'ComfyUI',ROOT.parent/'ComfyUI',ROOT.parent/'ComfyUI_windows_portable/ComfyUI',
           Path.home()/'Documents/ComfyUI',Path.home()/'ComfyUI']
    result=[]
    for raw in paths:
        if not raw:
            continue
        try:
            p=str(resolve_engine(str(raw),True))
            if p not in result:
                result.append(p)
        except (OSError,ValueError,RuntimeError):
            continue
    return result


def settings():
    return {**{k:CFGDATA[k] for k in EDITABLE},'suggestions':candidates(),
            'locked':any(alive(k) for k in processes),'notice':config_notice,
            'ports':{k:CFGDATA[k] for k in ('entry','studio','editor')}}


def save_settings(request):
    global CFGDATA,config_notice
    if not isinstance(request,dict) or set(request)!=EDITABLE:
        raise ValueError('仅可修改引擎位置、引擎端口和预检档位。')
    with lock:
        if any(alive(k) for k in processes):
            raise ValueError('请先保存作品，在启动页安全停止工作区后再改设置。')
        updated=valid_config({**CFGDATA,**request})
        location=resolve_engine(updated['comfy_root'],True)
        updated['comfy_root']=location.relative_to(ROOT).as_posix() if location.is_relative_to(ROOT) else str(location)
        if CFG.is_symlink() or (CFG.exists() and (not CFG.is_file() or CFG.stat().st_nlink!=1)):
            raise ValueError('设置文件不是普通文件，请检查安装目录。')
        # Command-line service ports are temporary and never become web-editable settings.
        persisted={**updated,**runtime_ports}
        valid_config(persisted)
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=ROOT,prefix='.yingzuo-',suffix='.tmp',delete=False) as handle:
                tmp=Path(handle.name)
                json.dump(persisted,handle,ensure_ascii=False,indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp,CFG)
        except OSError as exc:
            if 'tmp' in locals():
                tmp.unlink(missing_ok=True)
            raise ValueError('本地设置未保存，请把映作解压到自己有写入权限的位置。') from exc
        config_notice=''
        CFGDATA=updated
        return settings()


def external(name):
    if name not in ('ffmpeg','ffprobe'):
        raise ValueError('未知工具。')
    raw=CFGDATA.get(name)
    paths=([ROOT/path_value(raw)] if raw else [])+[ROOT/'bin'/(name+'.exe'),ROOT/'bin'/name]
    for path in paths:
        if path.is_file():
            return str(path.resolve())
    return shutil.which(name+'.exe' if os.name=='nt' else name)


def ping(port):
    with socket.socket() as sock:
        sock.settimeout(.25)
        return sock.connect_ex(('127.0.0.1',port))==0


def ff(command):
    return sp.check_output(command,stdin=sp.DEVNULL,stderr=sp.STDOUT,timeout=12,
                           creationflags=HIDDEN).decode('utf-8','replace')


def alive(key):
    return key in processes and processes[key].poll() is None


def localcheck():
    err,ok=[],[]
    try:
        import PIL.Image
        ok.append('Pillow '+PIL.__version__)
    except ImportError:
        err.append('当前 Python 缺少 Pillow，请双击 Setup.cmd 安装工作台所需的包。')
    if sys.version_info<(3,10):
        err.append('请使用 Python 3.10 或更高版本。')
    for name in ('ffmpeg','ffprobe'):
        binary=external(name)
        if not binary:
            err.append('找不到 '+name+'，请将 '+name+'.exe 放进 bin 文件夹或加入 PATH。')
            continue
        try:
            ok.append(ff([binary,'-version']).splitlines()[0].split(' Copyright')[0])
            if name=='ffmpeg':
                for flag,needed in [('-encoders',['libx264','aac']),('-filters',[' ass ','zscale'])]:
                    listing=ff([binary,'-hide_banner',flag])
                    for value in needed:
                        if value not in listing:
                            err.append('FFmpeg 缺少 '+value.strip()+'，请更换完整版本。')
        except (OSError,sp.SubprocessError,IndexError):
            err.append('无法运行 '+name+'，请检查 bin 文件夹和 PATH。')
    for file in ('post/example/bell.mp4','post/server.py','workbench/server.py','workbench/web/pilot.json',
                 'workbench/portable/h3-2k--2.0.json','deps/model-lock.json','deps/scripts/h3graph.py'):
        if not (ROOT/file).is_file():
            err.append('包不完整，缺少 '+file+'，请重新完整解压。')
    for key in ('studio','editor'):
        if ping(CFGDATA[key]) and not alive(key):
            err.append(f'本机端口 {CFGDATA[key]} 正在使用。保留原进程，使用 Start.cmd --{key} 加空闲端口重开。')
    return dict(errors=err,ok=ok)


def checks(online=True,profile=None,deep=False):
    import deps
    with lock:
        basic=localcheck()
        engine_root=fullroot()
        profile=profile or CFGDATA['profile']
        ready=online and ping(CFGDATA['engine'])
        urls={k:local(CFGDATA[k]) for k in PORTS}
        try:
            status=deps.check(engine_root,urls['engine'],online=ready,verify_hashes=deep,profile=profile)
        except (OSError,ValueError,RuntimeError) as error:
            status=dict(ready=False,errors=['生成依赖检查未完成，请复核目录。'+str(error)[:120]],
                        warnings=[],models=[],nodes=[],profile=profile,submitted=False)
        if online and not ready:
            status['errors'].append('尚未连接本机引擎。请启动自己的 ComfyUI，核对引擎端口后重新检查。')
        status['ready']=bool(ready and status['ready'] and not basic['errors'] and not status['errors'])
        return dict(basic=basic,engine=status,root=str(engine_root),profile=profile,urls=urls,
                    running=[k for k in processes if alive(k)],mode=mode,settings=settings())


def child_response(key,route='health'):
    control=route!='health'
    if control:
        verified_pid=child_response(key)['pid']
    connection=http.client.HTTPConnection('127.0.0.1',CFGDATA[key],timeout=3 if control else .9)
    try:
        connection.request('POST' if control else 'GET','/api/'+route,
                           headers={'X-Yingzuo-Session':SESSION} if control else {})
        response=connection.getresponse()
        if response.status!=200:
            raise ValueError('子服务尚未响应。')
        data=json.loads(response.read(4096))
        if not isinstance(data,dict) or type(data.get('pid')) is not int or not alive(key):
            raise ValueError('端口上的进程与启动记录不同。')
        if control:
            if data['pid']!=verified_pid:
                raise ValueError('子服务已变化，请重新检查。')
        else:
            # Windows venv uses a forwarding process. Authenticate the actual server,
            # whose PID can differ from the PID recorded by Popen.
            marker=f"{CFGDATA[key]}/{data['pid']}".encode()
            expected=hmac.digest(SESSION.encode(),marker,'sha256').hex()
            supplied=data.get('owner')
            if not isinstance(supplied,str) or not supplied.isascii() or not hmac.compare_digest(expected,supplied):
                raise ValueError('该端口未由本次启动器管理。')
        return data
    finally:
        connection.close()


def wait_ready(key):
    expires=time.monotonic()+23
    while time.monotonic()<expires and alive(key):
        try:
            if child_response(key).get('ready'):
                return
        except (http.client.HTTPException,OSError,ValueError):
            pass
        time.sleep(.12)
    raise RuntimeError(f'无法启动{"工作台" if key=="studio" else "后期台"}，请查看 workspace/{key}.log。')


def terminate_owned(keys):
    for key in keys:
        proc=processes[key]
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=4)
        except sp.TimeoutExpired as exc:
            raise RuntimeError('进程尚未退出，请稍后再试。') from exc


def stop():
    """Stop only children started here, once both have stopped accepting new writes."""
    global mode
    with lock:
        keys=[k for k in ('studio','editor') if alive(k)]
        paused=[]
        attempted=[]
        try:
            for key in keys:
                attempted.append(key)
                state=child_response(key,'launcher/pause')
                if not state.get('paused'):
                    raise ValueError(state.get('message') or '工作区还有任务，暂未停止。')
                paused.append(key)
            for key in paused:
                child_response(key,'launcher/close')
            for key in paused:
                try:
                    processes[key].wait(timeout=6)
                except sp.TimeoutExpired as exc:
                    raise RuntimeError('服务尚未完全退出，请稍后再试。') from exc
        except (OSError,http.client.HTTPException,json.JSONDecodeError) as exc:
            raise ValueError('无法确认工作区是否空闲。为保护当前任务，保留运行中的服务，请稍后再试。') from exc
        finally:
            for key in attempted:
                if alive(key):
                    with contextlib.suppress(OSError,http.client.HTTPException,ValueError):
                        child_response(key,'launcher/resume')
        mode=None


def start(online):
    global mode
    with lock:
        if closing:
            raise ValueError('启动器正在安全退出。')
        nxt='online' if online else 'offline'
        if any(alive(k) for k in processes) and mode!=nxt:
            raise ValueError('请先保存，在启动页安全停止工作区，再切换模式。')
        d=checks(online)
        if d['basic']['errors']:
            raise ValueError(' '.join(d['basic']['errors']))
        if online and not d['engine']['ready']:
            raise ValueError('请先核对生成环境，再尝试连接。')
        env=dict(os.environ,COMFY_ROOT=d['root'],COMFY_URL=d['urls']['engine'],WORKBENCH_PROFILE='portable',
                 WORKBENCH_FFMPEG=external('ffmpeg'),WORKBENCH_POST_ROOT=str(ROOT/'workspace'/'post-projects'),
                 WORKBENCH_POST_PORT=str(CFGDATA['editor']),YINGZUO_FFMPEG=external('ffmpeg'),
                 YINGZUO_FFPROBE=external('ffprobe'),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='',
                 YINGZUO_LAUNCH_TOKEN=SESSION)
        commands={
            'editor':['-m','post','serve','--port',str(CFGDATA['editor']),'--root','workspace/post-projects'],
            'studio':['workbench/server.py','--port',str(CFGDATA['studio']),'--data','workspace/studio']+([] if online else ['--offline'])
        }
        workspace = ROOT/'workspace'
        for target in (workspace,workspace/'studio',workspace/'post-projects',workspace/'studio.log',workspace/'editor.log'):
            if not target.resolve().is_relative_to(ROOT):
                raise ValueError('工作区必须保存在映作目录内，请检查文件夹链接。')
        workspace.mkdir(exist_ok=True)
        started=[]
        try:
            for key,command in commands.items():
                if alive(key):
                    continue
                with (ROOT/'workspace'/(key+'.log')).open('ab') as fp:
                    child=sp.Popen([sys.executable,'-B','-X','utf8','-u',*command],env=env,stdout=fp,stderr=fp,
                                   stdin=sp.DEVNULL,cwd=ROOT,creationflags=CHILD_FLAGS,start_new_session=os.name!='nt')
                processes[key]=child
                started.append(key)
                wait_ready(key)
        except (OSError,RuntimeError,ValueError):
            terminate_owned(reversed(started))
            raise
        mode=nxt
        d.update(mode=mode,running=[k for k in processes if alive(k)],settings=settings())
        return d


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def answer(self,body,status=200,fmt='application/json'):
        blob=json.dumps(body,ensure_ascii=False).encode('utf-8') if fmt=='application/json' else body
        self.send_response(status)
        self.send_header('Content-Type',fmt+'; charset=utf-8')
        self.send_header('Content-Length',str(len(blob)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(blob)

    def handle_req(self,post):
        expected=local(CFGDATA['entry'])
        if (self.headers.get('Host')!=expected[7:] or self.headers.get('Origin',expected)!=expected
                or (post and (self.headers.get('X-Yingzuo')!='1' or self.headers.get('Sec-Fetch-Site') not in (None,'same-origin')))):
            return self.answer({'error':'请从本机启动页操作。'},403)
        try:
            if not post:
                if self.path=='/':
                    return self.answer((ROOT/'start.html').read_bytes(),fmt='text/html')
                if self.path=='/check':
                    return self.answer(checks())
                if self.path=='/settings':
                    return self.answer(settings())
                if self.path=='/favicon.ico':
                    return self.answer(b'',204,'image/x-icon')
            elif self.path=='/settings':
                size=int(self.headers.get('Content-Length','0'))
                if self.headers.get_content_type()!='application/json' or not 1<=size<=8192:
                    raise ValueError('请使用本机设置表单。')
                body=json.loads(self.rfile.read(size).decode('utf-8'))
                return self.answer(save_settings(body))
            elif self.path in ('/offline','/online'):
                return self.answer(start(self.path=='/online'))
            elif self.path=='/stop':
                stop()
                return self.answer({'stopped':True})
            return self.answer({'error':'未找到此操作。'},404)
        except (ValueError,RuntimeError,OSError,TypeError) as error:
            return self.answer({'error':str(error)[:600]},400)

    def do_POST(self):
        self.handle_req(True)

    def do_GET(self):
        self.handle_req(False)


def main():
    global CFGDATA,closing
    ap=argparse.ArgumentParser(description='映作 · 便携启动器')
    ap.add_argument('--check',action='store_true')
    ap.add_argument('--verify-hashes',action='store_true')
    ap.add_argument('--no-browser',action='store_true')
    ap.add_argument('--open',choices=['online','offline'])
    for key in ('entry','studio','editor'):
        ap.add_argument('--'+key,type=int,help='仅本次更换端口')
    args=ap.parse_args()
    for k in ('entry','studio','editor'):
        if getattr(args,k) is not None:
            runtime_ports[k]=CFGDATA[k]
            CFGDATA[k]=getattr(args,k)
    CFGDATA=valid_config(CFGDATA)
    if args.check:
        d=checks(True,deep=args.verify_hashes)
        print(json.dumps(d,ensure_ascii=False,indent=2))
        return int(not d['engine']['ready'])
    if ping(CFGDATA['entry']):
        raise RuntimeError('启动端口已占用。请检查已有窗口，或用 Start.cmd --entry 加空闲端口重开。')
    exiting=threading.Event()
    def request_exit(*_):
        exiting.set()
    signal.signal(signal.SIGINT,request_exit)
    if hasattr(signal,'SIGBREAK'):
        signal.signal(signal.SIGBREAK,request_exit)
    with ThreadingHTTPServer(('127.0.0.1',CFGDATA['entry']),Handler) as service:
        print('映作　',local(CFGDATA['entry']),'  请先保存，按 Ctrl+C 安全退出。',flush=True)
        if args.open:
            start(args.open=='online')
        worker=threading.Thread(target=service.serve_forever,daemon=True)
        worker.start()
        if not args.no_browser:
            webbrowser.open(local(CFGDATA['entry']))
        while True:
            if not exiting.wait(.25):
                continue
            exiting.clear()
            try:
                with lock:
                    closing=True
                    stop()
            except (ValueError,RuntimeError,OSError) as error:
                closing=False
                print(str(error),'请等工作区空闲后再次按 Ctrl+C。',flush=True)
                continue
            service.shutdown()
            worker.join()
            break
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError,RuntimeError,OSError,ImportError) as error:
        sys.exit('映作启动失败。'+str(error))

