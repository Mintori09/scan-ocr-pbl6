"""Page structure from PP-DocLayoutV3 (regions, reading order) and the RT-DETR-L wired-table cell detector (T093).

The models run in a persistent .venv-paddle worker (src/structure_worker.py), reached through the same stdin/stdout
protocol as the line detector. They give geometry and labels only: every line, cell and region is read by the
user's VietOCR. Here:
  * grid_from_cells: detected cell boxes -> a table in the format of adapters/tables.py (rows, cols, merged cells,
    fitted row/column rulings, slot owner), so assign_lines / accept / public work on it unchanged;
  * split_across_cells: a detected text line that runs across a cell border is cut there, to be read again;
  * region_of: the layout region under each line's centre.
"""
from __future__ import annotations

import numpy as np

from . import tables as table_adapter
from .text_detector import TextDetector

FIGURE_LABELS = ('image', 'chart', 'seal')         # regions kept as pictures; their lines leave the text flow
HEADING_LABELS = {'doc_title': 1, 'paragraph_title': 2}
EDGE_TOL = 0.35          # edges closer than this share of a small cell (25th percentile) are one ruling
EDGE_SAMPLES = 5         # points taken along every cell edge for the ruling fit
MAX_DROPPED = 0.10       # share of detected cells the grid cannot place before the table needs review ...
MAX_FILLED = 0.15        # ... or share of grid slots no detected cell covers
MIN_PLACED = 0.5         # under this share of detected cells placed, the grid is dropped (lines stay text)


def _cluster(values, tol):
    order = np.argsort(values)
    groups, current = [], [order[0]]
    for a, b in zip(order, order[1:]):
        if values[b] - values[a] > tol:
            groups.append(np.array(current))
            current = []
        current.append(b)
    groups.append(np.array(current))
    return groups


TILT_MAX = 0.06          # steepest tilt searched (px per px): about 3.4 degrees
BEND_MAX_SHARE = 0.06    # strongest bend searched: sagitta as a share of the span


def _shape(pos, along, tol):
    """Tilt and bend shared by all rulings of one direction, as (a, b, centre): offset(t) = a*(t-c) + b*(t-c)^2.
    Found by a grid search for the shape that stacks the edge positions into the sharpest peaks: on a turned
    or curled photo one row's edges spread wider than the gap between rows, so plain grouping chains rows."""
    centre = (float(along.min()) + float(along.max())) / 2
    half = max(float(np.ptp(along)) / 2, 1.0)
    bin_width = max(tol / 2, 1.0)
    b_max = BEND_MAX_SHARE * 2 / half                  # sagitta b*half^2 up to BEND_MAX_SHARE of the span

    def score(a, b):
        off = a * (along - centre) + b * (along - centre) ** 2
        moved = pos - off
        counts = np.bincount(np.floor((moved - moved.min()) / bin_width).astype(int))
        return float(np.sum(counts.astype(float) ** 2))
    best = (score(0.0, 0.0), 0.0, 0.0)
    for a in np.linspace(-TILT_MAX, TILT_MAX, 61):
        for b in np.linspace(-b_max, b_max, 21):
            value = score(a, b)
            if value > best[0] * 1.02:            # a clearly sharper stack, not noise
                best = (value, float(a), float(b))
    return best[1], best[2], centre


def _offset(shape, t):
    a, b, c = shape
    t = np.asarray(t, float) - c
    return a * t + b * t ** 2


def _edge_points(boxes, row_shape, col_shape):
    """Points on the rulings under every box. A detector box is axis-aligned around a turned or curled cell, so
    its top is the highest point of the top ruling: the ruling there is top + shape(x) - min shape over the box
    (and the same for the other sides). Also -> for each point, its box and side (0 top/left, 1 bottom/right)."""
    hy, hx, vx, vy, h_who, v_who = [], [], [], [], [], []
    for index, (x0, y0, x1, y1) in enumerate(boxes):
        xs = np.linspace(x0, x1, max(EDGE_SAMPLES, int((x1 - x0) // 40) + 2))
        ys = np.linspace(y0, y1, max(EDGE_SAMPLES, int((y1 - y0) // 40) + 2))
        sx, sy = _offset(row_shape, xs), _offset(col_shape, ys)
        hx += [*xs, *xs]
        hy += [*(y0 + sx - sx.min()), *(y1 - (sx.max() - sx))]
        h_who += [(index, 0)] * len(xs) + [(index, 1)] * len(xs)
        vy += [*ys, *ys]
        vx += [*(x0 + sy - sy.min()), *(x1 - (sy.max() - sy))]
        v_who += [(index, 0)] * len(ys) + [(index, 1)] * len(ys)
    return np.array(hy), np.array(hx), np.array(vx), np.array(vy), np.array(h_who), np.array(v_who)


def _split_both_sides(moved, group, who):
    """A ruling cannot hold both the near and the far edge of one cell (T100, IMG_3032: a 33 px column whose edges
    wander chained into one ruling). Such a group is cut at its widest gap, again until no cell straddles."""
    if len(group) < 2 or who is None:
        return [group]
    sides = {}
    for box, side in who[group]:
        sides.setdefault(int(box), set()).add(int(side))
    if not any(len(v) == 2 for v in sides.values()):
        return [group]
    order = group[np.argsort(moved[group])]
    k = int(np.argmax(np.diff(moved[order]))) + 1
    return _split_both_sides(moved, order[:k], who) + _split_both_sides(moved, order[k:], who)


def _rulings(pos, along, tol, shape, who=None):
    """Group edge points (position across the ruling, coordinate along it) into fitted rulings, once the shape
    every ruling shares is taken out. `who`: (box, side) of each point, to split a group holding both edges of
    one cell."""
    rules = []
    moved = pos - _offset(shape, along)
    groups = [part for g in _cluster(moved, tol) for part in _split_both_sides(moved, g, who)]
    for g in groups:
        t, p = along[g].astype(float), pos[g].astype(float)
        rules.append(table_adapter._rule(t, p, True, float(t.min()), float(t.max())))
    return rules


def _corrected(box, row_shape, col_shape):
    """(top, bottom) of the box on its rulings at its centre column, (left, right) at its centre row."""
    x0, y0, x1, y1 = box
    sx, sy = _offset(row_shape, np.linspace(x0, x1, 9)), _offset(col_shape, np.linspace(y0, y1, 9))
    mx, my = float(_offset(row_shape, (x0 + x1) / 2)), float(_offset(col_shape, (y0 + y1) / 2))
    return y0 + mx - sx.min(), y1 - (sx.max() - mx), x0 + my - sy.min(), x1 - (sy.max() - my)


def _nearest(rules, at, value):
    return int(np.argmin([abs(table_adapter._at(r, at) - value) for r in rules]))


def grid_from_cells(cells):
    """Detected cells [[x0, y0, x1, y1, score], ...] -> table dict as adapters/tables.find_tables returns, or None
    when they do not make a grid of at least 2 slots. Slots no cell covers become single cells; a cell that
    overlaps slots already taken (a duplicate) is dropped."""
    if len(cells) < 2:
        return None
    boxes = np.array([c[:4] for c in cells], float)
    scores = np.array([c[4] if len(c) > 4 else 1.0 for c in cells], float)
    heights, widths = boxes[:, 3] - boxes[:, 1], boxes[:, 2] - boxes[:, 0]
    tol_y = max(4.0, EDGE_TOL * float(np.percentile(heights, 25)))
    tol_x = max(4.0, EDGE_TOL * float(np.percentile(widths, 25)))
    narrow_w, narrow_h = widths <= 2 * np.median(widths), heights <= 2 * np.median(heights)
    cx_all, cy_all = (boxes[:, 0] + boxes[:, 2]) / 2, (boxes[:, 1] + boxes[:, 3]) / 2
    row_shape = _shape(np.concatenate([boxes[narrow_w, 1], boxes[narrow_w, 3]]),
                       np.concatenate([cx_all[narrow_w]] * 2), tol_y)
    col_shape = _shape(np.concatenate([boxes[narrow_h, 0], boxes[narrow_h, 2]]),
                       np.concatenate([cy_all[narrow_h]] * 2), tol_x)
    hy, hx, vx, vy, _h_who, v_who = _edge_points(boxes, row_shape, col_shape)
    # only columns are split (T100): splitting rows gave worse grids where a bad flattening fans the rows (3033)
    hs = _rulings(hy, hx, tol_y, row_shape)
    vs = _rulings(vx, vy, tol_x, col_shape, v_who)
    mid_x, mid_y = float(np.mean(hx)), float(np.mean(vy))
    hs.sort(key=lambda r: table_adapter._at(r, mid_x))
    vs.sort(key=lambda r: table_adapter._at(r, mid_y))
    rows, cols = len(hs) - 1, len(vs) - 1
    if rows < 1 or cols < 1 or rows * cols < 2:
        return None
    corners = [table_adapter._cross(h, v) for h in (hs[0], hs[-1]) for v in (vs[0], vs[-1])]
    table = {'bbox': [min(p[0] for p in corners), min(p[1] for p in corners),
                      max(p[0] for p in corners), max(p[1] for p in corners)],
             'rows': rows, 'cols': cols, 'status': 'valid', 'h_rules': hs, 'v_rules': vs}
    owner = [[None] * cols for _ in range(rows)]
    spans = []
    for index in np.argsort(-scores):
        x0, y0, x1, y1 = boxes[index]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        top, bottom, left, right = _corrected(boxes[index], row_shape, col_shape)
        r0, r1 = _nearest(hs, cx, top), _nearest(hs, cx, bottom)
        c0, c1 = _nearest(vs, cy, left), _nearest(vs, cy, right)
        if r1 <= r0 or c1 <= c0:
            continue
        slots = [(r, c) for r in range(r0, r1) for c in range(c0, c1)]
        if any(owner[r][c] is not None for r, c in slots):
            continue
        for r, c in slots:
            owner[r][c] = len(spans)
        spans.append((r0, c0, r1 - r0, c1 - c0))
    placed = len(spans)
    for r in range(rows):
        for c in range(cols):
            if owner[r][c] is None:
                owner[r][c] = len(spans)
                spans.append((r, c, 1, 1))
    filled = len(spans) - placed
    table['stats'] = {'detected': len(cells), 'placed': placed, 'filled': filled}
    if placed < len(cells) or filled:
        ranked = _grid_by_column_order(boxes, scores, vs, row_shape, col_shape, table)
        if ranked is not None:
            return ranked
        linked = _grid_by_linked_edges(boxes, scores, vs, row_shape, col_shape, table)
        if linked is not None and grid_fit(linked) > grid_fit(table):
            return linked
    if (len(cells) - placed) / len(cells) > MAX_DROPPED or filled / (rows * cols) > MAX_FILLED:
        table['status'] = 'needs_review'
    spans.sort()
    table['cells'] = [table_adapter._cell(table, r, c, rs, cs) for r, c, rs, cs in spans]
    table['owner'] = [[None] * cols for _ in range(rows)]
    for index, (r, c, rs, cs) in enumerate(spans):
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                table['owner'][rr][cc] = index
    return table


DUPLICATE_IOU = 0.7      # two detected boxes this alike are one cell (the higher score is kept)
ROW_OVERLAP = 0.25       # the k-th cells of neighbouring columns share at least this share of the lower one's height


def _iou(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def _distinct(boxes, scores):
    kept = []
    for index in np.argsort(-scores):
        if all(_iou(boxes[index], boxes[k]) < DUPLICATE_IOU for k in kept):
            kept.append(int(index))
    return kept


def _grid_by_column_order(boxes, scores, vs, row_shape, col_shape, base):
    """Second grid for a table with no merged cells whose rows bend too sharply for one shared tilt + bend (a
    creased page): every column holds one cell per row, so the k-th cell from the top of a column is row k.
    Each row ruling is then fitted on its own through the column centres. None unless every cell spans one
    column, every column has the same count, the k-th cells of neighbouring columns overlap in height,
    and every cell's centre lands in its own slot."""
    kept = _distinct(boxes, scores)
    cols = len(vs) - 1
    columns = [[] for _ in range(cols)]
    for index in kept:
        x0, y0, x1, y1 = boxes[index]
        _top, _bottom, left, right = _corrected(boxes[index], row_shape, col_shape)
        cy = (y0 + y1) / 2
        c0, c1 = _nearest(vs, cy, left), _nearest(vs, cy, right)
        if c1 - c0 != 1:
            return None
        columns[c0].append(index)
    rows = len(columns[0])
    if rows < 2 or any(len(column) != rows for column in columns):
        return None
    for column in columns:
        column.sort(key=lambda k: boxes[k, 1] + boxes[k, 3])
    for a, b in zip(columns, columns[1:]):
        for r in range(rows):
            top, bottom = max(boxes[a[r], 1], boxes[b[r], 1]), min(boxes[a[r], 3], boxes[b[r], 3])
            low = min(boxes[a[r], 3] - boxes[a[r], 1], boxes[b[r], 3] - boxes[b[r], 1])
            if bottom - top < ROW_OVERLAP * low:
                return None                       # e.g. one column misses its top cell, another its bottom one
    # a box is axis-aligned around a slanted cell: inside one column a shared border runs from the lower cell's
    # top (its highest point) to the upper cell's bottom (its lowest), so their middle is the border at the
    # column centre; the outer borders are moved by half the slant measured on the nearest inner border.
    xs, ys = [], [[] for _ in range(rows + 1)]
    for column in columns:
        top, bottom = boxes[column, 1], boxes[column, 3]
        xs.append(float((boxes[column, 0].mean() + boxes[column, 2].mean()) / 2))
        slant = np.maximum(bottom[:-1] - top[1:], 0.0)
        ys[0].append(float(top[0] + slant[0] / 2))
        for r in range(1, rows):
            ys[r].append(float((bottom[r - 1] + top[r]) / 2))
        ys[rows].append(float(bottom[-1] - slant[-1] / 2))
    xs = np.array(xs)
    lo, hi = float(boxes[kept, 0].min()), float(boxes[kept, 2].max())
    hs = [table_adapter._rule(xs, np.array(y), cols >= 4, lo, hi) for y in ys]
    corners = [table_adapter._cross(h, v) for h in (hs[0], hs[-1]) for v in (vs[0], vs[-1])]
    table = {**{k: v for k, v in base.items() if k not in ('cells', 'owner', 'stats')},
             'bbox': [min(p[0] for p in corners), min(p[1] for p in corners),
                      max(p[0] for p in corners), max(p[1] for p in corners)],
             'rows': rows, 'cols': cols, 'status': 'valid', 'h_rules': hs, 'v_rules': vs, 'grid': 'column_order'}
    table['owner'] = [[r * cols + c for c in range(cols)] for r in range(rows)]
    for c, column in enumerate(columns):
        for r, index in enumerate(column):
            x0, y0, x1, y1 = boxes[index]
            if table_adapter._slot(table, (x0 + x1) / 2, (y0 + y1) / 2) != (r, c):
                return None
    table['cells'] = [table_adapter._cell(table, r, c, 1, 1) for r in range(rows) for c in range(cols)]
    table['stats'] = {'detected': len(boxes), 'placed': len(kept), 'filled': 0}
    if (len(boxes) - len(kept)) / len(boxes) > MAX_DROPPED:
        table['status'] = 'needs_review'
    return table


LINK_GAP = 0.5           # cell edges closer than this share of the smaller cell (or of a row) are one border


def _column_borders(boxes, members, gap):
    """The row borders down one column, top to bottom: [(height at the column centre, slant, [(box, side), ...])].
    A box is axis-aligned around a slanted cell, so the bottom of a cell and the top of the next one overlap by
    the slant across the column: they are one border, at the middle of the two, unless a gap over half of `gap`
    lies between them (a row with no cell in this column). An unshared top or bottom moves in by half the
    slant of the nearest shared border. A cell whose centre is within `gap` of the one above is left out (placed
    later, or dropped as a duplicate)."""
    chain = []
    for index in sorted(members, key=lambda k: boxes[k, 1] + boxes[k, 3]):
        if chain and (boxes[index, 1] + boxes[index, 3]) / 2 - (boxes[chain[-1], 1] + boxes[chain[-1], 3]) / 2 < gap:
            continue
        chain.append(index)
    borders = []
    for k, index in enumerate(chain):
        top = float(boxes[index, 1])
        bottom = float(boxes[chain[k - 1], 3]) if k else None
        if bottom is not None and top - bottom < gap / 2:
            borders[-1] = ((bottom + top) / 2, max(bottom - top, 0.0), borders[-1][2] + [(index, 0)])
        else:
            borders.append((top, None, [(index, 0)]))
        borders.append((float(boxes[index, 3]), None, [(index, 1)]))
    known = [k for k, (_y, slant, _nodes) in enumerate(borders) if slant is not None]
    out = []
    for k, (y, slant, nodes) in enumerate(borders):
        if slant is None:
            slant = borders[min(known, key=lambda j: abs(j - k))][1] if known else 0.0
            y = y + slant / 2 if nodes[0][1] == 0 else y - slant / 2
        out.append((y, slant, nodes))
    return out


def _ends(column, sign):
    """Heights of a column's borders at its left and right edge; sign +1: the left end is the lower one."""
    return ([y + sign * slant / 2 for y, slant, _n in column], [y - sign * slant / 2 for y, slant, _n in column])


def _slant_sign(columns, c):
    """Which end of column c's slanted borders is the lower one: the side whose ends meet the neighbouring
    columns' borders more closely."""
    def miss(sign):
        left, right = _ends(columns[c], sign)
        cost = 0.0
        for ends, k in ((left, c - 1), (right, c + 1)):
            if 0 <= k < len(columns) and columns[k] and ends:
                there = np.array([y for y, _s, _n in columns[k]])
                cost += sum(float(np.min(np.abs(there - y))) for y in ends)
        return cost
    return 1.0 if miss(1.0) <= miss(-1.0) else -1.0


def _align(a, b, skip):
    """Pairs (i, j) of border heights a (one column's right edge) and b (the next column's left edge) that are one
    row border, in order. The two can still differ (a crease between them, a box edge off its ruling), so a
    pairing is scored by how much that difference changes from one pair to the next; a border left unpaired (a
    merged cell on one side) costs `skip`."""
    n, m = len(a), len(b)
    if not n or not m:
        return []
    drift = np.array([[a[i] - b[j] for j in range(m)] for i in range(n)])
    best = np.full((n, m), np.inf)
    back = {}
    for i in range(n):
        for j in range(m):
            if abs(drift[i, j]) > 3 * skip:
                continue
            cost, came = skip * (i + j) + abs(drift[i, j]) / 2, None
            for p in range(i):
                for q in range(j):
                    if not np.isfinite(best[p, q]):
                        continue
                    change = abs(drift[i, j] - drift[p, q])
                    if change > skip:
                        continue
                    value = best[p, q] + change + skip * (i - p - 1 + j - q - 1)
                    if value < cost:
                        cost, came = value, (p, q)
            best[i, j] = cost
            back[(i, j)] = came
    total = best + skip * ((n - 1 - np.arange(n))[:, None] + (m - 1 - np.arange(m))[None, :])
    if not np.isfinite(total).any() or total.min() >= skip * (n + m):
        return []
    at = tuple(int(v) for v in np.unravel_index(int(np.argmin(total)), total.shape))
    pairs = []
    while at is not None:
        pairs.append(at)
        at = back[at]
    return pairs[::-1]


def _row_order(level, after):
    """Rulings top to bottom: each below every ruling above it in some column; ties by mean height. None on a
    cycle."""
    waiting = {g: 0 for g in level}
    for g in level:
        for h in after[g]:
            waiting[h] += 1
    ready = [g for g in level if not waiting[g]]
    order = []
    while ready:
        ready.sort(key=lambda g: -np.mean(list(level[g].values())))
        g = ready.pop()
        order.append(g)
        for h in after[g]:
            waiting[h] -= 1
            if not waiting[h]:
                ready.append(h)
    return order if len(order) == len(level) else None


def _ruling_heights(order, level, cols):
    """Height of every ruling at every column centre. Where a merged cell hides a ruling in a column, its height
    is copied from the nearest column that has it, shifted as much as the nearest ruling (in order) seen in
    both columns."""
    rank = {g: k for k, g in enumerate(order)}
    ys = np.zeros((len(order), cols))
    for g in order:
        for c in range(cols):
            if c in level[g]:
                ys[rank[g], c] = level[g][c]
                continue
            source = min(level[g], key=lambda d: (abs(d - c), d))
            shared = [h for h in order if c in level[h] and source in level[h]]
            ys[rank[g], c] = level[g][source]
            if shared:
                ref = min(shared, key=lambda h: abs(rank[h] - rank[g]))
                ys[rank[g], c] += level[ref][c] - level[ref][source]
    return ys


def _grid_by_linked_edges(boxes, scores, vs, row_shape, col_shape, base):
    """Third grid, for a creased page whose table also has merged cells (IMG_3033: neither one shared tilt +
    bend nor the k-th cell of each column fits). Down every column the borders between single-column cells are
    listed; the borders of neighbouring columns are paired in order (_align); paired borders are one row
    ruling, fitted through its height at each column centre (copied from the nearest column, shifted by a
    neighbouring ruling both share, where a merged cell hides it). Cells spanning columns are then placed on
    the rulings nearest their top and bottom. None when the rulings cannot be put in one top-to-bottom order."""
    kept = _distinct(boxes, scores)
    cols = len(vs) - 1
    heights = boxes[kept, 3] - boxes[kept, 1]
    gap = LINK_GAP * float(np.median(heights))
    span = {}
    for index in kept:
        _top, _bottom, left, right = _corrected(boxes[index], row_shape, col_shape)
        cy = (boxes[index, 1] + boxes[index, 3]) / 2
        c0, c1 = _nearest(vs, cy, left), _nearest(vs, cy, right)
        if c1 > c0:
            span[index] = (c0, c1)
    columns = [_column_borders(boxes, [k for k, (c0, c1) in span.items() if c1 - c0 == 1 and c0 == c], gap)
               for c in range(cols)]
    parent = {}

    def find(node):
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        parent[find(a)] = find(b)
    for column in columns:
        for _y, _s, nodes in column:
            for node in nodes:
                union(node, nodes[0])
    signs = [_slant_sign(columns, c) for c in range(cols)]
    for c in range(cols - 1):
        right = _ends(columns[c], signs[c])[1]
        left = _ends(columns[c + 1], signs[c + 1])[0]
        for i, j in _align(right, left, gap):
            union(columns[c][i][2][0], columns[c + 1][j][2][0])
    groups = {}
    for c, column in enumerate(columns):
        for y, _s, nodes in column:
            groups.setdefault(find(nodes[0]), {}).setdefault(c, []).append(y)
    if len(groups) < 2:
        return None
    level = {g: {c: float(np.mean(v)) for c, v in by.items()} for g, by in groups.items()}
    after = {g: set() for g in groups}
    for column in columns:
        for (_y0, _s0, upper), (_y1, _s1, lower) in zip(column, column[1:]):
            g0, g1 = find(upper[0]), find(lower[0])
            if g0 == g1:
                return None
            after[g0].add(g1)
    while True:
        order = _row_order(level, after)
        if order is None:
            return None                           # a border both above and below another: no row order
        ys = _ruling_heights(order, level, cols)
        # one ruling cut in two where merged cells hide it on the columns between (the top of a two-row header
        # under a cell spanning columns): neighbours in the order, on no common column, at one height
        join = next((k for k in range(len(order) - 1) if not set(level[order[k]]) & set(level[order[k + 1]])
                     and float(np.mean(np.abs(ys[k] - ys[k + 1]))) < gap), None)
        if join is None:
            break
        keep, gone = order[join], order[join + 1]
        level[keep].update(level.pop(gone))
        after[keep] |= after.pop(gone)
        for g in after:
            if gone in after[g]:
                after[g].discard(gone)
                after[g].add(keep)
        parent[gone] = keep
    if cols > 1 and any(len(level[g]) < 2 for g in order):
        return None                               # a border no neighbouring column has: a stray box, not a row
    rank = {g: k for k, g in enumerate(order)}
    rows = len(order) - 1
    if rows < 1 or rows * cols < 2:
        return None
    mid_y = float(np.mean(boxes[kept, 1] + boxes[kept, 3])) / 2
    xs = np.array([(table_adapter._at(vs[c], mid_y) + table_adapter._at(vs[c + 1], mid_y)) / 2 for c in range(cols)])
    lo, hi = float(boxes[kept, 0].min()), float(boxes[kept, 2].max())
    hs = [table_adapter._rule(xs, ys[k], cols >= 4, lo, hi) for k in range(len(order))]
    corners = [table_adapter._cross(h, v) for h in (hs[0], hs[-1]) for v in (vs[0], vs[-1])]
    table = {**{k: v for k, v in base.items() if k not in ('cells', 'owner', 'stats')},
             'bbox': [min(p[0] for p in corners), min(p[1] for p in corners),
                      max(p[0] for p in corners), max(p[1] for p in corners)],
             'rows': rows, 'cols': cols, 'status': 'valid', 'h_rules': hs, 'v_rules': vs, 'grid': 'linked_edges'}
    linked = {}
    for column in columns:
        for _y, _s, nodes in column:
            for index, side in nodes:
                linked[(index, side)] = rank[find(nodes[0])]
    owner = [[None] * cols for _ in range(rows)]
    spans = []
    for index in sorted(span, key=lambda k: -scores[k]):
        c0, c1 = span[index]
        if (index, 0) in linked and (index, 1) in linked:
            r0, r1 = linked[(index, 0)], linked[(index, 1)]
        else:                                     # spans columns, or left out of its column's chain
            r0 = int(np.argmin(np.abs(ys[:, c0:c1].min(axis=1) - boxes[index, 1])))
            r1 = int(np.argmin(np.abs(ys[:, c0:c1].max(axis=1) - boxes[index, 3])))
        if r1 <= r0:
            continue
        slots = [(r, c) for r in range(r0, r1) for c in range(c0, c1)]
        if any(owner[r][c] is not None for r, c in slots):
            continue
        for r, c in slots:
            owner[r][c] = len(spans)
        spans.append((r0, c0, r1 - r0, c1 - c0))
    placed = len(spans)
    for r in range(rows):
        for c in range(cols):
            if owner[r][c] is None:
                owner[r][c] = len(spans)
                spans.append((r, c, 1, 1))
    filled = len(spans) - placed
    table['stats'] = {'detected': len(boxes), 'placed': placed, 'filled': filled}
    if (len(boxes) - placed) / len(boxes) > MAX_DROPPED or filled / (rows * cols) > MAX_FILLED:
        table['status'] = 'needs_review'
    spans.sort()
    table['cells'] = [table_adapter._cell(table, r, c, rs, cs) for r, c, rs, cs in spans]
    table['owner'] = [[None] * cols for _ in range(rows)]
    for index, (r, c, rs, cs) in enumerate(spans):
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                table['owner'][rr][cc] = index
    return table


def grid_fit(table):
    """Share of detected cells the grid placed, less the share of slots it had to fill: 1.0 is a perfect fit."""
    stats = table.get('stats') or {}
    if not stats.get('detected'):
        return 1.0
    return stats['placed'] / stats['detected'] - stats['filled'] / max(1, table['rows'] * table['cols'])


def imperfect(tables):
    return any(grid_fit(t) < 1.0 for t in tables)


def pick_tables(first, second):
    """Grids found on two images of one page: each grid of the first is swapped for the second's grid over the
    same place (bbox IoU over 0.5) when that one fits its cells better. -> (tables, how many swapped)."""
    out, swapped = [], 0
    for table in first:
        best = max(second, key=lambda t: _iou(t['bbox'], table['bbox']), default=None)
        if best is not None and _iou(best['bbox'], table['bbox']) > 0.5 and grid_fit(best) > grid_fit(table):
            out.append(best)
            swapped += 1
        else:
            out.append(table)
    return out, swapped


def split_across_cells(table, box):
    """Cut a line box at every column ruling it runs well across (the rule assign_lines uses for `straddle`)
    where the ruling separates two cells on that row. Returns the pieces, left to right ([box] if none)."""
    x0, y0, x1, y1 = (float(v) for v in box)
    cy, width = (y0 + y1) / 2, x1 - x0
    cuts = []
    for k, v in enumerate(table['v_rules'][1:-1], start=1):
        x = table_adapter._at(v, cy)
        if not x0 + 0.2 * width < x < x1 - 0.2 * width:
            continue
        slot = table_adapter._slot(table, x, cy)
        if slot is None:
            continue
        r = slot[0]
        if table['owner'][r][k - 1] != table['owner'][r][k]:
            cuts.append(x)
    if not cuts:
        return [list(box)]
    edges = [x0, *sorted(cuts), x1]
    return [[a, y0, b, y1] for a, b in zip(edges, edges[1:])]


CELL_INSET = 0.1          # share of a cell's width/height kept clear of its rulings when looking for ink
INK_DARKER = 0.75         # ink is darker than this share of the cell's median brightness (works under a shadow;
                          # at 0.6 the faint '7' of photo 21 broke into stubs)
MIN_GLYPH_HEIGHT = 0.3    # a glyph is at least this share of the cell's inner height
MIN_ROW_SHARE = 0.6       # a cell lower than this share of the table's median row height is not read


def _covered(box, lines) -> bool:
    """True when half of `box` or more lies under one of the line boxes."""
    area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
    for x0, y0, x1, y1 in lines:
        w, h = min(box[2], x1) - max(box[0], x0), min(box[3], y1) - max(box[1], y0)
        if w > 0 and h > 0 and w * h >= 0.5 * area:
            return True
    return False


def unread_cells(table, gray, taken, lines=()) -> list:
    """Cells no line landed in (index not in `taken`) that still hold text-sized ink: a lone row number pressed
    against a ruling is often skipped by the line detector (photo 21). -> [(cell index, box)]: the box VietOCR
    should read, the cell's full height and the ink's extent widened by half that height (inside the cell), since
    VietOCR misreads a crop cut tight around one glyph. Ruling stubs (thin and as long as the cell) and a uniform
    shadow are not ink. Ink lying under a line already read (`lines`, boxes) is that line's start or end, which
    was placed in the next cell by its centre: it is not read twice."""
    import cv2
    found = []
    rows = [c['bbox'][3] - c['bbox'][1] for c in table['cells'] if c.get('rowspan', 1) == 1]
    row_height = float(np.median(rows)) if rows else 0.0
    for index, cell in enumerate(table['cells']):
        if index in taken:
            continue
        x0, y0, x1, y1 = cell['bbox']
        if y1 - y0 < MIN_ROW_SHARE * row_height:
            continue                                        # a sliver row of the grid, not a line of text
        dx, dy = max(2.0, CELL_INSET * (x1 - x0)), max(2.0, CELL_INSET * (y1 - y0))
        ax, ay = int(round(x0 + dx)), int(round(y0 + dy))
        crop = gray[max(0, ay):max(0, int(round(y1 - dy))), max(0, ax):max(0, int(round(x1 - dx)))]
        if crop.shape[0] < 6 or crop.shape[1] < 4:
            continue
        ink = (crop < INK_DARKER * float(np.median(crop))).astype(np.uint8)
        count, _labels, stats, _centres = cv2.connectedComponentsWithStats(ink, connectivity=8)
        h_in, w_in = crop.shape
        boxes = []
        for x, y, w, h, _area in stats[1:count]:
            if h < MIN_GLYPH_HEIGHT * h_in:
                continue
            if (h >= 0.9 * h_in and w <= 0.25 * h) or (w >= 0.9 * w_in and h <= 0.25 * w):
                continue                                    # a ruling that leaks into the inset
            if y == 0 or y + h == h_in:
                continue                                    # a neighbouring row's text (or a thumb) over the ruling
            boxes.append((x, y, x + w, y + h))
        if boxes:
            ink = [ax + min(b[0] for b in boxes), ay + min(b[1] for b in boxes),
                   ax + max(b[2] for b in boxes), ay + max(b[3] for b in boxes)]
            if _covered(ink, lines):
                continue
            margin = 0.5 * (y1 - y0)
            left = max(x0, ink[0] - margin)
            right = min(x1, ink[2] + margin)
            found.append((index, [float(left), float(y0), float(right), float(y1)]))
    return found


def accept(table):
    """(keep, reason) for a table built from detected cells. The heuristic gates on empty columns and lines across
    rulings (tables.accept) guard against rulings read from letter stems; here the cells come from a table model
    and lines across a border are cut and read again, so only a grid too small to be a table is dropped."""
    if table['cols'] < 2 or table['rows'] * table['cols'] < 4:
        return False, 'too_small'
    stats = table.get('stats') or {}
    if stats.get('detected') and stats['placed'] / stats['detected'] < MIN_PLACED:
        return False, 'grid_mismatch'            # e.g. a page flattened so badly that rows fan out
    return True, ''


def _contains(region, point):
    x0, y0, x1, y1 = region['bbox']
    if not (x0 <= point[0] <= x1 and y0 <= point[1] <= y1):
        return False
    polygon = region.get('polygon')
    if polygon is None or len(polygon) < 3:
        return True
    import cv2
    return cv2.pointPolygonTest(np.float32(polygon), (float(point[0]), float(point[1])), False) >= 0


def region_of(regions, boxes):
    """Index of the smallest region holding each box centre, or None."""
    areas = [(r['bbox'][2] - r['bbox'][0]) * (r['bbox'][3] - r['bbox'][1]) for r in regions]
    out = []
    for x0, y0, x1, y1 in boxes:
        centre = ((x0 + x1) / 2, (y0 + y1) / 2)
        hits = [k for k, region in enumerate(regions) if _contains(region, centre)]
        out.append(min(hits, key=lambda k: areas[k]) if hits else None)
    return out


ROW_REGION_HEIGHT = 1.8   # a text region at most this many line heights tall holds a single row


def form_rows(regions, line_height):
    """(region index -> index it is read with, {group index: box}). A run of one-row text regions next to each
    other in the model's order is a form block (labels and values): it is read as one group whose rows come
    from the line geometry (reading_order), because on curled paper the model may pair or order a label and
    its value wrongly, or leave a value outside every region."""
    group, boxes = list(range(len(regions))), {}
    one_row = [r['label'] == 'text' and r['bbox'][3] - r['bbox'][1] <= ROW_REGION_HEIGHT * line_height
               for r in regions]
    start = None
    for k in range(len(regions) + 1):
        if k < len(regions) and one_row[k]:
            start = k if start is None else start
            continue
        if start is not None and k - start >= 2:
            members = range(start, k)
            for m in members:
                group[m] = start
            boxes[start] = [min(regions[m]['bbox'][0] for m in members), min(regions[m]['bbox'][1] for m in members),
                            max(regions[m]['bbox'][2] for m in members), max(regions[m]['bbox'][3] for m in members)]
        start = None
    return group, boxes


def parse_reply(reply):
    """Worker reply -> (regions [{label, score, bbox, polygon?}], tables [grid dict + 'region'])."""
    regions = [dict(region) for region in reply.get('regions', [])]
    found = []
    for entry in reply.get('tables', []):
        table = grid_from_cells(entry['cells'])
        if table is not None:
            table['region'] = entry['region']
            found.append(table)
    return regions, found


class StructureDetector(TextDetector):
    """The persistent structure worker; weights are hash-checked by the caller before it starts."""

    def __init__(self, python, layout_dir, cells_dir, script=None, extra_args=(), timeout: float = 300):
        from ..config import ROOT
        super().__init__(python=python, script=script or ROOT / 'src/structure_worker.py', model_dir=None,
                         extra_args=('--layout-dir', layout_dir, '--cells-dir', cells_dir, *extra_args),
                         timeout=timeout)

    def structure(self, img_bgr, cells=True):
        return parse_reply(self.request(img_bgr, what='bố cục', cells=bool(cells)))
