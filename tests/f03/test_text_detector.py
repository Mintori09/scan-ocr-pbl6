"""T077: text-line detection through the persistent PP-OCRv5 worker (research R4, update 05/12/2026).

The protocol tests talk to tests/f03/fake_text_det_worker.py (a stand-in process that lives only in the tests).
The real worker test needs .venv-paddle and the pinned weights and skips with a reason otherwise.
"""
import io
import sys
import unittest
from unittest import mock
from pathlib import Path

import cv2
import numpy as np

from . import ROOT
from .support import text_page_png
from scan_service.adapters import text_detector as td

FAKE = Path(__file__).with_name('fake_text_det_worker.py')
PADDLE_PY = ROOT / '.venv-paddle/Scripts/python.exe'
DET_DIR = ROOT / 'models/text_det/PP-OCRv5_server_det'


def fake(*args):
    return td.TextDetector(python=sys.executable, script=FAKE, model_dir=DET_DIR, extra_args=args, timeout=20)


class WorkerSettingsTests(unittest.TestCase):
    def test_box_threshold_keeps_curved_lines(self):
        """TABLE-03: the model's 0.6 drops a bent or slanted line (its box is mostly paper)."""
        stub, stdout = mock.MagicMock(), sys.stdout
        try:
            import text_det_worker as worker                  # importing redirects stdout
        finally:
            sys.stdout = stdout
        with mock.patch.dict(sys.modules, {'paddleocr': stub}), mock.patch.object(sys, 'argv', ['w', '--model-dir', 'x']), \
                mock.patch.object(sys, 'stdin', io.StringIO('')), mock.patch.object(worker, 'reply'):
            worker.main()
        self.assertEqual(stub.TextDetection.call_args.kwargs['box_thresh'], 0.4)


class ProtocolTests(unittest.TestCase):
    def test_detect_returns_polygons_in_reading_order(self):
        img = np.full((200, 300, 3), 255, np.uint8)
        with fake() as detector:
            lines = detector.detect(img)
            again = detector.detect(img)                  # the same process serves several pages
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines, again)
        # rows by vertical centre: row y 10-40, row y 60-90, then the tall box (centre y 100) at x 270
        self.assertEqual([line['bbox'][1] for line in lines[:2]], [10, 60])
        self.assertEqual(lines[2]['bbox'][0], 270)
        for line in lines:
            self.assertEqual(len(line['poly']), 4)
            self.assertIn('score', line)

    def test_worker_error_and_death_raise_detector_error(self):
        img = np.full((50, 80, 3), 255, np.uint8)
        with fake('--error') as detector:
            with self.assertRaises(td.TextDetectorError):
                detector.detect(img)
        with fake('--die-after', '0') as detector:
            with self.assertRaises(td.TextDetectorError):
                detector.detect(img)

    def test_worker_that_never_gets_ready_times_out(self):
        detector = td.TextDetector(python=sys.executable, script=FAKE, model_dir=DET_DIR, extra_args=('--no-ready',),
                                   timeout=1)
        with self.assertRaises(td.TextDetectorError):
            detector.start()
        detector.close()

    def test_missing_python_is_reported(self):
        with self.assertRaises(td.TextDetectorError):
            td.TextDetector(python=ROOT / 'no/such/python.exe', script=FAKE, model_dir=DET_DIR).start()


class CropTests(unittest.TestCase):
    def test_polygon_crop_is_padded_and_upright(self):
        img = np.zeros((200, 400, 3), np.uint8)
        img[50:80, 100:300] = 255
        crop = td.poly_crop(img, [[100, 50], [300, 50], [300, 80], [100, 80]], pad=0.2)
        self.assertEqual(crop.shape[:2], (30 + 2 * 6, 200 + 2 * 6))
        vertical = td.poly_crop(img, [[10, 10], [30, 10], [30, 190], [10, 190]], pad=0.0)
        self.assertGreater(vertical.shape[1], vertical.shape[0], 'tall boxes are turned to read left to right')
        self.assertIsNone(td.poly_crop(img, [[0, 0], [2, 0], [2, 2], [0, 2]], pad=0.1))

    def test_order_rows_top_down_then_left_right(self):
        boxes = [[[300, 102], [400, 102], [400, 122], [300, 122]],     # right half of row 1 (slightly lower)
                 [[10, 100], [200, 100], [200, 120], [10, 120]],       # left half of row 1
                 [[10, 160], [400, 160], [400, 180], [10, 180]]]       # row 2
        ordered = td.order_lines([{'poly': p, 'score': 1.0} for p in boxes])
        self.assertEqual([l['bbox'][0] for l in ordered], [10, 300, 10])


@unittest.skipUnless(PADDLE_PY.is_file() and (DET_DIR / 'inference.pdiparams').is_file(),
                     'Thiếu .venv-paddle hoặc trọng số PP-OCRv5_server_det.')
class RealWorkerTests(unittest.TestCase):
    def test_finds_every_line_of_a_synthetic_page(self):
        lines = [f'Dong thu {i} cua trang kiem tra phat hien dong' for i in range(8)]
        img = cv2.imdecode(np.frombuffer(text_page_png(lines=lines, width=900, height=700), np.uint8), cv2.IMREAD_COLOR)
        with td.TextDetector(python=PADDLE_PY, model_dir=DET_DIR, timeout=600) as detector:
            found = detector.detect(img)
        self.assertGreaterEqual(len(found), 8)
        self.assertLessEqual(len(found), 10)
        centres = [(l['bbox'][1] + l['bbox'][3]) / 2 for l in found]
        self.assertEqual(centres, sorted(centres))


if __name__ == '__main__':
    unittest.main()
