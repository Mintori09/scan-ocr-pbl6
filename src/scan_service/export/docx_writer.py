"""Editable (reflow) DOCX from DocumentIR (FR-007, FR-015 option A): paragraphs as runs, tables as Word
tables with merged cells (US3-a), headings as Word headings, two-column bands as two-column sections and
figures as inline pictures (US3-b), no text boxes.

Font conventions follow src/layout_doc.build_docx (Times New Roman with eastAsia/cs mapping, A4);
that file is not modified.
"""
from __future__ import annotations

import io
import unicodedata

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from layout_doc import A4

from ..text_fix import correct_line

FONT = 'Times New Roman'
BODY_PT = 12
TEXT_WIDTH_PT = A4[0] - 2 * 72                # A4 width minus the 1-inch margins set below


CODE_FONT = 'Courier New'           # code blocks (T104)


def _font(run_or_style, size=BODY_PT, family=FONT):
    run_or_style.font.name = family
    run_or_style.font.size = Pt(size)
    fonts = run_or_style._element.get_or_add_rPr().get_or_add_rFonts()
    for attr in ('w:ascii', 'w:hAnsi', 'w:eastAsia', 'w:cs'):
        fonts.set(qn(attr), family)


def _shown(item):
    """The lines to print for an element or cell: its text_corrected (T095) when there is one, still one run per
    line so low-confidence lines keep their highlight; an edited text that no longer maps to the lines is one run."""
    lines = item.get('lines') or ([{'line_id': None, 'text_raw': item['text_raw'], 'confidence': None}]
                                  if item.get('text_raw') else [])
    fixed = item.get('text_corrected')
    if fixed is None or not lines:
        return lines
    pieces = [correct_line(l['text_raw']) for l in lines]
    if ' '.join(pieces) == fixed:
        return [dict(l, text_raw=p) for l, p in zip(lines, pieces)]
    scores = [l['confidence'] for l in lines if l['confidence'] is not None]
    return [{'line_id': None, 'text_raw': fixed, 'confidence': min(scores) if scores else None,
             'line_ids': [l['line_id'] for l in lines]}]


def _code_indents(lines):
    """Leading spaces per line of a code block (T104): how far right of the block's leftmost line it starts, in
    monospace letter widths measured on the photo (median line width over its length)."""
    boxed = [l for l in lines if l.get('bbox') and l['text_raw'].strip()]
    if len(boxed) != len(lines) or not boxed:
        return [0] * len(lines)
    import statistics
    letter = statistics.median((l['bbox'][2] - l['bbox'][0]) / len(l['text_raw'].strip()) for l in boxed)
    left = min(l['bbox'][0] for l in boxed)
    return [max(0, round((l['bbox'][0] - left) / letter)) if letter > 0 else 0 for l in boxed]


def _runs(paragraph, lines, flagged, low_confidence_threshold, keep_lines=False, size=BODY_PT):
    """One run per line, joined by spaces (Word reflows); low-confidence lines are highlighted (FR-009). A code
    block (keep_lines) keeps its lines: a line break between them, monospace, each line indented as on the photo."""
    indents = _code_indents(lines) if keep_lines else [0] * len(lines)
    for index, line in enumerate(lines):
        text = unicodedata.normalize('NFC', line['text_raw'])
        if keep_lines:
            text = ' ' * indents[index] + text.strip()
        elif index < len(lines) - 1:
            text += ' '
        run = paragraph.add_run(text)
        if keep_lines:
            _font(run, size, family=CODE_FONT)
            if index < len(lines) - 1:
                run.add_break()
        else:
            _font(run, size)
        low = line['line_id'] in flagged or bool(flagged.intersection(line.get('line_ids', ()))) or (
            low_confidence_threshold is not None and line['confidence'] is not None
            and line['confidence'] < low_confidence_threshold)
        if low:
            run.font.highlight_color = WD_COLOR_INDEX.YELLOW


DENSE_COLUMNS = 8                 # a table with this many columns or more is set in smaller type ...
DENSE_PT = 9
DENSE_MARGIN_PT = 2               # ... with narrower cell margins (Word's default is 5.4 pt a side)
WORD_MARGIN_PT = 5.4
DIGIT_EM, UPPER_EM, LOWER_EM = 0.5, 0.75, 0.55   # Times New Roman advance widths, rounded up
BOLD_SCALE = 1.1                  # header cells are bold
LONGEST_WORD_EM = 6.0             # a longer "word" (a URL, a misread) may wrap rather than starve the others


def _word_em(word, bold):
    em = sum(DIGIT_EM if ch.isdigit() else UPPER_EM if ch.isupper() else LOWER_EM for ch in word)
    return min(LONGEST_WORD_EM, em * (BOLD_SCALE if bold else 1.0))


def _column_widths(grid, size=BODY_PT, margin=WORD_MARGIN_PT):
    """Column widths in pt: each column's share of the table on the photo (median width of its single-column
    cells), scaled to the text width; None when no cell gives a width (Word then splits evenly). A column is never
    narrower than its longest word (up to LONGEST_WORD_EM) at `size` plus the cell margins, so a course code such
    as 1022970 or a bold header 'TT' stays on one line; the room comes out of the columns wider than their minimum."""
    import statistics
    measured, longest = {}, {}
    for cell in grid['cells']:
        if cell['colspan'] != 1:
            continue
        if cell.get('bbox'):
            measured.setdefault(cell['col'], []).append(cell['bbox'][2] - cell['bbox'][0])
        words = ' '.join(line['text_raw'] for line in _shown(cell)).split()
        longest[cell['col']] = max([longest.get(cell['col'], LOWER_EM)] +
                                   [_word_em(w, bool(cell.get('header'))) for w in words])
    if not measured:
        return None
    known = {c: statistics.median(v) for c, v in measured.items()}
    fallback = statistics.median(known.values())
    raw = [max(1.0, known.get(c, fallback)) for c in range(grid['cols'])]
    floor = [longest.get(c, LOWER_EM) * size + 2 * margin for c in range(grid['cols'])]
    if sum(floor) >= TEXT_WIDTH_PT:                         # cannot all fit: share the width by the minimums
        return [f * TEXT_WIDTH_PT / sum(floor) for f in floor]
    widths = [w * TEXT_WIDTH_PT / sum(raw) for w in raw]
    while True:                                             # raise columns below their floor, shrink the rest
        low = [c for c, w in enumerate(widths) if w < floor[c] - 1e-6]
        if not low:
            return widths
        for c in low:
            widths[c] = floor[c]
        free = [c for c, w in enumerate(widths) if w > floor[c] + 1e-6]
        excess = sum(widths) - TEXT_WIDTH_PT
        share = sum(widths[c] for c in free)
        for c in free:
            widths[c] -= excess * widths[c] / share


def table_blocks(ir: dict) -> list:
    """APP-TABLE-01: every table as the Word file lays it out (column widths, type size, printed text), for the
    app's text view. line_ids tie each cell to the recognized lines."""
    out = []
    for page in ir['pages']:
        for element in page.get('elements') or []:
            grid = element.get('table') if element.get('kind') == 'table' else None
            if not grid:
                continue
            dense = grid['cols'] >= DENSE_COLUMNS
            widths = _column_widths(grid, DENSE_PT, DENSE_MARGIN_PT) if dense else _column_widths(grid)
            out.append({
                'page_index': page['page_index'], 'rows': grid['rows'], 'cols': grid['cols'],
                'font_pt': DENSE_PT if dense else BODY_PT,
                'col_widths': [round(w, 2) for w in widths or [TEXT_WIDTH_PT / grid['cols']] * grid['cols']],
                'cells': [{'row': c['row'], 'col': c['col'], 'rowspan': c['rowspan'], 'colspan': c['colspan'],
                           'header': bool(c.get('header')),
                           'text': unicodedata.normalize('NFC', ' '.join(l['text_raw'] for l in _shown(c))),
                           'line_ids': [l['line_id'] for l in c.get('lines') or []]} for c in grid['cells']]})
    return out


def _table(document, element, flagged, low_confidence_threshold):
    """Real Word table (US3-AS1): merged cells via Word merges, header row repeats on a new page."""
    grid = element['table']
    table = document.add_table(rows=grid['rows'], cols=grid['cols'])
    table.style = 'Table Grid'
    dense = grid['cols'] >= DENSE_COLUMNS
    if dense:
        margins = OxmlElement('w:tblCellMar')
        for side in ('left', 'right'):
            edge = OxmlElement(f'w:{side}')
            edge.set(qn('w:w'), str(DENSE_MARGIN_PT * 20))
            edge.set(qn('w:type'), 'dxa')
            margins.append(edge)
        table._tbl.tblPr.append(margins)
    widths = _column_widths(grid, DENSE_PT, DENSE_MARGIN_PT) if dense else _column_widths(grid)
    if widths:
        table.autofit = False
        for r in range(grid['rows']):
            for c in range(grid['cols']):
                table.cell(r, c).width = Pt(widths[c])
    for cell in grid['cells']:
        target = table.cell(cell['row'], cell['col'])
        if cell['rowspan'] > 1 or cell['colspan'] > 1:
            target = target.merge(table.cell(cell['row'] + cell['rowspan'] - 1, cell['col'] + cell['colspan'] - 1))
        paragraph = target.paragraphs[0]
        _runs(paragraph, _shown(cell), flagged, low_confidence_threshold)
        for run in paragraph.runs:
            run.bold = bool(cell['header'])
            if dense:
                _font(run, DENSE_PT)
    if any(cell['header'] for cell in grid['cells']):
        row_pr = table.rows[0]._tr.get_or_add_trPr()
        header = OxmlElement('w:tblHeader')
        header.set(qn('w:val'), 'true')
        row_pr.append(header)


HEADING_PT = {1: 16, 2: 14}
ALIGN = {'left': WD_ALIGN_PARAGRAPH.LEFT, 'center': WD_ALIGN_PARAGRAPH.CENTER, 'right': WD_ALIGN_PARAGRAPH.RIGHT,
         'justify': WD_ALIGN_PARAGRAPH.JUSTIFY}
RUNNING = ('header', 'footer', 'page_number')       # T102: kept out of the body, in the page's header / footer


def _layout(paragraph, element):
    """T103: alignment and indents measured on the photo (style.alignment, indent_pt, first_line_indent_pt); an
    element without them keeps Word's default (left, no indent)."""
    style = element.get('style') or {}
    if style.get('alignment') in ALIGN:
        paragraph.alignment = ALIGN[style['alignment']]
    if style.get('indent_pt'):
        paragraph.paragraph_format.left_indent = Pt(min(style['indent_pt'], TEXT_WIDTH_PT * 0.8))
    if style.get('first_line_indent_pt'):
        paragraph.paragraph_format.first_line_indent = Pt(min(style['first_line_indent_pt'], TEXT_WIDTH_PT * 0.5))
    if style.get('right_indent_pt'):
        paragraph.paragraph_format.right_indent = Pt(min(style['right_indent_pt'], TEXT_WIDTH_PT * 0.8))
    for key, attr in (('spacing_before_pt', 'space_before'), ('spacing_after_pt', 'space_after')):
        if style.get(key) is not None:
            setattr(paragraph.paragraph_format, attr, Pt(style[key]))


def _running(section, elements, flagged, low_confidence_threshold):
    """This page's running header / footer (its own, not the previous page's)."""
    for part, kinds in ((section.header, ('header',)), (section.footer, ('footer', 'page_number'))):
        part.is_linked_to_previous = False
        first = True
        for element in elements:
            if element['kind'] not in kinds:
                continue
            paragraph = part.paragraphs[0] if first and part.paragraphs else part.add_paragraph()
            first = False
            _runs(paragraph, _shown(element), flagged, low_confidence_threshold)
            _layout(paragraph, element)


def _heading(document, element, flagged, low_confidence_threshold):
    """Word heading style (navigation pane, table of contents) in the document font, black."""
    level = min(9, max(1, (element.get('style') or {}).get('heading_level') or 2))
    paragraph = document.add_paragraph(style=f'Heading {level}')
    _runs(paragraph, _shown(element), flagged, low_confidence_threshold)
    _layout(paragraph, element)
    for run in paragraph.runs:
        _font(run, (element.get('style') or {}).get('size_pt') or HEADING_PT.get(level, 12))
        run.bold = True
        run.font.color.rgb = RGBColor(0, 0, 0)


def _columns(section, count):
    cols = section._sectPr.find(qn('w:cols'))
    if cols is None:
        cols = OxmlElement('w:cols')
        section._sectPr.append(cols)
    cols.set(qn('w:num'), str(count))
    cols.set(qn('w:space'), '720')


def _figure(document, element, page_width_px, images):
    """Inline picture (no anchor, no text box), scaled to the share of the page width it had on the photo."""
    data = None
    if images is not None:
        try:
            data = images(element['image_ref']['artifact_id'])
        except Exception:  # noqa: BLE001 - a missing artifact leaves a visible placeholder, not a failed export
            data = None
    if not data:
        run = document.add_paragraph().add_run('[Hình]')
        _font(run)
        run.italic = True
        return
    x0, _y0, x1, _y1 = element['bbox']
    width = TEXT_WIDTH_PT * min(1.0, max(0.1, (x1 - x0) / max(1.0, page_width_px)))
    document.add_picture(io.BytesIO(data), width=Pt(width))


def write_docx(ir: dict, low_confidence_threshold=None, images=None) -> bytes:
    """images: artifact_id -> bytes for figures (the export reads them from the store)."""
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Pt(A4[0]), Pt(A4[1])
    for margin in ('left_margin', 'right_margin', 'top_margin', 'bottom_margin'):
        setattr(section, margin, Pt(72))
    normal = document.styles['Normal']
    _font(normal)
    normal.paragraph_format.space_after = Pt(6)
    flagged = set()
    for page in ir['pages']:
        flagged.update(w.split(':', 1)[1] for w in page['warnings'] if w.startswith('low_confidence:'))
    pages = {page['page_id']: page for page in ir['pages']}
    # with a running header / footer anywhere, every page is its own section (each keeps its own footer);
    # otherwise pages are split by a page break as before
    sectioned = any(e['kind'] in RUNNING for p in ir['pages'] for e in p['elements'])
    first = True
    for page_id in ir['page_order']:
        page = pages[page_id]
        if not first:
            if sectioned:
                document.add_section(WD_SECTION.NEW_PAGE)
            else:
                document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        first = False
        if sectioned:
            _running(document.sections[-1], page['elements'] if page['status'] != 'failed' else [],
                     flagged, low_confidence_threshold)
        if page['status'] == 'failed':
            run = document.add_paragraph().add_run(f"[Trang {page['page_index'] + 1}: không xử lý được]")
            _font(run)
            run.italic = True
            continue
        by_id = {e['element_id']: e for e in page['elements']}
        column = None                              # None: one-column flow; 'c1'/'c2': inside a two-column band
        for element_id in page['reading_order']:
            element = by_id[element_id]
            if element['kind'] in RUNNING:
                continue
            col_id = (element.get('attributes') or {}).get('col_id')
            if col_id != column:
                if column is None:                 # entering the band: continuous section with two columns
                    _columns(document.add_section(WD_SECTION.CONTINUOUS), 2)
                elif col_id is None:               # leaving it: back to one column
                    _columns(document.add_section(WD_SECTION.CONTINUOUS), 1)
                elif col_id == 'c2':               # the right column starts at the top of the second column
                    document.add_paragraph().add_run().add_break(WD_BREAK.COLUMN)
                column = col_id
            if element['kind'] == 'table' and element.get('table'):
                _table(document, element, flagged, low_confidence_threshold)
            elif element['kind'] == 'figure':
                _figure(document, element, page['width_px'], images)
            elif element['kind'] in ('heading', 'title'):
                _heading(document, element, flagged, low_confidence_threshold)
            else:
                paragraph = document.add_paragraph()
                _runs(paragraph, _shown(element), flagged, low_confidence_threshold,
                      keep_lines=bool((element.get('style') or {}).get('keep_lines')),
                      size=(element.get('style') or {}).get('size_pt') or BODY_PT)
                _layout(paragraph, element)
        if column is not None:
            _columns(document.add_section(WD_SECTION.CONTINUOUS), 1)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
