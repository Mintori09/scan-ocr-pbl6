"""Source overlays stay linked to canonical lines, even after revision persistence."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import numpy as np
from jsonschema import ValidationError

from . import ROOT
from .support import png_bytes, temp_settings
from .test_ir_builder import build_test_ir, table_page
from scan_service.api import export_out
from scan_service.pipeline import Processor, recognized_lines
from scan_service.store import Store
from validate_contracts import validate_api_schema, validate_api_semantics, validate_semantics


POINTS = [[1200, 160], [1310, 148], [1360, 155], [1371, 200], [1201, 210]]


class SourcePolygonContractTests(unittest.TestCase):
    def test_paragraph_and_merged_cell_preserve_geometry_without_mutating_ocr(self):
        result = table_page()
        baseline = build_test_ir([result])
        source = {**result, 'source_width': 1500,
                  'lines': [{**line, 'source_polygon': POINTS} for line in result['lines']]}
        snapshot = copy.deepcopy(source)
        ir = build_test_ir([source])
        validate_semantics(ir)
        self.assertEqual(source, snapshot)
        before = recognized_lines(baseline)
        self.assertEqual(len(before), 6)
        self.assertTrue(all('source_polygon' not in line and 'source_width' not in line for line in before))
        self.assertEqual(recognized_lines(ir), [
            {**line, 'source_polygon': POINTS, 'source_width': 1500, 'source_height': 1400}
            for line in before])

    def test_source_bounds_validate_against_original_not_canonical_or_cell(self):
        ir = build_test_ir([table_page()])
        page = ir['pages'][0]
        page['source_width_px'] = 1500
        line = page['elements'][1]['table']['cells'][0]['lines'][0]
        line['source_polygon'] = POINTS
        validate_semantics(ir)
        for points in (POINTS[:3], POINTS * 52, [[0, 0]] * 4, [[1, 1], [2, 2], [3, 3], [4, 4]],
                       *([point, *POINTS[1:]] for point in
                         ([0], [-1, 12], [1500, 2], [8, 1400], [1, float('nan')], [1, float('inf')]))):
            with self.subTest(points=points[:4]):
                line['source_polygon'] = points
                with self.assertRaises((ValidationError, ValueError)):
                    validate_semantics(ir)

    def test_api_requires_all_three_source_fields_or_none(self):
        examples = json.loads((ROOT / 'docs/requirements/contracts/api_examples.json').read_text(encoding='utf8'))
        line = recognized_lines(build_test_ir([table_page()]))[0]
        for incomplete in ({'source_width': 1500}, {'source_height': 1400}, {'source_polygon': POINTS}):
            with self.subTest(fields=list(incomplete)):
                export = {**examples['Export'], 'diagnostics': {'recognized_lines': [{**line, **incomplete}]}}
                with self.assertRaises(ValidationError):
                    validate_api_schema('Export', export)

    def test_export_rejects_coordinates_beyond_source_dimensions(self):
        examples = json.loads((ROOT / 'docs/requirements/contracts/api_examples.json').read_text(encoding='utf8'))
        invalid = {'source_width': 500, 'source_height': 1500, 'source_polygon': POINTS}
        export = {**examples['Export'], 'diagnostics': {'recognized_lines': [invalid]}}
        with self.assertRaisesRegex(ValueError, 'outside the source'):
            validate_api_semantics('Export', export)


class SourcePolygonPipelineTests(unittest.TestCase):
    def setUp(self):
        settings, _ = temp_settings(profile_overrides={
            'quality': {}, 'orientation': {}, 'canonical_long_side': 300, 'layout': {'tables': 'none'},
            'enhance': {'mode': 'raw'}, 'scan': {'enhance': 'raw'},
        })
        self.store = Store(settings)
        self.user = self.store.create_user()
        self.doc = self.store.create_document(self.user, 'Test')['id']
        art = self.store.put_artifact(self.doc, 'original', png_bytes(400, 600), 'image/png', 400, 600)
        page = self.store.add_page(self.doc, art, 'test.png')
        self.store.set_prepare(page['id'], {'rotation': 90, 'rotation_source': 'user'})
        profile = settings.profile()
        self.proc = Processor(self.store, settings, {}, profile, self.store.ensure_profile(profile))
        self.proc._recognizer = Mock(checkpoint_sha256='a' * 64)
        self.proc._recognizer.read_boxes.return_value = [('Xin chào', 0.94)]
        self.proc.detect_lines = self.synthetic_detector

    @staticmethod
    def synthetic_detector(image, _rectified):
        shift = np.array([[1, 0, 3], [0, 1, 0], [0, 0, 1]], float)
        return image, shift, [{'bbox': [20, 35, 100, 55], 'poly': None}], {}, []

    def test_missing_map_never_fabricates_source_overlay_from_canonical_bbox(self):
        job = self.store.create_job(self.doc, self.user, 'process', {})
        with patch.object(self.proc, 'prepare_geometry',
                          side_effect=lambda image, prep, **kw: (image, np.eye(3), {'dewarp': 'uvdoc'})):
            outcome = self.proc.process(job, Mock())
        self.assertEqual(outcome['status'], 'SUCCEEDED')
        ir = self.store.get_revision(outcome['revision_id'])['ir']
        line, = recognized_lines(ir)
        self.assertEqual(line['bbox'], [20, 35, 100, 55])
        self.assertTrue({'source_polygon', 'source_width', 'source_height'}.isdisjoint(line))

    def test_rotated_resized_deskewed_revision_roundtrips_through_all_export_formats(self):
        job = self.store.create_job(self.doc, self.user, 'process', {})
        outcome = self.proc.process(job, Mock())
        self.assertEqual(outcome['status'], 'SUCCEEDED')
        ir = self.store.get_revision(outcome['revision_id'])['ir']
        line, = recognized_lines(ir)
        self.assertEqual(line['bbox'], [20, 35, 100, 55])
        self.assertEqual(line['text'], 'Xin chào')
        self.assertEqual((line['page_width'], line['page_height']), (300, 200))
        self.assertIn('source_polygon', line)
        self.assertEqual((line['source_width'], line['source_height']), (400, 600))
        points = np.asarray(line['source_polygon'])
        np.testing.assert_allclose(points.min(0), [70.5, 404.5], atol=1)
        np.testing.assert_allclose(points.max(0), [110.5, 564.5], atol=1)
        for fmt in ('docx', 'md', 'png', 'jpg', 'pdf'):
            with self.subTest(fmt=fmt):
                spec = {'revision_id': outcome['revision_id'], 'format': fmt,
                        'mode': 'high_fidelity' if fmt in ('png', 'jpg') else 'editable',
                        'pdf_kind': 'image' if fmt == 'pdf' else None}
                export_job = self.store.create_job(self.doc, self.user, 'export', spec)
                out = self.proc.export(export_job, None)
                response = export_out(self.store, self.store.get_export(out['output_id']))
                self.assertEqual(response['diagnostics']['recognized_lines'], [line])
                validate_api_schema('Export', response)
        self.proc._recognizer.read_boxes.assert_called_once()
