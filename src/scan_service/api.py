"""FastAPI /api/v1 for F03 (contracts/api-v1-subset.md). Runs on the GPU server the Flutter app calls (FR-014).

Logs carry ids, timings and error codes only: never OCR text, images or tokens (FR-012).
No user data is sent to third parties.
"""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import asynccontextmanager
import hashlib
import io
import logging
import threading
import time
import uuid
from typing import Literal

from fastapi import Body, FastAPI, File, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import auth, model_lock
from .config import Settings, canonical_sha
from .jobs import JobQueue
from .retention import purge_expired
from .store import Store, StoreError

LOG = logging.getLogger('scan_service.api')
PROBLEM = 'application/problem+json'
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


class ApiProblem(Exception):
    def __init__(self, status, code, detail, errors=None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.errors = status, code, detail, errors or []


def problem(status, code, detail, request_id, errors=None):
    body = {'type': f'urn:digitization:error:{code.lower()}', 'title': code, 'status': status, 'code': code,
            'detail': detail, 'request_id': request_id, 'errors': errors or []}
    return JSONResponse(body, status_code=status, media_type=PROBLEM)


# ----------------------------------------------------------------- request models (mirror openapi.yaml)
class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class DeviceRegister(Strict):
    device_label: str | None = Field(default=None, min_length=1, max_length=64)


class DocumentCreate(Strict):
    title: str = Field(min_length=1, max_length=200)
    locale: str = Field(pattern='^vi-VN$')


class Prepare(Strict):
    rotation: int
    corners: list[list[float]] | None
    outline: list[list[list[float]]] | None = None      # T099: points along the 4 edges


class PageOrder(Strict):
    page_ids: list[str] = Field(min_length=1, max_length=40)


class JobCreate(Strict):
    profile_id: str = Field(min_length=1, max_length=128)
    page_ids: list[str] | None = None
    strict: bool | None = None
    use_enhanced: bool | None = None        # APP-FLOW-03: read the scan-enhanced page


class Retry(Strict):
    failed_pages_only: bool | None = None


class ExportCreate(Strict):
    revision_id: str
    format: str
    mode: str
    pdf_kind: str | None
    allow_partial: bool
    include_unreviewed: bool
    preview: bool | None = None


# ----------------------------------------------------------------------------------- serializers
def document_out(store: Store, doc: dict) -> dict:
    active = store._one("SELECT 1 FROM processing_jobs WHERE document_id=? AND kind='process' AND status IN "
                        "('QUEUED','RUNNING','CANCEL_REQUESTED')", (doc['id'],))
    if doc['lifecycle'] in ('DELETING', 'DELETED', 'ARCHIVED'):
        state = doc['lifecycle']
    else:
        state = 'PROCESSING' if active else ('REVIEW_READY' if doc['current_revision_id'] else 'DRAFT')
    return {'id': doc['id'], 'title': doc['title'], 'locale': doc['locale'], 'lifecycle': doc['lifecycle'],
            'state': state, 'current_revision_id': doc['current_revision_id'], 'created_at': doc['created_at'],
            'updated_at': doc['updated_at']}


def processing_out(prep: dict) -> dict:
    """What preprocessing did to a processed page (APP-PREP-01)."""
    geometry = prep.get('geometry') or {}
    turn = (prep.get('orientation') or {}).get('rotation') or prep.get('rotation') or 0
    return {'corners_source': geometry.get('corners_source'), 'dewarp': geometry.get('dewarp'), 'rotation': turn,
            'quality_flags': list((prep.get('quality') or {}).get('flags', []))}


def page_out(store: Store, page: dict) -> dict:
    art = store.get_artifact(page['original_artifact_id'])
    prep = page['prepare_json'] or {}
    out = {'id': page['id'], 'page_index': page['page_index'], 'width_px': art['width_px'], 'height_px': art['height_px'],
           'original_artifact_id': art['id'],
           'prepare': {k: prep[k] for k in ('rotation', 'corners', 'outline') if k in prep}}
    if prep.get('geometry'):
        out['processing'] = processing_out(prep)
    return out


def job_out(job: dict) -> dict:
    return {'id': job['id'], 'kind': job['kind'], 'status': job['status'], 'progress': job['progress'],
            'document_id': job['document_id'], 'warnings': job['warnings'], 'revision_id': job['revision_id'],
            'output_id': job['output_id'], 'error_code': job['error_code']}


def export_out(store: Store, export: dict) -> dict:
    art = store.get_artifact(export['artifact_id'])
    diagnostics = export['diagnostics'] or {}
    return {'id': export['id'], 'document_id': export['document_id'], 'revision_id': export['revision_id'],
            'format': export['format'], 'mode': export['mode'], 'pdf_kind': export['pdf_kind'], 'sha256': art['sha256'],
            'warnings': list(diagnostics.get('warnings', [])), 'diagnostics': diagnostics}


class RateLimiter:
    def __init__(self, limit=20, window=60.0):
        self.limit, self.window, self.hits, self.lock = limit, window, defaultdict(deque), threading.Lock()

    def allow(self, key) -> bool:
        now = time.monotonic()
        with self.lock:
            hits = self.hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


def sniff_image(data: bytes, settings: Settings):
    """Header-only check: JPEG/PNG and <= 25 MP. Full decode happens in the worker (corrupt -> FAILED page)."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            fmt, (width, height) = image.format, image.size
    except Image.DecompressionBombError as error:
        raise ApiProblem(413, 'FILE_TOO_LARGE', 'Ảnh vượt quá 25 MP.') from error
    except Exception as error:      # noqa: BLE001 - any unreadable header is an unsupported file
        raise ApiProblem(415, 'UNSUPPORTED_MEDIA', 'Chỉ nhận ảnh JPEG hoặc PNG.') from error
    mime = {'JPEG': 'image/jpeg', 'PNG': 'image/png'}.get(fmt)
    if mime is None:
        raise ApiProblem(415, 'UNSUPPORTED_MEDIA', 'Chỉ nhận ảnh JPEG hoặc PNG.')
    if width * height > settings.max_pixels:
        raise ApiProblem(413, 'FILE_TOO_LARGE', 'Ảnh vượt quá 25 MP.')
    return mime, width, height


def export_problem(fmt: str, mode: str, pdf_kind: str | None) -> str | None:
    """None when the export can be made: docx, md, png, jpg, or pdf (image T098, searchable US4). -> message."""
    if fmt in ('docx', 'md'):
        if pdf_kind is not None:
            return 'pdf_kind chỉ dùng cho format pdf.'
        if mode != 'editable':
            return 'Chỉ hỗ trợ mode editable (quyết định FR-015 A).'
        return None
    if fmt in ('png', 'jpg'):
        if pdf_kind is not None:
            return 'pdf_kind chỉ dùng cho format pdf.'
        if mode not in ('editable', 'high_fidelity'):
            return f'mode không hỗ trợ: {mode}'
        return None
    if fmt == 'pdf':
        if pdf_kind in ('image', 'searchable'):
            return None
        if pdf_kind is None:
            return 'PDF cần pdf_kind (image hoặc searchable).'
        return f'pdf_kind không hỗ trợ: {pdf_kind}'
    return f'format không hỗ trợ: {fmt}'


def create_app(settings: Settings | None = None, start_worker: bool = True, processor=None) -> FastAPI:
    settings = settings or Settings()
    locked = model_lock.verify_profiles(settings.locked_profile_ids(), settings.manifest_path)   # refuse on mismatch
    store = Store(settings)
    profile = settings.profile()
    profile_sha = store.ensure_profile(profile)
    for profile_id, info in locked.items():
        store.register_model_version(profile_id, info['sha256'], str(info['path'].name), {'ref': info['ref']})
    if processor is None:
        from .pipeline import Processor
        processor = Processor(store, settings, locked, profile, profile_sha)
    jobs = JobQueue(store, processor)
    limiter = RateLimiter()
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_app):
        if start_worker:
            jobs.start()

            def retention_loop():
                while not stop.wait(600):
                    try:
                        purge_expired(store)
                    except Exception as error:      # noqa: BLE001
                        LOG.error('retention failed: %s', type(error).__name__)
            purge_expired(store)
            threading.Thread(target=retention_loop, name='f03-retention', daemon=True).start()
        yield
        stop.set()
        jobs.stop()
        if hasattr(processor, 'close'):
            processor.close()                       # PP-OCRv5 detection worker

    app = FastAPI(title='F03 scan service', version='1.0.0', docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.store, app.state.jobs, app.state.settings, app.state.locked = store, jobs, settings, locked

    @app.middleware('http')
    async def request_log(request: Request, call_next):
        request.state.request_id = request.headers.get('x-request-id') or uuid.uuid4().hex[:16]
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get('route')
        LOG.info('rid=%s %s %s -> %s %.0fms', request.state.request_id, request.method,
                 getattr(route, 'path', '?'), response.status_code, (time.perf_counter() - start) * 1000)
        response.headers['X-Request-ID'] = request.state.request_id
        return response

    def rid(request):
        return getattr(request.state, 'request_id', 'unknown')

    @app.exception_handler(ApiProblem)
    async def _api_problem(request, error: ApiProblem):
        return problem(error.status, error.code, error.detail, rid(request), error.errors)

    @app.exception_handler(StoreError)
    async def _store_problem(request, error: StoreError):
        return problem(error.status, error.code, str(error), rid(request))

    @app.exception_handler(RequestValidationError)
    async def _validation(request, error: RequestValidationError):
        errors = [{'path': '/'.join(str(p) for p in item.get('loc', ())), 'message': str(item.get('msg', ''))}
                  for item in error.errors()]
        return problem(422, 'INVALID_INPUT', 'Dữ liệu gửi lên không hợp lệ.', rid(request), errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request, error: StarletteHTTPException):
        code = {404: 'NOT_FOUND', 405: 'INVALID_INPUT'}.get(error.status_code, 'INVALID_INPUT')
        return problem(error.status_code, code, 'Không tìm thấy.' if error.status_code == 404 else 'Yêu cầu không hợp lệ.',
                       rid(request))

    # ----------------------------------------------------------------- dependencies
    def user_of(authorization: str | None) -> str:
        try:
            return auth.authenticate(store, auth.bearer_token(authorization))
        except auth.AuthError as error:
            raise ApiProblem(401, 'AUTH_REQUIRED', 'Cần token thiết bị hợp lệ.') from error

    def owned_document(doc_id, user_id) -> dict:
        doc = store.get_document(doc_id)
        if doc is None or doc['owner_id'] != user_id or doc['lifecycle'] == 'DELETED':
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy tài liệu.')
        return doc

    def owned_job(job_id, user_id) -> dict:
        job = store.get_job(job_id)
        if job is None:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy job.')
        owned_document(job['document_id'], user_id)
        return job

    def idempotent(user_id, route, key, payload, create):
        request_hash = canonical_sha(payload)
        found = store.idem_get(user_id, route, key)
        if found is not None:
            if found['request_hash'] != request_hash:
                raise ApiProblem(409, 'STATE_CONFLICT', 'Idempotency-Key đã dùng cho yêu cầu khác.')
            return found['response']
        response = create()
        store.idem_put(user_id, route, key, request_hash, response)
        return response

    # ----------------------------------------------------------------------- routes
    prefix = '/api/v1'

    @app.post(prefix + '/auth/device', status_code=201)
    def post_auth_device(request: Request, body: DeviceRegister | None = Body(default=None)):
        client = request.client.host if request.client else 'unknown'
        if not limiter.allow(client):
            raise ApiProblem(429, 'QUOTA_EXCEEDED', 'Quá nhiều yêu cầu, hãy thử lại sau.')
        return auth.issue_device_token(store, body.device_label if body else None)

    @app.post(prefix + '/documents', status_code=201)
    def post_documents(body: DocumentCreate, authorization: str | None = Header(default=None)):
        user = user_of(authorization)
        return document_out(store, store.create_document(user, body.title, body.locale))

    @app.post(prefix + '/documents/{document_id}/sources', status_code=201)
    async def post_sources(document_id: str, files: list[UploadFile] = File(...),
                           authorization: str | None = Header(default=None),
                           idempotency_key: str | None = Header(default=None, min_length=8, max_length=128)):
        user = user_of(authorization)
        owned_document(document_id, user)
        if not 1 <= len(files) <= settings.max_pages:
            raise ApiProblem(422, 'INVALID_INPUT', 'Cần 1–40 tệp.')
        blobs = []
        for upload in files:
            data = await upload.read(settings.max_upload_bytes + 1)
            if len(data) > settings.max_upload_bytes:
                raise ApiProblem(413, 'FILE_TOO_LARGE', 'Tệp quá lớn.')
            blobs.append((upload.filename or 'page', data, *sniff_image(data, settings)))

        def create():
            source_ids, pages = [], []
            for name, data, mime, width, height in blobs:
                art = store.put_artifact(document_id, 'original', data, mime, width, height)
                page = store.add_page(document_id, art, name)
                source_ids.append(page['source_file_id'])
                pages.append(page_out(store, page))
            store.touch_document(document_id)
            return {'source_ids': source_ids, 'pages': pages, 'warnings': []}
        if idempotency_key:
            payload = [canonical_sha({'n': n, 'sha': hashlib.sha256(d).hexdigest()}) for n, d, *_ in blobs]
            return idempotent(user, f'sources:{document_id}', idempotency_key, payload, create)
        return create()

    def page_list(pages, limit=None, offset=0):
        window = pages[offset:] if limit is None else pages[offset:offset + limit]
        more = limit is not None and offset + limit < len(pages)
        return {'items': [page_out(store, p) for p in window], 'next_cursor': str(offset + limit) if more else None}

    @app.get(prefix + '/documents/{document_id}/pages')
    def get_pages(document_id: str, limit: int = Query(default=20, ge=1, le=100), cursor: str | None = None,
                  authorization: str | None = Header(default=None)):
        owned_document(document_id, user_of(authorization))
        if cursor is not None and not cursor.isdigit():
            raise ApiProblem(422, 'INVALID_INPUT', 'cursor không hợp lệ.')
        return page_list(store.list_pages(document_id), limit, int(cursor or 0))

    @app.patch(prefix + '/documents/{document_id}/pages/order')
    def patch_page_order(document_id: str, body: PageOrder, authorization: str | None = Header(default=None)):
        owned_document(document_id, user_of(authorization))
        return page_list(store.reorder_pages(document_id, body.page_ids))

    @app.patch(prefix + '/documents/{document_id}/pages/{page_id}/prepare')
    def patch_prepare(document_id: str, page_id: str, body: Prepare, authorization: str | None = Header(default=None)):
        from .adapters.geometry import GeometryError, validate_prepare
        user = user_of(authorization)
        owned_document(document_id, user)
        page = store.get_page(page_id)
        if page is None or page['document_id'] != document_id:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy trang.')
        art = store.get_artifact(page['original_artifact_id'])
        try:
            prepare = validate_prepare(body.rotation, body.corners, art['width_px'], art['height_px'],
                                       outline=body.outline)
        except GeometryError as error:
            raise ApiProblem(422, 'INVALID_INPUT', str(error)) from error
        merged = {**(page['prepare_json'] or {}), **prepare}
        # a new crop invalidates the stored quality check; a non-zero rotation is the user's choice (no auto-orient)
        merged.pop('quality', None)
        merged['rotation_source'] = 'user' if prepare['rotation'] else 'auto'
        return page_out(store, store.set_prepare(page_id, merged))

    def owned_page(document_id, page_id, user):
        owned_document(document_id, user)
        page = store.get_page(page_id)
        if page is None or page['document_id'] != document_id:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy trang.')
        return page

    @app.get(prefix + '/documents/{document_id}/pages/{page_id}/quality')
    def get_quality(document_id: str, page_id: str, authorization: str | None = Header(default=None)):
        from .adapters.quality import report
        page = owned_page(document_id, page_id, user_of(authorization))
        return report(page_id, (page['prepare_json'] or {}).get('quality'))

    @app.post(prefix + '/documents/{document_id}/pages/{page_id}/quality', status_code=202)
    def post_quality(document_id: str, page_id: str, authorization: str | None = Header(default=None)):
        user = user_of(authorization)
        owned_page(document_id, page_id, user)
        if not (profile.get('quality') or {}).get('thresholds'):
            raise ApiProblem(503, 'SERVICE_UNAVAILABLE', 'Chưa có ngưỡng chất lượng đã hiệu chỉnh.')
        job = store.create_job(document_id, user, 'quality', {'page_ids': [page_id]}, profile['id'])
        jobs.submit(job['id'])
        store.touch_document(document_id)
        return job_out(job)

    @app.get(prefix + '/documents/{document_id}/pages/{page_id}/images/{stage}')
    def get_page_image(document_id: str, page_id: str, stage: Literal['processed', 'enhanced'],
                       authorization: str | None = Header(default=None)):
        user = user_of(authorization)
        owned_page(document_id, page_id, user)
        revision_id = store.get_document(document_id)['current_revision_id']
        ir = store.get_revision(revision_id)['ir'] if revision_id else {}
        page = next((p for p in ir.get('pages', []) if p.get('page_id') == page_id), None)
        if page is None:                                        # not read yet: cut and turn it now
            artifact_id = processor.preview_page(document_id, store.get_page(page_id))
        elif page.get('status') == 'failed':
            raise ApiProblem(409, 'STATE_CONFLICT', 'Trang này xử lý lỗi nên không có ảnh đã xử lý.')
        else:
            artifact_id = page['selected']['artifact_id']
        art = (processor.scan_view(document_id, artifact_id) if stage == 'enhanced'
               else store.get_artifact(artifact_id))
        return Response(store.read_artifact(art['id']), media_type=art['mime'])

    @app.post(prefix + '/documents/{document_id}/jobs', status_code=202)
    def post_jobs(document_id: str, body: JobCreate, authorization: str | None = Header(default=None),
                  idempotency_key: str = Header(min_length=8, max_length=128)):
        user = user_of(authorization)
        owned_document(document_id, user)
        if body.profile_id != profile['id']:
            raise ApiProblem(422, 'INVALID_INPUT', f'Profile không tồn tại: {body.profile_id}')
        pages = store.list_pages(document_id)
        if not pages:
            raise ApiProblem(409, 'STATE_CONFLICT', 'Tài liệu chưa có trang nào.')
        known = {p['id'] for p in pages}
        if body.page_ids and not set(body.page_ids) <= known:
            raise ApiProblem(422, 'INVALID_INPUT', 'page_ids có trang không thuộc tài liệu.')

        def create():
            spec = {'page_ids': body.page_ids or [], 'strict': bool(body.strict)}
            if body.use_enhanced:
                spec['use_enhanced'] = True
            job = store.create_job(document_id, user, 'process', spec, profile['id'])
            jobs.submit(job['id'])
            return job_out(job)
        stored = idempotent(user, f'jobs:{document_id}', idempotency_key,
                            body.model_dump(exclude=None if body.use_enhanced else {'use_enhanced'}), create)
        return job_out(store.get_job(stored['id']))

    @app.get(prefix + '/jobs/{job_id}')
    def get_job(job_id: str, authorization: str | None = Header(default=None)):
        return job_out(owned_job(job_id, user_of(authorization)))

    @app.post(prefix + '/jobs/{job_id}/cancel', status_code=202)
    def post_cancel(job_id: str, authorization: str | None = Header(default=None)):
        owned_job(job_id, user_of(authorization))
        return job_out(jobs.cancel(job_id))

    @app.post(prefix + '/jobs/{job_id}/retry', status_code=202)
    def post_retry(job_id: str, body: Retry | None = Body(default=None), authorization: str | None = Header(default=None),
                   idempotency_key: str = Header(min_length=8, max_length=128)):
        user = user_of(authorization)
        owned_job(job_id, user)
        payload = body.model_dump() if body else {}

        def create():
            return job_out(jobs.retry(job_id, user, failed_pages_only=payload.get('failed_pages_only') is not False))
        stored = idempotent(user, f'retry:{job_id}', idempotency_key, payload, create)
        return job_out(store.get_job(stored['id']))

    @app.post(prefix + '/documents/{document_id}/exports', status_code=202)
    def post_exports(document_id: str, body: ExportCreate, authorization: str | None = Header(default=None),
                     idempotency_key: str = Header(min_length=8, max_length=128)):
        user = user_of(authorization)
        owned_document(document_id, user)
        revision = store.get_revision(body.revision_id)
        if revision is None or revision['document_id'] != document_id:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy revision.')
        problem = export_problem(body.format, body.mode, body.pdf_kind)
        if problem:
            raise ApiProblem(422, 'INVALID_INPUT', problem)
        failed = [p for p in revision['ir'].get('pages', []) if p.get('status') == 'failed']
        if failed and not body.allow_partial:
            raise ApiProblem(409, 'STATE_CONFLICT', 'Có trang lỗi; gửi allow_partial=true để xuất phần còn lại.')

        def create():
            spec = {'revision_id': body.revision_id, 'format': body.format, 'mode': body.mode, 'pdf_kind': body.pdf_kind,
                    'allow_partial': body.allow_partial}
            job = store.create_job(document_id, user, 'export', spec, profile['id'])
            jobs.submit(job['id'])
            return job_out(job)
        stored = idempotent(user, f'exports:{document_id}', idempotency_key, body.model_dump(), create)
        return job_out(store.get_job(stored['id']))

    @app.get(prefix + '/exports/{export_id}')
    def get_export(export_id: str, authorization: str | None = Header(default=None)):
        user = user_of(authorization)
        export = store.get_export(export_id)
        if export is None:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy bản xuất.')
        owned_document(export['document_id'], user)
        return export_out(store, export)

    @app.get(prefix + '/exports/{export_id}/download')
    def download_export(export_id: str, authorization: str | None = Header(default=None)):
        user = user_of(authorization)
        export = store.get_export(export_id)
        if export is None:
            raise ApiProblem(404, 'NOT_FOUND', 'Không tìm thấy bản xuất.')
        owned_document(export['document_id'], user)
        art = store.get_artifact(export['artifact_id'])
        return Response(store.read_artifact(art['id']), media_type=art['mime'],
                        headers={'Content-Disposition': f'attachment; filename="scan-{export_id[:8]}.{export["format"]}"'})

    return app


def main():  # pragma: no cover - manual server start
    import argparse
    import uvicorn
    parser = argparse.ArgumentParser(description='F03 scan service')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--device', default='cpu')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(create_app(Settings(device=args.device)), host=args.host, port=args.port)


if __name__ == '__main__':  # pragma: no cover
    main()
