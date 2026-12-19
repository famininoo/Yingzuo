"""安全清理：文件先进回收站，再决定彻底删。

工作台原本没有删除入口，`media` 表和磁盘只会单向增长（实测 368 行素材、几十 GB 测试片）。
这里补的是“可逆删除”：任何文件先搬进 `data/trash/<日期>/`，登记到 `trash/index.json`，
随时可以按记录恢复；彻底删必须显式调用 purge。

设计约束：
- 只动磁盘文件，不动 `document`——镜头里引用的 id 不会因为进回收站而断链，
  因为调用方（server 的 delete 路由）会先把引用摘掉，这里只负责文件本身的往返。
- 恢复时若原路径已被占用，拒绝覆盖，报错让人决定。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def uid():
    return hashlib.sha256((stamp() + os.urandom(8).hex()).encode()).hexdigest()[:16]


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def referenced_media(doc):
    """document 里所有还会被用到的 media id（含首帧/末帧/预览这类派生件）。"""
    found = set()
    for shot_value in doc.get('shots', []):
        for take_value in shot_value.get('takes', []):
            if take_value.get('media'):
                found.add(take_value['media'])
    for asset in doc.get('assets', []):
        found.update(v for v in (asset.get('views') or {}).values() if v)
        if asset.get('voice_media'):
            found.add(asset['voice_media'])
        for candidate in asset.get('candidates', []):
            if candidate.get('media'):
                found.add(candidate['media'])
    for export in doc.get('exports', []):
        if export.get('media'):
            found.add(export['media'])
    return found


class Trash:
    def __init__(self, folder):
        self.root = Path(folder) / 'trash'
        self.root.mkdir(parents=True, exist_ok=True)
        self.index = self.root / 'index.json'
        self.lock_stub = None

    # -- index ---------------------------------------------------------
    def _read(self):
        if not self.index.is_file():
            return {}
        try:
            return json.loads(self.index.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return {}

    def _write(self, value):
        temporary = self.index.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, self.index)

    # -- move in / out -------------------------------------------------
    def send(self, paths, *, reason='', meta=None):
        """把文件搬进回收站并登记；返回一条可恢复的记录。"""
        entry_id = uid()
        day = datetime.now().strftime('%Y%m%d')
        bucket = self.root / day
        bucket.mkdir(parents=True, exist_ok=True)
        files = []
        for raw in paths:
            source = Path(raw)
            if not source.is_file():
                continue
            stored = bucket / f'{entry_id}-{len(files):02d}-{source.name}'
            size = source.stat().st_size
            shutil.move(str(source), str(stored))
            files.append({'original': str(source), 'stored': str(stored), 'size': size,
                          'sha256': digest(stored), 'name': source.name})
        if not files:
            raise ValueError('没有可清理的文件。')
        entry = {'id': entry_id, 'created': stamp(), 'reason': reason, 'meta': meta or {},
                 'files': files, 'restored': None, 'purged': None}
        index = self._read()
        index[entry_id] = entry
        self._write(index)
        return entry

    def entries(self):
        index = self._read()
        values = [v for v in index.values() if not v.get('purged')]
        values.sort(key=lambda v: v['created'], reverse=True)
        for value in values:
            value['size'] = sum(f['size'] for f in value['files'])
            value['missing'] = [f['original'] for f in value['files'] if not Path(f['stored']).is_file()]
        return values

    def restore(self, entry_id):
        index = self._read()
        entry = index.get(entry_id)
        if not entry or entry.get('purged'):
            raise ValueError('这条清理记录已不存在。')
        if entry.get('restored'):
            raise ValueError('这条记录已经恢复过。')
        blocked = [f['original'] for f in entry['files'] if Path(f['original']).exists()]
        if blocked:
            raise ValueError('原位置已被占用，无法恢复：' + '、'.join(Path(p).name for p in blocked[:3]))
        for item in entry['files']:
            stored, original = Path(item['stored']), Path(item['original'])
            if not stored.is_file():
                raise ValueError('文件已不在回收站：' + item['name'])
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stored), str(original))
        entry['restored'] = stamp()
        index[entry_id] = entry
        self._write(index)
        return entry

    def purge(self, entry_id=None, *, older_than_days=None):
        """彻底删除：指定一条，或按保留期批量清理。"""
        index = self._read()
        targets = []
        if entry_id:
            if entry_id not in index:
                raise ValueError('这条清理记录已不存在。')
            targets = [entry_id]
        elif older_than_days is not None:
            edge = datetime.now(timezone.utc) - timedelta(days=older_than_days)
            for key, value in index.items():
                if value.get('purged') or value.get('restored'):
                    continue
                created = datetime.fromisoformat(value['created'])
                if created < edge:
                    targets.append(key)
        removed = 0
        for key in targets:
            entry = index[key]
            for item in entry['files']:
                path = Path(item['stored'])
                if path.is_file():
                    path.unlink()
                    removed += 1
            entry['purged'] = stamp()
            index[key] = entry
        self._write(index)
        return {'entries': len(targets), 'files': removed}

    # -- 找垃圾 ---------------------------------------------------------
    def orphans(self, store, project=None):
        """没被任何镜头/资产/成片引用的素材：删掉不影响作品。"""
        media = store.media_list(project) if project else [r for p in store.projects() for r in store.media_list(p['id'])]
        docs = {p['id']: p for p in store.projects()}
        values = []
        for record in media:
            doc = docs.get(record['project'])
            if not doc:
                continue
            if record['id'] in referenced_media(doc):
                continue
            path = Path(record['path'])
            values.append({'media': record['id'], 'project': record['project'], 'title': record['title'],
                           'kind': record['kind'], 'path': record['path'],
                           'size': path.stat().st_size if path.is_file() else 0,
                           'created': record['created']})
        values.sort(key=lambda v: v['size'], reverse=True)
        return values