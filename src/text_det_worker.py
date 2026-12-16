"""Text-line detection worker: PP-OCRv5_server_det from local weights only. Runs in .venv-paddle (Python 3.10).

Protocol (stdin/stdout, one JSON per line; replies carry the "@@" prefix, see scan_service/adapters/text_detector.py):
  in : {"id": n, "png": "<base64 PNG>"}
  out: @@{"id": n, "polys": [[[x, y] x4], ...], "scores": [...], "size": [w, h]}   or   @@{"id": n, "error": "..."}
Prints @@READY when the model is loaded. Detection only, no recognition, no training.

  .venv-paddle/Scripts/python.exe -X utf8 src/text_det_worker.py --model-dir models/text_det/PP-OCRv5_server_det
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys

os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')     # never reach for remote weights
# TABLE-03: the model's 0.6 drops bent or slanted lines, whose box is mostly paper (inference.yml box_thresh).
BOX_THRESH = 0.4
_stdout = sys.stdout
sys.stdout = sys.stderr            # library prints go to stderr; only the protocol uses _stdout


def reply(payload):
    _stdout.write('@@' + (payload if isinstance(payload, str) else json.dumps(payload)) + '\n')
    _stdout.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model-dir', required=True)
    ap.add_argument('--model-name', default='PP-OCRv5_server_det')
    ap.add_argument('--device', default='cpu')
    args = ap.parse_args()
    import cv2
    import numpy as np
    from paddleocr import TextDetection
    # enable_mkldnn=False: oneDNN + PIR raises NotImplementedError on Windows CPU (measured 05/12/2026)
    detector = TextDetection(model_name=args.model_name, model_dir=args.model_dir, device=args.device,
                             enable_mkldnn=False, box_thresh=BOX_THRESH)
    reply('READY')
    for line in sys.stdin:
        if not line.strip():
            continue
        request_id = None
        try:
            request = json.loads(line)
            request_id = request['id']
            img = cv2.imdecode(np.frombuffer(base64.b64decode(request['png']), np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError('bad image')
            result = detector.predict(img, batch_size=1)[0]
            polys = [[[float(x), float(y)] for x, y in poly] for poly in result['dt_polys']]
            scores = [float(s) for s in result['dt_scores']]
            reply({'id': request_id, 'polys': polys, 'scores': scores, 'size': [img.shape[1], img.shape[0]]})
        except Exception as error:     # noqa: BLE001 - report and keep serving
            reply({'id': request_id, 'error': type(error).__name__})


if __name__ == '__main__':
    main()
