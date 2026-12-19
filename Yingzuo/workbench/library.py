"""跨作品资产库：角色 / 场景 / 道具的设定图与声音参考，存一份、多处复用。

工作台原来把资产放在 `document.assets[]` 里，图存成 media 行 + 文件路径，**只属于那一个作品**。
这里补的是“库”：一份资产可以存进 `data/library/`，在另一部戏里一键取用。

设计取舍：
- 入库 = 复制文件进库（按 sha256 去重），库是自包含的，删作品不影响库。
- 取用 = 复制回作品的 uploads 并新建 media 行，**不做共享引用**——这样删库、改名、重做
  都不会把别的作品带崩，和现有 `views`/`candidates` 的模型完全兼容。
- 库条目只记图片与人设文本（prompt/negative），声音参考单独一个文件位；不存镜头、不存方案。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import media
from store import uid

IMAGE_SUFFIX = ('.png', '.jpg', '.jpeg', '.webp')
AUDIO_SUFFIX = ('.wav', '.mp3', '.m4a')


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


class Library:
    def __init__(self, folder):
        self.root = Path(folder) / 'library'
        self.root.mkdir(parents=True, exist_ok=True)
        self.index = self.root / 'index.json'

    # -- index ----------------------------------------------------------
    def _read(self):
        if not self.index.is_file():
            return {}
        try:
            raw = json.loads(self.index.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw.get('entries', {}) if isinstance(raw, dict) else {}

    def _write(self, entries):
        temporary = self.index.with_suffix('.tmp')
        temporary.write_text(json.dumps({'format': 'video-workbench.library/1', 'entries': entries},
                                        ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, self.index)

    # -- 查 -------------------------------------------------------------
    def entries(self):
        values = list(self._read().values())
        values.sort(key=lambda v: v['created'], reverse=True)
        for value in values:
            value['urls'] = {view: f"/api/library/{value['id']}/{view}" for view in value.get('views', {})}
            value['voice_url'] = f"/api/library/{value['id']}/voice" if value.get('voice') else None
        return values

    def file(self, entry_id, name):
        entry = self._read().get(entry_id)
        if not entry:
            raise ValueError('库中没有这条资产。')
        if name == 'voice':
            relative = (entry.get('voice') or {}).get('file')
        else:
            relative = ((entry.get('views') or {}).get(name) or {}).get('file')
        if not relative:
            raise ValueError('这条资产没有这个视图。')
        path = (self.root / relative).resolve()
        if not path.is_file() or not path.is_relative_to(self.root.resolve()):
            raise ValueError('库文件已丢失。')
        return path

    # -- 入库 -----------------------------------------------------------
    def save(self, store, project, asset_id, *, title=None):
        document = store.project(project)
        asset = next((a for a in document['assets'] if a['id'] == asset_id), None)
        if not asset:
            raise ValueError('请选择当前作品中的资产。')
        views = {k: v for k, v in (asset.get('views') or {}).items() if v}
        if not views and not asset.get('voice_media'):
            raise ValueError('这条资产还没有图或声音，先出一版再入库。')
        entry_id = uid()
        folder = self.root / entry_id
        folder.mkdir(parents=True, exist_ok=True)
        stored_views = {}
        for view, media_id in views.items():
            record = store.media(media_id)
            source = Path(record['path'])
            if not source.is_file():
                continue
            suffix = source.suffix.lower()
            if suffix not in IMAGE_SUFFIX:
                continue
            target = folder / f'{view}{suffix}'
            shutil.copy2(source, target)
            metadata = record.get('metadata') or {}
            stored_views[view] = {'file': f'{entry_id}/{target.name}', 'sha256': digest(target),
                                  'size': target.stat().st_size, 'width': metadata.get('width'),
                                  'height': metadata.get('height'), 'media_title': record.get('title')}
        voice = None
        if asset.get('voice_media'):
            record = store.media(asset['voice_media'])
            source = Path(record['path'])
            if source.is_file() and source.suffix.lower() in AUDIO_SUFFIX:
                target = folder / ('voice' + source.suffix.lower())
                shutil.copy2(source, target)
                voice = {'file': f'{entry_id}/{target.name}', 'sha256': digest(target),
                         'size': target.stat().st_size, 'duration': (record.get('metadata') or {}).get('duration')}
        if not stored_views and not voice:
            shutil.rmtree(folder, ignore_errors=True)
            raise ValueError('这条资产的文件都已丢失，无法入库。')
        entry = {'id': entry_id, 'title': str(title or asset['title']).strip()[:100], 'type': asset.get('type', '其他'),
                 'prompt': asset.get('prompt', ''), 'negative': asset.get('negative', ''),
                 'views': stored_views, 'voice': voice, 'created': stamp(),
                 'source': {'project': project, 'asset': asset_id, 'project_title': document.get('title', '')}}
        entries = self._read()
        entries[entry_id] = entry
        self._write(entries)
        return entry

    # -- 取用 -----------------------------------------------------------
    def import_asset(self, store, project, entry_id, *, title=None):
        entry = self._read().get(entry_id)
        if not entry:
            raise ValueError('库中没有这条资产。')
        document = store.project(project)
        name = str(title or entry['title']).strip()[:100] or '库资产'
        taken = {a['title'] for a in document['assets']}
        if name in taken:
            for index in range(2, 100):
                candidate_name = f'{name} {index}'
                if candidate_name not in taken:
                    name = candidate_name
                    break
        uploads = store.folder / 'uploads'
        uploads.mkdir(parents=True, exist_ok=True)
        views = {}
        for view, item in (entry.get('views') or {}).items():
            source = (self.root / item['file']).resolve()
            if not source.is_file():
                continue
            target = uploads / (uid() + source.suffix.lower())
            shutil.copy2(source, target)
            metadata = media.probe(target)
            record = store.media_add(project, target, f'{name} · {view}', 'image', metadata)
            views[view] = record['id']
        voice_media = None
        if entry.get('voice'):
            source = (self.root / entry['voice']['file']).resolve()
            if source.is_file():
                target = uploads / (uid() + source.suffix.lower())
                shutil.copy2(source, target)
                record = store.media_add(project, target, f'{name} · 声音', 'audio',
                                         {'duration': entry['voice'].get('duration'), 'library': entry_id})
                voice_media = record['id']
        if not views and not voice_media:
            raise ValueError('这条资产的文件都已丢失。')
        asset = {'id': uid(), 'title': name, 'type': entry.get('type', '其他'),
                 'prompt': entry.get('prompt', ''), 'negative': entry.get('negative', ''),
                 'views': views, 'candidates': [], 'origin': {'library': entry_id, 'created': stamp()}}
        if voice_media:
            asset['voice_media'] = voice_media

        def attach(doc):
            doc['assets'].append(asset)
        store.mutate(project, attach)
        return asset

    # -- 删除 -----------------------------------------------------------
    def delete(self, entry_id, trash):
        entries = self._read()
        entry = entries.get(entry_id)
        if not entry:
            raise ValueError('库中没有这条资产。')
        paths = [(self.root / item['file']) for item in (entry.get('views') or {}).values()]
        if entry.get('voice'):
            paths.append(self.root / entry['voice']['file'])
        existing = [str(p) for p in paths if Path(p).is_file()]
        if existing:
            trash.send(existing, reason='资产库删除', meta={'library': entry_id, 'title': entry['title']})
        folder = self.root / entry_id
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        entries.pop(entry_id, None)
        self._write(entries)
        return {'deleted': entry_id, 'files': len(existing)}