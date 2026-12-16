"""Job processor: geometry (+ orientation) -> quality -> enhance -> lines -> recognize -> IR; DOCX export; quality jobs.

Every stage writes processing_stages with duration (ms) and the model SHA it used. Per-page failures end the page
as `failed` (job PARTIAL/FAILED); nothing is faked when a model is missing.
"""
from __future__ import annotations

import io
import json
import logging
import sys
import threading
import time

import numpy as np

from . import model_lock
from .config import ROOT
from .ir_builder import build_ir
from .store import Store, iso, new_id, now_utc

LOG = logging.getLogger('scan_service.pipeline')
sys.path.insert(0, str(ROOT / 'docs/requirements/contracts'))
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
PDF_MIME = 'application/pdf'
MD_MIME = 'text/markdown; charset=utf-8'
PNG_MIME = 'image/png'
EMPTY_CELL_MIN_CONFIDENCE = 0.5     # a read of an otherwise empty cell below this is dropped (stain, stamp edge)
JPG_MIME = 'image/jpeg'
WEIGHTS = (('geometry', 5), ('quality', 2), ('enhance', 43), ('lines', 8), ('recognize', 40), ('ir', 2))
DECODE_MESSAGE = 'Không đọc được ảnh trang {n}: tệp hỏng hoặc không phải JPEG/PNG. Hãy chụp lại rồi thử lại.'
PAGE_MESSAGE = 'Trang {n} xử lý lỗi. Ảnh gốc vẫn được giữ; hãy bấm "Thử lại".'


def low_confidence_lines(ir: dict) -> list:
    """Lines flagged in the IR, for the app's review list (FR-009). Returned to the owner only; never logged."""
    out = []
    for page in ir['pages']:
        flagged = {w.split(':', 1)[1] for w in (page.get('warnings') or []) if w.startswith('low_confidence:')}
        for element in (page.get('elements') or []):
            cells = (element.get('table') or {}).get('cells', [])
            for line in element.get('lines', []) + [l for cell in cells for l in cell.get('lines', [])]:
                if line['line_id'] in flagged:
                    out.append({'page_index': page['page_index'], 'line_id': line['line_id'], 'text': line['text_raw'],
                                'confidence': line['confidence']})
    return out


def recognized_lines(ir: dict) -> list:
    """All recognized lines in reading order with bbox, confidence and page dimensions. Never logged."""
    out = []
    for page in sorted(ir.get('pages', []), key=lambda p: p.get('page_index', 0)):
        pw, ph = page.get('width_px'), page.get('height_px')
        for element in page.get('elements') or []:
            block = {}                  # lines Word joins into one paragraph share it; table cells have none
            if element.get('kind') == 'table' and element.get('table'):
                cells = sorted(element['table'].get('cells') or [], key=lambda c: (c.get('row', 0), c.get('col', 0)))
                lines = [l for cell in cells for l in (cell.get('lines') or [])]
            else:
                lines = element.get('lines') or []
                block = {'paragraph': element['element_id']}
                if (element.get('style') or {}).get('keep_lines'):
                    block['keep_line'] = True
            for line in lines:
                text = line.get('text_corrected') or line.get('text_raw', '')
                source = {}
                if line.get('source_polygon'):
                    source = {'source_polygon': line['source_polygon'],
                              'source_width': page['source_width_px'], 'source_height': page['source_height_px']}
                out.append({
                    'page_index': page['page_index'],
                    'line_id': line['line_id'],
                    'text': text,
                    'confidence': line.get('confidence'),
                    'bbox': line.get('bbox'),
                    'page_width': pw,
                    'page_height': ph,
                    **block,
                    **source,
                })
    return out


def _clip_box(box, width, height):
    """Detector polygons may reach past the page edge; IR boxes stay inside the page."""
    x0, y0, x1, y1 = box
    x0, y0 = min(max(int(x0), 0), width - 1), min(max(int(y0), 0), height - 1)
    return [x0, y0, max(min(int(x1), width), x0 + 1), max(min(int(y1), height), y0 + 1)]


class PageDecodeError(ValueError):
    pass


def decode_image(data: bytes) -> np.ndarray:
    """Full decode (truncated/corrupt files raise) -> BGR uint8."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            rgb = np.asarray(image.convert('RGB'))
    except Exception as error:      # noqa: BLE001 - any decoder failure is a bad page
        raise PageDecodeError(type(error).__name__) from error
    return np.ascontiguousarray(rgb[..., ::-1])


def encode_png(img: np.ndarray) -> bytes:
    import cv2
    ok, data = cv2.imencode('.png', img)
    if not ok:
        raise RuntimeError('PNG encode failed')
    return data.tobytes()


class Processor:
    def __init__(self, store: Store, settings, locked: dict, profile: dict, profile_sha: str):
        self.store, self.settings, self.locked = store, settings, dict(locked)
        self.profile, self.profile_sha = profile, profile_sha
        self._recognizer, self._dewarp_model, self._detector, self._structure = None, None, None, None
        self._scan_views, self._scan_lock = {}, threading.Lock()
        self._previews = {}

    # ------------------------------------------------------------------ models
    def lock(self, profile_id) -> dict:
        if profile_id not in self.locked:
            self.locked.update(model_lock.verify_profiles((profile_id,), self.settings.manifest_path))
        return self.locked[profile_id]

    def dewarp_model(self):
        """UVDoc, hash-checked against configs/f03_external_models.json before torch.load(weights_only=True)."""
        if self._dewarp_model is None:
            from .adapters import dewarp
            info = self.lock(self.geometry_config().get('dewarp_profile', 'uvdocBest'))
            self._dewarp_model = dewarp.load_model(info['path'], self.settings.device)
        return self._dewarp_model

    def text_detector(self):
        """One persistent PP-OCRv5 detection worker (.venv-paddle); weights hash-checked before it starts."""
        if self._detector is None:
            from .adapters.text_detector import DEFAULT_SCRIPT, TextDetector, resolve_python
            config = self.lines_config()
            model_dir = config.get('model_dir')
            if config.get('detector_profile'):
                model_dir = self.lock(config['detector_profile'])['path'].parent
            self._detector = TextDetector(python=resolve_python(config['python']),
                                          script=config.get('script') or DEFAULT_SCRIPT, model_dir=model_dir,
                                          timeout=float(config.get('timeout_s', 300)))
        return self._detector

    def structure_detector(self):
        """One persistent layout + table-cell worker (.venv-paddle, T093); weights hash-checked before it starts.
        Geometry and labels only: VietOCR reads every line."""
        if self._structure is None:
            from .adapters.structure import StructureDetector
            from .adapters.text_detector import resolve_python
            config = self.layout_config()
            dirs = {}
            for key, profile_key in (('layout_dir', 'layout_profile'), ('cells_dir', 'cells_profile')):
                dirs[key] = config.get(key)
                if config.get(profile_key):
                    dirs[key] = self.lock(config[profile_key])['path'].parent
            self._structure = StructureDetector(python=resolve_python(config['python']), script=config.get('script'),
                                                extra_args=config.get('extra_args', ()),
                                                timeout=float(config.get('timeout_s', 300)), **dirs)
        return self._structure

    def close(self):
        """Stop helper processes (called when the server shuts down)."""
        for name in ('_detector', '_structure'):
            worker = getattr(self, name)
            setattr(self, name, None)
            if worker is not None:
                worker.close()

    def recognizer(self):
        if self._recognizer is None:
            from .adapters.recognizer import Recognizer
            info = self.lock(self.profile['recognizer']['profile'])
            rec_cfg = self.profile['recognizer']
            self._recognizer = Recognizer(self.settings.device, fast_default=bool(rec_cfg.get('fast_decode')),
                                          batch=int(rec_cfg.get('batch', 16)))
            if self._recognizer.checkpoint_sha256 != info['sha256']:
                raise model_lock.ModelLockError('VietOCR đang nạp không khớp manifest.')
        return self._recognizer

    # --------------------------------------------------------------- dispatch
    def __call__(self, job, ctx):
        if job['kind'] == 'process':
            return self.process(job, ctx)
        if job['kind'] == 'export':
            return self.export(job, ctx)
        if job['kind'] == 'quality':
            return self.quality_job(job, ctx)
        raise ValueError(f"job kind không hỗ trợ: {job['kind']}")

    def _stage(self, job_id, page_id, stage, started, result, output_ref=None, state='SUCCEEDED'):
        result = {**result, 'ms': round((time.perf_counter() - started) * 1000, 1)}
        self.store.add_stage(job_id, page_id, stage, state, result, output_ref, started_at=iso(now_utc()),
                             finished_at=iso(now_utc()))

    # ----------------------------------------------------------------- process
    def process(self, job, ctx):
        process_started = time.perf_counter()
        doc = self.store.get_document(job['document_id'])
        pages = self.store.list_pages(doc['id'])
        wanted = set(job['spec'].get('page_ids') or [])
        if wanted:
            pages = [p for p in pages if p['id'] in wanted]
        results, user_warnings, failed_ids = [], [], []
        for number, page in enumerate(pages):
            ctx.check_cancel()
            base = 100 * number / len(pages)

            def progress(done_weight, base=base):
                ctx.progress(base + done_weight * (100 / len(pages)) / 100)
            try:
                results.append(self.process_page(job['id'], page, ctx, progress,
                                                  use_enhanced=bool(job['spec'].get('use_enhanced'))))
            except PageDecodeError:
                results.append(self.failed_page(page, 'decode_failed'))
                user_warnings.append(DECODE_MESSAGE.format(n=page['page_index'] + 1))
                failed_ids.append(page['id'])
            except Exception as error:   # noqa: BLE001 - a page error must not hide other pages
                from .jobs import JobCancelled
                if isinstance(error, JobCancelled):
                    raise
                LOG.error('job %s page %s failed: %s', job['id'], page['id'], type(error).__name__)
                results.append(self.failed_page(page, f'page_failed:{type(error).__name__}'))
                user_warnings.append(PAGE_MESSAGE.format(n=page['page_index'] + 1))
                failed_ids.append(page['id'])
        spec = {**job['spec'], 'failed_page_ids': failed_ids}
        if len(failed_ids) == len(results):
            return {'status': 'FAILED', 'error_code': 'ALL_PAGES_FAILED', 'warnings': user_warnings, 'spec': spec}
        started = time.perf_counter()
        warnings = []
        if not self.profile['enhance'].get('calibrated', False) and self.profile['enhance']['mode'] != 'raw':
            warnings.append('enhance_uncalibrated')
        if not self.quality_config():
            warnings.append('quality_not_evaluated')
        warnings.append(self.layout_warning())
        refs = sorted({info['ref'] for info in self.locked.values()})
        revision_id = new_id()
        ir = build_ir(doc, job['id'], revision_id, results, refs, self.profile_sha, iso(now_utc()),
                      self.profile.get('low_confidence_threshold'), warnings)
        from validate_contracts import validate_semantics
        validate_semantics(ir)                       # schema + F01 semantics before persisting (schema.sql note)
        revision = self.store.create_revision(doc['id'], job['id'], ir, job['requested_by'], rev_id=revision_id)
        for page in pages:
            if page['id'] not in failed_ids:
                self._stage(job['id'], page['id'], 'ir', started, {'ir_sha': revision['ir_sha']})
        spec['elapsed_seconds'] = round(time.perf_counter() - process_started, 2)
        return {'status': 'PARTIAL' if failed_ids else 'SUCCEEDED', 'revision_id': revision['id'],
                'warnings': user_warnings, 'spec': spec}

    def failed_page(self, page, reason):
        art = self.store.get_artifact(page['original_artifact_id'])
        ref = {'artifact_id': art['id'], 'sha256': art['sha256'], 'mime': art['mime']}
        return {'page_id': page['id'], 'page_index': page['page_index'], 'status': 'failed',
                'width': art['width_px'] or 1, 'height': art['height_px'] or 1,
                'source_width': art['width_px'] or 1, 'source_height': art['height_px'] or 1,
                'original': ref, 'selected': ref, 'matrix': np.eye(3).tolist(), 'lines': [], 'warnings': [reason]}

    def _save(self, doc_id, kind, img):
        h, w = img.shape[:2]
        return self.store.put_artifact(doc_id, kind, encode_png(img), 'image/png', w, h)

    # ------------------------------------------------------------- US2 steps
    def quality_config(self):
        config = self.profile.get('quality') or {}
        return config if config.get('thresholds') else None

    def orientation_config(self):
        config = self.profile.get('orientation') or {}
        ready = config.get('enabled') and config.get('axis_margin') is not None and config.get('flip_margin') is not None
        return config if ready else None

    def geometry_config(self):
        return self.profile.get('geometry') or {'dewarp': 'none'}

    def lines_config(self):
        return self.profile.get('lines') or {'detector': 'projection'}

    def layout_config(self):
        return self.profile.get('layout') or {'tables': 'none'}

    def layout_warning(self):
        """IR-level note on how layout was found (no layout model yet, T059-T062)."""
        config = self.layout_config()
        if config.get('mode') == 'model':
            return 'layout_model'
        if config.get('headings') or config.get('columns') or config.get('figures'):
            return 'layout_heuristic'
        return 'layout_heuristic_tables' if config.get('tables') == 'ruled' else 'layout_heuristic_paragraphs_only'

    def find_page_layout(self, image, lines, polys, tables):
        """Headings, a two-column band and figures (US3-b, heuristic). Sets `height` and `axis` on every line
        (from its detector polygon when there is one; the axis orders lines on curled paper, T089).
        -> {figures: [{bbox, crop}], columns: band | None, layout: {...}, record}."""
        from .adapters import layout
        config = self.layout_config()
        started = time.perf_counter()
        for line, poly in zip(lines, polys):
            line['height'] = layout.text_height(poly, line['bbox'])
            line['axis'] = layout.text_axis(poly, line['bbox'])
        free = [l for l in lines if 'cell' not in l]
        figures = []
        if config.get('figures'):
            for box in layout.find_figures(image, [l['bbox'] for l in lines], [t['bbox'] for t in tables]):
                x0, y0, x1, y1 = (int(round(v)) for v in box)
                figures.append({'bbox': box, 'crop': image[y0:y1, x0:x1].copy()})
            inside = lambda l: any(f['bbox'][0] <= (l['bbox'][0] + l['bbox'][2]) / 2 <= f['bbox'][2]
                                   and f['bbox'][1] <= (l['bbox'][1] + l['bbox'][3]) / 2 <= f['bbox'][3]
                                   for f in figures)
            free = [l for l in free if not inside(l)]
        columns = layout.find_columns(free, image.shape[1]) if config.get('columns') else None
        flags = {'headings': True} if config.get('headings') else {}
        record = {'headings': bool(config.get('headings')), 'columns': columns is not None, 'figures': len(figures),
                  'ms': round((time.perf_counter() - started) * 1000, 1)}
        return {'figures': figures, 'columns': columns, 'layout': flags, 'record': record}

    def find_page_structure(self, image, read_image, lines, polys, alt_image=None):
        """Layout regions + ruled tables from the structure worker (T093). A line that runs across a cell border is
        cut there and the pieces are read again by VietOCR. On a worker failure the heuristics run instead, with
        the warning layout_model_failed. -> (tables, found as find_page_layout, record, lines).
        alt_image (T097/T098): a function giving another image (the scan-enhanced page). It is called only when a
        grid does not place every detected cell; cells are then found again on it and, table by table, the better
        fitting grid is kept; regions stay from `image`."""
        from .adapters import layout, structure
        from .adapters import tables as table_adapter
        from .adapters.text_detector import TextDetectorError
        config = self.layout_config()
        started = time.perf_counter()
        cells_on = config.get('tables', 'model') != 'none'
        second = 0
        try:
            regions, found_tables = self.structure_detector().structure(image, cells=cells_on)
            if cells_on and alt_image is not None and structure.imperfect(found_tables):
                _regions, again = self.structure_detector().structure(alt_image(), cells=True)
                found_tables, second = structure.pick_tables(found_tables, again)
        except TextDetectorError as error:
            LOG.warning('structure worker failed: %s', error)
            tables, record = self.find_page_tables(image, lines)
            found = self.find_page_layout(image, lines, polys, tables)
            record.update(found['record'])
            record.update(mode='heuristic_fallback', warnings=['layout_model_failed'])
            return tables, found, record, lines
        for line, poly in zip(lines, polys):
            line['height'] = layout.text_height(poly, line['bbox'])
            line['axis'] = layout.text_axis(poly, line['bbox'])
        kept, rejected = [], []
        for table in found_tables:
            ok, reason = structure.accept(table)
            (kept if ok else rejected).append(table if ok else reason)
        # lines across a cell border: cut at the ruling, each piece read again by VietOCR
        cut, out = 0, []
        hits = table_adapter.assign_lines(kept, [l['bbox'] for l in lines])
        for line, hit in zip(lines, hits):
            pieces = structure.split_across_cells(kept[hit[0]], line['bbox']) if hit and hit[2] else [line['bbox']]
            if len(pieces) < 2:
                out.append(line)
                continue
            polys_ = [[[a, b], [c, b], [c, d], [a, d]] for a, b, c, d in pieces]
            read = self.recognizer().read_polys(read_image, polys_, float(self.lines_config().get('pad', 0.15)),
                                                retry_pad=self.lines_config().get('retry_pad'))
            for box, (text, confidence) in zip(pieces, read):
                if any(ch.isalnum() for ch in text):
                    out.append({**line, 'bbox': [int(round(v)) for v in box], 'text': text, 'confidence': confidence})
            cut += 1
        lines = out
        # a cell no line landed in but with text-sized ink (a lone row number by a ruling): read its ink by VietOCR
        import cv2
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        hits = table_adapter.assign_lines(kept, [l['bbox'] for l in lines])
        cells_read = 0
        for t_index, table in enumerate(kept):
            empty = structure.unread_cells(table, gray, {hit[1] for hit in hits if hit and hit[0] == t_index},
                                           lines=[l['bbox'] for l in lines])
            if not empty:
                continue
            boxes = [box for _index, box in empty]
            read = self.recognizer().read_polys(read_image, [[[a, b], [c, b], [c, d], [a, d]] for a, b, c, d in boxes],
                                                float(self.lines_config().get('pad', 0.15)),
                                                retry_pad=self.lines_config().get('retry_pad'))
            for box, (text, confidence) in zip(boxes, read):
                if confidence is not None and confidence >= EMPTY_CELL_MIN_CONFIDENCE and any(ch.isalnum() for ch in text):
                    box = [int(round(v)) for v in box]
                    lines.append({'bbox': box, 'text': text, 'confidence': confidence,
                                  'height': float(box[3] - box[1]), 'axis': layout.text_axis(None, box)})
                    cells_read += 1
        for line, hit in zip(lines, table_adapter.assign_lines(kept, [l['bbox'] for l in lines])):
            line.pop('cell', None)
            if hit is not None:
                line['cell'] = [hit[0], hit[1], bool(hit[2])]
        figure_labels = tuple(config.get('figure_labels', structure.FIGURE_LABELS))
        figures = []
        for region in regions:
            if region['label'] not in figure_labels:
                continue
            x0, y0, x1, y1 = (int(round(v)) for v in region['bbox'])
            if any(t['bbox'][0] < x1 and x0 < t['bbox'][2] and t['bbox'][1] < y1 and y0 < t['bbox'][3] for t in kept):
                continue
            x0, y0 = max(0, x0), max(0, y0)
            figures.append({'bbox': [x0, y0, x1, y1], 'crop': image[y0:y1, x0:x1].copy()})
        public_regions = [{key: region[key] for key in ('label', 'bbox', 'polygon') if key in region}
                          for region in regions]
        record = {'mode': 'model', 'tables': len(kept), 'rejected': rejected,
                  'grids': [[t['rows'], t['cols']] for t in kept], 'regions': [r['label'] for r in regions],
                  'figures': len(figures), 'lines_cut': cut, 'cells_read': cells_read, 'tables_second_image': second, 'ms': round((time.perf_counter() - started) * 1000, 1)}
        found = {'figures': figures, 'columns': None, 'layout': {}, 'regions': public_regions, 'record': record}
        return [table_adapter.public(t) for t in kept], found, record, lines

    def find_page_tables(self, image, lines):
        """Ruled tables on `image` (same coordinates as the line boxes). Lines inside an accepted table get
        `cell` = [table index, cell index, straddle]. -> (tables for the page result, record)."""
        if self.layout_config().get('tables') != 'ruled':
            return [], {'tables': 0, 'mode': 'none'}
        from .adapters import tables as table_adapter
        started = time.perf_counter()
        boxes = [line['bbox'] for line in lines]
        found = [table_adapter.split_by_lines(t, boxes) for t in table_adapter.find_tables(image)]
        placed = table_adapter.assign_lines(found, boxes)
        kept, rejected = [], []
        for index, table in enumerate(found):
            ok, reason = table_adapter.accept(table, index, placed)
            (kept if ok else rejected).append(table if ok else reason)
        for line, hit in zip(lines, table_adapter.assign_lines(kept, boxes)):
            if hit is not None:
                line['cell'] = [hit[0], hit[1], bool(hit[2])]
        record = {'mode': 'ruled', 'tables': len(kept), 'rejected': rejected,
                  'grids': [[t['rows'], t['cols']] for t in kept], 'ms': round((time.perf_counter() - started) * 1000, 1)}
        return [table_adapter.public(t) for t in kept], record

    def prepare_geometry(self, source, prepare, *, source_sink=None):
        """Perspective (+ UVDoc when the profile says so) and rotation, before the canonical resize."""
        from .adapters.dewarp import prepare_page
        config = self.geometry_config()
        model = self.dewarp_model() if config.get('dewarp') == 'uvdoc' else None
        return prepare_page(source, prepare.get('corners'), prepare.get('rotation', 0), config, model,
                            outline=prepare.get('outline'), source_sink=source_sink)

    @staticmethod
    def geometry_warnings(info):
        """UVDoc's grid and the Coons outline warp (T091) are not homographies: the page->original matrix is approximate."""
        return ['geometry_dewarp_nonlinear'] if info.get('dewarp') in ('uvdoc', 'outline') else []

    def rectified(self, page, *, source_sink=None):
        """Decode the original and apply the stored corners/rotation (auto corners when none) at canonical size."""
        original = self.store.get_artifact(page['original_artifact_id'])
        prepare = dict(page['prepare_json'] or {})
        source = decode_image(self.store.read_artifact(original['id']))
        maps = []
        image, matrix, info = self.prepare_geometry(source, prepare, source_sink=maps.append if source_sink else None)
        scale = 1.0
        long_side = int(self.profile.get('canonical_long_side') or 0)
        if long_side and max(image.shape[:2]) > long_side:
            import cv2
            scale = long_side / max(image.shape[:2])
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            matrix = np.diag([scale, scale, 1.0]) @ matrix
        if maps:
            source_sink((maps[0], scale))
        return original, prepare, image, matrix, info

    def orient(self, image, matrix, prepare):
        """Auto-orientation unless the user chose a rotation. Returns (image, matrix, record or None)."""
        config = self.orientation_config()
        if config is None or prepare.get('rotation_source') == 'user':
            return image, matrix, None
        from .adapters import orientation
        from .adapters.geometry import _rotation_matrix
        record = orientation.detect(image, config, self.recognizer().read_boxes)
        if record['confident'] and record['rotation']:
            h, w = image.shape[:2]
            matrix = _rotation_matrix(record['rotation'], w, h) @ matrix
            image = orientation._rotate(image, record['rotation'])
        return np.ascontiguousarray(image), matrix, record

    def detect_lines(self, enhanced, rectified):
        """-> (selected image, matrix selected<-enhanced, [{'bbox', 'poly'|None}], record, page warnings).

        PP-OCRv5 detection on the enhanced page when configured; if the worker is missing or fails, the old
        projection detector runs instead and the page says so (`lines_fallback_projection`)."""
        from .adapters.lines import find_lines
        config, record, warnings = self.lines_config(), {}, []
        if config.get('detector') == 'ppocr_det':
            from .adapters.text_detector import TextDetectorError
            try:
                found = self.text_detector().detect(enhanced)
                items = [{'bbox': line['bbox'], 'poly': line['poly']} for line in found]
                return enhanced, np.eye(3), items, {'detector': 'ppocr_det', 'count': len(items)}, warnings
            except (TextDetectorError, model_lock.ModelLockError) as error:
                LOG.error('line detector unavailable: %s', error)
                record['fallback_reason'] = str(error)[:200]
                warnings.append('lines_fallback_projection')
        selected, matrix, boxes, degrees = find_lines(enhanced, color_ref=rectified)
        record.update(detector='projection', count=len(boxes), skew_deg=round(degrees, 3))
        return selected, matrix, [{'bbox': list(box), 'poly': None} for box in boxes], record, warnings

    def assess_quality(self, image):
        from .adapters.quality import assess
        return assess(image, self.quality_config())

    def quality_job(self, job, ctx):
        """Operation 6 (POST): assess the page as it will be processed; result in prepare_json.quality."""
        done, failed = [], []
        for page_id in job['spec'].get('page_ids') or []:
            ctx.check_cancel()
            page = self.store.get_page(page_id)
            started = time.perf_counter()
            try:
                _original, prepare, image, _matrix, _info = self.rectified(page)
            except PageDecodeError:
                failed.append(page_id)
                prepare = dict(page['prepare_json'] or {})
                prepare['quality'] = {'status': 'failed', 'features': {}, 'flags': [], 'severity': 'unknown'}
                self.store.set_prepare(page_id, prepare)
                self._stage(job['id'], page_id, 'quality', started, {'status': 'failed'}, state='FAILED')
                continue
            record = self.assess_quality(image)
            prepare['quality'] = record
            self.store.set_prepare(page_id, prepare)
            self._stage(job['id'], page_id, 'quality', started, {'flags': record['flags'], 'severity': record['severity']})
            done.append(page_id)
        if failed and not done:
            return {'status': 'FAILED', 'error_code': 'ALL_PAGES_FAILED',
                    'warnings': ['Không đọc được ảnh: tệp hỏng hoặc không phải JPEG/PNG. Hãy chụp lại.']}
        return {'status': 'PARTIAL' if failed else 'SUCCEEDED', 'warnings': []}

    def process_page(self, job_id, page, ctx, progress, use_enhanced=False):
        from .adapters import enhance as enhance_adapter
        doc_id = page['document_id']
        page_warnings = []
        # geometry (+ orientation, T047: before enhance)
        started = time.perf_counter()
        source_maps = []
        original, prepare, rectified, matrix, info = self.rectified(page, source_sink=source_maps.append)
        rectified, matrix, oriented = self.orient(rectified, matrix, prepare)
        page_warnings += self.geometry_warnings(info)
        prepare['geometry'] = {key: info[key] for key in ('dewarp', 'corners_source', 'margin', 'crop') if key in info}
        prepare['geometry']['size'] = list(rectified.shape[1::-1])
        if oriented is not None:
            info['orientation'] = oriented
            prepare['orientation'] = oriented
            if not oriented['confident'] and oriented['reason'] != 'blank':
                page_warnings.append('orientation_uncertain')
        rect_art = self._save(doc_id, 'rectified', rectified)
        self._stage(job_id, page['id'], 'geometry', started, {**info, 'size': list(rectified.shape[1::-1])}, rect_art['id'])
        progress(5)
        # quality (T046)
        started = time.perf_counter()
        if self.quality_config():
            record = self.assess_quality(rectified)
            prepare['quality'] = record
            page_warnings += [f'quality_{flag}' for flag in record['flags']]
            self._stage(job_id, page['id'], 'quality', started, {'flags': record['flags'], 'severity': record['severity']})
        else:
            self._stage(job_id, page['id'], 'quality', started, {'status': 'not_evaluated'}, state='SKIPPED')
        self.store.set_prepare(page['id'], prepare)
        ctx.check_cancel()
        progress(7)
        # enhance
        started = time.perf_counter()
        scan_run, scan_mode = self.scan_enhancer() if use_enhanced else (None, None)
        if scan_run is not None:     # the picture the user was shown (cached), read instead of the flattened page
            mode, profile_id = scan_mode, enhance_adapter.profile_for(scan_mode)
            enh_art = self.scan_view(doc_id, rect_art['id'])
            enhanced = decode_image(self.store.read_artifact(enh_art['id']))
            sha = self.lock(profile_id)['sha256']   # the run itself is only done once, in scan_view
            record = {'mode': mode, 'reason': 'chosen_by_user'}
        else:
            mode = self.profile['enhance']['mode']
            profile_id = enhance_adapter.profile_for(mode)
            sha = self.lock(profile_id)['sha256'] if profile_id else None
            tile = self.profile['enhance'].get('tile') or None
            enhanced, record = enhance_adapter.enhance(rectified, mode, self.settings.device, self.locked, tile=tile)
            record.update(calibrated=bool(self.profile['enhance'].get('calibrated', False)),
                          reason=self.profile['enhance'].get('reason', ''))
        prepare['enhance'] = record
        self.store.set_prepare(page['id'], prepare)
        if scan_run is None:
            enh_art = self._save(doc_id, 'enhanced', enhanced) if profile_id else rect_art
        self._stage(job_id, page['id'], 'enhance', started, {'mode': mode, 'model_sha': sha}, enh_art['id'])
        ctx.check_cancel()
        progress(50)
        # lines
        started = time.perf_counter()
        selected, deskew_matrix, items, lines_record, lines_warnings = self.detect_lines(enhanced, rectified)
        matrix = deskew_matrix @ matrix
        page_warnings += lines_warnings
        prepare['lines'] = lines_record
        self.store.set_prepare(page['id'], prepare)
        if scan_run is not None and selected is enhanced and selected.shape == rectified.shape:
            sel_art = rect_art       # stored unenhanced, so views and exports do not enhance it a second time
        else:   # shortcut: the projection fallback keeps the deskewed enhanced page; PNG export enhances it again
            sel_art = enh_art if selected is enhanced else self._save(doc_id, 'selected', selected)
        self._stage(job_id, page['id'], 'lines', started, lines_record, sel_art['id'])
        ctx.check_cancel()
        progress(58)
        # recognize
        started = time.perf_counter()
        recognizer = self.recognizer() if items else None
        if not items:
            read = []
        elif items[0]['poly'] is not None:
            read = recognizer.read_polys(selected, [it['poly'] for it in items], float(self.lines_config().get('pad', 0.15)),
                                          straighten=bool(self.lines_config().get('straighten', False)),
                                          retry_pad=self.lines_config().get('retry_pad'))
        else:
            read = recognizer.read_boxes(selected, [it['bbox'] for it in items])
        h, w = selected.shape[:2]
        kept = [(item, text, confidence) for item, (text, confidence) in zip(items, read)
                if any(ch.isalnum() for ch in text)]
        lines = [{'bbox': _clip_box(item['bbox'], w, h), 'text': text, 'confidence': confidence}
                 for item, text, confidence in kept]
        polys = [item['poly'] for item, _text, _confidence in kept]
        # ruled tables (US3-a): found on the page before enhancement, which can wash out faint grey rulings
        import cv2
        if rectified.shape[:2] != enhanced.shape[:2]:
            table_image = selected
        elif selected is enhanced:
            table_image = rectified
        else:
            table_image = cv2.warpPerspective(rectified, deskew_matrix, (w, h), borderValue=(255, 255, 255))
        if self.layout_config().get('mode') == 'model':
            tables, found, layout_record, lines = self.find_page_structure(
                table_image, selected, lines, polys, alt_image=self.second_table_image(selected, enhanced, table_image,
                                                        reading_enhanced=scan_run is not None))
            page_warnings += layout_record.pop('warnings', [])
        else:
            tables, layout_record = self.find_page_tables(table_image, lines)
            found = self.find_page_layout(table_image, lines, polys, tables)
        page_warnings += [f'layout_table_rejected:{reason}' for reason in layout_record.get('rejected', [])]
        # Project final boxes after table cells have split lines. Never persist the UVDoc sampling grid.
        if source_maps and rectified.shape[:2] == enhanced.shape[:2]:
            mapping, scale = source_maps[0]
            lines = [{**line, **mapping.fields(line['bbox'], matrix, scale)} for line in lines]
        figures = []
        for figure in found['figures']:
            art = self._save(doc_id, 'figure', figure['crop'])
            figures.append({'bbox': figure['bbox'], 'image': {'artifact_id': art['id'], 'sha256': art['sha256'],
                                                                'mime': art['mime']}})
        if layout_record is not found['record']:
            layout_record.update(found['record'])
        prepare['layout'] = layout_record
        self.store.set_prepare(page['id'], prepare)
        self._stage(job_id, page['id'], 'recognize', started,
                    {'count': len(lines), 'model_sha': recognizer.checkpoint_sha256 if recognizer else None,
                     'tables': layout_record['tables']})
        progress(98)

        def ref(art):
            return {'artifact_id': art['id'], 'sha256': art['sha256'], 'mime': art['mime']}
        return {'page_id': page['id'], 'page_index': page['page_index'], 'status': 'ready', 'width': w, 'height': h,
                'source_width': original['width_px'], 'source_height': original['height_px'],
                'original': ref(original), 'selected': ref(sel_art), 'matrix': (matrix / matrix[2, 2]).tolist(),
                'lines': lines, 'tables': tables, 'figures': figures, 'columns': found['columns'],
                'layout': found['layout'], 'regions': found.get('regions', []), 'warnings': page_warnings,
                'text_fix': bool((self.profile.get('text_fix') or {}).get('enabled'))}

    def scan_enhancer(self):
        """The scan feature's enhancement (profile scan.enhance, M4 by default) -> (image -> image, or None for raw;
        mode). The model is locked and loaded on the first call, not here."""
        from .adapters import enhance as enhance_adapter
        scan = self.profile.get('scan') or {}
        mode = scan.get('enhance', 'raw')
        profile_id = enhance_adapter.profile_for(mode)
        if profile_id is None:
            return None, mode
        tile = scan.get('tile') or None

        def run(image):
            self.lock(profile_id)
            return enhance_adapter.enhance(image, mode, self.settings.device, self.locked, tile=tile)[0]
        return run, mode

    def preview_page(self, doc_id, page) -> str:
        """APP-FLOW-02: the cut and turned page before OCR has run -> artifact id (cached per prepare settings)."""
        key = (page['id'], json.dumps(page['prepare_json'], sort_keys=True))
        with self._scan_lock:
            if key not in self._previews:
                _original, prepare, image, matrix, _info = self.rectified(page)
                self._previews[key] = self._save(doc_id, 'rectified', self.orient(image, matrix, prepare)[0])['id']
            return self._previews[key]

    def scan_view(self, doc_id, artifact_id) -> dict:
        """APP-PREP-01: one processed page after the scan enhancement, as the PNG/JPG export renders it.
        -> artifact row. shortcut: the cache is in memory, so a restart computes the image again."""
        from .export.image_pdf import page_image
        with self._scan_lock:                       # M4 on CPU takes tens of seconds: never run it twice at once
            key = (doc_id, self.store.get_artifact(artifact_id)['sha256'])   # same pixels before and after reading
            cached = self.store.get_artifact(self._scan_views.get(key))
            if cached is not None:
                return cached
            run, _mode = self.scan_enhancer()
            if run is None:
                return self.store.get_artifact(artifact_id)
            art = self._save(doc_id, 'scan_view', run(page_image(self.store.read_artifact(artifact_id))))
            self._scan_views[key] = art['id']
            return art

    def second_table_image(self, selected, enhanced, table_image, reading_enhanced=False):
        """T097/T098: a function giving the image for a second cell search, so the image is made only when needed.
        Reading on the enhanced page -> that page; reading on the raw page -> its scan enhancement."""
        if reading_enhanced or self.profile['enhance']['mode'] != 'raw':
            return (lambda: selected) if table_image is not selected else None
        run, _mode = self.scan_enhancer()
        return None if run is None else (lambda: run(selected))

    # ------------------------------------------------------------------ export
    def _elapsed_seconds(self, revision: dict) -> float | None:
        proc_job = self.store.get_job(revision['job_id'])
        if proc_job and isinstance(proc_job.get('spec'), dict):
            val = proc_job['spec'].get('elapsed_seconds')
            if val is not None:
                return float(val)
        return None

    def export(self, job, ctx):
        spec = job['spec']
        fmt = spec['format']
        if fmt == 'pdf':
            return self.export_image_pdf(job, spec)
        if fmt in ('png', 'jpg'):
            return self.export_image(job, spec)
        revision = self.store.get_revision(spec['revision_id'])
        started = time.perf_counter()
        from .export.docx_writer import table_blocks
        if fmt == 'md':
            from .export.markdown_writer import write_markdown
            data = write_markdown(revision['ir'])
            mime, writer = MD_MIME, 'markdown_writer.v1'
        else:
            from .export.docx_writer import write_docx
            data = write_docx(revision['ir'], self.profile.get('low_confidence_threshold'),
                              images=self.store.read_artifact)
            mime, writer = DOCX_MIME, 'docx_writer.reflow.v1'
        art = self.store.put_artifact(job['document_id'], 'export', data, mime, None, None)
        failed = [p['page_index'] + 1 for p in revision['ir']['pages'] if p['status'] == 'failed']
        warnings = [f'Trang lỗi không có nội dung: {", ".join(map(str, failed))}'] if failed else []
        low = low_confidence_lines(revision['ir'])
        lines = recognized_lines(revision['ir'])
        export = self.store.create_export(job['document_id'], revision['id'], job['id'], art['id'], fmt,
                                          spec['mode'], spec.get('pdf_kind'),
                                          {'warnings': warnings, 'writer': writer,
                                           'low_confidence_lines': low,
                                           'recognized_lines': lines,
                                           'tables': table_blocks(revision['ir']),
                                           'elapsed_seconds': self._elapsed_seconds(revision),
                                           'ir_sha': revision['ir_sha'],
                                           'ms': round((time.perf_counter() - started) * 1000, 1)})
        return {'status': 'SUCCEEDED', 'output_id': export['id'], 'revision_id': revision['id'], 'warnings': warnings}

    def export_image(self, job, spec):
        """Enhanced PNG/JPG export using NAFNet M4 scan enhancement."""
        from .export.image_export import write_image_export
        from .adapters import enhance as enhance_adapter
        fmt = spec['format']
        revision = self.store.get_revision(spec['revision_id'])
        started = time.perf_counter()
        run, mode = self.scan_enhancer()
        data, info = write_image_export(revision['ir'], self.store.read_artifact, fmt, run)
        mime = PNG_MIME if fmt == 'png' else JPG_MIME
        art = self.store.put_artifact(job['document_id'], 'export', data, mime, None, None)
        failed = [p['page_index'] + 1 for p in revision['ir']['pages'] if p['status'] == 'failed']
        warnings = [f'Trang lỗi in từ ảnh gốc: {", ".join(map(str, failed))}'] if failed else []
        profile_id = enhance_adapter.profile_for(mode)
        export = self.store.create_export(job['document_id'], revision['id'], job['id'], art['id'], fmt,
                                          spec['mode'], spec.get('pdf_kind'),
                                          {'warnings': warnings, 'writer': f'image_export.{fmt}.v1',
                                           'scan_enhance': mode,
                                           'model_sha': self.locked[profile_id]['sha256'] if profile_id else None,
                                           'low_confidence_lines': low_confidence_lines(revision['ir']),
                                           'recognized_lines': recognized_lines(revision['ir']),
                                           'elapsed_seconds': self._elapsed_seconds(revision),
                                           **info, 'ir_sha': revision['ir_sha'],
                                           'ms': round((time.perf_counter() - started) * 1000, 1)})
        return {'status': 'SUCCEEDED', 'output_id': export['id'], 'revision_id': revision['id'], 'warnings': warnings}

    def export_image_pdf(self, job, spec):
        """T098 scan feature: PDF of the flattened pages after the scan enhancement. pdf_kind=image is raster only;
        pdf_kind=searchable (US4) adds the invisible text layer."""
        from .export.image_pdf import write_image_pdf
        from .export.pdf_writer import write_searchable_pdf
        searchable = spec.get('pdf_kind') == 'searchable'
        revision = self.store.get_revision(spec['revision_id'])
        started = time.perf_counter()
        run, mode = self.scan_enhancer()
        data, info = (write_searchable_pdf if searchable else write_image_pdf)(revision['ir'], self.store.read_artifact, run)
        art = self.store.put_artifact(job['document_id'], 'export', data, PDF_MIME, None, None)
        failed = [p['page_index'] + 1 for p in revision['ir']['pages'] if p['status'] == 'failed']
        warnings = [f'Trang lỗi in từ ảnh gốc: {", ".join(map(str, failed))}'] if failed else []
        from .adapters import enhance as enhance_adapter
        profile_id = enhance_adapter.profile_for(mode)
        export = self.store.create_export(job['document_id'], revision['id'], job['id'], art['id'], spec['format'],
                                          spec['mode'], spec.get('pdf_kind'),
                                          {'warnings': warnings, 'writer': 'pdf_writer.v1' if searchable else 'image_pdf.v1', 'scan_enhance': mode,
                                           'model_sha': self.locked[profile_id]['sha256'] if profile_id else None,
                                           'low_confidence_lines': low_confidence_lines(revision['ir']),
                                           'recognized_lines': recognized_lines(revision['ir']),
                                           'elapsed_seconds': self._elapsed_seconds(revision),
                                           **info, 'ir_sha': revision['ir_sha'],
                                           'ms': round((time.perf_counter() - started) * 1000, 1)})
        return {'status': 'SUCCEEDED', 'output_id': export['id'], 'revision_id': revision['id'], 'warnings': warnings}
