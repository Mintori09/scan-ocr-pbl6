"""T057/T083 (table part): Word keeps tables as real, editable tables with merged cells, no text boxes."""
import io
import unittest
import zipfile

import docx

from scan_service.export.docx_writer import write_docx
from .test_ir_builder import build_test_ir, table_page


class DocxTableTests(unittest.TestCase):
    def setUp(self):
        self.ir = build_test_ir([table_page(confidence=0.2)], low_confidence_threshold=0.5)
        self.document = docx.Document(io.BytesIO(write_docx(self.ir, 0.5)))

    def test_table_has_grid_and_cell_text(self):
        self.assertEqual(len(self.document.tables), 1)
        table = self.document.tables[0]
        self.assertEqual((len(table.rows), len(table.columns)), (2, 3))
        self.assertEqual([table.cell(1, c).text for c in range(3)], ['1', '94', 'Xuất sắc'])

    def test_column_widths_follow_the_photo(self):
        """T094: columns get the share of the table width they have on the photo (200/300/300 px here), so a
        wide name column is not squeezed into an equal share and wrapped word by word."""
        table = self.document.tables[0]
        widths = [table.cell(1, c).width for c in range(3)]
        self.assertAlmostEqual(widths[0] / widths[1], 200 / 300, delta=0.05)
        self.assertAlmostEqual(widths[1] / widths[2], 1.0, delta=0.05)
        self.assertLessEqual(sum(widths), 6.3 * 914400)            # inside the 6.27 inch text width

    def test_wide_table_uses_smaller_type(self):
        """A table of 8 columns or more (a transcript) is set in 9 pt with narrow cell margins."""
        import copy
        ir = copy.deepcopy(self.ir)
        table = next(e for p in ir['pages'] for e in p['elements'] if e['kind'] == 'table')
        table['table']['cols'] = 8
        document = docx.Document(io.BytesIO(write_docx(ir, 0.5)))
        run = document.tables[0].cell(1, 1).paragraphs[0].runs[0]
        self.assertEqual(run.font.size.pt, 9)
        self.assertGreaterEqual(document.tables[0].cell(1, 7).width, 33 * 12700)
        normal = self.document.tables[0].cell(1, 1).paragraphs[0].runs[0]
        self.assertNotEqual(normal.font.size and normal.font.size.pt, 9)

    def test_course_code_fits_on_one_line_in_a_wide_table(self):
        """A 12-column transcript (photos 20-23): the narrow columns were all shrunk to 27 pt when the minimum
        pushed the table past the text width, and Word broke the code '1022970' into '10229 / 70'. A column is
        now at least as wide as its longest word, and the room is taken from the wide columns only."""
        from scan_service.export.docx_writer import TEXT_WIDTH_PT, DENSE_PT, DENSE_MARGIN_PT, _column_widths
        px = [30, 70, 300] + [30] * 9                           # TT, code, course name, 9 score columns
        edges = [sum(px[:i]) for i in range(13)]
        cells = [{'row': 0, 'col': c, 'rowspan': 1, 'colspan': 1, 'bbox': [edges[c], 0, edges[c + 1], 40],
                  'text_raw': '8.0'} for c in range(12)]
        cells[1]['text_raw'] = '1022970'
        cells[0]['text_raw'], cells[0]['header'] = 'TT', True          # bold capitals are wider than digits
        cells[3]['text_raw'], cells[3]['header'] = 'PHỤ', True
        widths = _column_widths({'rows': 1, 'cols': 12, 'cells': cells}, DENSE_PT, DENSE_MARGIN_PT)
        self.assertGreaterEqual(widths[0], 2 * 0.75 * 1.1 * DENSE_PT + 2 * DENSE_MARGIN_PT, "'TT' is not broken")
        self.assertGreaterEqual(widths[3], 3 * 0.75 * 1.1 * DENSE_PT + 2 * DENSE_MARGIN_PT, "'PHỤ' is not broken")
        need = 7 * 0.5 * DENSE_PT + 2 * DENSE_MARGIN_PT        # seven digits are half an em each in Times
        self.assertGreaterEqual(widths[1], need)
        self.assertGreaterEqual(min(widths), 3 * 0.5 * DENSE_PT + 2 * DENSE_MARGIN_PT, "'8.0' fits as well")
        self.assertLessEqual(sum(widths), TEXT_WIDTH_PT + 0.01)
        self.assertEqual(max(widths), widths[2], 'the name column gives up the room and stays the widest')

    def test_merged_cell_spans_the_row(self):
        table = self.document.tables[0]
        self.assertIs(table.cell(0, 0)._tc, table.cell(0, 2)._tc)
        self.assertEqual(table.cell(0, 0).text, 'Năm học 2023 - 2024')

    def test_paragraphs_around_the_table_keep_order(self):
        body = self.document.element.body
        kinds = [child.tag.split('}')[1] for child in body if child.tag.split('}')[1] in ('p', 'tbl')]
        texts = [p.text for p in self.document.paragraphs]
        self.assertEqual(kinds[:3], ['p', 'tbl', 'p'])
        self.assertEqual(texts[0], 'Kết quả quá trình rèn luyện:')
        self.assertEqual(texts[1], 'Đà Nẵng, ngày 29 tháng 08 năm 2025')

    def test_low_confidence_cell_is_highlighted(self):
        run = self.document.tables[0].cell(1, 1).paragraphs[0].runs[0]
        self.assertIsNotNone(run.font.highlight_color)

    def test_no_text_boxes(self):
        xml = zipfile.ZipFile(io.BytesIO(write_docx(self.ir))).read('word/document.xml').decode('utf-8')
        for tag in ('w:txbxContent', 'wp:anchor', 'v:textbox', 'w:framePr', 'wps:txbx'):
            self.assertNotIn(tag, xml)



PNG_1x1 = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8ffff3f0005fe02fea7d6a4c90000000049454e44ae426082')


class DocxLayoutTests(unittest.TestCase):
    """US3-AS2/AS3: headings as Word headings, a two-column section, an inline picture between paragraphs."""

    def setUp(self):
        from .test_ir_builder import layout_page
        self.ir = build_test_ir([layout_page()])
        self.data = write_docx(self.ir, images=lambda artifact_id: PNG_1x1)
        self.document = docx.Document(io.BytesIO(self.data))
        self.xml = zipfile.ZipFile(io.BytesIO(self.data)).read('word/document.xml').decode('utf-8')

    def test_heading_style(self):
        first = self.document.paragraphs[0]
        self.assertEqual(first.style.name, 'Heading 1')
        self.assertEqual(first.text, 'THƯ ĐỀ ĐẠT NGUYỆN VỌNG')

    def test_two_column_section_left_then_right(self):
        self.assertIn('w:num="2"', self.xml)
        self.assertIn('w:type="column"', self.xml)
        text = '\n'.join(p.text for p in self.document.paragraphs)
        self.assertLess(text.index('Cột trái dòng 3'), text.index('Cột phải dòng 1'))
        self.assertGreaterEqual(len(self.document.sections), 3, 'one column, two columns, back to one')

    def test_inline_picture_between_paragraphs(self):
        self.assertIn('wp:inline', self.xml)
        self.assertNotIn('wp:anchor', self.xml)
        self.assertLess(self.xml.index('Cột phải dòng 3'), self.xml.index('wp:inline'))
        self.assertLess(self.xml.index('wp:inline'), self.xml.index('Đà Nẵng, ngày 29'))
        self.assertNotIn('chữ trong ảnh', self.xml)

    def test_missing_image_bytes_leave_a_visible_placeholder(self):
        document = docx.Document(io.BytesIO(write_docx(self.ir)))
        self.assertIn('[Hình]', '\n'.join(p.text for p in document.paragraphs))


if __name__ == '__main__':
    unittest.main()
