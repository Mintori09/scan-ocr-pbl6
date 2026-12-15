"""Searchable PDF (US4 / T066, FR-008): the page image as the visible layer, plus an invisible text layer with one
string per recognized line, stretched to the line's box so selection and search land on the printed words.

Text is `text_corrected` when present, else `text_raw`. The font is embedded (Noto Sans, OFL, `assets/fonts/`): there is
no fallback to a system font, and a missing font file is an error, not a silent downgrade. Glyphs the font lacks are
dropped rather than written as .notdef. A failed page is printed from its original photo with no text layer."""
from __future__ import annotations

import io
import unicodedata
from pathlib import Path

import cv2
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .image_pdf import A4_WIDTH_IN, page_image

FONT_PATH = Path(__file__).resolve().parents[3] / 'assets' / 'fonts' / 'NotoSans-Regular.ttf'
PAGE_WIDTH_PT = A4_WIDTH_IN * 72
JPEG_QUALITY = 85
GLYPH_BASELINE = 0.2        # baseline sits this fraction of the line height above the box bottom
GLYPH_SIZE = 0.75           # font size as a fraction of the line height (ascender + descender fit the box)
TZ_RANGE = (10, 500)        # horizontal scaling limits, percent

_registered: dict[Path, str] = {}


def register_font(path: Path) -> str:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f'Thiếu font nhúng cho PDF tìm kiếm được: {path}')
    key = path.resolve()
    if key not in _registered:
        name = f'F03Font{len(_registered)}'
        pdfmetrics.registerFont(TTFont(name, str(key)))
        _registered[key] = name
    return _registered[key]


def _printable(text: str, glyphs) -> str:
    text = unicodedata.normalize('NFC', text)
    return ''.join(ch for ch in text if ord(ch) in glyphs)


def write_searchable_pdf(ir: dict, read_bytes, enhance=None, font_path: Path = FONT_PATH) -> tuple[bytes, dict]:
    """read_bytes(artifact_id) -> image bytes; enhance(BGR array) -> BGR array, or None to print pages as stored.
    -> (pdf bytes, {'pages', 'enhanced', 'text_lines', 'failed_pages': [1-based page numbers]})."""
    from ..pipeline import recognized_lines          # lazy: pipeline imports the export package
    pages = sorted(ir['pages'], key=lambda p: p['page_index'])
    if not pages:
        raise ValueError('tài liệu không có trang')
    font = register_font(font_path)
    glyphs = pdfmetrics.getFont(font).face.charToGlyph
    by_page: dict[int, list] = {}
    for found in recognized_lines(ir):
        by_page.setdefault(found['page_index'], []).append(found)

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pageCompression=0, invariant=1)     # plain content streams: inspectable, tiny
    enhanced = text_lines = 0
    failed_pages = []
    for page in pages:
        ready = page.get('status') != 'failed' and (page.get('selected') or {}).get('artifact_id')
        source = page['selected'] if ready else page['original']
        image = page_image(read_bytes(source['artifact_id']))
        if ready and enhance is not None:
            image = enhance(image)
            enhanced += 1
        if not ready:
            failed_pages.append(page['page_index'] + 1)
        height_px, width_px = image.shape[:2]
        pdf_w, pdf_h = PAGE_WIDTH_PT, PAGE_WIDTH_PT * height_px / width_px
        pdf.setPageSize((pdf_w, pdf_h))
        ok, jpeg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            raise ValueError('không mã hóa được ảnh trang')
        pdf.drawImage(ImageReader(io.BytesIO(jpeg.tobytes())), 0, 0, pdf_w, pdf_h)
        scale = pdf_w / (page.get('width_px') or width_px)           # IR boxes are in the reading page's pixels
        for found in (by_page.get(page['page_index'], []) if ready else []):
            text = _printable(found['text'] or '', glyphs)
            if not text.strip() or not found.get('bbox'):
                continue
            x0, y0, x1, y1 = (float(v) for v in found['bbox'])
            box_h, box_w = max((y1 - y0) * scale, 1.0), max((x1 - x0) * scale, 1.0)
            size = max(box_h * GLYPH_SIZE, 1.0)
            natural = pdfmetrics.stringWidth(text, font, size) or 1.0
            tz = min(max(box_w / natural * 100, TZ_RANGE[0]), TZ_RANGE[1])
            obj = pdf.beginText()
            obj.setTextRenderMode(3)                                  # invisible
            obj.setFont(font, size)
            obj.setHorizScale(tz)
            obj.setTextOrigin(x0 * scale, pdf_h - y1 * scale + GLYPH_BASELINE * box_h)
            obj.textOut(text)
            pdf.drawText(obj)
            text_lines += 1
        pdf.showPage()
    pdf.save()
    return buffer.getvalue(), {'pages': len(pages), 'enhanced': enhanced, 'text_lines': text_lines,
                               'failed_pages': failed_pages}
