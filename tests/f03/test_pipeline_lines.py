"""T079/T080: the Processor uses UVDoc geometry and the PP-OCRv5 line detector, with a visible fallback.

The detector runs through tests/f03/fake_text_det_worker.py (test-only process); the recognizer test replaces
only `predict` in a test subclass. No model is loaded except UVDoc, and that test skips without its weights.
"""
import sys
import unittest

import numpy as np

from . import ROOT
from .support import temp_settings
from scan_service.adapters.geometry import rectify
from scan_service.adapters.recognizer import Recognizer
from scan_service.pipeline import Processor
from scan_service.store import Store

FAKE = ROOT / 'tests/f03/fake_text_det_worker.py'
UVDOC = ROOT / 'models/dewarp/uvdoc_best_model.pkl'


def processor(**profile):
    settings, _ = temp_settings(profile_overrides=profile)
    store = Store(settings)
    full = settings.profile()
    return Processor(store, settings, {}, full, store.ensure_profile(full))


def fake_lines(**extra):
    return {'detector': 'ppocr_det', 'python': sys.executable, 'script': str(FAKE), 'pad': 0.15, 'timeout_s': 20,
            **extra}


class LineStageTests(unittest.TestCase):
    def test_detector_lines_carry_polygons_in_reading_order(self):
        proc = processor(lines=fake_lines())
        img = np.full((200, 300, 3), 255, np.uint8)
        try:
            selected, matrix, items, record, warnings = proc.detect_lines(img, img)
        finally:
            proc.close()
        self.assertIs(selected, img)
        np.testing.assert_allclose(matrix, np.eye(3))
        self.assertEqual(record['detector'], 'ppocr_det')
        self.assertEqual(record['count'], 3)
        self.assertEqual(warnings, [])
        self.assertEqual([it['bbox'][1] for it in items[:2]], [10, 60])
        self.assertTrue(all(len(it['poly']) == 4 for it in items))

    def test_detector_failure_falls_back_to_projection_with_a_warning(self):
        proc = processor(lines=fake_lines(python=str(ROOT / 'no/such/python.exe')))
        img = np.full((200, 300, 3), 255, np.uint8)
        _selected, _matrix, items, record, warnings = proc.detect_lines(img, img)
        proc.close()
        self.assertEqual(record['detector'], 'projection')
        self.assertIn('fallback_reason', record)
        self.assertEqual(warnings, ['lines_fallback_projection'])
        self.assertTrue(all(it.get('poly') is None for it in items))

    def test_projection_when_configured_has_no_warning(self):
        proc = processor()                     # temp_settings default: projection, no detector process
        img = np.full((200, 300, 3), 255, np.uint8)
        _s, _m, _items, record, warnings = proc.detect_lines(img, img)
        self.assertEqual(record['detector'], 'projection')
        self.assertNotIn('fallback_reason', record)
        self.assertEqual(warnings, [])


class EchoRecognizer(Recognizer):
    """Test double: answers with each crop's size instead of running VietOCR."""
    def __init__(self):                        # noqa: D401 - no model
        self.calls = []

    def predict(self, images, fast=None):
        self.calls.append([im.size for im in images])
        return [(f'{im.size[0]}x{im.size[1]}', 0.5) for im in images]


class ReadPolysTests(unittest.TestCase):
    def test_each_polygon_is_cropped_padded_and_long_lines_are_split(self):
        img = np.full((300, 2000, 3), 255, np.uint8)
        img[100:130, 50:1950] = 0
        polys = [[[50, 20], [250, 20], [250, 50], [50, 50]],          # short: 200 x 30
                 [[50, 100], [1950, 100], [1950, 130], [50, 130]],    # long: split into chunks
                 [[5, 5], [7, 5], [7, 7], [5, 7]]]                    # too small: empty text
        rec = EchoRecognizer()
        out = rec.read_polys(img, polys, pad=0.2)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0], ('212x42', 0.5))
        self.assertGreater(len(out[1][0].split()), 1, 'a 63:1 line must be read in several chunks')
        self.assertEqual(out[2], ('', None))


class GeometryStageTests(unittest.TestCase):
    def test_dewarp_none_is_the_old_rectify(self):
        proc = processor(geometry={'dewarp': 'none'})
        img = np.full((400, 300, 3), 200, np.uint8)
        got, matrix, info = proc.prepare_geometry(img, {'rotation': 90})
        want, want_matrix, _ = rectify(img, None, 90, auto=True)
        np.testing.assert_array_equal(got, want)
        np.testing.assert_allclose(matrix, want_matrix)
        self.assertEqual(info['dewarp'], 'none')

    @unittest.skipUnless(UVDOC.is_file(), 'Thiếu trọng số UVDoc (models/dewarp/uvdoc_best_model.pkl).')
    def test_uvdoc_is_locked_and_marked_nonlinear(self):
        proc = processor(geometry={'dewarp': 'uvdoc', 'dewarp_profile': 'uvdocBest', 'user_corner_margin': 0.06})
        img = np.full((400, 300, 3), 200, np.uint8)
        out, _matrix, info = proc.prepare_geometry(img, {'rotation': 0})
        self.assertEqual(out.shape, img.shape)
        self.assertEqual(info['dewarp'], 'uvdoc')
        self.assertIn('uvdocBest', proc.locked)
        self.assertEqual(proc.geometry_warnings(info), ['geometry_dewarp_nonlinear'])
        self.assertEqual(proc.geometry_warnings({'dewarp': 'none'}), [])


class PortableConfigTests(unittest.TestCase):
    def test_locked_models_follow_the_enabled_steps(self):
        from scan_service.config import Settings
        on = Settings(profile_overrides={}).locked_profile_ids()
        self.assertTrue({'uvdocBest', 'ppocrV5ServerDet'} <= set(on))
        off = Settings(profile_overrides={'geometry': {'dewarp': 'none'},
                                          'lines': {'detector': 'projection'}}).locked_profile_ids()
        self.assertFalse({'uvdocBest', 'ppocrV5ServerDet'} & set(off))
        self.assertIn('deployedVietOCRInheritedStage3', off)

    def test_paddle_python_resolves_on_windows_and_posix_layouts(self):
        import tempfile
        from pathlib import Path
        from scan_service.adapters.text_detector import resolve_python
        root = Path(tempfile.mkdtemp())
        (root / 'venv/bin').mkdir(parents=True)
        (root / 'venv/bin/python').write_text('')
        self.assertEqual(resolve_python('venv/Scripts/python.exe', root), root / 'venv/bin/python')
        (root / 'venv/Scripts').mkdir()
        (root / 'venv/Scripts/python.exe').write_text('')
        self.assertEqual(resolve_python('venv/Scripts/python.exe', root), root / 'venv/Scripts/python.exe')
        self.assertEqual(resolve_python('other/bin/python', root), root / 'other/bin/python')   # missing: as given



class LayoutStageTests(unittest.TestCase):
    """T082/T083: ruled tables are found on the selected image and lines are placed in their cells."""

    def test_ruled_tables_attach_cells_to_lines(self):
        from .test_tables import draw_table
        img, boxes = draw_table(degrees=1.0)
        proc = processor(layout={'tables': 'ruled'})
        lines = [{'bbox': boxes[(r, c)], 'text': f'r{r}c{c}', 'confidence': 0.9} for r, c in sorted(boxes)]
        lines.append({'bbox': [150, 225, 700, 260], 'text': 'Ket qua', 'confidence': 0.9})
        tables, record = proc.find_page_tables(img, lines)
        self.assertEqual(len(tables), 1)
        self.assertEqual(record['tables'], 1)
        self.assertEqual([l.get('cell', [None])[0] for l in lines], [0] * 12 + [None])
        self.assertEqual(proc.layout_warning(), 'layout_heuristic_tables')

    def test_tables_off_keeps_paragraphs_only(self):
        from .test_tables import draw_table
        img, boxes = draw_table()
        proc = processor(layout={'tables': 'none'})
        lines = [{'bbox': boxes[(0, 0)], 'text': 'x', 'confidence': 0.9}]
        tables, record = proc.find_page_tables(img, lines)
        self.assertEqual(tables, [])
        self.assertNotIn('cell', lines[0])
        self.assertEqual(proc.layout_warning(), 'layout_heuristic_paragraphs_only')


class PageLayoutStageTests(unittest.TestCase):
    """T085: the Processor turns on headings/columns/figures from the profile and cuts figure crops."""

    def test_figures_and_heights_from_the_page(self):
        from .test_layout import page_with_photo
        img, boxes = page_with_photo()
        proc = processor(layout={'tables': 'none', 'headings': True, 'columns': True, 'figures': True})
        lines = [{'bbox': box, 'text': 'Dong chu van ban thuong', 'confidence': 0.9} for box in boxes]
        polys = [None] * len(lines)
        found = proc.find_page_layout(img, lines, polys, [])
        self.assertEqual(len(found['figures']), 1)
        crop = found['figures'][0]['crop']
        self.assertGreater(crop.shape[0], 300)
        self.assertTrue(all('height' in l for l in lines))
        self.assertIsNone(found['columns'])
        self.assertEqual(found['layout'], {'headings': True})

    def test_all_off(self):
        from .test_layout import page_with_photo
        img, boxes = page_with_photo()
        proc = processor(layout={'tables': 'none'})
        found = proc.find_page_layout(img, [{'bbox': boxes[0], 'text': 'x', 'confidence': 0.9}], [None], [])
        self.assertEqual((found['figures'], found['columns'], found['layout']), ([], None, {}))



FAKE_STRUCTURE = ROOT / 'tests/f03/fake_structure_worker.py'


def model_layout(**extra):
    return {'mode': 'model', 'python': sys.executable, 'script': str(FAKE_STRUCTURE), 'layout_dir': '.',
            'cells_dir': '.', 'timeout_s': 20, **extra}


class StructureStageTests(unittest.TestCase):
    """T093: layout regions and table cells from the structure worker; VietOCR re-reads lines cut at a cell."""

    def page(self):
        img = np.full((1000, 1000, 3), 255, np.uint8)
        lines = [{'bbox': [200, 30, 800, 70], 'text': 'TIEU DE', 'confidence': 0.9},
                 {'bbox': [110, 260, 150, 280], 'text': '1', 'confidence': 0.9},
                 {'bbox': [380, 300, 470, 320], 'text': '94 Xuat', 'confidence': 0.9},   # runs across x=400
                 {'bbox': [780, 450, 900, 480], 'text': 'dau', 'confidence': 0.9}]
        return img, lines, [None] * len(lines)

    def test_regions_tables_and_seal_from_the_worker(self):
        proc = processor(layout=model_layout())
        proc._recognizer = EchoRecognizer()
        try:
            img, lines, polys = self.page()
            tables, found, record, lines = proc.find_page_structure(img, img, lines, polys)
        finally:
            proc.close()
        self.assertEqual(record['mode'], 'model')
        self.assertEqual(len(tables), 1)
        self.assertEqual((tables[0]['rows'], tables[0]['cols']), (3, 4))
        self.assertEqual([r['label'] for r in found['regions']], ['doc_title', 'table', 'seal'])
        self.assertEqual(len(found['figures']), 1, 'the seal is kept as a picture')
        self.assertIsNone(found['columns'])
        cut = [l for l in lines if l.get('cell') and l['bbox'][1] == 300]
        self.assertEqual(len(cut), 2, 'the line across a column ruling is read again as two pieces')
        self.assertNotEqual(cut[0]['cell'][1], cut[1]['cell'][1])
        self.assertTrue(all('height' in l for l in lines))
        self.assertEqual(proc.layout_warning(), 'layout_model')

    def test_an_empty_cell_with_a_digit_in_it_is_read_by_vietocr(self):
        """The detector found no line for a lone row number; the cell is cropped around its ink and read."""
        import cv2
        proc = processor(layout=model_layout())
        proc._recognizer = EchoRecognizer()
        try:
            img, lines, polys = self.page()
            cv2.putText(img, '7', (112, 318), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)   # row 2, column 0
            tables, _found, record, lines = proc.find_page_structure(img, img, lines, polys)
        finally:
            proc.close()
        cells = {(c['row'], c['col']): i for i, c in enumerate(tables[0]['cells'])}
        added = [l for l in lines if l.get('cell') and l['cell'][1] == cells[(2, 0)]]
        self.assertEqual(len(added), 1)
        self.assertTrue(all(k in added[0] for k in ('height', 'axis', 'confidence')))
        self.assertEqual(record['cells_read'], 1)
        self.assertFalse([l for l in lines if l.get('cell') and l['cell'][1] == cells[(2, 3)]],
                         'a blank cell stays blank')

    def test_a_grid_that_misses_cells_is_found_again_on_the_enhanced_page(self):
        """Cells are found on the page before enhancement; when that grid does not place every detected cell the
        enhanced page is asked too, and the grid placing the larger share of its cells is kept (photo 3032: the
        first column was missed on the unenhanced page)."""
        proc = processor(layout=model_layout(extra_args=['--miss-column-when-bright']))
        proc._recognizer = EchoRecognizer()
        try:
            img, lines, polys = self.page()
            calls = []

            def enhanced():                      # T098: made only when needed (reading runs on the raw page)
                calls.append(1)
                return np.full_like(img, 200)
            tables, _found, record, _lines = proc.find_page_structure(img, img, lines, polys, alt_image=enhanced)
        finally:
            proc.close()
        self.assertEqual((tables[0]['rows'], tables[0]['cols']), (3, 4))
        self.assertEqual(record['tables_second_image'], 1)
        self.assertEqual(len(calls), 1)

    def test_a_grid_that_places_every_cell_is_not_looked_for_again(self):
        proc = processor(layout=model_layout(extra_args=['--miss-column-when-bright']))
        proc._recognizer = EchoRecognizer()
        try:
            img, lines, polys = self.page()
            first, calls = np.full_like(img, 200), []

            def enhanced():
                calls.append(1)
                return np.full_like(img, 255)
            tables, _found, record, _lines = proc.find_page_structure(first, first, lines, polys, alt_image=enhanced)
        finally:
            proc.close()
        self.assertEqual((tables[0]['rows'], tables[0]['cols']), (3, 4))
        self.assertEqual(record['tables_second_image'], 0)
        self.assertEqual(calls, [], 'no enhancement when the first grid fits')

    def test_the_second_grid_is_kept_only_when_it_places_more(self):
        """Both pages miss the column: the first grid stays."""
        proc = processor(layout=model_layout(extra_args=['--miss-column-when-bright']))
        proc._recognizer = EchoRecognizer()
        try:
            img, lines, polys = self.page()
            tables, _found, record, _lines = proc.find_page_structure(img, img, lines, polys, alt_image=img.copy)
        finally:
            proc.close()
        self.assertEqual(tables[0]['cols'], 3)
        self.assertEqual(record['tables_second_image'], 0)

    def test_worker_failure_falls_back_to_the_heuristics_with_a_warning(self):
        proc = processor(layout=model_layout(script=str(FAKE_STRUCTURE), extra_args=['--error'], tables='ruled'))
        try:
            img, lines, polys = self.page()
            tables, found, record, lines = proc.find_page_structure(img, img, lines, polys)
        finally:
            proc.close()
        self.assertEqual(record['mode'], 'heuristic_fallback')
        self.assertIn('layout_model_failed', record['warnings'])
        self.assertEqual(len(lines), 4)

    def test_profile_locks_the_structure_models(self):
        from scan_service.config import Settings
        on = Settings(profile_overrides={'layout': {'mode': 'model', 'layout_profile': 'ppDocLayoutV3',
                                                    'cells_profile': 'rtdetrWiredTableCellDet'}}).locked_profile_ids()
        self.assertTrue({'ppDocLayoutV3', 'rtdetrWiredTableCellDet'} <= set(on))
        off = Settings(profile_overrides={'layout': {'tables': 'ruled'}}).locked_profile_ids()
        self.assertFalse({'ppDocLayoutV3', 'rtdetrWiredTableCellDet'} & set(off))


if __name__ == '__main__':
    unittest.main()
