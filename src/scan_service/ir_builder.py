"""Build DocumentIR v1 (docs/requirements/contracts/document_ir.schema.json) from per-page results.

Page result (from pipeline.py):
  {page_id, page_index, status, width, height, source_width, source_height, original, selected,
   matrix (3x3 source->canonical), lines: [{bbox, text, confidence, height?, axis?, cell?}], warnings}
"""
from __future__ import annotations

import unicodedata

import numpy as np

from .adapters.layout import body_height, column_of, heading_level, split_by_height
from .adapters.reading_order import paragraphs, reading_rows
from .adapters.structure import HEADING_LABELS, form_rows, region_of
from . import code_block, paragraph_spacing, paragraph_style
from .text_fix import correct_line

SCHEMA_VERSION = '1.0.0'


def nfc(text: str) -> str:
    return unicodedata.normalize('NFC', text or '')


def group_lines(lines: list) -> list:
    """Paragraphs from lines in reading order. Lines that carry the same `row` (reading_order.reading_rows) are
    one row; a line without one is a row of its own. See reading_order.paragraphs for the rules."""
    rows = []
    for line in lines:
        if rows and line.get('row') is not None and rows[-1][-1].get('row') == line['row']:
            rows[-1].append(line)
        else:
            rows.append([line])
    return paragraphs(rows)


def _clip_box(box, width, height):
    x0, y0, x1, y1 = (float(v) for v in box)
    x0, x1 = max(0.0, min(x0, width - 1.0)), max(0.0, min(x1, float(width)))
    y0, y1 = max(0.0, min(y0, height - 1.0)), max(0.0, min(y1, float(height)))
    if x1 <= x0:
        x1 = min(float(width), x0 + 1)
    if y1 <= y0:
        y1 = min(float(height), y0 + 1)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def _union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _weighted_confidence(lines):
    scored = [(l['confidence'], max(1, len(l['text']))) for l in lines if l['confidence'] is not None]
    if not scored:
        return None
    return round(sum(c * n for c, n in scored) / sum(n for _, n in scored), 4)


def _artifact(ref, role):
    return {'artifact_id': ref['artifact_id'], 'sha256': ref['sha256'], 'mime': ref['mime'], 'role': role}


def _ir_lines(group, prefix, warnings, low_confidence_threshold):
    """IR lines for one element or cell; returns (lines, flagged)."""
    out, flagged = [], False
    for index, line in enumerate(group, start=1):
        line_id = f'{prefix}-l{index}'
        source = {'source_polygon': line['source_polygon']} if line.get('source_polygon') else {}
        out.append({'line_id': line_id, 'bbox': line['bbox'], 'text_raw': line['text'],
                    'confidence': line['confidence'], **source})
        if (low_confidence_threshold is not None and line['confidence'] is not None
                and line['confidence'] < low_confidence_threshold):
            warnings.append(f'low_confidence:{line_id}')
            flagged = True
    return out, flagged


def _paragraph(element_id, group, warnings, low_confidence_threshold):
    ir_lines, flagged = _ir_lines(group, element_id, warnings, low_confidence_threshold)
    return {'element_id': element_id, 'kind': 'paragraph', 'bbox': _union([l['bbox'] for l in group]),
            'text_raw': ' '.join(l['text'] for l in group), 'text_corrected': None,
            'confidence': _weighted_confidence(group), 'lines': ir_lines,
            'review_status': 'needs_review' if flagged else 'unreviewed'}


def _table(element_id, table, members, width, height, warnings, low_confidence_threshold):
    """Ruled table (US3-a, T083): one IR cell per merged cell, cell lines in reading order inside the cell.
    A cell box grows to hold its lines (text may touch or cross a ruling); the table box holds every cell."""
    by_cell = {}
    for line in members:
        by_cell.setdefault(line['cell'][1], []).append(line)
    cells, flagged, straddle = [], False, any(line['cell'][2] for line in members)
    for index, cell in enumerate(table['cells']):
        group = sorted(by_cell.get(index, []), key=lambda l: (l['bbox'][1], l['bbox'][0]))
        box = _clip_box(_union([cell['bbox']] + [l['bbox'] for l in group]), width, height)
        cell_id = f'{element_id}-c{index + 1}'
        ir_lines, low = _ir_lines(group, cell_id, warnings, low_confidence_threshold)
        flagged |= low
        entry = {'cell_id': cell_id, 'row': cell['row'], 'col': cell['col'], 'rowspan': cell['rowspan'],
                 'colspan': cell['colspan'], 'bbox': box, 'text_raw': ' '.join(l['text'] for l in group),
                 'text_corrected': None, 'header': cell['row'] == 0 and table['rows'] >= 2}
        if ir_lines:
            entry['lines'] = ir_lines
        cells.append(entry)
    rows = {}
    for cell in cells:
        rows.setdefault(cell['row'], []).append(cell['text_raw'])
    status = 'needs_review' if straddle or table['status'] != 'valid' else 'valid'
    return {'element_id': element_id, 'kind': 'table', 'bbox': _union([c['bbox'] for c in cells]),
            'text_raw': '\n'.join('\t'.join(rows[r]) for r in sorted(rows)), 'text_corrected': None,
            'confidence': _weighted_confidence(members),
            'table': {'rows': table['rows'], 'cols': table['cols'], 'cells': cells, 'status': status},
            'review_status': 'needs_review' if flagged or status != 'valid' else 'unreviewed'}


def _corrected(lines):
    """text_corrected of an element or cell from its lines (text_fix, T095), or None when nothing changes."""
    if not lines:
        return None
    fixed = ' '.join(correct_line(l['text_raw']) for l in lines)
    return fixed if fixed != ' '.join(l['text_raw'] for l in lines) else None


def _fix_text(element):
    """Fill text_corrected (text_raw stays as VietOCR read it). Figure text is not printed and is left."""
    if element['kind'] == 'table':
        rows, changed = {}, False
        for cell in element['table']['cells']:
            cell['text_corrected'] = _corrected(cell.get('lines'))
            changed |= cell['text_corrected'] is not None
            rows.setdefault(cell['row'], []).append(cell['text_corrected'] or cell['text_raw'])
        if changed:
            element['text_corrected'] = '\n'.join('\t'.join(rows[r]) for r in sorted(rows))
    elif element['kind'] != 'figure':
        element['text_corrected'] = _corrected(element.get('lines'))


def _centre(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(point, box):
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _figure(element_id, figure, members, width, height, warnings, low_confidence_threshold):
    """Figure (US3-AS3): the picture is an artifact; text read inside it is kept as its lines, not printed."""
    ir_lines, _flagged = _ir_lines(members, element_id, warnings, low_confidence_threshold)
    element = {'element_id': element_id, 'kind': 'figure',
               'bbox': _clip_box(_union([figure['bbox']] + [l['bbox'] for l in members]), width, height),
               'text_raw': ' '.join(l['text'] for l in members), 'text_corrected': None,
               'confidence': _weighted_confidence(members) if members else None,
               'image_ref': _artifact(figure['image'], 'figure'), 'review_status': 'unreviewed'}
    if ir_lines:
        element['lines'] = ir_lines
    return element


def build_page(result: dict, low_confidence_threshold=None) -> dict:
    width, height = int(result['width']), int(result['height'])
    prefix = f"p{result['page_index']}"
    warnings = list(result.get('warnings', []))
    matrix = np.array(result['matrix'], float)
    inverse = np.linalg.inv(matrix)
    elements = []
    if result['status'] != 'failed':
        lines = [{'bbox': _clip_box(l['bbox'], width, height), 'text': nfc(l['text']).strip(),
                  'confidence': None if l.get('confidence') is None else float(min(1.0, max(0.0, l['confidence']))),
                  'cell': l.get('cell'), 'height': l.get('height'), 'axis': l.get('axis'),
                  'source_polygon': l.get('source_polygon')}
                 for l in result.get('lines', [])]
        lines = [l for l in lines if l['text']]
        tables = result.get('tables') or []
        figures = result.get('figures') or []
        band = result.get('columns')
        headings = bool((result.get('layout') or {}).get('headings'))
        regions = result.get('regions') or []           # layout model (T093): regions in reading order
        # lines inside a figure (text in a photo, a stamp over it) stay with the figure, not in the text flow
        for line in lines:
            line['figure'] = None if line['cell'] is not None else next(
                (k for k, f in enumerate(figures) if _inside(_centre(line['bbox']), f['bbox'])), None)
            line['col'] = column_of(band, line['bbox'])
        found = region_of(regions, [l['bbox'] for l in lines]) if regions else [None] * len(lines)
        if regions and lines:
            line_height = float(np.median([l['bbox'][3] - l['bbox'][1] for l in lines]))
            group, blocks = form_rows(regions, line_height)
            reach = line_height / 2

            def block_of(box):
                # a value can run on past the block's right edge (its region was missed): across, the line only
                # has to overlap the block; down, its centre must be within half a line of it
                cy = _centre(box)[1]
                return next((k for k, b in blocks.items() if box[0] < b[2] + reach and box[2] > b[0] - reach
                             and b[1] - reach <= cy <= b[3] + reach), None)
            found = [block_of(l['bbox']) if k is None else group[k] for k, l in zip(found, lines)]
        for line, region in zip(lines, found):
            line['region'] = region
        # rows from line geometry (curled paper, header blocks); figure lines keep their place, they are not read.
        # With layout regions, rows are found inside each region: side-by-side blocks never share a row.
        rank, number = 0, 0
        flow = [l for l in lines if l['figure'] is None]
        groups = {}
        for line in flow:
            groups.setdefault(line['region'] if regions else 0, []).append(line)
        for group in groups.values():
            for row in reading_rows(group, width):
                for line in row:
                    line['row'], line['rank'] = number, rank
                    rank += 1
                number += 1
        for line in lines:
            if line['figure'] is not None:
                line['row'], line['rank'] = None, rank
        # reading order in a two-column band: everything above it, the left column, the right column, the rest
        def region_key(line):
            if line['region'] is not None:
                return float(line['region'])
            cy = _centre(line['bbox'])[1]               # outside every region: before the first region below it
            return next((k - 0.5 for k, r in enumerate(regions) if r['bbox'][1] > cy), float(len(regions)))

        def segment(item):
            index, line = item
            cy = _centre(line['bbox'])[1]
            if regions:
                return (region_key(line), 0, line['rank'], index)
            if band is None or line['col'] is None:
                return (0 if band is None or cy < band['y0'] else 2, 0, line['rank'], index)
            return (1, line['col'], line['rank'], index)
        lines = [line for _i, line in sorted(enumerate(lines), key=segment)]
        body = body_height([l for l in lines if l['cell'] is None and l['figure'] is None]) if headings else None
        # reading sequence: paragraphs from runs of free lines; a table sits where its first line is read
        sequence, run, placed = [], [], set()

        def flush():
            for group in group_lines(run):
                for part in (split_by_height(group) if headings else [group]):
                    sequence.append(('paragraph', part))
            run.clear()
        for line in lines:
            if line['figure'] is not None:
                continue
            if line['cell'] is None:
                if run and (run[-1]['col'] != line['col'] or run[-1]['region'] != line['region']):
                    flush()
                run.append(line)
                continue
            flush()
            if line['cell'][0] not in placed:
                placed.add(line['cell'][0])
                sequence.append(('table', line['cell'][0]))
        flush()
        floating = [('table', t) for t in range(len(tables)) if t not in placed] + \
                   [('figure', k) for k in range(len(figures))]
        for kind, index in sorted(floating, key=lambda f: (tables if f[0] == 'table' else figures)[f[1]]['bbox'][1]):
            top = (tables if kind == 'table' else figures)[index]['bbox'][1]   # before the first block below it
            at = next((k for k, (k_kind, value) in enumerate(sequence)
                       if k_kind == 'paragraph' and value[0]['bbox'][1] > top), len(sequence))
            sequence.insert(at, (kind, index))
        free = [l for l in lines if l['cell'] is None and l['figure'] is None]
        region_of_element, heights = {}, {}
        for number, (kind, value) in enumerate(sequence, start=1):
            element_id = f'{prefix}-e{number}'
            if kind == 'paragraph':
                element = _paragraph(element_id, value, warnings, low_confidence_threshold)
                heights[element_id] = float(np.median([l.get('height') or (l['bbox'][3] - l['bbox'][1]) for l in value]))
                if regions:
                    region = value[0]['region']
                    region_of_element[element_id] = region
                    level = HEADING_LABELS.get(regions[region]['label']) if region is not None else None
                else:
                    level = heading_level(value, body, width, free) if headings else None
                if level:
                    element['kind'] = 'heading'
                    element['style'] = {'heading_level': level, 'estimated': True}
                if value[0]['col'] is not None:
                    element['attributes'] = {'col_id': f"c{value[0]['col'] + 1}"}
                elements.append(element)
            elif kind == 'table':
                members = [l for l in lines if l['cell'] is not None and l['cell'][0] == value]
                elements.append(_table(element_id, tables[value], members, width, height, warnings,
                                       low_confidence_threshold))
            else:
                members = [l for l in lines if l['figure'] == value]
                elements.append(_figure(element_id, figures[value], members, width, height, warnings,
                                        low_confidence_threshold))
        paragraph_style.apply(elements, regions, region_of_element, height, heights=heights)
        elements = code_block.merge(elements, regions, region_of_element, height)
        geometry = {tuple(l['bbox']): {'axis': l.get('axis'), 'height': l.get('height')} for l in lines}
        elements = paragraph_spacing.apply(elements, geometry=geometry)
        if result.get('text_fix'):
            for element in elements:
                _fix_text(element)
        if not elements:
            warnings.append('blank_page')
    elif not any(w.strip() for w in warnings):
        warnings.append('page_failed')
    return {'page_id': result['page_id'], 'page_index': result['page_index'], 'status': result['status'],
            'width_px': width, 'height_px': height,
            'source_width_px': int(result['source_width']), 'source_height_px': int(result['source_height']),
            'coordinate_system': 'canonical_px_top_left',
            'original': _artifact(result['original'], 'original'), 'selected': _artifact(result['selected'], 'selected'),
            'transform': {'source_to_canonical': [float(v) for v in matrix.reshape(-1)],
                          'canonical_to_source': [float(v) for v in (inverse / inverse[2, 2]).reshape(-1)],
                          'exif_orientation': 1},
            'orientation': 'portrait' if height >= width else 'landscape',
            'elements': elements, 'reading_order': [e['element_id'] for e in elements], 'warnings': warnings,
            **({'columns': [_clip_box(c, width, height) for c in result['columns']['columns']]}
               if result.get('columns') and result['status'] != 'failed' else {})}


def build_ir(document: dict, job_id, revision_id, pages: list, model_refs: list, profile_sha, created_at,
             low_confidence_threshold=None, warnings=()) -> dict:
    built = [build_page(page, low_confidence_threshold) for page in sorted(pages, key=lambda p: p['page_index'])]
    for index, page in enumerate(built):            # canonical order must be consecutive
        page['page_index'] = index
    return {'schema_version': SCHEMA_VERSION, 'document_id': document['id'], 'revision_id': revision_id,
            'parent_revision_id': None,
            'metadata': {'title': document['title'], 'locale': document.get('locale', 'vi-VN'), 'created_at': created_at},
            'job_id': job_id, 'model_refs': list(model_refs), 'profile_sha': profile_sha,
            'page_order': [p['page_id'] for p in built], 'pages': built, 'warnings': list(warnings), 'corrections': []}
