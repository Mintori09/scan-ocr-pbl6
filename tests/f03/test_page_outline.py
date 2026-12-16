"""T091: curved page outline (corners + points along each edge) and a Coons-patch warp, so a bent sheet is not cut.

A quad cuts off the parts of a curled sheet that bulge past the straight edges (demo photos: up to 11% of the paper
on 3032). Synthetic photos only; the 13 demo photos are measured offline (outputs/, personal data, not in git).
"""
import unittest

import cv2
import numpy as np

from .test_page_detect import desk, printed_page, QUAD
from scan_service.adapters import dewarp, page_detect
from scan_service.adapters.orientation import axis_score


def lined_page(width=800, height=1100):
    page = np.full((height, width, 3), 255, np.uint8)
    for y in range(90, height - 60, 45):
        cv2.line(page, (60, y), (width - 60, y), (0, 0, 0), 9)
    return page


def bowed_on_desk(page, bow=48, at=(350, 250), seed=0):
    """Top and bottom edges bowed into arcs (a sheet curling along its width), on a wooden desk.

    48 px on an 800 px wide sheet = 6%, about the largest edge bend measured on the demo photos (0.059)."""
    h, w = page.shape[:2]
    canvas = desk(1500, 1600, seed)
    x0, y0 = at
    yy, xx = np.mgrid[0:canvas.shape[0], 0:canvas.shape[1]].astype(np.float32)
    u = (xx - x0) / (w - 1)
    src_y = yy - y0 + bow * np.sin(np.pi * np.clip(u, 0, 1))          # the page moves down by up to `bow` px
    src_x = xx - x0
    inside = (src_x >= 0) & (src_x <= w - 1) & (src_y >= 0) & (src_y <= h - 1)
    warped = cv2.remap(page, src_x, src_y, cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    out = canvas.copy()
    out[inside] = warped[inside]
    return out, inside


def coverage(points, mask):
    poly = np.zeros(mask.shape, np.uint8)
    cv2.fillPoly(poly, [np.int32(np.round(points))], 1)
    return np.logical_and(poly, mask).sum() / mask.sum()


class OutlineTests(unittest.TestCase):
    def test_bowed_sheet_is_covered_by_the_outline_but_not_by_the_quad(self):
        photo, paper = bowed_on_desk(printed_page(800, 1100))
        edges, info = page_detect.detect_outline(photo)
        self.assertIsNotNone(edges, info)
        self.assertEqual(len(edges), 4)
        polygon = np.vstack([e[:-1] for e in edges])
        quad, _ = page_detect.detect_page(photo)
        self.assertGreater(coverage(polygon, paper), 0.99)
        self.assertLess(coverage(quad, paper), coverage(polygon, paper) - 0.01, 'the quad cuts the bulge')

    def test_edges_run_corner_to_corner_tl_tr_br_bl(self):
        photo = page_detect_photo()
        edges, _ = page_detect.detect_outline(photo)
        quad, _ = page_detect.detect_page(photo)
        for i, edge in enumerate(edges):
            self.assertGreaterEqual(len(edge), 5)
            # corners snap onto the paper contour (work scale: ~2.5 source px per pixel)
            np.testing.assert_allclose(edge[0], quad[i], atol=8)
            np.testing.assert_allclose(edge[-1], quad[(i + 1) % 4], atol=8)
            np.testing.assert_allclose(edge[-1], edges[(i + 1) % 4][0])

    def test_straight_sheet_gives_straight_edges(self):
        photo = page_detect_photo()
        edges, _ = page_detect.detect_outline(photo)
        for edge in edges:
            a, b = edge[0], edge[-1]
            d = (b - a) / np.linalg.norm(b - a)
            off = np.abs((edge - a) @ np.array([-d[1], d[0]]))
            self.assertLess(off.max(), 0.01 * np.linalg.norm(b - a))

    def test_wedge_shaped_paper_is_not_a_page(self):
        """Open book under a lamp: the bright patch is a wedge (one side ~10x its opposite), not a sheet seen in
        perspective; cutting along it threw away most of the page on 4 of 30 demo photos (top/bottom ratio 0.03-0.44)."""
        from .test_page_detect import place
        wedge = [[620, 300], [760, 300], [1250, 1700], [250, 1700]]
        edges, info = page_detect.detect_outline(place(desk(), printed_page(), wedge))
        self.assertIsNone(edges, info)
        self.assertEqual(info['reason'], 'not_page_shape')

    def test_tilted_page_keeps_its_outline(self):
        edges, info = page_detect.detect_outline(page_detect_photo())
        self.assertIsNotNone(edges, info)
        self.assertGreaterEqual(info['opposite'], page_detect.MIN_OPPOSITE)

    def test_untrusted_page_gives_no_outline(self):
        edges, info = page_detect.detect_outline(desk(seed=2))
        self.assertIsNone(edges)
        self.assertIn('reason', info)


def page_detect_photo():
    from .test_page_detect import place
    return place(desk(), printed_page(), QUAD)


class CoonsWarpTests(unittest.TestCase):
    def test_rectangle_edges_give_a_plain_crop(self):
        img = np.random.default_rng(0).integers(0, 255, (300, 400, 3), np.uint8)
        x = np.linspace(50, 349, 7)
        y = np.linspace(40, 239, 7)
        edges = [np.c_[x, np.full(7, 40)], np.c_[np.full(7, 349), y],
                 np.c_[x[::-1], np.full(7, 239)], np.c_[np.full(7, 50), y[::-1]]]
        out, matrix = dewarp.coons_warp(img, edges)
        self.assertEqual(out.shape[:2], (200, 300))
        self.assertLess(np.abs(out[5:-5, 5:-5].astype(int) - img[45:235, 55:345].astype(int)).mean(), 3)
        np.testing.assert_allclose(matrix @ [50, 40, 1], [0, 0, 1], atol=1e-6)

    def test_bowed_lines_come_out_straight(self):
        photo, _ = bowed_on_desk(lined_page())
        edges, info = page_detect.detect_outline(photo)
        self.assertIsNotNone(edges, info)
        flat, _ = dewarp.coons_warp(photo, edges)
        gray = cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY)
        rows = (gray < 100).mean(axis=1)
        self.assertGreater(rows.max(), 0.8, 'a printed rule fills its whole row once straightened')
        self.assertGreater(axis_score(flat), axis_score(photo) + 0.3)


class PreparePageOutlineTests(unittest.TestCase):
    CONFIG = {'dewarp': 'uvdoc', 'auto_corners': 'outline', 'user_corner_margin': 0.06}

    def test_outline_then_uvdoc(self):
        photo, _ = bowed_on_desk(lined_page())
        seen = {}

        def fake_uvdoc(image, model=None):
            seen['shape'] = image.shape
            return image
        out, matrix, info = dewarp.prepare_page(photo, None, 0, self.CONFIG, model=object(), _uvdoc=fake_uvdoc)
        self.assertEqual((info['corners_source'], info['crop']), ('auto', 'outline'))
        self.assertEqual(len(info['outline']), 4)
        self.assertIn('shape', seen)
        self.assertLess(seen['shape'][0] * seen['shape'][1], 0.8 * photo.shape[0] * photo.shape[1])

    def test_outline_without_uvdoc(self):
        photo, _ = bowed_on_desk(lined_page())
        config = {**self.CONFIG, 'outline_uvdoc': False}

        def no_uvdoc(image, model=None):
            raise AssertionError('UVDoc must not run')
        out, matrix, info = dewarp.prepare_page(photo, None, 90, config, model=object(), _uvdoc=no_uvdoc)
        self.assertEqual(info['dewarp'], 'outline')
        self.assertGreater(out.shape[1], out.shape[0], 'rotation is still applied')

    def test_nonlinear_warning_for_both_variants(self):
        from scan_service.pipeline import Processor
        self.assertEqual(Processor.geometry_warnings({'dewarp': 'outline'}), ['geometry_dewarp_nonlinear'])
        self.assertEqual(Processor.geometry_warnings({'dewarp': 'uvdoc'}), ['geometry_dewarp_nonlinear'])
        self.assertEqual(Processor.geometry_warnings({'dewarp': 'none'}), [])

    def test_untrusted_outline_keeps_the_whole_photo(self):
        photo = desk(seed=2)
        out, matrix, info = dewarp.prepare_page(photo, None, 0, self.CONFIG, model=object(),
                                                _uvdoc=lambda im, model=None: im)
        self.assertEqual(info['corners_source'], 'none')
        self.assertEqual(out.shape, photo.shape)


if __name__ == '__main__':
    unittest.main()
