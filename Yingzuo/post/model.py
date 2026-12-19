"""Portable 24 fps edit decisions. A clip is an occurrence, not a source."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile

FPS = 24
SAMPLES = 2000
ROLES = {"DX": "对白", "AMB": "环境", "FX": "拟音", "MX": "音乐"}
MOVIES = {".mp4", ".mov", ".mkv", ".webm"}
AUDIO = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg"}
SAFE_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist",
              "mov,matroska,webm,wav,flac,mp3,aac,ogg"]
SCHEMA = "yingzuo.edit/1"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def uid():
    return uuid.uuid4().hex[:12]


def executable(name):
    path = os.environ.get("YINGZUO_" + name.upper(), name)
    resolved = shutil.which(path)
    require(resolved, f"未找到 {name}。请把 FFmpeg 的 bin 文件夹加入 PATH 后重启后期台。")
    return str(Path(resolved).resolve())


def run(args, label, **kwargs):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kwargs)
    if proc.returncode:
        reason = proc.stderr.decode("utf-8", "replace").strip()[-650:]
        raise ValueError(f"{label} 处理失败。{reason}")
    return proc.stdout


def probe(path):
    return json.loads(run([executable("ffprobe"), "-v", "error", *SAFE_INPUT,
                          "-show_entries", "stream=codec_type,codec_name,width,height,"
                          "nb_frames,avg_frame_rate,r_frame_rate,sample_rate,duration,"
                          "duration_ts,time_base:format=duration", "-of", "json", str(path)],
                          Path(path).name, timeout=90))


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def child(root, name):
    root = Path(root).resolve()
    require(isinstance(name, str) and re.fullmatch(r"[\w-][\w .-]{0,126}", name)
            and name.rstrip(". ") == name, "工程目录名无效")
    folder = (root / name).resolve()
    require(folder.parent == root, "工程不在指定目录内")
    return folder


def local(folder, relative):
    root = Path(folder).resolve()
    out = root / relative
    require(out.resolve().is_relative_to(root) and out.resolve() == out, "工程文件必须在本工程内，不能使用链接")
    return out


def asset_path(folder, ident, obj):
    ext = obj["ext"]
    require(re.fullmatch("[0-9a-f]{64}", ident) and ext in MOVIES | AUDIO, "素材索引无效")
    return local(folder, f"media/{ident}{ext}")


def add_media(folder, doc, path, kind, display=None):
    path = Path(path)
    name = Path(display or path.name).name
    ext = Path(name).suffix.lower()
    require(ext in (MOVIES if kind == "video" else AUDIO), f"{name} 的格式不支持")
    require(path.is_file(), f"{name} 文件缺失")
    key = digest(path)
    if key in doc["media"] and asset_path(folder, key, doc["media"][key]).is_file():
        require(doc["media"][key]["kind"] == kind, "该素材类型不匹配")
        return key
    info = probe(path)
    streams = info.get("streams", [])
    v = next((s for s in streams if s["codec_type"] == "video"), None)
    a = next((s for s in streams if s["codec_type"] == "audio"), None)
    obj = {"name": name, "ext": ext, "kind": kind, "audio": bool(a)}
    if kind == "video":
        require(v and v["avg_frame_rate"] == v["r_frame_rate"] == "24/1",
                f"{name} 需要恒定 24 帧/秒，请先转换帧率后导入")
        count = v.get("nb_frames")
        if not count or count == "N/A":
            count = run([executable("ffprobe"), "-v", "error", *SAFE_INPUT, "-select_streams", "v:0",
                         "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)], name)
        obj.update(frames=int(count), width=v["width"], height=v["height"])
    else:
        require(a, f"{name} 没有可用的音频")
        obj["frames"] = math.ceil(float(a.get("duration") or info["format"]["duration"]) * FPS - 0.0001)
    require(obj["frames"] > 0, f"{name} 没有可用的内容")
    dest = asset_path(folder, key, obj)
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        tmp = dest.with_suffix("." + uid() + ".tmp")
        try:
            shutil.copyfile(path, tmp)
            require(digest(tmp) == key, "复制过程中原素材发生变化，请重试")
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
    require(digest(dest) == key, f"{name} 副本损坏，请重新连接")
    doc["media"][key] = obj
    return key


def make_clip(key, name, last, **options):
    clip = dict(id=uid(), name=name, asset=key, start=0, end=last, speed=1,
                original=bool(key), reframe=False, zoom=110, x=50, y=50,
                light=False, exposure=0, card={})
    clip.update({k: v for k, v in options.items() if k in clip and k not in ("id", "asset")})
    return clip


def make_track(key=None, **options):
    track = dict(asset=key, mute=False, solo=False, gain=0, fadeIn=0, fadeOut=0, at=0, offset=0)
    track.update({k: v for k, v in options.items() if k in track and k != "asset"})
    return track


def duration(clip):
    return (clip["end"] - clip["start"] + clip["speed"] - 1) // clip["speed"]


def frames(doc):
    return sum(map(duration, doc["clips"]))


def used(doc):
    return {v["asset"] for v in [*doc["clips"], *doc["tracks"].values()] if v["asset"]}


def validate(doc):
    require(doc["schema"] == SCHEMA and doc["fps"] == FPS, "无法打开此版本工程")
    require(isinstance(doc["title"], str) and 0 < len(doc["title"].strip()) <= 128, "请填写片名")
    require(type(doc["subtitles"]) is bool, "请检查字幕开关")
    require(1 <= len(doc["clips"]) <= 250, "工程需要 1 到 250 个片段")
    require(len({c["id"] for c in doc["clips"]}) == len(doc["clips"]), "片段编号重复")
    for k, m in doc["media"].items():
        require(re.fullmatch("[0-9a-f]{64}", k) and m["ext"] in MOVIES | AUDIO, "请检查素材编号和扩展名")
    for index, c in enumerate(doc["clips"], 1):
        label = f"第 {index} 段「{c['name']}」"
        require(isinstance(c["name"], str) and c["name"].strip(), f"{label} 请填写镜头名称")
        asset = doc["media"].get(c["asset"])
        require(c["asset"] is None or asset and asset["kind"] == "video", f"{label} 画面素材未登记")
        end = asset["frames"] if asset else 86400
        require(type(c["start"]) is int and type(c["end"]) is int and 0 <= c["start"] < c["end"] <= end,
                f"{label} 入点应小于出点，范围为 0 到 {end} 帧")
        require(type(c["speed"]) is int and c["speed"] in (1, 2, 3), f"{label} 倍速应为 1、2 或 3")
        require(100 <= c["zoom"] <= 250 and 0 <= c["x"] <= 100 and 0 <= c["y"] <= 100
                and -30 <= c["exposure"] <= 30, f"{label} 请检查取景或亮度")
        require(all(type(c[k]) is bool for k in ("original", "reframe", "light")), f"{label} 开关无效")
    total = frames(doc)
    require(total <= 86400, "一次最多导出 60 分钟")
    require(set(doc["tracks"]) == set(ROLES), "请保留四条声音轨道")
    for role, t in doc["tracks"].items():
        name = ROLES[role]
        if t["asset"]:
            require(doc["media"][t["asset"]]["kind"] == "audio", f"{name} 需要音频文件")
            require(t["offset"] < doc["media"][t["asset"]]["frames"], f"{name} 已超出音频长度")
        require(type(t["mute"]) is bool and type(t["solo"]) is bool, f"{name} 开关无效")
        require(-60 <= t["gain"] <= 18, f"{name} 音量超出范围")
        require(all(type(t[k]) is int and 0 <= t[k] <= 86400 for k in ("fadeIn", "fadeOut", "at", "offset")),
                f"{name} 淡化时长、位置及入点应为非负整数帧")
    prev = 0
    for n, cue in enumerate(sorted(doc["captions"], key=lambda s: s["start"]), 1):
        require(type(cue["start"]) is int and type(cue["end"]) is int and
                prev <= cue["start"] < cue["end"] <= total, f"第 {n} 句字幕重叠或超出 {total} 帧，请调整时间")
        prev = cue["end"]
        lines = cue["text"].strip().splitlines()
        require(1 <= len(lines) <= 2 and all(1 <= len(line) <= 24 for line in lines),
                f"第 {n} 句字幕请写 1 到 2 行，每行不超过 24 字")
        require(cue.get("position", "bottom") in ("bottom", "top"), f"第 {n} 句字幕位置无效")
    return doc


def problems(folder, doc, verify=True):
    errors = {}
    for key in used(doc):
        media = doc["media"][key]
        p = asset_path(folder, key, media)
        owners = [s["name"] for s in doc["clips"] if s["asset"] == key]
        owners += [ROLES[k] for k, t in doc["tracks"].items() if t["asset"] == key]
        reason = "缺失" if not p.is_file() else ("校验不符" if verify and digest(p) != key else "")
        if reason:
            errors[key] = f"{'、'.join(owners)} 的 {media['name']} {reason}，请重新连接原文件"
    return errors


def relink(folder, doc, key, src):
    obj = doc["media"][key]
    target = asset_path(folder, key, obj)
    require(digest(src) == key, f"所选内容与 {obj['name']} 不同。为保护剪辑点，请选择同一原件。")
    target.parent.mkdir(exist_ok=True)
    tmp = target.with_suffix("." + uid() + ".tmp")
    try:
        shutil.copyfile(src, tmp)
        require(digest(tmp) == key, "原件在复制时发生变化")
        if target.exists() and digest(target) != key:
            shutil.copyfile(target, target.with_suffix("." + uid() + ".bak"))
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def load(folder):
    return validate(json.loads(local(folder, "edit.json").read_text(encoding="utf-8-sig")))


def save(folder, doc):
    validate(doc)
    target = local(folder, "edit.json")
    if target.exists():
        require(load(folder)["revision"] == doc["revision"], "另一窗口已保存此工程，请先重新打开")
    updated = {**doc, "revision": doc["revision"] + 1}
    tmp = local(folder, uid() + ".tmp")
    try:
        tmp.write_text(json.dumps(updated, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(target)
        doc.update(updated)
    finally:
        tmp.unlink(missing_ok=True)
    return doc


def create_project(folder, title, shots, captions=None, tracks=None):
    """Import only accepted media and optional, path-free card metadata."""
    folder = Path(folder).resolve()
    require(not folder.exists(), "工程已存在，请使用新的目录名")
    folder.parent.mkdir(parents=True, exist_ok=True)
    doc = dict(schema=SCHEMA, title=title, revision=0, fps=FPS, media={}, clips=[],
               subtitles=True, captions=captions or [], tracks={k: make_track() for k in ROLES})
    with tempfile.TemporaryDirectory(prefix=".import-", dir=folder.parent) as tmp:
        work = Path(tmp) / "project"
        work.mkdir()
        for shot in shots:
            name = shot.get("name") or shot.get("id") or "黑场"
            try:
                path = shot.get("path")
                key = add_media(work, doc, path, "video") if path else None
                end = doc["media"][key]["frames"] if key else FPS
                options = {k: v for k, v in shot.items() if k not in ("name", "id", "path") and v is not None}
                clip = make_clip(key, name, end, **options)
                clip["shot"] = shot.get("id", "")
                if key and not doc["media"][key]["audio"]:
                    clip["original"] = False
                doc["clips"].append(clip)
            except (OSError, ValueError) as exc:
                raise ValueError(f"镜头「{name}」{exc}") from exc
        for role, item in (tracks or {}).items():
            require(role in ROLES, "音轨应为 DX、AMB、FX 或 MX")
            key = add_media(work, doc, item["path"], "audio")
            doc["tracks"][role] = make_track(key, **item)
        save(work, doc)
        work.rename(folder)
    return doc


def collect(folder, target):
    """Whitelist only used media and edit decisions. No exports, archives or hidden inputs."""
    doc = copy.deepcopy(load(folder))
    errors = problems(folder, doc)
    require(not errors, "；".join(errors.values()))
    doc["media"] = {k: v for k, v in doc["media"].items() if k in used(doc)}
    target = Path(target)
    require(target.suffix.lower() == ".zip" and not target.exists(), "请选择新的 ZIP 文件名")
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        temp = Path(tmp) / "portable.zip"
        with zipfile.ZipFile(temp, "w", allowZip64=True) as z:
            z.writestr("edit.json", json.dumps(doc, ensure_ascii=False, indent=2))
            for key, obj in doc["media"].items():
                path = asset_path(folder, key, obj)
                z.write(path, "media/" + path.name)
        temp.rename(target)
    return target
