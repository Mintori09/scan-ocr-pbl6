"""T095: verified post-correction of VietOCR text (text_raw kept; text_corrected filled)."""
import unittest

import numpy as np

from scan_service import text_fix
from scan_service.ir_builder import build_page


class PhraseTests(unittest.TestCase):
    def test_fixed_phrase_gets_its_marks_back(self):
        self.assertEqual(text_fix.correct_line('CỆNG HÒA XÁ HỆI CHỦ NGHĨA VIỆT NAM'),
                         'CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM')
        self.assertEqual(text_fix.correct_line('TL. HIỆU TRƯỚNG'), 'TL. HIỆU TRƯỞNG')
        self.assertEqual(text_fix.correct_line('Thành phố Đà Nẳng'), 'Thành phố Đà Nẵng')
        self.assertEqual(text_fix.correct_line('Đà Nẫng, ngày 29 tháng 08 năm 2025'),
                         'Đà Nẵng, ngày 29 tháng 08 năm 2025')

    def test_case_of_each_word_is_kept(self):
        self.assertEqual(text_fix.correct_line('Đại học đà năng'), 'Đại học đà nẵng')
        self.assertEqual(text_fix.correct_line('KT. TRƯỚNG PHONG'), 'KT. TRƯỞNG PHÒNG')

    def test_words_split_by_punctuation_are_not_a_phrase(self):
        self.assertEqual(text_fix.correct_line('khoa học, kỹ thuật'), 'khoa học, kỹ thuật')

    def test_other_words_with_the_same_letters_are_left(self):
        self.assertEqual(text_fix.correct_line('máy đa năng'), 'máy đa năng')
        self.assertEqual(text_fix.correct_line('nhớ học kỹ bài'), 'nhớ học kỹ bài')


class CaseTests(unittest.TestCase):
    def test_lower_marked_letter_inside_a_capital_word(self):
        self.assertEqual(text_fix.correct_line('NGUYỄN THÁI NGọC'), 'NGUYỄN THÁI NGỌC')

    def test_acronyms_with_plain_lower_letters_stay(self):
        for word in ('IPAs', 'NVMe', 'TTr-CNTT', 'HCOONa', 'DịCh'):
            self.assertEqual(text_fix.correct_line(word), word)


class PunctuationTests(unittest.TestCase):
    def test_question_marks_around_a_name_are_quotes(self):
        self.assertEqual(text_fix.correct_line('Học bổng ?SCG Sharing The Dream? - Năm 2026'),
                         'Học bổng “SCG Sharing The Dream” - Năm 2026')

    def test_real_question_mark_stays(self):
        self.assertEqual(text_fix.correct_line('Bạn khỏe không?'), 'Bạn khỏe không?')

    def test_runs_of_dashes_between_words_become_one(self):
        self.assertEqual(text_fix.correct_line('Bách khoa --- Đại học'), 'Bách khoa - Đại học')
        self.assertEqual(text_fix.correct_line('Bách khoa -. Đại học'), 'Bách khoa - Đại học')
        self.assertEqual(text_fix.correct_line('Điện-Từ-Quang 2023 - 2024'), 'Điện-Từ-Quang 2023 - 2024')


class RepeatTests(unittest.TestCase):
    """VietOCR stutter: a phrase read again and again. Vietnamese reduplication and code stay untouched."""

    def test_three_or_more_identical_words_collapse(self):
        self.assertEqual(text_fix.correct_line('hình thành một một một một trường'), 'hình thành một trường')
        self.assertEqual(text_fix.correct_line('hoàn toàn toàn toàn'), 'hoàn toàn')

    def test_double_phrase_of_two_or_more_words_collapses(self):
        self.assertEqual(text_fix.correct_line('Bảng 2: Bảng 2: Bảng danh sách'), 'Bảng 2: Bảng danh sách')
        self.assertEqual(text_fix.correct_line('chuyên biệt chuyên biệt cho'), 'chuyên biệt cho')

    def test_double_single_word_is_kept_because_vietnamese_reduplicates(self):
        for text in ('dần dần', 'mãi mãi tốt', 'từng từng bước'):
            self.assertEqual(text_fix.correct_line(text), text)

    def test_code_numbers_and_one_letter_words_are_untouched(self):
        for text in ('an() an()', 'x = x = x = 1;', '1 1 1 1', 'cin >> m >> m >> m;', 'a a a'):
            self.assertEqual(text_fix.correct_line(text), text)


class IrTests(unittest.TestCase):
    def page(self, enabled):
        return {'page_id': 'p', 'page_index': 0, 'status': 'ready', 'width': 1000, 'height': 1000,
                'source_width': 1000, 'source_height': 1000,
                'original': {'artifact_id': 'a', 'sha256': '0' * 64, 'mime': 'image/png'},
                'selected': {'artifact_id': 'b', 'sha256': '0' * 64, 'mime': 'image/png'},
                'matrix': np.eye(3).tolist(), 'warnings': [], 'text_fix': enabled,
                'lines': [{'bbox': [100, 100, 600, 140], 'text': 'TL. HIỆU TRƯỚNG', 'confidence': 0.9}]}

    def test_raw_text_is_kept_and_the_fix_is_text_corrected(self):
        element = build_page(self.page(True))['elements'][0]
        self.assertEqual(element['text_raw'], 'TL. HIỆU TRƯỚNG')
        self.assertEqual(element['text_corrected'], 'TL. HIỆU TRƯỞNG')
        self.assertEqual(element['lines'][0]['text_raw'], 'TL. HIỆU TRƯỚNG')

    def test_off_leaves_text_corrected_empty(self):
        self.assertIsNone(build_page(self.page(False))['elements'][0]['text_corrected'])


class DocxTests(unittest.TestCase):
    def test_word_shows_the_corrected_text(self):
        import io
        from docx import Document
        from scan_service.export.docx_writer import write_docx
        page = build_page(IrTests.page(None, True))
        ir = {'pages': [page], 'page_order': [page['page_id']]}
        text = '\n'.join(p.text for p in Document(io.BytesIO(write_docx(ir))).paragraphs)
        self.assertIn('TL. HIỆU TRƯỞNG', text)
        self.assertNotIn('TRƯỚNG', text)

    def test_edited_text_is_printed_and_keeps_the_low_confidence_mark(self):
        import io
        from docx import Document
        from docx.enum.text import WD_COLOR_INDEX
        from scan_service.export.docx_writer import write_docx
        page = build_page(IrTests.page(None, True), low_confidence_threshold=0.95)
        page['elements'][0]['text_corrected'] = 'TL. HIỆU TRƯỞNG TRƯỜNG'          # edited by hand in review
        ir = {'pages': [page], 'page_order': [page['page_id']]}
        runs = [r for p in Document(io.BytesIO(write_docx(ir))).paragraphs for r in p.runs if r.text.strip()]
        self.assertEqual([r.text for r in runs], ['TL. HIỆU TRƯỞNG TRƯỜNG'])
        self.assertEqual(runs[0].font.highlight_color, WD_COLOR_INDEX.YELLOW)


if __name__ == '__main__':
    unittest.main()
