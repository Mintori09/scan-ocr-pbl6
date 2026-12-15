"""US4 / T064: searchable PDF = the page image with an invisible text layer placed on each recognized line
(FR-008, export_files.pdf_kind = searchable). No model is loaded; the enhancement is a stand-in function.

There is no PDF text extractor in the locked environment, so `extract_text` below reads the writer's own output:
page content streams (written uncompressed) plus the /ToUnicode map of each embedded font subset."""
import io
import re
import unicodedata
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from scan_service.api import export_problem
from scan_service.export.pdf_writer import FONT_PATH, write_searchable_pdf
from scan_service.pipeline import Processor
from scan_service.store import Store

from .support import temp_settings

PAGE_W, PAGE_H = 400, 566


def png(color=(255, 255, 255), size=(PAGE_W, PAGE_H)):
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


def line(line_id, bbox, text, corrected=None):
    out = {'line_id': line_id, 'bbox': bbox, 'text_raw': text, 'confidence': 0.9}
    if corrected is not None:
        out['text_corrected'] = corrected
    return out


def page(index, lines, status='ready', width=PAGE_W, height=PAGE_H):
    return {'page_index': index, 'status': status, 'width_px': width, 'height_px': height,
            'selected': {'artifact_id': f's{index}'}, 'original': {'artifact_id': f'o{index}'},
            'elements': [{'element_id': f'p{index}', 'kind': 'paragraph', 'lines': lines}] if lines else []}


def blobs(n):
    out = {}
    for i in range(n):
        out[f's{i}'] = png((230, 230, 230))
        out[f'o{i}'] = png((120, 120, 120), (300, 400))
    return out


def objects(pdf):
    return {int(m.group(1)): m.group(2) for m in re.finditer(rb'(\d+) 0 obj(.*?)endobj', pdf, re.S)}


def unescape(raw: bytes) -> bytes:
    out, i = bytearray(), 0
    while i < len(raw):
        if raw[i:i + 1] == b'\\':
            nxt = raw[i + 1:i + 2]
            octal = re.match(rb'[0-7]{1,3}', raw[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8))
                i += 1 + len(octal.group(0))
            else:
                out += {b'n': b'\n', b'r': b'\r', b't': b'\t'}.get(nxt, nxt)
                i += 2
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


def to_unicode_maps(pdf):
    objs = objects(pdf)
    cmaps = {}
    for num, body in objs.items():
        if b'beginbfchar' in body:
            cmaps[num] = {int(c, 16): chr(int(u, 16)) for c, u in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', body)
                          if int(u, 16)}
    fonts = {}
    for num, body in objs.items():
        match = re.search(rb'/ToUnicode (\d+) 0 R', body)
        if match and b'/Type /Font' in body:
            fonts[num] = cmaps[int(match.group(1))]
    return objs, fonts


def pages_in_order(pdf):
    objs = objects(pdf)
    pages_obj = next(b for b in objs.values() if re.search(rb'/Type\s*/Pages\b', b))
    return [int(n) for n in re.findall(rb'(\d+) 0 R', re.search(rb'/Kids\s*\[(.*?)\]', pages_obj, re.S).group(1))]


def page_content(pdf, page_obj):
    """-> (content stream bytes, {font resource name: ToUnicode map})."""
    objs, fonts = to_unicode_maps(pdf)
    body = objs[page_obj]
    contents = objs[int(re.search(rb'/Contents (\d+) 0 R', body).group(1))]
    stream = contents.split(b'stream', 1)[1].rsplit(b'endstream', 1)[0]
    res = re.search(rb'/Resources (\d+) 0 R', body)
    res_body = objs[int(res.group(1))] if res else body
    font_dict = re.search(rb'/Font\s*(\d+) 0 R', res_body)
    font_body = objs[int(font_dict.group(1))] if font_dict else res_body
    names = {m.group(1).decode(): fonts[int(m.group(2))] for m in re.finditer(rb'/([\w+]+) (\d+) 0 R', font_body)
             if int(m.group(2)) in fonts}
    return stream, names


def extract_text(pdf):
    """Text per page in page order, one string per Tj."""
    result = []
    for page_obj in pages_in_order(pdf):
        stream, names = page_content(pdf, page_obj)
        current, texts = None, []
        for m in re.finditer(rb'/([\w+]+) [\d.]+ Tf|\(((?:\\.|[^\\)])*)\) Tj', stream):
            if m.group(1):
                current = names.get(m.group(1).decode())
            else:
                texts.append(''.join(current.get(b, '') for b in unescape(m.group(2))))
        result.append(texts)
    return result


class SearchablePdfTests(unittest.TestCase):
    def test_font_asset_is_shipped(self):
        self.assertTrue(Path(FONT_PATH).is_file())

    def test_one_page_per_page_in_order_with_vietnamese_text_findable(self):
        ir = {'pages': [page(1, [line('b1', [20, 40, 380, 70], 'Trang hai: Hoàn tất')]),
                        page(0, [line('a1', [20, 40, 380, 70], 'Tiếng Việt có dấu'),
                                 line('a2', [20, 90, 380, 120], 'Đường Nguyễn Huệ, Quận 1')])]}
        data, info = write_searchable_pdf(ir, blobs(2).__getitem__)
        self.assertTrue(data.startswith(b'%PDF'))
        text = extract_text(data)
        self.assertEqual(len(text), 2)
        self.assertEqual(text[0], ['Tiếng Việt có dấu', 'Đường Nguyễn Huệ, Quận 1'])
        self.assertEqual(text[1], ['Trang hai: Hoàn tất'])
        self.assertEqual((info['pages'], info['text_lines'], info['failed_pages']), (2, 3, []))

    def test_corrected_text_wins_and_raw_is_not_written_over_it(self):
        ir = {'pages': [page(0, [line('l1', [20, 40, 380, 70], 'Ngày lám việc', corrected='Ngày làm việc')])]}
        data, _ = write_searchable_pdf(ir, blobs(1).__getitem__)
        self.assertEqual(extract_text(data), [['Ngày làm việc']])

    def test_text_is_invisible_and_font_is_embedded(self):
        ir = {'pages': [page(0, [line('l1', [20, 40, 380, 70], 'Xin chào')])]}
        data, _ = write_searchable_pdf(ir, blobs(1).__getitem__)
        stream, _names = page_content(data, pages_in_order(data)[0])
        self.assertIn(b'3 Tr', stream)
        self.assertIn(b'/FontFile2', data)
        self.assertIn(b'/Subtype /Image', data)

    def test_text_sits_on_its_line_box(self):
        ir = {'pages': [page(0, [line('l1', [40, 100, 360, 140], 'Tiếng Việt có dấu')])]}
        data, _ = write_searchable_pdf(ir, blobs(1).__getitem__)
        stream, _ = page_content(data, pages_in_order(data)[0])
        width_pt = float(re.search(rb'/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)', data).group(1))
        height_pt = float(re.search(rb'/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)', data).group(2))
        scale = width_pt / PAGE_W
        x, y = (float(v) for v in re.findall(rb'1 0 0 1 ([\d.]+) ([\d.]+) Tm', stream)[-1])
        self.assertAlmostEqual(x, 40 * scale, delta=0.5)
        self.assertGreater(y, height_pt - 140 * scale)       # baseline inside the box: above its bottom edge
        self.assertLess(y, height_pt - 100 * scale)          # and below its top edge
        # horizontal scaling stretches the string to the box width
        tz = float(re.search(rb'([\d.]+) Tz', stream).group(1))
        self.assertGreater(tz, 10)

    def test_text_follows_the_ir_page_not_the_enhanced_image_size(self):
        ir = {'pages': [page(0, [line('l1', [40, 100, 360, 140], 'Chào')])]}
        small, _ = write_searchable_pdf(ir, blobs(1).__getitem__)
        data, info = write_searchable_pdf(ir, blobs(1).__getitem__,
                                          lambda img: np.zeros((img.shape[0] * 2, img.shape[1] * 2, 3), np.uint8))
        self.assertEqual(info['enhanced'], 1)
        pick = lambda pdf: re.findall(rb'1 0 0 1 ([\d.]+) ([\d.]+) Tm', page_content(pdf, pages_in_order(pdf)[0])[0])[-1]
        self.assertEqual(pick(data), pick(small))

    def test_failed_page_is_printed_from_the_original_without_text_and_reported(self):
        ir = {'pages': [page(0, [line('l1', [20, 40, 380, 70], 'Trang một')]),
                        page(1, [], status='failed', width=300, height=400),
                        page(2, [line('c1', [20, 40, 380, 70], 'Trang ba')])]}
        data, info = write_searchable_pdf(ir, blobs(3).__getitem__)
        text = extract_text(data)
        self.assertEqual([len(t) for t in text], [1, 0, 1])
        self.assertEqual(info['failed_pages'], [2])           # 1-based, as in the app's messages
        self.assertEqual(info['pages'], 3)

    def test_table_cell_lines_are_searchable_too(self):
        cell = {'row': 0, 'col': 0, 'rowspan': 1, 'colspan': 1, 'bbox': [20, 40, 200, 80],
                'lines': [line('t1', [20, 40, 200, 80], 'Họ và tên')]}
        pg = page(0, [])
        pg['elements'] = [{'element_id': 't', 'kind': 'table', 'table': {'rows': 1, 'cols': 1, 'cells': [cell]}}]
        data, info = write_searchable_pdf({'pages': [pg]}, blobs(1).__getitem__)
        self.assertEqual(extract_text(data), [['Họ và tên']])
        self.assertEqual(info['text_lines'], 1)

    def test_empty_lines_and_glyphs_the_font_lacks_are_not_written(self):
        ir = {'pages': [page(0, [line('l1', [20, 40, 380, 70], '   '),
                                 line('l2', [20, 90, 380, 120], 'Chào 漢字 bạn'),
                                 line('l3', [20, 140, 380, 170], unicodedata.normalize('NFD', 'Việt'))])]}
        data, info = write_searchable_pdf(ir, blobs(1).__getitem__)
        self.assertEqual(extract_text(data), [['Chào  bạn', 'Việt']])     # decomposed input comes out as NFC
        self.assertEqual(info['text_lines'], 2)

    def test_text_survives_the_font_subset_split_beyond_128_glyphs(self):
        letters = ('aàáảãạăằắẳẵặâầấẩẫậeèéẻẽẹêềếểễệiìíỉĩịoòóỏõọôồốổỗộơờớởỡợuùúủũụưừứửữựyỳýỷỹỵd'
                   'AÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬEÈÉẺẼẸÊỀẾỂỄỆIÌÍỈĨỊOÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢUÙÚỦŨỤƯỪỨỬỮỰYỲÝỶỸỴĐđ0123456789')
        self.assertGreater(len(set(letters)), 128)
        ir = {'pages': [page(0, [line('l1', [10, 20, 390, 50], letters[:80]), line('l2', [10, 60, 390, 90], letters[80:])])]}
        data, _ = write_searchable_pdf(ir, blobs(1).__getitem__)
        self.assertEqual(extract_text(data), [[letters[:80], letters[80:]]])

    def test_no_pages_and_a_missing_font_are_refused(self):
        with self.assertRaises(ValueError):
            write_searchable_pdf({'pages': []}, blobs(1).__getitem__)
        with self.assertRaises(FileNotFoundError):
            write_searchable_pdf({'pages': [page(0, [])]}, blobs(1).__getitem__, font_path=Path('no/such/font.ttf'))


class SearchableExportTests(unittest.TestCase):
    def test_export_request_accepts_searchable_and_still_refuses_unknown_kinds(self):
        self.assertIsNone(export_problem('pdf', 'editable', 'searchable'))
        self.assertIsNone(export_problem('pdf', 'high_fidelity', 'searchable'))
        self.assertIsNone(export_problem('pdf', 'editable', 'image'))
        self.assertIsNotNone(export_problem('pdf', 'editable', 'scanned'))
        self.assertIsNotNone(export_problem('pdf', 'editable', None))
        self.assertIsNotNone(export_problem('docx', 'editable', 'searchable'))

    def test_searchable_pdf_export_job_stores_a_findable_pdf(self):
        settings, _ = temp_settings(profile_overrides={'scan': {'enhance': 'raw'}})
        store = Store(settings)
        full = settings.profile()
        proc = Processor(store, settings, {}, full, store.ensure_profile(full))
        user = {'id': store.create_user()}
        doc = store.create_document(user['id'], 'Scan')
        ok = store.put_artifact(doc['id'], 'selected', png((210, 210, 210)), 'image/png', PAGE_W, PAGE_H)
        bad = store.put_artifact(doc['id'], 'original', png((90, 90, 90), (300, 400)), 'image/png', 300, 400)
        good_page = page(0, [line('l1', [20, 40, 380, 70], 'Hồ sơ đăng ký học bổng')])
        good_page['selected'], good_page['original'] = {'artifact_id': ok['id']}, {'artifact_id': ok['id']}
        bad_page = page(1, [], status='failed', width=300, height=400)
        bad_page['selected'] = bad_page['original'] = {'artifact_id': bad['id']}
        job = store.create_job(doc['id'], user['id'], 'process', {})
        revision = store.create_revision(doc['id'], job['id'], {'pages': [good_page, bad_page]}, user['id'])
        export_job = store.create_job(doc['id'], user['id'], 'export',
                                      {'revision_id': revision['id'], 'format': 'pdf', 'mode': 'editable',
                                       'pdf_kind': 'searchable', 'allow_partial': True})
        out = proc.export(export_job, None)
        self.assertEqual(out['status'], 'SUCCEEDED')
        self.assertTrue(any('2' in w for w in out['warnings']), 'the failed page is named in the warnings')
        export = store.get_export(out['output_id'])
        self.assertEqual((export['format'], export['pdf_kind']), ('pdf', 'searchable'))
        self.assertEqual(export['diagnostics']['writer'], 'pdf_writer.v1')
        self.assertEqual((export['diagnostics']['text_lines'], export['diagnostics']['failed_pages']), (1, [2]))
        stored = store.get_artifact(export['artifact_id'])
        self.assertEqual(stored['mime'], 'application/pdf')
        self.assertEqual(extract_text(store.read_artifact(stored['id'])), [['Hồ sơ đăng ký học bổng'], []])


if __name__ == '__main__':
    unittest.main()
