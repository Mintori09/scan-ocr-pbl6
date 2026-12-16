"""TDD tests for multi-format export (md, png, jpg) and recognized_lines + elapsed_seconds diagnostics."""
import io
import unittest

import sys

import numpy as np
from docx import Document
from PIL import Image

from .support import ROOT, temp_settings
from scan_service.api import export_out, export_problem
from scan_service.pipeline import Processor, recognized_lines
from scan_service.store import Store

sys.path.insert(0, str(ROOT / 'docs/requirements/contracts'))
from validate_contracts import validate_api_schema  # noqa: E402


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

    def test_recognized_lines_say_which_paragraph_they_belong_to(self):
        """The app's paragraph tab joins the lines Word joins; a code block keeps its line breaks; table cells are
        drawn as a table, so they carry no paragraph."""
        ir = sample_ir()
        elements = ir['pages'][0]['elements']
        elements[1]['style'] = {'keep_lines': True}
        lines = recognized_lines(ir)
        self.assertEqual(lines[0]['paragraph'], elements[0]['element_id'])
        self.assertEqual({l.get('paragraph') for l in lines if l.get('keep_line')}, {elements[1]['element_id']})
        cells = {c_line['line_id'] for e in elements if e['kind'] == 'table' for c in e['table']['cells']
                 for c_line in c.get('lines') or []}
        self.assertTrue(cells)
        self.assertFalse([l for l in lines if l['line_id'] in cells and 'paragraph' in l])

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


class TableBlockTests(unittest.TestCase):
    """APP-TABLE-01: the app draws the same tables as the Word file."""

    def test_docx_export_reports_tables_as_word_lays_them_out(self):
        settings, _ = temp_settings()
        store = Store(settings)
        full = settings.profile()
        proc = Processor(store, settings, {}, full, store.ensure_profile(full))
        user = {'id': store.create_user()}
        doc = store.create_document(user['id'], 'Table Doc')
        art = store.put_artifact(doc['id'], 'selected', png_bytes(), 'image/png', 300, 420)
        job = store.create_job(doc['id'], user['id'], 'process', {})
        ir = sample_ir(art['id'])
        page = ir['pages'][0]
        page['page_id'] = 'page-1'
        ir['page_order'] = ['page-1']
        page['reading_order'] = [e['element_id'] for e in page['elements']]
        table = page['elements'][2]
        for cell in table['table']['cells']:
            cell.update(header=cell['row'] == 0, bbox=[0, 0, 60 if cell['col'] == 0 else 180, 20])
        table['table']['cells'][2]['text_corrected'] = 'Giá trị MỘT'
        rev = store.create_revision(doc['id'], job['id'], ir, user['id'])
        export_job = store.create_job(doc['id'], user['id'], 'export',
                                      {'revision_id': rev['id'], 'format': 'docx', 'mode': 'editable',
                                       'pdf_kind': None, 'allow_partial': False})
        out = proc.export(export_job, None)
        export = store.get_export(out['output_id'])
        [block] = export['diagnostics']['tables']
        self.assertEqual((block['page_index'], block['rows'], block['cols'], block['font_pt']), (0, 2, 2, 12))
        word = Document(io.BytesIO(store.read_artifact(export['artifact_id']))).tables[0]
        self.assertEqual([round(w) for w in block['col_widths']], [round(c.width.pt) for c in word.rows[0].cells])
        self.assertEqual(block['cells'][2], {'row': 1, 'col': 0, 'rowspan': 1, 'colspan': 1, 'header': False,
                                             'text': 'Giá trị MỘT', 'line_ids': ['p0-e3-c3-l1']})
        validate_api_schema('Export', export_out(store, export))


if __name__ == '__main__':
    unittest.main()
