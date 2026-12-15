"""T021: IR built from page results validates (schema + F01 semantics); model_refs carry real SHA."""
import copy
import functools
import sys
import unittest

from . import ROOT
from scan_service import model_lock
from scan_service.config import canonical_sha
from scan_service.ir_builder import build_ir, group_lines

sys.path.insert(0, str(ROOT / 'docs/requirements/contracts'))
from validate_contracts import validate_semantics  # noqa: E402

SHA = 'a' * 64


def page(index=0, lines=None, status='ready', warnings=()):
    art = {'artifact_id': f'art-{index}', 'sha256': SHA, 'mime': 'image/png'}
    return {'page_id': f'00000000-0000-4000-8000-00000000000{index}', 'page_index': index, 'status': status,
            'width': 1000, 'height': 1400, 'source_width': 1000, 'source_height': 1400,
            'original': art, 'selected': {**art, 'artifact_id': f'sel-{index}'},
            'matrix': [[1, 0, 0], [0, 1, 0], [0, 0, 1]], 'lines': lines or [], 'warnings': list(warnings)}


LINES = [{'bbox': [100, 100, 900, 140], 'text': 'Cộng hòa xã hội chủ nghĩa Việt Nam', 'confidence': 0.97},
         {'bbox': [100, 150, 880, 190], 'text': 'Độc lập - Tự do - Hạnh phúc', 'confidence': 0.95},
         {'bbox': [100, 400, 900, 440], 'text': 'Đoạn thứ hai bắt đầu sau khoảng trống.', 'confidence': 0.9}]


@functools.lru_cache(maxsize=1)
def real_refs():
    return tuple(v['ref'] for v in model_lock.verify_profiles(('originalM4', 'deployedVietOCRInheritedStage3')).values())


def build_test_ir(pages, **kw):
    args = dict(document={'id': 'doc-1', 'title': 'Tài liệu', 'locale': 'vi-VN'}, job_id='job-1',
                revision_id='rev-1', pages=pages, model_refs=list(real_refs()), profile_sha=canonical_sha({'p': 1}),
                created_at='2026-12-04T00:00:00Z', low_confidence_threshold=None, warnings=[])
    args.update(kw)
    return build_ir(**args)


class IrBuilderTests(unittest.TestCase):
    def build(self, pages, **kw):
        return build_test_ir(pages, **kw)

    def test_valid_ir_with_real_model_refs(self):
        ir = self.build([page(0, LINES)])
        validate_semantics(ir)
        self.assertTrue(any(r.startswith('originalM4@sha256:b9ff6d2a') for r in ir['model_refs']))
        self.assertTrue(any(r.startswith('deployedVietOCRInheritedStage3@sha256:77bc3964') for r in ir['model_refs']))
        elements = ir['pages'][0]['elements']
        self.assertEqual(len(elements), 2)                       # two paragraphs separated by the gap
        self.assertEqual(ir['pages'][0]['reading_order'], [e['element_id'] for e in elements])
        self.assertEqual(len(elements[0]['lines']), 2)

    def test_ir_sha_is_stable(self):
        self.assertEqual(canonical_sha(self.build([page(0, LINES)])), canonical_sha(self.build([page(0, LINES)])))

    def test_blank_page_has_no_phantom_text(self):
        ir = self.build([page(0, [])])
        validate_semantics(ir)
        self.assertEqual(ir['pages'][0]['elements'], [])
        self.assertIn('blank_page', ir['pages'][0]['warnings'])

    def test_failed_page_is_kept_and_marked(self):
        ir = self.build([page(0, LINES), page(1, [], status='failed', warnings=['decode_failed: Ảnh hỏng'])])
        validate_semantics(ir)
        self.assertEqual(ir['pages'][1]['status'], 'failed')

    def test_lines_are_clipped_to_page(self):
        lines = copy.deepcopy(LINES)
        lines[0]['bbox'] = [-3, 95, 1004, 141]
        validate_semantics(self.build([page(0, lines)]))

    def test_group_lines(self):
        self.assertEqual([len(g) for g in group_lines(LINES)], [2, 1])


def table_page(straddle=False, confidence=0.95):
    """Caption, a 2x3 ruled table whose first row is one merged cell, then a closing paragraph (T083)."""
    cells = [{'row': 0, 'col': 0, 'rowspan': 1, 'colspan': 3, 'bbox': [100, 300, 900, 360]},
             {'row': 1, 'col': 0, 'rowspan': 1, 'colspan': 1, 'bbox': [100, 360, 300, 420]},
             {'row': 1, 'col': 1, 'rowspan': 1, 'colspan': 1, 'bbox': [300, 360, 600, 420]},
             {'row': 1, 'col': 2, 'rowspan': 1, 'colspan': 1, 'bbox': [600, 360, 900, 420]}]
    lines = [{'bbox': [100, 240, 600, 280], 'text': 'Kết quả quá trình rèn luyện:', 'confidence': 0.97},
             {'bbox': [300, 310, 700, 350], 'text': 'Năm học 2023 - 2024', 'confidence': 0.96, 'cell': [0, 0, False]},
             {'bbox': [120, 370, 280, 410], 'text': '1', 'confidence': 0.9, 'cell': [0, 1, False]},
             {'bbox': [320, 370, 580, 410], 'text': '94', 'confidence': confidence, 'cell': [0, 2, straddle]},
             {'bbox': [620, 370, 880, 410], 'text': 'Xuất sắc', 'confidence': 0.93, 'cell': [0, 3, False]},
             {'bbox': [100, 600, 900, 640], 'text': 'Đà Nẵng, ngày 29 tháng 08 năm 2025', 'confidence': 0.95}]
    result = page(0, lines)
    result['tables'] = [{'bbox': [100, 300, 900, 420], 'rows': 2, 'cols': 3, 'status': 'valid', 'cells': cells}]
    return result


class TableIrTests(unittest.TestCase):
    """T083: ruled tables become `table` elements with cells, spans and their own lines."""

    def test_table_element_sits_between_paragraphs(self):
        ir = build_test_ir([table_page()])
        validate_semantics(ir)
        elements = ir['pages'][0]['elements']
        self.assertEqual([e['kind'] for e in elements], ['paragraph', 'table', 'paragraph'])
        self.assertEqual(ir['pages'][0]['reading_order'], [e['element_id'] for e in elements])
        table = elements[1]['table']
        self.assertEqual((table['rows'], table['cols'], table['status']), (2, 3, 'valid'))
        first = table['cells'][0]
        self.assertEqual((first['row'], first['col'], first['rowspan'], first['colspan']), (0, 0, 1, 3))
        self.assertEqual(first['text_raw'], 'Năm học 2023 - 2024')
        self.assertEqual([c['text_raw'] for c in table['cells'][1:]], ['1', '94', 'Xuất sắc'])
        self.assertTrue(first['header'])
        self.assertFalse(table['cells'][1]['header'])
        self.assertIn('Xuất sắc', elements[1]['text_raw'])
        self.assertNotIn('lines', elements[1], 'table lines live in their cells only')

    def test_line_across_cells_or_low_confidence_needs_review(self):
        ir = build_test_ir([table_page(straddle=True)])
        validate_semantics(ir)
        element = ir['pages'][0]['elements'][1]
        self.assertEqual(element['table']['status'], 'needs_review')
        self.assertEqual(element['review_status'], 'needs_review')
        ir = build_test_ir([table_page(confidence=0.2)], low_confidence_threshold=0.5)
        validate_semantics(ir)
        element = ir['pages'][0]['elements'][1]
        self.assertEqual(element['review_status'], 'needs_review')
        flagged = [w for w in ir['pages'][0]['warnings'] if w.startswith('low_confidence:')]
        self.assertEqual(len(flagged), 1)
        line_id = flagged[0].split(':', 1)[1]
        self.assertIn(line_id, [l['line_id'] for c in element['table']['cells'] for l in c.get('lines', [])])

    def test_cell_line_past_the_ruling_still_validates(self):
        result = table_page()
        result['lines'][2]['bbox'] = [90, 365, 310, 425]          # text touching the rulings
        validate_semantics(build_test_ir([result]))

    def test_empty_table_keeps_its_place(self):
        result = table_page()
        result['lines'] = [l for l in result['lines'] if 'cell' not in l]
        ir = build_test_ir([result])
        validate_semantics(ir)
        self.assertEqual([e['kind'] for e in ir['pages'][0]['elements']], ['paragraph', 'table', 'paragraph'])

    def test_low_confidence_cell_lines_reach_the_review_list(self):
        from scan_service.pipeline import low_confidence_lines
        ir = build_test_ir([table_page(confidence=0.2)], low_confidence_threshold=0.5)
        self.assertEqual([item['text'] for item in low_confidence_lines(ir)], ['94'])



def layout_page():
    """Title, a two-column band (3 lines per side, read left then right), a photo, then a closing line (T086)."""
    lines = [{'bbox': [200, 80, 800, 140], 'height': 50.0, 'text': 'THƯ ĐỀ ĐẠT NGUYỆN VỌNG', 'confidence': 0.95}]
    for k in range(3):                         # the detector reads row by row: left, right, left, right ...
        lines.append({'bbox': [100, 200 + 40 * k, 480, 230 + 40 * k], 'height': 30.0,
                      'text': f'Cột trái dòng {k + 1}', 'confidence': 0.95})
        lines.append({'bbox': [520, 200 + 40 * k, 900, 230 + 40 * k], 'height': 30.0,
                      'text': f'Cột phải dòng {k + 1}', 'confidence': 0.95})
    lines.append({'bbox': [120, 500, 300, 530], 'height': 30.0, 'text': 'chữ trong ảnh', 'confidence': 0.4})
    lines.append({'bbox': [100, 900, 900, 930], 'height': 30.0, 'text': 'Đà Nẵng, ngày 29 tháng 08 năm 2025',
                  'confidence': 0.95})
    result = page(0, lines)
    result['layout'] = {'headings': True}
    result['columns'] = {'y0': 195, 'y1': 315, 'gutter': 500,
                         'columns': [[100, 195, 480, 315], [520, 195, 900, 315]]}
    art = {'artifact_id': 'fig-1', 'sha256': SHA, 'mime': 'image/png'}
    result['figures'] = [{'bbox': [100, 400, 400, 700], 'image': art}]
    return result


class LayoutIrTests(unittest.TestCase):
    """T086: headings, column reading order and figures in the IR."""

    def setUp(self):
        self.ir = build_test_ir([layout_page()])
        validate_semantics(self.ir)
        self.page = self.ir['pages'][0]
        self.elements = self.page['elements']

    def test_title_is_a_heading(self):
        first = self.elements[0]
        self.assertEqual(first['kind'], 'heading')
        self.assertEqual(first['style']['heading_level'], 1)
        self.assertTrue(first['style']['estimated'])
        self.assertTrue(all(e['kind'] != 'heading' for e in self.elements[1:]))

    def test_left_column_is_read_before_right_column(self):
        text = [e['text_raw'] for e in self.elements if e.get('attributes', {}).get('col_id')]
        joined = ' '.join(text)
        self.assertLess(joined.index('Cột trái dòng 3'), joined.index('Cột phải dòng 1'))
        cols = {e['attributes']['col_id'] for e in self.elements if e.get('attributes', {}).get('col_id')}
        self.assertEqual(cols, {'c1', 'c2'})
        self.assertEqual(len(self.page['columns']), 2)

    def test_figure_keeps_its_lines_and_place(self):
        kinds = [e['kind'] for e in self.elements]
        figure = self.elements[kinds.index('figure')]
        self.assertEqual(figure['image_ref']['artifact_id'], 'fig-1')
        self.assertEqual([l['text_raw'] for l in figure['lines']], ['chữ trong ảnh'])
        self.assertEqual(kinds[-1], 'paragraph')
        self.assertLess(kinds.index('figure'), len(kinds) - 1, 'figure sits before the closing line')
        self.assertNotIn('chữ trong ảnh', ' '.join(e['text_raw'] for e in self.elements if e['kind'] != 'figure'))

    def test_headings_off_keeps_paragraphs(self):
        result = layout_page()
        result['layout'] = {}
        ir = build_test_ir([result])
        self.assertNotIn('heading', [e['kind'] for e in ir['pages'][0]['elements']])


if __name__ == '__main__':
    unittest.main()
