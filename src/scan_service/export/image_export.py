"""PNG/JPG image export from DocumentIR v1, enhancing ready pages with NAFNet M4."""
from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image

from .image_pdf import page_image


def write_image_export(ir: dict, read_bytes, fmt: str, enhance=None) -> tuple[bytes, dict]:
    """Render flattened (and enhanced when ready) pages to PNG or JPEG bytes.

    Single-page documents export at exact page dimensions; multi-page documents stack vertically.
    """
    fmt_lower = fmt.lower()
    if fmt_lower not in ('png', 'jpg'):
        raise ValueError(f'Định dạng ảnh không hỗ trợ: {fmt}')
    pictures: list[Image.Image] = []
    enhanced = 0
    for page in sorted(ir.get('pages', []), key=lambda p: p.get('page_index', 0)):
        ready = page.get('status') != 'failed' and (page.get('selected') or {}).get('artifact_id')
        source = page['selected'] if ready else page['original']
        image = page_image(read_bytes(source['artifact_id']))
        if ready and enhance is not None:
            image = enhance(image)
            enhanced += 1
        pictures.append(Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)))
    if not pictures:
        raise ValueError('tài liệu không có trang')

    if len(pictures) == 1:
        out_img = pictures[0]
    else:
        max_w = max(p.width for p in pictures)
        gap = 16
        total_h = sum(p.height for p in pictures) + gap * (len(pictures) - 1)
        out_img = Image.new('RGB', (max_w, total_h), (242, 244, 247))
        y = 0
        for p in pictures:
            out_img.paste(p, ((max_w - p.width) // 2, y))
            y += p.height + gap

    buf = io.BytesIO()
    if fmt_lower == 'png':
        out_img.save(buf, format='PNG')
    else:
        out_img.save(buf, format='JPEG', quality=95)
    return buf.getvalue(), {'pages': len(pictures), 'enhanced': enhanced}
