"""T093: layout regions (PP-DocLayoutV3) and table cells (RT-DETR-L wired cell detector) -> page structure.

The models only give geometry and labels; every line is still read by VietOCR. These tests cover the server side
(no Paddle): grid from detected cell boxes, strips for tall tables, lines to regions and reading order, lines that
run across a cell border split for re-reading, and the IR built from regions.
"""
import sys
import unittest

import numpy as np

from scan_service.adapters import structure
from scan_service.adapters import tables as table_adapter
from scan_service.config import ROOT
from scan_service.ir_builder import build_page

sys.path.insert(0, str(ROOT / 'src'))
import structure_worker  # noqa: E402  (server-side helpers only; Paddle is imported inside main())


def grid_cells(xs, ys, merges=(), sag=0.0, width=None, tilt=0.0):
    """Cell boxes (axis-aligned, as a detector returns them) of a ruled grid with column rulings at xs and row
    rulings at ys. merges: (r, c, rs, cs). sag bends every row ruling down by `sag` px in the middle (a curled
    page); tilt raises the right end of every row ruling by `tilt` px per px (a turned photo)."""
    width = width or xs[-1]
    shift = lambda x: sag * 4 * (x / width) * (1 - x / width) - tilt * x

    def box(r, c, rs, cs):
        x0, x1 = xs[c], xs[c + cs]
        ends = [shift(x) for x in np.linspace(x0, x1, 9)]
        return [x0, ys[r] + min(ends), x1, ys[r + rs] + max(ends), 0.9]
    taken, out = set(), []
    for r, c, rs, cs in merges:
        taken |= {(r + i, c + j) for i in range(rs) for j in range(cs)}
        out.append(box(r, c, rs, cs))
    for r in range(len(ys) - 1):
        for c in range(len(xs) - 1):
            if (r, c) not in taken:
                out.append(box(r, c, 1, 1))
    return out


def spans(table):
    return sorted((c['row'], c['col'], c['rowspan'], c['colspan']) for c in table['cells'])


XS = [100, 160, 400, 520, 700]
YS = [200, 250, 290, 330]


class GridTests(unittest.TestCase):
    def test_plain_grid(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        self.assertEqual((table['rows'], table['cols'], table['status']), (3, 4, 'valid'))
        self.assertEqual(len(table['cells']), 12)
        self.assertTrue(all(v is not None for row in table['owner'] for v in row))

    def test_narrow_first_column_is_kept_when_its_edges_chain(self):
        """IMG_3032 (app run 07/12): the TT column is about 33 px wide and its cell edges wander by +-10 px on the
        flattened page, so its left and right edges chain into one ruling and all 26 TT cells were dropped. A
        group holding both the left and the right edge of one cell is two rulings."""
        rng = np.random.default_rng(3032)
        xs, ys = [40, 75, 160, 640, 700, 760, 820, 880], [100 + 44 * r for r in range(31)]
        cells = []
        for r in range(30):
            for c in range(7):
                x0, x1 = xs[c] + rng.uniform(-10, 10), xs[c + 1] + rng.uniform(-10, 10)
                if c == 0:
                    x1 = xs[1] + rng.uniform(-4, 10)                   # TT: 20..45 px wide, edges spread
                cells.append([x0, ys[r] + rng.uniform(-2, 2), x1, ys[r + 1] + rng.uniform(-2, 2), 0.9])
        table = structure.grid_from_cells(cells)
        self.assertEqual((table['rows'], table['cols']), (30, 7))
        self.assertEqual(table['stats']['placed'], len(cells))

    def test_merged_header_keeps_its_span(self):
        table = structure.grid_from_cells(grid_cells(XS, YS, merges=[(0, 2, 1, 2), (0, 0, 2, 1)]))
        self.assertEqual((table['rows'], table['cols']), (3, 4))
        self.assertIn((0, 2, 1, 2), spans(table))
        self.assertIn((0, 0, 2, 1), spans(table))
        self.assertEqual(len(table['cells']), 10)          # 12 slots, two 2-slot merges

    def test_missing_cell_is_filled(self):
        cells = grid_cells(XS, YS)
        del cells[5]
        table = structure.grid_from_cells(cells)
        self.assertEqual((table['rows'], table['cols']), (3, 4))
        self.assertEqual(len(table['cells']), 12)

    def test_rows_follow_a_curled_page(self):
        xs = [100 + 80 * k for k in range(12)]
        ys = [200 + 40 * k for k in range(9)]
        table = structure.grid_from_cells(grid_cells(xs, ys, sag=18, width=1000))
        self.assertEqual((table['rows'], table['cols']), (8, 11))
        self.assertEqual(len(table['cells']), 88)

    def test_full_width_rows_on_a_turned_photo(self):
        """A full-width cell (a section heading inside a table) on a turned photo: its box is as tall as the
        tilt, so its edges must not be taken as straight rulings."""
        xs = [40, 70, 150, 620, 670, 720, 780, 830, 880, 930, 1050, 1090, 1140]
        ys = [100 + 45 * k for k in range(10)]
        cols = len(xs) - 1
        table = structure.grid_from_cells(grid_cells(xs, ys, merges=[(3, 0, 1, cols), (4, 0, 1, cols)],
                                                     tilt=0.018, width=1200))
        self.assertEqual((table['rows'], table['cols']), (9, 12))
        self.assertIn((3, 0, 1, cols), spans(table))
        self.assertIn((4, 0, 1, cols), spans(table))
        self.assertEqual(len(table['cells']), 9 * 12 - 2 * (cols - 1))

    def test_lines_are_placed_in_model_cells(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        hits = table_adapter.assign_lines([table], [[110, 260, 150, 280], [410, 300, 500, 320], [10, 10, 50, 30]])
        self.assertEqual(table['cells'][hits[0][1]]['row'], 1)
        self.assertEqual(table['cells'][hits[0][1]]['col'], 0)
        self.assertEqual((table['cells'][hits[1][1]]['row'], table['cells'][hits[1][1]]['col']), (2, 2))
        self.assertIsNone(hits[2])
        self.assertFalse(hits[0][2])

    def test_a_grid_that_does_not_fit_its_cells_needs_review(self):
        """Cells the grid cannot place (they overlap others) or many slots no cell covers: the page was not
        flattened well enough for one grid, so the table is marked for review."""
        good = structure.grid_from_cells(grid_cells(XS, YS))
        self.assertEqual(good['stats'], {'detected': 12, 'placed': 12, 'filled': 0})
        cells = grid_cells(XS, YS)
        holes = structure.grid_from_cells([c for k, c in enumerate(cells) if k % 3])
        self.assertEqual(holes['status'], 'needs_review')
        self.assertEqual(holes['stats']['filled'], 4)

    def test_accept_drops_a_grid_that_places_under_half_its_cells(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        self.assertEqual(structure.accept(table), (True, ''))
        table['stats'] = {'detected': 125, 'placed': 36, 'filled': 8}
        self.assertEqual(structure.accept(table), (False, 'grid_mismatch'))

    def test_too_few_cells_is_no_table(self):
        self.assertIsNone(structure.grid_from_cells([[0, 0, 10, 10, 0.9]]))

    def test_kinked_table_rows_follow_each_column(self):
        """Cell boxes the detector gave on the flattened page of demo photo 3029 (4 x 6, no merged cells). The
        paper is creased: the rows drop by about 0.1 px per px over the two left columns and run flat on the
        right, which no single tilt + bend fits, so the shared-shape grid put the left columns one row low.
        Every column holds one cell per row, so the k-th cell from the top of each column is row k."""
        cells = [  # exact worker output: rounding these to 0.1 px is enough to flip the shared-shape search
            [207.80997467041016, 598.1849250793457, 312.2555389404297, 661.6809310913086, 0.9678], [311.5943603515625, 569.1359672546387, 598.295654296875, 651.8242568969727, 0.9673],
            [696.2354736328125, 566.619010925293, 848.0806274414062, 622.3302764892578, 0.962], [847.249755859375, 557.8446674346924, 962.2402954101562, 618.1779479980469, 0.9602],
            [209.60271072387695, 721.7098236083984, 310.3395080566406, 770.3771667480469, 0.9586], [598.2198181152344, 568.9231815338135, 696.6171264648438, 622.5178680419922, 0.9579],
            [309.4984893798828, 691.9123077392578, 596.5986022949219, 757.9472351074219, 0.9575], [310.7951354980469, 621.2296981811523, 597.692138671875, 686.8079376220703, 0.9564],
            [209.18255615234375, 687.1625823974609, 310.4298400878906, 732.0917510986328, 0.9558], [208.67678451538086, 652.3056945800781, 311.29383850097656, 696.1787414550781, 0.9539],
            [310.35401916503906, 656.0520935058594, 597.1420593261719, 721.5042572021484, 0.9526], [846.9263916015625, 609.7440948486328, 961.913330078125, 653.4341201782227, 0.9496],
            [694.1893310546875, 691.2335968017578, 846.2559814453125, 728.1142272949219, 0.9494], [158.45752239227295, 607.841381072998, 208.33523178100586, 662.0561141967773, 0.9494],
            [695.21533203125, 654.1017456054688, 846.970947265625, 692.3073120117188, 0.9488], [597.6966857910156, 621.474479675293, 696.28662109375, 656.8485488891602, 0.9481],
            [695.9901123046875, 618.8862152099609, 847.635986328125, 656.635871887207, 0.9474], [596.9483337402344, 656.3398742675781, 695.5975952148438, 692.5136871337891, 0.9464],
            [846.4764404296875, 645.6922225952148, 961.0616455078125, 690.7180938720703, 0.9462], [845.9822387695312, 684.8439025878906, 960.36328125, 728.1319885253906, 0.946],
            [596.1488647460938, 692.1359252929688, 694.7176513671875, 727.9881896972656, 0.9447], [159.26514148712158, 661.7673492431641, 208.90824127197266, 697.2397766113281, 0.9358],
            [161.0916872024536, 732.4053192138672, 210.28475189208984, 774.4427642822266, 0.935], [160.30514907836914, 696.3414764404297, 209.4554672241211, 733.8170623779297, 0.9309],
        ]
        table = structure.grid_from_cells(cells)
        self.assertEqual((table['rows'], table['cols'], table['status']), (4, 6, 'valid'))
        self.assertEqual(table['stats'], {'detected': 24, 'placed': 24, 'filled': 0})
        for x0, y0, x1, y1, _s in cells:            # a text line at each detected cell's centre lands in that cell
            hit = table_adapter.assign_lines([table], [[x0 + 8, (y0 + y1) / 2 - 6, x1 - 8, (y0 + y1) / 2 + 6]])[0]
            cell = table['cells'][hit[1]]
            column = sorted(c for c in cells if abs(c[0] - x0) < 20)
            self.assertEqual(cell['row'], sorted(c[1] for c in column).index(y0))

    def test_synthetic_kinked_grid(self):
        """A grid whose rows drop steeply left of x=300 and are flat right of it (a crease)."""
        xs, ys = [100, 160, 300, 500, 620, 760], [200, 240, 275, 310, 345]
        drop = lambda x: 0.11 * max(0.0, 300 - x)
        cells = []
        for r in range(len(ys) - 1):
            for c in range(len(xs) - 1):
                ends = [drop(x) for x in np.linspace(xs[c], xs[c + 1], 9)]
                cells.append([xs[c], ys[r] + min(ends), xs[c + 1], ys[r + 1] + max(ends), 0.9])
        table = structure.grid_from_cells(cells)
        self.assertEqual((table['rows'], table['cols'], table['status']), (4, 5, 'valid'))
        self.assertEqual(table['stats']['placed'], 20)

    def test_creased_table_with_merged_cells_links_row_edges_column_to_column(self):
        """IMG_3033: a creased page under a wide name column. Left of it every row ruling drops by a share of the
        distance to the crease that grows down the page (20 px at the first data row, 45 px at the bottom), so no
        shared tilt + bend fits; and the two-row header, a section row and merged header cells keep the k-th
        cell of a column from being row k. Rows are found by linking cell edges from column to column."""
        xs = [40, 80, 170, 640, 700, 760, 820, 880, 940, 1000, 1170, 1240, 1320]
        ys = [40, 82, 125, 170] + [212 + 42 * k for k in range(9)]
        drop = lambda r, x: (0.02 + 0.005 * r) * max(0.0, 640 - x)
        cols = len(xs) - 1

        def box(r, c, rs, cs):
            tops = [ys[r] + drop(r, x) for x in np.linspace(xs[c], xs[c + cs], 9)]
            bottoms = [ys[r + rs] + drop(r + rs, x) for x in np.linspace(xs[c], xs[c + cs], 9)]
            return [xs[c], min(tops), xs[c + cs], max(bottoms), 0.9]
        merges = [(0, c, 2, 1) for c in (0, 1, 2, 3, 4, 5, 11)] + [(0, 6, 1, 3), (0, 9, 1, 2), (2, 1, 1, cols - 1)]
        taken = {(r + i, c + j) for r, c, rs, cs in merges for i in range(rs) for j in range(cs)} | {(2, 0)}
        cells = [box(*m) for m in merges]
        cells += [box(r, c, 1, 1) for r in range(len(ys) - 1) for c in range(cols) if (r, c) not in taken]
        table = structure.grid_from_cells(cells)
        self.assertEqual((table['rows'], table['cols']), (12, 12))
        self.assertEqual(table['stats'], {'detected': len(cells), 'placed': len(cells), 'filled': 1})
        self.assertTrue(structure.accept(table)[0])
        for merge in merges:
            self.assertIn(merge, spans(table))
        for r in range(3, 12):                       # a text line in the middle of each data cell lands in it
            for c in range(cols):
                x = (xs[c] + xs[c + 1]) / 2
                y = (ys[r] + ys[r + 1]) / 2 + drop(r, x)
                hit = table_adapter.assign_lines([table], [[x - 8, y - 5, x + 8, y + 5]])[0]
                self.assertEqual((table['cells'][hit[1]]['row'], table['cells'][hit[1]]['col']), (r, c))

    def test_column_order_is_not_used_when_a_cell_spans_columns(self):
        """With a merged cell the k-th cell of a column is not row k; the shared-shape grid stays."""
        table = structure.grid_from_cells(grid_cells(XS, YS, merges=[(0, 2, 1, 2)]))
        self.assertIn((0, 2, 1, 2), spans(table))
        self.assertEqual((table['rows'], table['cols']), (3, 4))


class StraddleTests(unittest.TestCase):
    def test_line_across_a_column_ruling_is_cut_there(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        pieces = structure.split_across_cells(table, [380, 255, 470, 285])
        self.assertEqual(len(pieces), 2)
        self.assertAlmostEqual(pieces[0][2], 400, delta=2)
        self.assertAlmostEqual(pieces[1][0], 400, delta=2)

    def test_line_inside_one_cell_is_not_cut(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        self.assertEqual(structure.split_across_cells(table, [170, 255, 390, 285]), [[170, 255, 390, 285]])


class UnreadCellTests(unittest.TestCase):
    """Photo 21: the row numbers 6 and 7 sit alone against the column ruling in a thumb's shadow; the line
    detector found no box there and the TT cells stayed empty. A cell with no line but text-sized ink in it is
    handed back with the ink's box, to be read by VietOCR."""

    def page(self):
        import cv2
        gray = np.full((400, 800), 255, np.uint8)
        for x in XS:
            cv2.line(gray, (x, YS[0]), (x, YS[-1]), 0, 2)
        for y in YS:
            cv2.line(gray, (XS[0], y), (XS[-1], y), 0, 2)
        gray[YS[1]:YS[3], XS[0]:XS[1]] = 150                                 # the shadow
        cv2.putText(gray, '7', (112, 318), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 100, 2)  # row 2, TT column, faint
        return gray

    def test_cell_with_ink_and_no_line_is_returned_with_a_box_to_read(self):
        """The box is the cell's height and the ink's extent widened by half that height: VietOCR read the
        bare ink of the photo-21 '6' as 'ẹ' (0.33) and the cell as '6' (0.91)."""
        table = structure.grid_from_cells(grid_cells(XS, YS))
        found = structure.unread_cells(table, self.page(), taken=set())
        self.assertEqual(len(found), 1)
        index, box = found[0]
        cell = table['cells'][index]
        self.assertEqual((cell['row'], cell['col']), (2, 0))
        x0, y0, x1, y1 = cell['bbox']
        self.assertTrue(x0 <= box[0] <= 112 and 128 <= box[2] <= x1, box)
        self.assertEqual((box[1], box[3]), (y0, y1))

    def test_cell_that_already_has_a_line_is_skipped(self):
        table = structure.grid_from_cells(grid_cells(XS, YS))
        index = next(i for i, c in enumerate(table['cells']) if (c['row'], c['col']) == (2, 0))
        self.assertEqual(structure.unread_cells(table, self.page(), taken={index}), [])

    def test_text_of_the_next_row_reaching_over_the_ruling_is_not_this_cells_text(self):
        """Photo 21, bottom of a curled page: the last row's text sagged over the ruling into a thin cell above and
        was read as 'ái lưa'. Ink that touches the top or bottom of the cell's inner area belongs to a neighbour."""
        import cv2
        table = structure.grid_from_cells(grid_cells(XS, YS))
        gray = self.page()
        cv2.rectangle(gray, (540, 280), (556, 306), 20, -1)                  # crosses the ruling at y=290, column 3
        found = [table['cells'][i] for i, _box in structure.unread_cells(table, gray, taken=set())]
        self.assertEqual([(c['row'], c['col']) for c in found], [(2, 0)])

    def test_ink_under_a_line_already_read_is_not_read_again(self):
        """Photo 22: the section row 'HỌC KỲ 2 ...' starts in the TT column, its line was placed in the next cell
        by its centre, and the TT cell was read again as 'HỌC'. Ink covered by a read line's box is skipped."""
        table = structure.grid_from_cells(grid_cells(XS, YS))
        line = [105, 296, 380, 324]                                       # starts over the '7', centre in column 1
        self.assertEqual(structure.unread_cells(table, self.page(), taken=set(), lines=[line]), [])

    def test_a_sliver_row_is_not_read(self):
        """Photo 21: the grid had a 17 px row (median 44 px) laid over the tops of the next row's letters. A cell
        much lower than the table's rows cannot hold its own line of text."""
        import cv2
        gray = np.full((300, 300), 255, np.uint8)
        cells = [{'row': r, 'col': 0, 'rowspan': 1, 'colspan': 1, 'bbox': [10.0, 10.0 + 40 * r, 200.0, 50.0 + 40 * r]}
                 for r in range(4)]
        cells.append({'row': 4, 'col': 0, 'rowspan': 1, 'colspan': 1, 'bbox': [10.0, 170.0, 200.0, 186.0]})
        cv2.rectangle(gray, (40, 174), (46, 182), 0, -1)                     # glyph tops inside the sliver
        self.assertEqual(structure.unread_cells({'cells': cells}, gray, taken={0, 1, 2, 3}), [])

    def test_rulings_and_shadow_alone_are_not_text(self):
        import cv2
        table = structure.grid_from_cells(grid_cells(XS, YS))
        gray = self.page()
        cv2.rectangle(gray, (110, 295), (150, 325), 120, -1)                 # erase the digit, keep the shadow
        self.assertEqual(structure.unread_cells(table, gray, taken=set()), [])


class StripTests(unittest.TestCase):
    def test_short_table_is_one_window(self):
        self.assertEqual(structure_worker.strips(300, 1000), [(0, 300, 0, 300)])

    def test_tall_table_windows_cover_it_and_keep_zones_partition_it(self):
        windows = structure_worker.strips(2000, 1000)
        self.assertGreater(len(windows), 2)
        self.assertEqual(windows[0][0], 0)
        self.assertEqual(windows[-1][1], 2000)
        for (_t, _b, _kt, kb), (_t2, _b2, kt2, _kb2) in zip(windows, windows[1:]):
            self.assertEqual(kb, kt2)
        for top, bottom, keep_top, keep_bottom in windows:
            self.assertLessEqual(bottom - top, 600)
            self.assertGreaterEqual(keep_top - top, 0)
            self.assertGreaterEqual(bottom - keep_bottom, 0)
        self.assertEqual((windows[0][2], windows[-1][3]), (0, 2000))

    def test_cells_cut_by_a_window_edge_inside_the_table_are_dropped(self):
        cut = structure_worker.cut_by_window
        self.assertTrue(cut(500, 599, 400, 1000, 2000))       # runs past the window bottom (window 600 high)
        self.assertTrue(cut(1, 40, 400, 1000, 2000))          # starts at the window top
        self.assertFalse(cut(1, 40, 0, 600, 2000))            # the window top is the table top
        self.assertFalse(cut(560, 599, 1400, 2000, 2000))     # the window bottom is the table bottom
        self.assertFalse(cut(200, 260, 400, 1000, 2000))


class RegionTests(unittest.TestCase):
    REGIONS = [{'label': 'doc_title', 'bbox': [100, 50, 900, 120]},
               {'label': 'text', 'bbox': [520, 150, 900, 400]},      # the model reads the right block first
               {'label': 'text', 'bbox': [100, 150, 480, 400]},
               {'label': 'seal', 'bbox': [600, 450, 800, 650]}]

    def test_lines_take_the_region_under_their_centre(self):
        boxes = [[150, 60, 850, 110], [110, 160, 470, 190], [530, 160, 890, 190], [100, 900, 300, 930]]
        self.assertEqual(structure.region_of(self.REGIONS, boxes), [0, 2, 1, None])

    def test_ir_follows_region_order_and_marks_titles(self):
        def line(box, text):
            return {'bbox': box, 'text': text, 'confidence': 0.99}
        result = {'page_id': 'p', 'page_index': 0, 'status': 'ready', 'width': 1000, 'height': 1000,
                  'source_width': 1000, 'source_height': 1000,
                  'original': {'artifact_id': 'a', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'selected': {'artifact_id': 'b', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'matrix': np.eye(3).tolist(), 'warnings': [], 'regions': self.REGIONS,
                  'lines': [line([150, 60, 850, 110], 'TIEU DE'), line([110, 160, 470, 190], 'trai mot'),
                            line([110, 200, 470, 230], 'trai hai'), line([530, 160, 890, 190], 'phai mot')]}
        page = build_page(result)
        texts = [e['text_raw'] for e in page['elements']]
        self.assertEqual(texts, ['TIEU DE', 'phai mot', 'trai mot trai hai'])
        self.assertEqual(page['elements'][0]['kind'], 'heading')
        self.assertEqual(page['elements'][0]['style']['heading_level'], 1)
        self.assertEqual(page['elements'][1]['kind'], 'paragraph')


    def test_form_label_and_value_on_one_row_are_read_left_to_right(self):
        """A form row: the label and its value come as two one-line regions, the value sometimes first in the
        model's order. One-line text regions on the same row are read as one row, left to right."""
        regions = [{'label': 'text', 'bbox': [300, 150, 700, 185]},          # value first in the model's order
                   {'label': 'text', 'bbox': [100, 150, 250, 185]},
                   {'label': 'text', 'bbox': [100, 300, 900, 420]}]          # a paragraph below
        def line(box, text):
            return {'bbox': box, 'text': text, 'confidence': 0.99}
        result = {'page_id': 'p', 'page_index': 0, 'status': 'ready', 'width': 1000, 'height': 1000,
                  'source_width': 1000, 'source_height': 1000,
                  'original': {'artifact_id': 'a', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'selected': {'artifact_id': 'b', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'matrix': np.eye(3).tolist(), 'warnings': [], 'regions': regions,
                  'lines': [line([310, 155, 690, 182], 'NGUYEN VAN A'), line([110, 155, 240, 182], 'Ho va ten:'),
                            line([110, 310, 890, 340], 'Doan van mot'), line([110, 350, 890, 380], 'dong hai')]}
        texts = [e['text_raw'] for e in build_page(result)['elements']]
        self.assertEqual(texts[0], 'Ho va ten: NGUYEN VAN A')


    def test_form_block_keeps_rows_from_line_geometry(self):
        """A run of one-row regions is one form block: rows inside come from the lines, so a value the model left
        outside every region and a label region that sits half a row off still pair up."""
        regions = [{'label': 'doc_title', 'bbox': [300, 40, 700, 90]},
                   {'label': 'text', 'bbox': [100, 150, 250, 185]},          # 'Ho va ten:'
                   {'label': 'text', 'bbox': [100, 178, 250, 215]},          # 'Ngay sinh:', half a row low
                   {'label': 'text', 'bbox': [300, 195, 500, 225]},          # its value
                   {'label': 'text', 'bbox': [100, 300, 900, 420]}]
        def line(box, text):
            return {'bbox': box, 'text': text, 'confidence': 0.99}
        result = {'page_id': 'p', 'page_index': 0, 'status': 'ready', 'width': 1000, 'height': 1000,
                  'source_width': 1000, 'source_height': 1000,
                  'original': {'artifact_id': 'a', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'selected': {'artifact_id': 'b', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'matrix': np.eye(3).tolist(), 'warnings': [], 'regions': regions,
                  'lines': [line([300, 50, 700, 85], 'TIEU DE'),
                            line([310, 155, 690, 182], 'NGUYEN VAN A'),                 # in no region
                            line([110, 155, 240, 182], 'Ho va ten:'),
                            line([110, 197, 240, 222], 'Ngay sinh:'), line([310, 197, 480, 222], '1/1/2005'),
                            line([110, 310, 890, 340], 'Doan van mot')]}
        texts = [e['text_raw'] for e in build_page(result)['elements']]
        self.assertEqual(texts[:3], ['TIEU DE', 'Ho va ten: NGUYEN VAN A', 'Ngay sinh: 1/1/2005'])

    def test_curled_form_value_above_the_block_pairs_in_order(self):
        """IMG_3029 (boxes measured 07/12): the value column sits about 0.7 row above the labels and the first
        value lies above every region of the block, its centre right of the block. The value still joins the block
        and the k-th label goes with the k-th value."""
        regions = [{'label': 'paragraph_title', 'bbox': [366, 224, 727, 276]},
                   {'label': 'text', 'bbox': [157, 328, 275, 361]}, {'label': 'text', 'bbox': [157, 362, 278, 395]},
                   {'label': 'text', 'bbox': [381, 339, 496, 374]}, {'label': 'text', 'bbox': [157, 395, 261, 426]},
                   {'label': 'text', 'bbox': [377, 406, 506, 441]}, {'label': 'text', 'bbox': [155, 494, 283, 533]},
                   {'label': 'text', 'bbox': [155, 526, 453, 594]}, {'label': 'table', 'bbox': [156, 554, 964, 780]}]
        labels = [([151, 320, 276, 365], 'Ho va ten:'), ([151, 354, 280, 396], 'Ngay sinh:'),
                  ([154, 392, 261, 425], 'Noi sinh:'), ([149, 423, 217, 463], 'Lop:'),
                  ([149, 451, 323, 496], 'Nganh dao tao:'), ([151, 487, 285, 532], 'He dao tao:')]
        values = [([376, 296, 713, 338], 'NGUYEN VAN A'), ([376, 333, 495, 373], '1/1/2005'),
                  ([374, 364, 596, 406], 'Thanh pho X'), ([372, 397, 506, 442], '23T_A'),
                  ([370, 429, 604, 476], 'Cong nghe'), ([370, 468, 493, 511], 'Chinh quy')]
        # text height and axis (x0, y0, x1, y1) from the polygons: rows are 33 px apart, text is 37 px high
        shape = {'NGUYEN VAN A': (37.5, [376.5, 319.0, 713.0, 314.5]), 'Ho va ten:': (37.6, [152.0, 346.5, 275.0, 339.0]),
                 '1/1/2005': (35.1, [377.0, 355.5, 494.0, 350.5]), 'Ngay sinh:': (37.0, [151.5, 377.5, 279.5, 372.5]),
                 'Thanh pho X': (37.5, [374.5, 387.5, 595.5, 383.0]), 'Noi sinh:': (33.0, [154.0, 408.5, 261.0, 408.5]),
                 '23T_A': (37.6, [373.0, 423.5, 504.5, 416.0]), 'Lop:': (40.0, [149.0, 443.0, 217.0, 443.0]),
                 'Cong nghe': (35.5, [370.5, 458.0, 603.5, 446.5]),
                 'Nganh dao tao:': (35.6, [150.0, 478.5, 322.0, 469.0]),
                 'Chinh quy': (38.0, [370.5, 492.0, 492.0, 487.0]), 'He dao tao:': (38.1, [152.0, 513.0, 284.0, 506.0]),
                 'Ket qua qua trinh:': (44.3, [152.5, 573.0, 453.5, 544.0])}
        lines = [{'bbox': box, 'text': text, 'confidence': 0.99, 'height': shape.get(text, (None,))[0],
                  'axis': shape.get(text, (None, None))[1]}
                 for box, text in [([366, 226, 724, 270], 'KET QUA')] + values + labels +
                 [([150, 522, 456, 595], 'Ket qua qua trinh:')]]
        for l in lines:
            if l['height'] is None:
                del l['height'], l['axis']
        result = {'page_id': 'p', 'page_index': 0, 'status': 'ready', 'width': 1077, 'height': 2000,
                  'source_width': 1077, 'source_height': 2000,
                  'original': {'artifact_id': 'a', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'selected': {'artifact_id': 'b', 'sha256': '0' * 64, 'mime': 'image/png'},
                  'matrix': np.eye(3).tolist(), 'warnings': [], 'regions': regions, 'lines': lines}
        texts = [e['text_raw'] for e in build_page(result)['elements']]
        self.assertEqual(texts[1:7], [f'{a} {b}' for (_, a), (_, b) in zip(labels, values)])
        self.assertEqual(texts[7], 'Ket qua qua trinh:')


class ParseTests(unittest.TestCase):
    def test_reply_becomes_regions_and_tables(self):
        reply = {'size': [1000, 1000], 'regions': [{'label': 'table', 'score': 0.9, 'bbox': [90, 190, 710, 340]}],
                 'tables': [{'region': 0, 'cells': grid_cells(XS, YS)}]}
        regions, found = structure.parse_reply(reply)
        self.assertEqual(regions[0]['label'], 'table')
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]['rows'], found[0]['cols']), (3, 4))
        self.assertEqual(found[0]['region'], 0)


if __name__ == '__main__':
    unittest.main()
