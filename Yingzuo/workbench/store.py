"""Transactional local workspace; media stays outside the database."""
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def uid():
    return uuid.uuid4().hex


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def new_shot(title='新镜头', **settings):
    return {'id': uid(), 'title': title, 'prompt': '', 'negative': '', 'recipe': 'h3-draft',
            'params': {}, 'seed': 42, 'randomize': True, 'references': [],
            'first_frame': None, 'last_frame': None, 'transition': 'cut', 'dependency': None,
            'takes': [], 'adopted': None, 'stale': False, 'trim_in': 0, 'trim_out': None,
            **settings}


def next_shot_title(doc):
    titles = [v['title'] for v in doc['shots']] + [v['shot']['title'] for v in doc.get('archived_shots', [])]
    numbers = [int(m.group(1)) for title in titles if (m := re.fullmatch(r'镜头\s+(\d+)', title))]
    return '镜头 ' + str(max(numbers, default=0) + 1).zfill(2)


SCHEMA_VERSION = 1


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / 'workspace.sqlite'
        self.lock = threading.RLock()
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, document TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS media(id TEXT PRIMARY KEY, project TEXT, kind TEXT, title TEXT,
                    path TEXT, metadata TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, project TEXT, shot TEXT, kind TEXT,
                    status TEXT, payload TEXT, result TEXT, error TEXT, prompt_id TEXT, request_key TEXT UNIQUE,
                    created TEXT, updated TEXT);
                CREATE INDEX IF NOT EXISTS media_project ON media(project);
                CREATE INDEX IF NOT EXISTS jobs_project ON jobs(project);
                CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value TEXT);
            ''')
            self.migrate(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # -- schema migration -------------------------------------------------
    @staticmethod
    def migrate(db):
        """SQLite 没有迁移框架，用 PRAGMA user_version 记版本，逐步补齐。"""
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version < 1:
            # 逐次调用的账本：一行一次提交，产物与耗时都记在这里，document 不动。
            db.executescript('''
                CREATE TABLE IF NOT EXISTS job_metrics(
                    id TEXT PRIMARY KEY, project TEXT, shot TEXT, kind TEXT,
                    recipe TEXT, version TEXT, adapter TEXT, model TEXT,
                    seed INTEGER, width INTEGER, height INTEGER, frames INTEGER,
                    duration REAL, wall_seconds REAL, engine_seconds REAL,
                    status TEXT, error TEXT, created TEXT, finished TEXT,
                    cost REAL, currency TEXT, note TEXT);
                CREATE INDEX IF NOT EXISTS job_metrics_project ON job_metrics(project, created);
            ''')
            db.execute('PRAGMA user_version=1')

    # -- ledger -----------------------------------------------------------
    METRIC_FIELDS = ('id', 'project', 'shot', 'kind', 'recipe', 'version', 'adapter', 'model',
                     'seed', 'width', 'height', 'frames', 'duration', 'wall_seconds', 'engine_seconds',
                     'status', 'error', 'created', 'finished', 'cost', 'currency', 'note')

    def metric_upsert(self, record):
        values = {k: record.get(k) for k in self.METRIC_FIELDS}
        values['id'] = values['id'] or uid()
        with self.connect() as db:
            db.execute('INSERT INTO job_metrics(' + ','.join(self.METRIC_FIELDS) + ') VALUES('
                       + ','.join('?' for _ in self.METRIC_FIELDS) + ') ON CONFLICT(id) DO UPDATE SET '
                       + ','.join(k + '=excluded.' + k for k in self.METRIC_FIELDS if k != 'id'),
                       tuple(values[k] for k in self.METRIC_FIELDS))
        return values

    def metrics(self, project=None, limit=300):
        with self.connect() as db:
            if project:
                rows = db.execute('SELECT * FROM job_metrics WHERE project=? ORDER BY created DESC LIMIT ?',
                                  (project, limit)).fetchall()
            else:
                rows = db.execute('SELECT * FROM job_metrics ORDER BY created DESC LIMIT ?', (limit,)).fetchall()
        return [dict(r) for r in rows]

    def metrics_summary(self, project=None):
        where, arguments = ('WHERE project=?', (project,)) if project else ('', ())
        with self.connect() as db:
            rows = db.execute(
                'SELECT kind, adapter, recipe, COUNT(*) n, SUM(wall_seconds) wall, SUM(engine_seconds) engine,'
                ' SUM(duration) duration, SUM(cost) cost FROM job_metrics ' + where
                + ' GROUP BY kind, adapter, recipe ORDER BY n DESC', arguments).fetchall()
        return [dict(r) for r in rows]

    def metrics_backfill(self):
        """把历史 jobs 补进账本；幂等，重复跑只会覆盖同一行。"""
        with self.connect() as db:
            jobs = [self.job_decode(r) for r in db.execute("SELECT * FROM jobs WHERE status IN ('done','failed','cancelled')")]
        written = 0
        for job in jobs:
            payload, result = job['payload'], job['result']
            timing = result.get('timing') or {}
            if job['kind'] == 'export':
                items = payload.get('items') or []
                record = {'id': job['id'], 'project': job['project'], 'shot': payload.get('seam') or '',
                          'kind': 'export', 'recipe': 'assemble', 'version': payload.get('mode'),
                          'adapter': 'ffmpeg', 'model': None, 'wall_seconds': timing.get('seconds'),
                          'duration': round(sum(float(i['out']) - float(i['in']) for i in items), 3) if items else None,
                          'status': job['status'], 'error': job['error'] or None,
                          'created': job['created'], 'finished': job['updated']}
            else:
                spec, settings = payload.get('recipe') or {}, payload.get('settings') or {}
                actual = payload.get('actual') or {}
                record = {'id': job['id'], 'project': job['project'], 'shot': job['shot'], 'kind': 'generation',
                          'recipe': spec.get('id'), 'version': spec.get('version'), 'adapter': spec.get('adapter'),
                          'model': spec.get('model') or spec.get('adapter'), 'seed': settings.get('seed'),
                          'width': actual.get('width'), 'height': actual.get('height'),
                          'frames': actual.get('generated_frames'), 'duration': actual.get('duration'),
                          'wall_seconds': timing.get('seconds'), 'engine_seconds': timing.get('seconds'),
                          'status': job['status'], 'error': job['error'] or None,
                          'created': job['created'], 'finished': job['updated']}
            self.metric_upsert(record)
            written += 1
        return written

    def projects(self):
        with self.connect() as db:
            return [json.loads(r['document']) for r in db.execute('SELECT document FROM projects ORDER BY updated DESC')]

    def context(self, value=None):
        with self.connect() as db:
            if value is not None:
                db.execute('INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                           ('editing_context', encoded(value)))
            row = db.execute('SELECT value FROM preferences WHERE key=?', ('editing_context',)).fetchone()
        return json.loads(row['value']) if row else {}

    def project(self, key):
        with self.connect() as db:
            row = db.execute('SELECT document FROM projects WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('作品不存在，请重新选择。')
        return json.loads(row['document'])

    def create(self, title, **settings):
        title = str(title).strip()[:100]
        if not title:
            raise ValueError('请给作品起一个名字。')
        doc = {'id': uid(), 'title': title, 'description': '', 'script': '', 'assets': [],
               'shots': [new_shot('镜头 01')], 'exports': [], 'revision': 1, 'updated': stamp(),
               **settings}
        with self.connect() as db:
            db.execute('INSERT INTO projects VALUES(?,?,?)', (doc['id'], encoded(doc), doc['updated']))
        return doc

    def mutate(self, key, action, *, media_records=()):
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT document FROM projects WHERE id=?', (key,)).fetchone()
            if not row:
                raise ValueError('作品不存在。')
            doc = json.loads(row['document'])
            for record in media_records:
                if record['project']!=key:
                    raise ValueError('素材归属与作品不一致。')
                db.execute('INSERT INTO media VALUES(?,?,?,?,?,?,?)',
                           tuple(encoded(record[k]) if k=='metadata' else record[k]
                                 for k in ('id','project','kind','title','path','metadata','created')))
            result = action(doc)
            doc['revision'] += 1
            doc['updated'] = stamp()
            db.execute('UPDATE projects SET document=?,updated=? WHERE id=?', (encoded(doc), doc['updated'], key))
        return doc, result

    def media_add(self, project, path, title, kind, metadata=None):
        self.project(project)
        record = {'id': uid(), 'project': project, 'path': str(Path(path).resolve()), 'title': title,
                  'kind': kind, 'metadata': metadata or {}, 'created': stamp()}
        with self.connect() as db:
            db.execute('INSERT INTO media VALUES(?,?,?,?,?,?,?)',
                       tuple(encoded(record[k]) if k == 'metadata' else record[k]
                             for k in ('id', 'project', 'kind', 'title', 'path', 'metadata', 'created')))
        return record

    def media(self, key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM media WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('素材不存在。')
        record = dict(row)
        record['metadata'] = json.loads(record['metadata'])
        return record

    def media_list(self, project):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM media WHERE project=? ORDER BY created DESC', (project,)).fetchall()
        return [{**dict(r), 'metadata': json.loads(r['metadata'])} for r in rows]

    def media_delete(self, keys):
        """只删素材行；文件由调用方先搬去回收站。"""
        keys = [k for k in keys if k]
        if not keys:
            return 0
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            result = db.execute('DELETE FROM media WHERE id IN (' + ','.join('?' for _ in keys) + ')', keys)
            return result.rowcount

    def media_edit(self, project, key, *, title=None, archived=None):
        """Keep IDs and files stable so old takes remain reproducible."""
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM media WHERE id=? AND project=?', (key, project)).fetchone()
            if not row:
                raise ValueError('请选择当前作品中的素材。')
            metadata = json.loads(row['metadata'])
            name = row['title']
            if title is not None:
                name = str(title).strip()[:100]
                if not name:
                    raise ValueError('图片名称不能为空。')
            if archived is not None:
                metadata['archived'] = bool(archived)
            db.execute('UPDATE media SET title=?,metadata=? WHERE id=?', (name, encoded(metadata), key))
        return self.media(key)

    def job_add(self, project, shot, kind, payload, request_key):
        jobs, created = self.jobs_add(project, shot, kind, [payload], request_key)
        return jobs[0], created

    def jobs_for_request(self, request_key):
        with self.connect() as db:
            return self._request_jobs(db, request_key)

    def _request_jobs(self, db, request_key):
        row = db.execute('SELECT * FROM jobs WHERE request_key=?', (request_key,)).fetchone()
        if not row:
            return []
        first = self.job_decode(row)
        batch = first['payload'].get('batch')
        if not batch:
            return [first]
        if batch['request_key'] != request_key:
            raise ValueError('请求编号已被其他操作使用。')
        keys = [request_key] + [request_key + ':' + str(i) for i in range(2, batch['count'] + 1)]
        rows = db.execute('SELECT * FROM jobs WHERE request_key IN (' + ','.join('?' for _ in keys) + ')', keys).fetchall()
        values = {r['request_key']: self.job_decode(r) for r in rows}
        return [values[key] for key in keys]

    def jobs_add(self, project, shot, kind, payloads, request_key):
        """Commit a whole draw before workers can see its first candidate."""
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = self._request_jobs(db, request_key)
            if existing:
                if any(j['project'] != project or j['shot'] != shot or j['kind'] != kind for j in existing):
                    raise ValueError('请求编号已被其他操作使用。')
                return existing, False
            if kind == 'generation' and shot:
                row = db.execute('SELECT document FROM projects WHERE id=?', (project,)).fetchone()
                if not row or not any(v['id'] == shot for v in json.loads(row['document'])['shots']):
                    raise ValueError('镜头已删除，请从回收站恢复后再生成。')
            keys = [request_key] + [request_key + ':' + str(i) for i in range(2, len(payloads) + 1)]
            if db.execute('SELECT 1 FROM jobs WHERE request_key IN (' + ','.join('?' for _ in keys) + ')', keys).fetchone():
                raise ValueError('请求编号已被其他操作使用。')
            values = []
            for payload, request in zip(payloads, keys):
                now, key = stamp(), uid()
                db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                           (key, project, shot, kind, 'queued', encoded(payload), '{}', '', '', request, now, now))
                values.append(self.job_decode(db.execute('SELECT * FROM jobs WHERE id=?', (key,)).fetchone()))
        return values, True

    def batch_jobs(self, project, shot, batch_id):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM jobs WHERE project=? AND shot=? AND kind='generation' ORDER BY rowid", (project, shot)).fetchall()
        values = [self.job_decode(r) for r in rows]
        values = [j for j in values if j['payload'].get('batch', {}).get('id') == batch_id]
        if not values:
            raise ValueError('这轮连抽不存在，请重新打开镜头。')
        return values

    @staticmethod
    def job_decode(row):
        return {**dict(row), 'payload': json.loads(row['payload']), 'result': json.loads(row['result'])}

    def job(self, key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('任务不存在。')
        return self.job_decode(row)

    def jobs(self, project=None, *, active=False, limit=100):
        conditions, arguments = [], []
        if project:
            conditions.append('project=?')
            arguments.append(project)
        if active:
            conditions.append("status NOT IN ('done','failed','cancelled')")
        with self.connect() as db:
            sql = 'SELECT * FROM jobs' + (' WHERE ' + ' AND '.join(conditions) if conditions else '') + ' ORDER BY created DESC,rowid DESC'
            if not active:
                sql += ' LIMIT ?'
                arguments.append(limit)
            rows = db.execute(sql, arguments).fetchall()
        return [self.job_decode(r) for r in rows]

    def job_update(self, key, *, expected_status=None, **values):
        allowed = {'status', 'payload', 'result', 'error', 'prompt_id'}
        if not values.keys() <= allowed:
            raise ValueError('不支持的任务字段。')
        values['updated'] = stamp()
        with self.connect() as db:
            arguments = tuple(encoded(v) if k in ('payload', 'result') else v for k, v in values.items()) + (key,)
            condition = ' WHERE id=?'
            if expected_status is not None:
                states = tuple(expected_status) if isinstance(expected_status, (tuple, list)) else (expected_status,)
                condition += ' AND status IN (' + ','.join('?' for _ in states) + ')'
                arguments += states
            result = db.execute('UPDATE jobs SET ' + ','.join(k + '=?' for k in values) + condition, arguments)
            return bool(result.rowcount)


def shot(doc, key, *, include_archived=False):
    found = next((s for s in doc['shots'] if s['id'] == key), None)
    if not found and include_archived:
        found = next((v['shot'] for v in doc.get('archived_shots', []) if v['shot']['id'] == key), None)
    if not found:
        raise ValueError('镜头不存在。')
    return found


def take(shot_value, key=None):
    key = key or shot_value['adopted']
    found = next((t for t in shot_value['takes'] if t['id'] == key), None)
    if not found:
        raise ValueError('请先采用一个候选。')
    return found
