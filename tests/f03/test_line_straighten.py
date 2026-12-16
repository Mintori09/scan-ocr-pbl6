"""T092: straighten a curved text line inside its crop before VietOCR reads it (user report 06/12/2026: after
flattening, words are still bent, squeezed or stretched).

The detector returns a quad per line; on a curled page the quad of a bent line is taller than the text, so VietOCR
(fixed input height) sees small, bent letters. straighten_line moves each column so the ink centre lies on one row,
then crops tightly. No new model: geometry only, VietOCR still reads every crop.
"""
import unittest

import cv2
import numpy as np

from scan_service.adapters.line_straighten import ink_centre_curve, straighten_line
from scan_service.adapters import recognizer as recognizer_adapter


def text_line(width=900, height=60, text='Dong chu mau de kiem tra nan thang 0123456789'):
    img = np.full((height, width, 3), 255, np.uint8)
    cv2.putText(img, text, (10, int(height * 0.7)), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2, cv2.LINE_AA)
    return img


def bend(img, sag=22, pad=30):
    """Arc the line by `sag` px (middle lower than the ends), inside a crop `pad` px taller on each side."""
    h, w = img.shape[:2]
    canvas = np.full((h + 2 * pad + sag, w, 3), 255, np.uint8)
    canvas[pad:pad + h] = img
    yy, xx = np.mgrid[0:canvas.shape[0], 0:w].astype(np.float32)
    shift = sag * np.sin(np.pi * xx / (w - 1))
    return cv2.remap(canvas, xx, yy - shift, cv2.INTER_LINEAR, borderValue=(255, 255, 255))


def spread(curve):
    return float(np.max(curve) - np.min(curve))


class StraightenTests(unittest.TestCase):
    def test_bent_line_comes_out_straight_and_tight(self):
        bent = bend(text_line())
        before = ink_centre_curve(bent)
        self.assertGreater(spread(before), 15)
        out, info = straighten_line(bent)
        self.assertTrue(info['bent'])
        self.assertLess(spread(ink_centre_curve(out)), 6)
        self.assertLess(out.shape[0], bent.shape[0] * 0.8, 'cropped to the straightened text')
        self.assertEqual(out.shape[1], bent.shape[1])

    def test_straight_line_is_left_alone(self):
        line = text_line()
        out, info = straighten_line(line)
        self.assertFalse(info['bent'])
        np.testing.assert_array_equal(out, line)

    def test_blank_or_tiny_crop_is_left_alone(self):
        blank = np.full((40, 300, 3), 255, np.uint8)
        out, info = straighten_line(blank)
        self.assertFalse(info['bent'])
        np.testing.assert_array_equal(out, blank)
        tiny = text_line(width=60, height=20, text='ab')
        out, _ = straighten_line(tiny)
        self.assertEqual(out.shape, tiny.shape)

    def test_letters_keep_their_height(self):
        """Straightening must not squeeze or stretch the letters: ink height per column stays the same."""
        line = text_line()
        bent = bend(line)
        out, _ = straighten_line(bent)
        ink = lambda im: (cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) < 128).sum(axis=0)
        np.testing.assert_allclose(ink(out).sum(), ink(bent).sum(), rtol=0.06)


class RecognizerHookTests(unittest.TestCase):
    def test_read_polys_straightens_only_when_asked(self):
        bent = bend(text_line())
        h, w = bent.shape[:2]
        poly = [[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]]
        seen = []

        class Probe(recognizer_adapter.Recognizer):
            def __init__(self):
                pass

            def _read_crops(self, crops):
                seen.append(crops[0].shape)
                return [('', None)]
        Probe().read_polys(bent, [poly], pad=0.0)
        Probe().read_polys(bent, [poly], pad=0.0, straighten=True)
        self.assertEqual(seen[0][:2], (h - 1, w - 1))           # poly_crop measures corner to corner
        self.assertLess(seen[1][0], h * 0.8)


class RetryPadTests(unittest.TestCase):
    """T094: VietOCR reads a nearly square one-character crop (a table digit) as '-' with the line pad; such a
    line was dropped. A read with no letter or digit is read once more with a wider pad (measured on the 13
    demo photos: 100 of 960 lines dropped, 88 recovered)."""

    def test_unreadable_line_is_read_again_with_a_wider_pad(self):
        img = np.full((200, 200, 3), 255, np.uint8)
        poly = [[50, 50], [80, 50], [80, 80], [50, 80]]
        widths = []

        class Probe(recognizer_adapter.Recognizer):
            def __init__(self):
                pass

            def _read_crops(self, crops):
                widths.extend(c.shape[1] for c in crops)
                return [('3', 0.9) if c.shape[1] > 45 else ('-', 0.8) for c in crops]
        self.assertEqual(Probe().read_polys(img, [poly], pad=0.15), [('-', 0.8)])
        self.assertEqual(Probe().read_polys(img, [poly], pad=0.15, retry_pad=0.4), [('3', 0.9)])
        self.assertEqual(len(widths), 3)                       # one read, then one read + one retry

    def test_readable_lines_are_not_read_twice(self):
        img = np.full((200, 400, 3), 255, np.uint8)
        calls = []

        class Probe(recognizer_adapter.Recognizer):
            def __init__(self):
                pass

            def _read_crops(self, crops):
                calls.append(len(crops))
                return [('ok', 0.9)] * len(crops)
        Probe().read_polys(img, [[[10, 10], [300, 10], [300, 40], [10, 40]]], pad=0.15, retry_pad=0.4)
        self.assertEqual(calls, [1])


class Reads(recognizer_adapter.Recognizer):
    """Records every crop; answers come from `answer(crop)`."""

    def __init__(self, answer):
        self.answer, self.crops = answer, []

    def _read_crops(self, crops):
        self.crops += crops
        return [self.answer(c) for c in crops]


class ShadowedPaperTests(unittest.TestCase):
    """TABLE-03: VietOCR stops at a shadow edge ("1. H" for a whole line); a crop on dark paper is read with its
    lighting evened out. Lit paper is read as it is."""
    POLY = [[10, 10], [390, 10], [390, 50], [10, 50]]

    def read(self, paper):
        img = np.full((60, 400, 3), paper, np.uint8)
        img[25:35, 30:200] = paper // 4                          # ink
        probe = Reads(lambda c: ('text', 0.95))
        probe.read_polys(img, [self.POLY], pad=0.0)
        return img, probe.crops[0]

    def test_dark_paper_is_brightened_before_reading(self):
        img, seen = self.read(90)
        self.assertGreater(np.median(seen), 200)
        self.assertLess(seen.min(), 120)                        # the ink stays dark
        self.assertEqual(int(img[0, 0, 0]), 90)                 # the page itself is not changed

    def test_lit_paper_is_read_as_it_is(self):
        img, seen = self.read(200)
        self.assertEqual(int(np.median(seen)), 200)


class TightReadTests(unittest.TestCase):
    """TABLE-03: on a curved line the padded box takes in the neighbouring line; an unsure read is tried again
    without the pad and the surer one is kept."""
    POLY = [[20, 40], [380, 40], [380, 80], [20, 80]]

    def read(self, padded, tight):
        probe = Reads(lambda c: padded if c.shape[0] > 41 else tight)
        out = probe.read_polys(np.full((120, 400, 3), 255, np.uint8), [self.POLY], pad=0.15)
        return out[0], len(probe.crops)

    def test_surer_tight_read_replaces_an_unsure_one(self):
        self.assertEqual(self.read(('garbled words', 0.75), ('the real line', 0.92)), (('the real line', 0.92), 2))

    def test_kept_when_not_clearly_surer_or_when_text_is_lost(self):
        for tight in (('the real line', 0.77), ('the', 0.99)):
            self.assertEqual(self.read(('garbled words', 0.75), tight)[0], ('garbled words', 0.75))

    def test_sure_and_very_short_reads_are_not_read_again(self):
        for padded in (('a sure line', 0.95), ('1', 0.5)):
            self.assertEqual(self.read(padded, ('I', 0.99)), (padded, 1))


if __name__ == '__main__':
    unittest.main()
