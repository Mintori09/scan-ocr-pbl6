"""Markdown export from DocumentIR v1 (preserving reading order, headings, code blocks, and tables)."""
from __future__ import annotations


def _element_text(element: dict) -> str:
    if element.get('text_corrected') is not None:
        return element['text_corrected']
    if element.get('text_raw') is not None:
        return element['text_raw']
    lines = element.get('lines') or []
    return ' '.join(l.get('text_corrected') or l.get('text_raw', '') for l in lines)


def _format_table(table: dict) -> list[str]:
    rows = int(table.get('rows') or 0)
    cols = int(table.get('cols') or 0)
    if rows <= 0 or cols <= 0:
        return []
    grid = [['' for _ in range(cols)] for _ in range(rows)]
    for cell in table.get('cells') or []:
        r = int(cell.get('row', 0))
        c = int(cell.get('col', 0))
        if 0 <= r < rows and 0 <= c < cols:
            text = (cell.get('text_corrected') or cell.get('text_raw') or '').replace('\n', ' ').replace('|', '\\|').strip()
            grid[r][c] = text
    out = ['| ' + ' | '.join(grid[0]) + ' |', '| ' + ' | '.join(['---'] * cols) + ' |']
    for r in range(1, rows):
        out.append('| ' + ' | '.join(grid[r]) + ' |')
    return out


def write_markdown(ir: dict) -> bytes:
    """Render DocumentIR v1 into UTF-8 Markdown bytes in reading order."""
    blocks: list[str] = []
    pages = sorted(ir.get('pages', []), key=lambda p: p.get('page_index', 0))
    for page_idx, page in enumerate(pages):
        if len(pages) > 1:
            blocks.append(f'<!-- Trang {page_idx + 1} -->')
        if page.get('status') == 'failed':
            blocks.append(f'> Trang {page_idx + 1}: xử lý thất bại.')
            continue
        for el in page.get('elements') or []:
            kind = el.get('kind', 'paragraph')
            style = el.get('style') or {}
            if kind == 'heading':
                level = max(1, min(6, int(style.get('heading_level') or 1)))
                text = _element_text(el).strip()
                if text:
                    blocks.append(f'{"#" * level} {text}')
            elif kind == 'table' and el.get('table'):
                table_lines = _format_table(el['table'])
                if table_lines:
                    blocks.append('\n'.join(table_lines))
            elif style.get('keep_lines') or kind == 'algorithm':
                lines = [l.get('text_corrected') or l.get('text_raw', '') for l in (el.get('lines') or [])]
                code_body = '\n'.join(lines) if lines else _element_text(el)
                blocks.append(f'```\n{code_body}\n```')
            elif kind == 'list_item':
                text = _element_text(el).strip()
                if text:
                    blocks.append(f'- {text}')
            elif kind == 'figure':
                caption = _element_text(el).strip()
                blocks.append(f'![Hình minh họa](figure)' if not caption else f'![{caption}](figure)')
            else:
                text = _element_text(el).strip()
                if text:
                    blocks.append(text)
    return ('\n\n'.join(blocks) + ('\n' if blocks else '')).encode('utf-8')
