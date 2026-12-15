"""SQLite + file store for F03, using schema.sql table/column names (data-model.md).

SQLite stand-ins: uuid/jsonb/timestamptz -> TEXT (UTC RFC3339). Files are written with
exclusive create and are never overwritten.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import uuid

from .config import Settings, canonical_sha

SHA_CHECK = "length({c})=64 AND {c} NOT GLOB '*[^0-9a-f]*'"
MIMES = {'image/jpeg': '.jpg', 'image/png': '.png', 'application/pdf': '.pdf',
         'text/markdown; charset=utf-8': '.md',
         'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx'}
STAGES = ('geometry', 'quality', 'enhance', 'layout', 'lines', 'recognize', 'ir')
JOB_STATUSES = ('QUEUED', 'RUNNING', 'CANCEL_REQUESTED', 'SUCCEEDED', 'PARTIAL', 'FAILED', 'CANCELLED')
TRANSITIONS = {'QUEUED': {'RUNNING', 'CANCELLED'},
               'RUNNING': {'SUCCEEDED', 'PARTIAL', 'FAILED', 'CANCEL_REQUESTED'},
               'CANCEL_REQUESTED': {'CANCELLED', 'SUCCEEDED', 'PARTIAL', 'FAILED'},
               'SUCCEEDED': set(), 'PARTIAL': set(), 'FAILED': set(), 'CANCELLED': set()}
ACTIVE = ('QUEUED', 'RUNNING', 'CANCEL_REQUESTED')

DDL = f"""
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE CHECK(email=lower(email)), password_hash TEXT,
  role TEXT NOT NULL CHECK(role IN ('owner','researcher','admin')),
  kind TEXT NOT NULL DEFAULT 'account' CHECK(kind IN ('account','device')),
  status TEXT NOT NULL DEFAULT 'ACTIVE', created_at TEXT NOT NULL,
  CHECK((kind='account' AND email IS NOT NULL AND password_hash IS NOT NULL)
     OR (kind='device' AND email IS NULL AND password_hash IS NULL AND role='owner')));
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT UNIQUE NOT NULL CHECK({SHA_CHECK.format(c='token_hash')}), expires_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS processing_profiles(id TEXT PRIMARY KEY, config TEXT NOT NULL,
  config_sha TEXT NOT NULL CHECK({SHA_CHECK.format(c='config_sha')}), created_by TEXT REFERENCES users(id),
  active INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
  title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200), locale TEXT NOT NULL DEFAULT 'vi-VN',
  lifecycle TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(lifecycle IN ('ACTIVE','ARCHIVED','DELETING','DELETED')),
  current_revision_id TEXT, row_version INTEGER NOT NULL DEFAULT 0 CHECK(row_version>=0),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, object_key TEXT UNIQUE NOT NULL, sha256 TEXT NOT NULL CHECK({SHA_CHECK.format(c='sha256')}),
  mime TEXT NOT NULL CHECK(mime IN ({','.join(repr(m) for m in MIMES)})),
  size_bytes INTEGER NOT NULL CHECK(size_bytes>0), width_px INTEGER CHECK(width_px>0), height_px INTEGER CHECK(height_px>0),
  created_at TEXT NOT NULL, expires_at TEXT,
  CHECK(width_px IS NULL OR height_px IS NULL OR width_px*height_px<=25000000), UNIQUE(document_id,id));
CREATE TABLE IF NOT EXISTS source_files(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  artifact_id TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, media_type TEXT NOT NULL,
  page_count INTEGER NOT NULL CHECK(page_count BETWEEN 1 AND 40), UNIQUE(document_id,id),
  FOREIGN KEY(document_id,artifact_id) REFERENCES artifacts(document_id,id));
CREATE TABLE IF NOT EXISTS document_pages(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  source_file_id TEXT NOT NULL, page_index INTEGER NOT NULL CHECK(page_index>=0 AND page_index<40),
  source_page_index INTEGER NOT NULL CHECK(source_page_index>=0), original_artifact_id TEXT NOT NULL,
  prepare_json TEXT NOT NULL DEFAULT '{{}}', UNIQUE(document_id,id), UNIQUE(document_id,page_index),
  FOREIGN KEY(document_id,source_file_id) REFERENCES source_files(document_id,id),
  FOREIGN KEY(document_id,original_artifact_id) REFERENCES artifacts(document_id,id));
CREATE TABLE IF NOT EXISTS processing_jobs(id TEXT PRIMARY KEY, document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
  requested_by TEXT REFERENCES users(id),
  kind TEXT NOT NULL CHECK(kind IN ('process','quality','export','preview','purge','evaluate')),
  status TEXT NOT NULL CHECK(status IN ({','.join(repr(s) for s in JOB_STATUSES)})),
  progress INTEGER NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100), profile_id TEXT REFERENCES processing_profiles(id),
  spec TEXT NOT NULL, parent_job_id TEXT REFERENCES processing_jobs(id) ON DELETE SET NULL, revision_id TEXT,
  lease_until TEXT, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
  warnings TEXT NOT NULL DEFAULT '[]', error_code TEXT, output_id TEXT, UNIQUE(document_id,id));
CREATE UNIQUE INDEX IF NOT EXISTS one_active_process_idx ON processing_jobs(document_id)
  WHERE kind='process' AND status IN ('QUEUED','RUNNING','CANCEL_REQUESTED');
CREATE TABLE IF NOT EXISTS processing_stages(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  page_id TEXT NOT NULL REFERENCES document_pages(id) ON DELETE CASCADE,
  stage TEXT NOT NULL CHECK(stage IN ({','.join(repr(s) for s in STAGES)})),
  stage_key TEXT NOT NULL CHECK({SHA_CHECK.format(c='stage_key')}), state TEXT NOT NULL,
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count>=0), output_ref TEXT REFERENCES artifacts(id) ON DELETE SET NULL,
  result_json TEXT NOT NULL DEFAULT '{{}}', started_at TEXT, finished_at TEXT, UNIQUE(job_id,page_id,stage,stage_key));
CREATE TABLE IF NOT EXISTS document_revisions(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  revision_no INTEGER NOT NULL CHECK(revision_no>0), parent_revision_id TEXT, job_id TEXT, ir TEXT NOT NULL,
  ir_sha TEXT NOT NULL CHECK({SHA_CHECK.format(c='ir_sha')}),
  review_state TEXT NOT NULL CHECK(review_state IN ('UNREVIEWED','REVIEWED','PARTIAL')),
  created_by TEXT REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(document_id,id), UNIQUE(document_id,revision_no));
CREATE UNIQUE INDEX IF NOT EXISTS revisions_job_idx ON document_revisions(job_id) WHERE job_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS export_files(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  revision_id TEXT NOT NULL, job_id TEXT UNIQUE NOT NULL, artifact_id TEXT NOT NULL,
  format TEXT NOT NULL CHECK(format IN ('docx','md','png','jpg','pdf')), mode TEXT NOT NULL CHECK(mode IN ('editable','high_fidelity')),
  pdf_kind TEXT CHECK(pdf_kind IN ('searchable','image')), diagnostics TEXT NOT NULL DEFAULT '{{}}', created_at TEXT NOT NULL,
  CHECK((format IN ('docx','md','png','jpg') AND pdf_kind IS NULL) OR (format='pdf' AND pdf_kind IS NOT NULL)),
  FOREIGN KEY(document_id,revision_id) REFERENCES document_revisions(document_id,id),
  FOREIGN KEY(document_id,job_id) REFERENCES processing_jobs(document_id,id),
  FOREIGN KEY(document_id,artifact_id) REFERENCES artifacts(document_id,id));
CREATE TABLE IF NOT EXISTS model_versions(id TEXT PRIMARY KEY, model_id TEXT NOT NULL, version TEXT NOT NULL, manifest TEXT NOT NULL,
  checkpoint_key TEXT NOT NULL, checkpoint_sha TEXT NOT NULL CHECK({SHA_CHECK.format(c='checkpoint_sha')}),
  status TEXT NOT NULL CHECK(status IN ('STAGED','VALIDATED','ACTIVE','RETIRED')), created_at TEXT NOT NULL,
  UNIQUE(model_id,version));
CREATE TABLE IF NOT EXISTS idempotency_keys(actor_id TEXT NOT NULL REFERENCES users(id), route TEXT NOT NULL, key TEXT NOT NULL,
  request_hash TEXT NOT NULL, response TEXT NOT NULL, expires_at TEXT NOT NULL, PRIMARY KEY(actor_id,route,key));
"""


class StoreError(ValueError):
    """Constraint violation detected before SQLite; mapped to HTTP 4xx by the API."""

    def __init__(self, message, code='INVALID_INPUT', status=422):
        super().__init__(message)
        self.code, self.status = code, status


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


JSON_COLUMNS = {'prepare_json', 'spec', 'warnings', 'result_json', 'ir', 'diagnostics', 'config', 'manifest', 'response'}


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.files_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(settings.db_path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(DDL)
        self._migrate_export_files()

    def _migrate_export_files(self) -> None:
        art_row = self.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='artifacts'").fetchone()
        if art_row and art_row[0] and 'text/markdown' not in art_row[0]:
            mimes_sql = ','.join(repr(m) for m in MIMES)
            self.db.executescript(f"""
                PRAGMA foreign_keys=OFF;
                PRAGMA legacy_alter_table=ON;
                BEGIN;
                ALTER TABLE artifacts RENAME TO artifacts_old;
                CREATE TABLE artifacts(id TEXT PRIMARY KEY, document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
                  kind TEXT NOT NULL, object_key TEXT UNIQUE NOT NULL, sha256 TEXT NOT NULL CHECK({SHA_CHECK.format(c='sha256')}),
                  mime TEXT NOT NULL CHECK(mime IN ({mimes_sql})),
                  size_bytes INTEGER NOT NULL CHECK(size_bytes>0), width_px INTEGER CHECK(width_px>0), height_px INTEGER CHECK(height_px>0),
                  created_at TEXT NOT NULL, expires_at TEXT,
                  CHECK(width_px IS NULL OR height_px IS NULL OR width_px*height_px<=25000000), UNIQUE(document_id,id));
                INSERT INTO artifacts SELECT * FROM artifacts_old;
                DROP TABLE artifacts_old;
                COMMIT;
                PRAGMA legacy_alter_table=OFF;
                PRAGMA foreign_keys=ON;
            """)
        row = self.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='export_files'").fetchone()
        if row and row[0] and "'md'" not in row[0]:
            self.db.executescript("""
                PRAGMA foreign_keys=OFF;
                PRAGMA legacy_alter_table=ON;
                BEGIN;
                ALTER TABLE export_files RENAME TO export_files_old;
                CREATE TABLE export_files(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                  revision_id TEXT NOT NULL, job_id TEXT UNIQUE NOT NULL, artifact_id TEXT NOT NULL,
                  format TEXT NOT NULL CHECK(format IN ('docx','md','png','jpg','pdf')), mode TEXT NOT NULL CHECK(mode IN ('editable','high_fidelity')),
                  pdf_kind TEXT CHECK(pdf_kind IN ('searchable','image')), diagnostics TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
                  CHECK((format IN ('docx','md','png','jpg') AND pdf_kind IS NULL) OR (format='pdf' AND pdf_kind IS NOT NULL)),
                  FOREIGN KEY(document_id,revision_id) REFERENCES document_revisions(document_id,id),
                  FOREIGN KEY(document_id,job_id) REFERENCES processing_jobs(document_id,id),
                  FOREIGN KEY(document_id,artifact_id) REFERENCES artifacts(document_id,id));
                INSERT INTO export_files SELECT * FROM export_files_old;
                DROP TABLE export_files_old;
                COMMIT;
                PRAGMA legacy_alter_table=OFF;
                PRAGMA foreign_keys=ON;
            """)

    # ------------------------------------------------------------------ helpers
    def _row(self, row):
        if row is None:
            return None
        out = dict(row)
        for key in JSON_COLUMNS & out.keys():
            out[key] = json.loads(out[key]) if out[key] is not None else None
        return out

    def _one(self, sql, args=()):
        with self.lock:
            return self._row(self.db.execute(sql, args).fetchone())

    def _all(self, sql, args=()):
        with self.lock:
            return [self._row(r) for r in self.db.execute(sql, args).fetchall()]

    def _exec(self, sql, args=()):
        with self.lock:
            try:
                return self.db.execute(sql, args)
            except sqlite3.IntegrityError as error:
                raise StoreError(f'Vi phạm ràng buộc dữ liệu: {error}', 'STATE_CONFLICT', 409) from error

    @staticmethod
    def _write_new(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(data)

    # -------------------------------------------------------------- users/auth
    def create_user(self, kind='device', role='owner', email=None, password_hash=None) -> str:
        user_id = new_id()
        self._exec('INSERT INTO users(id,email,password_hash,role,kind,created_at) VALUES(?,?,?,?,?,?)',
                   (user_id, email, password_hash, role, kind, iso(now_utc())))
        return user_id

    def create_session(self, user_id, token_hash, expires_at: datetime) -> str:
        session_id = new_id()
        self._exec('INSERT INTO sessions(id,user_id,token_hash,expires_at) VALUES(?,?,?,?)',
                   (session_id, user_id, token_hash, iso(expires_at)))
        return session_id

    def find_session(self, token_hash):
        return self._one('SELECT * FROM sessions WHERE token_hash=?', (token_hash,))

    def revoke_session(self, token_hash, when: datetime | None = None):
        self._exec('UPDATE sessions SET revoked_at=? WHERE token_hash=?', (iso(when or now_utc()), token_hash))

    # ---------------------------------------------------------------- profiles
    def ensure_profile(self, profile: dict) -> str:
        sha = canonical_sha(profile)
        with self.lock:
            if self._one('SELECT id FROM processing_profiles WHERE id=?', (profile['id'],)) is None:
                self._exec('INSERT INTO processing_profiles(id,config,config_sha,active,created_at) VALUES(?,?,?,1,?)',
                           (profile['id'], json.dumps(profile, ensure_ascii=False), sha, iso(now_utc())))
            else:
                self._exec('UPDATE processing_profiles SET config=?, config_sha=? WHERE id=?',
                           (json.dumps(profile, ensure_ascii=False), sha, profile['id']))
        return sha

    def register_model_version(self, profile_id, sha, checkpoint_key, manifest: dict):
        with self.lock:
            if self._one('SELECT id FROM model_versions WHERE model_id=? AND version=?', (profile_id, sha[:12])) is None:
                self._exec('INSERT INTO model_versions(id,model_id,version,manifest,checkpoint_key,checkpoint_sha,status,created_at)'
                           ' VALUES(?,?,?,?,?,?,?,?)', (new_id(), profile_id, sha[:12], json.dumps(manifest), checkpoint_key,
                                                         sha, 'ACTIVE', iso(now_utc())))

    # --------------------------------------------------------------- documents
    def create_document(self, owner_id, title, locale='vi-VN') -> dict:
        if not isinstance(title, str) or not 1 <= len(title) <= 200:
            raise StoreError('Tiêu đề phải dài 1–200 ký tự.')
        if locale != 'vi-VN':
            raise StoreError('Chỉ hỗ trợ locale vi-VN.')
        doc_id, stamp = new_id(), iso(now_utc())
        self._exec('INSERT INTO documents(id,owner_id,title,locale,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                   (doc_id, owner_id, title, locale, stamp, stamp))
        return self.get_document(doc_id)

    def get_document(self, doc_id):
        return self._one('SELECT * FROM documents WHERE id=?', (doc_id,))

    def touch_document(self, doc_id, **fields):
        fields['updated_at'] = iso(now_utc())
        sets = ', '.join(f'{k}=?' for k in fields)
        self._exec(f'UPDATE documents SET {sets}, row_version=row_version+1 WHERE id=?', (*fields.values(), doc_id))

    # --------------------------------------------------------------- artifacts
    def put_artifact(self, doc_id, kind, data: bytes, mime, width, height, expires_at: datetime | None = None) -> dict:
        if mime not in MIMES:
            raise StoreError('Chỉ nhận ảnh JPEG/PNG.', 'UNSUPPORTED_MEDIA', 415)
        if width is not None and height is not None and width * height > self.settings.max_pixels:
            raise StoreError('Ảnh vượt quá 25 MP.', 'FILE_TOO_LARGE', 413)
        if not data:
            raise StoreError('Tệp rỗng.')
        art_id = new_id()
        key = f'{doc_id}/{art_id}{MIMES[mime]}'
        sha = hashlib.sha256(data).hexdigest()
        with self.lock:
            self._write_new(self.settings.files_dir / key, data)
            self._exec('INSERT INTO artifacts(id,document_id,kind,object_key,sha256,mime,size_bytes,width_px,height_px,created_at,expires_at)'
                       ' VALUES(?,?,?,?,?,?,?,?,?,?,?)', (art_id, doc_id, kind, key, sha, mime, len(data), width, height,
                                                         iso(now_utc()), iso(expires_at) if expires_at else None))
        return self.get_artifact(art_id)

    def get_artifact(self, art_id):
        return self._one('SELECT * FROM artifacts WHERE id=?', (art_id,))

    def artifact_path(self, art_id, must_exist=True) -> Path:
        row = self.get_artifact(art_id)
        if row is None:
            if must_exist:
                raise StoreError('Không tìm thấy artifact.', 'NOT_FOUND', 404)
            matches = list(self.settings.files_dir.glob(f'*/{art_id}.*'))
            return matches[0] if matches else self.settings.files_dir / f'missing/{art_id}'
        return self.settings.files_dir / row['object_key']

    def read_artifact(self, art_id) -> bytes:
        row = self.get_artifact(art_id)
        if row is None:
            raise StoreError('Không tìm thấy artifact.', 'NOT_FOUND', 404)
        data = (self.settings.files_dir / row['object_key']).read_bytes()
        if hashlib.sha256(data).hexdigest() != row['sha256']:
            raise StoreError('Artifact bị thay đổi trên đĩa.', 'STATE_CONFLICT', 409)
        return data

    # ------------------------------------------------------------------- pages
    def add_page(self, doc_id, artifact: dict, display_name: str) -> dict:
        with self.lock:
            count = self.db.execute('SELECT count(*) FROM document_pages WHERE document_id=?', (doc_id,)).fetchone()[0]
            if count >= self.settings.max_pages:
                raise StoreError('Mỗi tài liệu tối đa 40 trang.', 'STATE_CONFLICT', 409)
            source_id, page_id = new_id(), new_id()
            self._exec('INSERT INTO source_files(id,document_id,artifact_id,display_name,media_type,page_count) VALUES(?,?,?,?,?,1)',
                       (source_id, doc_id, artifact['id'], display_name[:255] or 'page', artifact['mime']))
            self._exec('INSERT INTO document_pages(id,document_id,source_file_id,page_index,source_page_index,original_artifact_id)'
                       ' VALUES(?,?,?,?,0,?)', (page_id, doc_id, source_id, count, artifact['id']))
        return self.get_page(page_id)

    def get_page(self, page_id):
        return self._one('SELECT * FROM document_pages WHERE id=?', (page_id,))

    def list_pages(self, doc_id):
        return self._all('SELECT * FROM document_pages WHERE document_id=? ORDER BY page_index', (doc_id,))

    def reorder_pages(self, doc_id, page_ids: list) -> list:
        """Give the document's pages the order of `page_ids`, which must be a permutation of the current pages.
        All or nothing. Refused while a processing job runs (it reads the pages in order)."""
        with self.lock:
            current = [r['id'] for r in self._all('SELECT id FROM document_pages WHERE document_id=? ORDER BY page_index',
                                                  (doc_id,))]
            if len(page_ids) != len(current) or set(page_ids) != set(current):
                raise StoreError('page_ids phải là một hoán vị của đúng các trang hiện có.', 'INVALID_INPUT', 422)
            if self._one("SELECT 1 FROM processing_jobs WHERE document_id=? AND kind='process' AND status IN "
                         "('QUEUED','RUNNING','CANCEL_REQUESTED')", (doc_id,)):
                raise StoreError('Đang xử lý tài liệu; hãy đổi thứ tự sau khi xong hoặc hủy tác vụ.', 'STATE_CONFLICT', 409)
            # page_index is UNIQUE per document and CHECKed to 0..39, so a 40-page reversal has no free slot to pass
            # through: park the rows on negative indexes with the CHECK off, then settle them, then switch it back on.
            self.db.execute('BEGIN IMMEDIATE')
            try:
                self.db.execute('PRAGMA ignore_check_constraints=ON')
                for index, page_id in enumerate(page_ids):
                    self.db.execute('UPDATE document_pages SET page_index=? WHERE id=?', (-1 - index, page_id))
                self.db.execute('UPDATE document_pages SET page_index=-page_index-1 WHERE document_id=?', (doc_id,))
                self.db.execute('PRAGMA ignore_check_constraints=OFF')
                self.db.execute('COMMIT')
            except Exception:
                self.db.execute('PRAGMA ignore_check_constraints=OFF')
                self.db.execute('ROLLBACK')
                raise
            self.touch_document(doc_id)
        return self.list_pages(doc_id)

    def set_prepare(self, page_id, prepare: dict):
        self._exec('UPDATE document_pages SET prepare_json=? WHERE id=?', (json.dumps(prepare), page_id))
        return self.get_page(page_id)

    # -------------------------------------------------------------------- jobs
    def create_job(self, doc_id, user_id, kind, spec: dict, profile_id=None, parent_job_id=None) -> dict:
        job_id = new_id()
        try:
            with self.lock:
                self.db.execute('INSERT INTO processing_jobs(id,document_id,requested_by,kind,status,progress,profile_id,spec,'
                                'parent_job_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                (job_id, doc_id, user_id, kind, 'QUEUED', 0, profile_id, json.dumps(spec), parent_job_id,
                                 iso(now_utc())))
        except sqlite3.IntegrityError as error:
            raise StoreError('Tài liệu đang có job xử lý khác.', 'STATE_CONFLICT', 409) from error
        return self.get_job(job_id)

    def get_job(self, job_id):
        return self._one('SELECT * FROM processing_jobs WHERE id=?', (job_id,))

    def update_job(self, job_id, **fields) -> dict:
        with self.lock:
            job = self.get_job(job_id)
            if job is None:
                raise StoreError('Không tìm thấy job.', 'NOT_FOUND', 404)
            status = fields.get('status')
            if status and status != job['status']:
                if status not in TRANSITIONS[job['status']]:
                    raise StoreError(f"Không thể chuyển job {job['status']} → {status}.", 'STATE_CONFLICT', 409)
                if status == 'RUNNING':
                    fields.setdefault('started_at', iso(now_utc()))
                if status not in ACTIVE:
                    fields.setdefault('finished_at', iso(now_utc()))
            progress = fields.get('progress')
            if progress is not None and not 0 <= int(progress) <= 100:
                raise StoreError('progress phải trong 0–100.')
            if 'warnings' in fields:
                fields['warnings'] = json.dumps(list(fields['warnings']), ensure_ascii=False)
            if 'spec' in fields:
                fields['spec'] = json.dumps(fields['spec'])
            if fields:
                sets = ', '.join(f'{k}=?' for k in fields)
                self._exec(f'UPDATE processing_jobs SET {sets} WHERE id=?', (*fields.values(), job_id))
            return self.get_job(job_id)

    def queued_job_ids(self):
        return [r['id'] for r in self._all("SELECT id FROM processing_jobs WHERE status='QUEUED' ORDER BY created_at")]

    def add_stage(self, job_id, page_id, stage, state, result: dict, output_ref=None, attempt_count=1,
                  started_at=None, finished_at=None):
        if stage not in STAGES:
            raise StoreError(f'Tên bước không hợp lệ: {stage}')
        key = hashlib.sha256(f'{job_id}:{page_id}:{stage}'.encode()).hexdigest()
        self._exec('INSERT OR REPLACE INTO processing_stages(id,job_id,page_id,stage,stage_key,state,attempt_count,output_ref,'
                   'result_json,started_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (new_id(), job_id, page_id, stage, key, state, attempt_count, output_ref,
                    json.dumps(result, ensure_ascii=False), started_at, finished_at))

    def stages(self, job_id):
        return self._all('SELECT * FROM processing_stages WHERE job_id=? ORDER BY started_at, rowid', (job_id,))

    # --------------------------------------------------------------- revisions
    def create_revision(self, doc_id, job_id, ir: dict, user_id, review_state='UNREVIEWED', rev_id=None) -> dict:
        rev_id = rev_id or new_id()
        ir_sha = canonical_sha(ir)
        with self.lock:
            number = self.db.execute('SELECT coalesce(max(revision_no),0)+1 FROM document_revisions WHERE document_id=?',
                                     (doc_id,)).fetchone()[0]
            parent = self.get_document(doc_id)['current_revision_id']
            self._exec('INSERT INTO document_revisions(id,document_id,revision_no,parent_revision_id,job_id,ir,ir_sha,'
                       'review_state,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (rev_id, doc_id, number, parent, job_id, json.dumps(ir, ensure_ascii=False), ir_sha, review_state,
                        user_id, iso(now_utc())))
            self.touch_document(doc_id, current_revision_id=rev_id)
        return self.get_revision(rev_id)

    def get_revision(self, rev_id):
        return self._one('SELECT * FROM document_revisions WHERE id=?', (rev_id,))

    # ----------------------------------------------------------------- exports
    def create_export(self, doc_id, rev_id, job_id, artifact_id, fmt, mode, pdf_kind, diagnostics=None) -> dict:
        if fmt not in ('docx', 'md', 'png', 'jpg', 'pdf') or mode not in ('editable', 'high_fidelity'):
            raise StoreError('Định dạng/mode xuất không hợp lệ.')
        if (fmt != 'pdf') != (pdf_kind is None) or pdf_kind not in (None, 'searchable', 'image'):
            raise StoreError('pdf_kind chỉ dùng cho PDF và bắt buộc với PDF.')
        export_id = new_id()
        self._exec('INSERT INTO export_files(id,document_id,revision_id,job_id,artifact_id,format,mode,pdf_kind,diagnostics,created_at)'
                   ' VALUES(?,?,?,?,?,?,?,?,?,?)', (export_id, doc_id, rev_id, job_id, artifact_id, fmt, mode, pdf_kind,
                                                   json.dumps(diagnostics or {}, ensure_ascii=False), iso(now_utc())))
        return self.get_export(export_id)

    def get_export(self, export_id):
        return self._one('SELECT * FROM export_files WHERE id=?', (export_id,))

    # ------------------------------------------------------------- idempotency
    def idem_get(self, actor, route, key):
        return self._one('SELECT * FROM idempotency_keys WHERE actor_id=? AND route=? AND key=?', (actor, route, key))

    def idem_put(self, actor, route, key, request_hash, response: dict, ttl_hours=24):
        self._exec('INSERT INTO idempotency_keys(actor_id,route,key,request_hash,response,expires_at) VALUES(?,?,?,?,?,?)',
                   (actor, route, key, request_hash, json.dumps(response, ensure_ascii=False),
                    iso(now_utc() + timedelta(hours=ttl_hours))))

    # ------------------------------------------------------------------- purge
    def purge_document(self, doc_id) -> None:
        """Delete every stored byte and row of a document, then tombstone it (schema.sql purge order)."""
        with self.lock:
            keys = [r['object_key'] for r in self._all('SELECT object_key FROM artifacts WHERE document_id=?', (doc_id,))]
            self.db.execute('BEGIN')
            try:
                self.db.execute('UPDATE documents SET current_revision_id=NULL WHERE id=?', (doc_id,))
                self.db.execute('UPDATE processing_jobs SET revision_id=NULL, parent_job_id=NULL WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM export_files WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM document_revisions WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM processing_stages WHERE job_id IN (SELECT id FROM processing_jobs WHERE document_id=?)',
                                (doc_id,))
                self.db.execute('DELETE FROM processing_jobs WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM document_pages WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM source_files WHERE document_id=?', (doc_id,))
                self.db.execute('DELETE FROM artifacts WHERE document_id=?', (doc_id,))
                stamp = iso(now_utc())
                self.db.execute("UPDATE documents SET lifecycle='DELETED', deleted_at=?, updated_at=? WHERE id=?",
                                (stamp, stamp, doc_id))
                self.db.execute('COMMIT')
            except Exception:
                self.db.execute('ROLLBACK')
                raise
            for key in keys:
                (self.settings.files_dir / key).unlink(missing_ok=True)


UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
