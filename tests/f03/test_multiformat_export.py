"""TDD tests for multi-format export (md, png, jpg) and recognized_lines + elapsed_seconds diagnostics."""
import io
import unittest

import numpy as np
from PIL import Image

from .support import temp_settings
from scan_service.api import export_problem
from scan_service.pipeline import Processor, recognized_lines
from scan_service.store import Store


def png_bytes(color=(220, 220, 220), size=(300, 420)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


def sample_ir(art_id='art-1'):
    return {
        'pages': [
            {
                'page_index': 0,
                'status': 'ready',
                'width_px': 300,
                'height_px': 420,
                'selected': {'artifact_id': art_id},
                'original': {'artifact_id': art_id},
                'warnings': [],
                'elements': [
                    {
                        'element_id': 'p0-e1',
                        'kind': 'heading',
                        'style': {'heading_level': 1},
                        'bbox': [20, 20, 260, 50],
                        'text_raw': 'TIÊU ĐỀ TÀI LIỆU',
                        'text_corrected': None,
                        'lines': [
                            {
                                'line_id': 'p0-e1-l1',
                                'bbox': [20, 20, 260, 50],
                                'text_raw': 'TIÊU ĐỀ TÀI LIỆU',
                                'confidence': 0.96,
                            }
                        ],
                    },
                    {
                        'element_id': 'p0-e2',
                        'kind': 'paragraph',
                        'style': {'keep_lines': False},
                        'bbox': [20, 70, 280, 120],
                        'text_raw': 'Dòng văn bản thứ nhất.',
                        'text_corrected': 'Dòng văn bản thứ nhất.',
                        'lines': [
                            {
                                'line_id': 'p0-e2-l1',
                                'bbox': [20, 70, 280, 95],
                                'text_raw': 'Dòng văn bản thứ nhất.',
                                'confidence': 0.88,
                            }
                        ],
                    },
                    {
                        'element_id': 'p0-e3',
                        'kind': 'table',
                        'bbox': [20, 140, 280, 240],
                        'table': {
                            'rows': 2,
                            'cols': 2,
                            'cells': [
                                {'row': 0, 'col': 0, 'rowspan': 1, 'colspan': 1, 'text_raw': 'Cột A', 'lines': [
                                    {'line_id': 'p0-e3-c1-l1', 'bbox': [25, 145, 120, 170], 'text_raw': 'Cột A', 'confidence': 0.92}
                                ]},
                                {'row': 0, 'col': 1, 'rowspan': 1, 'colspan': 1, 'text_raw': 'Cột B', 'lines': [
                                    {'line_id': 'p0-e3-c2-l1', 'bbox': [150, 145, 250, 170], 'text_raw': 'Cột B', 'confidence': 0.91}
                                ]},
                                {'row': 1, 'col': 0, 'rowspan': 1, 'colspan': 1, 'text_raw': 'Giá trị 1', 'lines': [
                                    {'line_id': 'p0-e3-c3-l1', 'bbox': [25, 195, 120, 220], 'text_raw': 'Giá trị 1', 'confidence': 0.95}
                                ]},
                                {'row': 1, 'col': 1, 'rowspan': 1, 'colspan': 1, 'text_raw': 'Giá trị 2', 'lines': [
                                    {'line_id': 'p0-e3-c4-l1', 'bbox': [150, 195, 250, 220], 'text_raw': 'Giá trị 2', 'confidence': 0.94}
                                ]},
                            ],
                        },
                    },
                ],
            }
        ]
    }


class MultiFormatExportTests(unittest.TestCase):
    def test_export_problem_accepts_md_png_jpg(self):
        self.assertIsNone(export_problem('md', 'editable', None))
        self.assertIsNone(export_problem('png', 'high_fidelity', None))
        self.assertIsNone(export_problem('jpg', 'high_fidelity', None))
        self.assertIsNotNone(export_problem('md', 'editable', 'image'))
        self.assertIsNotNone(export_problem('png', 'editable', 'image'))

    def test_recognized_lines_preserves_reading_order_and_bbox(self):
        lines = recognized_lines(sample_ir())
        self.assertEqual(len(lines), 6)
        self.assertEqual(lines[0]['text'], 'TIÊU ĐỀ TÀI LIỆU')
        self.assertEqual(lines[0]['bbox'], [20, 20, 260, 50])
        self.assertEqual(lines[0]['confidence'], 0.96)
        self.assertEqual(lines[0]['page_width'], 300)
        self.assertEqual(lines[0]['page_height'], 420)
        self.assertEqual(lines[1]['text'], 'Dòng văn bản thứ nhất.')

    def test_markdown_export_job(self):
        settings, _ = temp_settings(profile_overrides={'scan': {'enhance': 'raw'}})
        store = Store(settings)
        full = settings.profile()
        proc = Processor(store, settings, {}, full, store.ensure_profile(full))
        user = {'id': store.create_user()}
        doc = store.create_document(user['id'], 'MD Doc')
        art = store.put_artifact(doc['id'], 'selected', png_bytes(), 'image/png', 300, 420)
        job = store.create_job(doc['id'], user['id'], 'process', {'elapsed_seconds': 4.25})
        rev = store.create_revision(doc['id'], job['id'], sample_ir(art['id']), user['id'])
        exp_job = store.create_job(doc['id'], user['id'], 'export',
                                   {'revision_id': rev['id'], 'format': 'md', 'mode': 'editable',
                                    'pdf_kind': None, 'allow_partial': False})
        out = proc.export(exp_job, None)
        self.assertEqual(out['status'], 'SUCCEEDED')
        export = store.get_export(out['output_id'])
        self.assertEqual(export['format'], 'md')
        md_text = store.read_artifact(export['artifact_id']).decode('utf-8')
        self.assertIn('# TIÊU ĐỀ TÀI LIỆU', md_text)
        self.assertIn('Dòng văn bản thứ nhất.', md_text)
        self.assertIn('| Cột A | Cột B |', md_text)
        self.assertEqual(len(export['diagnostics']['recognized_lines']), 6)
        self.assertEqual(export['diagnostics']['elapsed_seconds'], 4.25)

    def test_png_and_jpg_export_jobs_enhance_ready_pages(self):
        settings, _ = temp_settings(profile_overrides={'scan': {'enhance': 'raw'}})
        store = Store(settings)
        full = settings.profile()
        proc = Processor(store, settings, {}, full, store.ensure_profile(full))
        user = {'id': store.create_user()}
        doc = store.create_document(user['id'], 'Img Doc')
        art = store.put_artifact(doc['id'], 'selected', png_bytes((180, 190, 200)), 'image/png', 300, 420)
        job = store.create_job(doc['id'], user['id'], 'process', {})
        rev = store.create_revision(doc['id'], job['id'], sample_ir(art['id']), user['id'])

        for fmt, magic in (('png', b'\x89PNG'), ('jpg', b'\xff\xd8\xff')):
            exp_job = store.create_job(doc['id'], user['id'], 'export',
                                       {'revision_id': rev['id'], 'format': fmt, 'mode': 'high_fidelity',
                                        'pdf_kind': None, 'allow_partial': False})
            out = proc.export(exp_job, None)
            self.assertEqual(out['status'], 'SUCCEEDED')
            export = store.get_export(out['output_id'])
            blob = store.read_artifact(export['artifact_id'])
            self.assertTrue(blob.startswith(magic), fmt)
            with Image.open(io.BytesIO(blob)) as im:
                self.assertEqual(im.size, (300, 420))
            self.assertEqual(len(export['diagnostics']['recognized_lines']), 6)


if __name__ == '__main__':
    unittest.main()
