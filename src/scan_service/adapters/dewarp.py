"""Page flattening with UVDoc in the geometry step (research R2, update 05/12/2026). Wraps src/dewarp.py unchanged.

Order (profile "geometry"):
  user corners  -> widen the quad by `user_corner_margin` (UVDoc needs some background around the page)
                -> perspective warp -> UVDoc -> rotation
  no corners    -> if `auto_corners` is "paper" and page_detect trusts its quad (T090): same as user corners,
                   corners_source "auto"; otherwise UVDoc on the whole photo -> rotation
                   if `auto_corners` is "outline" (T091): corners + points along each edge (page_detect.detect_outline),
                   widened like the quad, Coons-patch warp -> UVDoc (or no UVDoc when `outline_uvdoc` is false,
                   dewarp "outline", no margin) -> rotation
  dewarp 'none' -> exactly geometry.rectify (perspective only, auto corners when none were given)

The returned 3x3 matrix keeps only the perspective/rotation part. UVDoc's grid is not a homography, so with
UVDoc the matrix is approximate; the pipeline adds the page warning `geometry_dewarp_nonlinear`.
"""
from __future__ import annotations

import numpy as np

from .geometry import _rotation_matrix, rectify
from .source_geometry import SourceMap


def _flatten(image, model, uvdoc, sink, source_size, matrix, rotation, boundaries=None):
    """Capture the small sampling grid on the same forward pass, never modifying the shared model."""
    if uvdoc is None:
        from dewarp import dewarp_uvdoc as uvdoc
    if sink is None:
        return uvdoc(image, model=model)

    def capture(tensor):
        result = model(tensor)
        grid = result[0][0].detach().cpu().numpy().transpose(1, 2, 0)
        if np.isfinite(grid).all() and min(grid.shape[:2]) >= 2:
            sink(SourceMap(source_size, image.shape[1::-1], matrix, rotation, boundaries, grid.copy()))
        return result

    return uvdoc(image, model=capture)


def expand_quad(quad, factor: float, width: int, height: int) -> np.ndarray:
    """Scale the 4 corners about their centroid by (1 + factor), clamped inside the image."""
    pts = np.asarray(quad, dtype=np.float64)
    centre = pts.mean(axis=0)
    out = centre + (pts - centre) * (1.0 + float(factor))
    out[:, 0] = out[:, 0].clip(0, width - 1)
    out[:, 1] = out[:, 1].clip(0, height - 1)
    return out


def load_model(path, device: str = 'cpu'):
    """Load UVDoc weights (torch.load weights_only=True inside src/dewarp.py). Hash-check with model_lock first."""
    from dewarp import load_uvdoc
    return load_uvdoc(str(path), device)


def _rotate(image, matrix, rotation):
    if not rotation:
        return image, matrix
    import cv2
    R = _rotation_matrix(rotation, image.shape[1], image.shape[0])
    code = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}[rotation]
    return cv2.rotate(image, code), R @ matrix


def expand_outline(edges, factor: float, width: int, height: int) -> list:
    """Scale every outline point about the centroid of the 4 corners by (1 + factor), clamped inside the image."""
    corners = np.array([np.asarray(e, np.float64)[0] for e in edges])
    centre = corners.mean(axis=0)
    out = []
    for e in edges:
        pts = centre + (np.asarray(e, np.float64) - centre) * (1.0 + float(factor))
        pts[:, 0] = pts[:, 0].clip(0, width - 1)
        pts[:, 1] = pts[:, 1].clip(0, height - 1)
        out.append(pts)
    return out


def _resample(curve: np.ndarray, count: int) -> np.ndarray:
    """`count` points evenly spaced along the polyline by arc length."""
    seg = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))]
    seg /= max(seg[-1], 1e-9)
    x = np.linspace(0.0, 1.0, count)
    return np.stack([np.interp(x, seg, curve[:, 0]), np.interp(x, seg, curve[:, 1])], axis=1)


def coons_warp(img_bgr: np.ndarray, edges, *, with_boundaries=False):
    """Map the region inside 4 boundary curves (top tl->tr, right tr->br, bottom br->bl, left bl->tl) onto a
    rectangle with a Coons patch (T091). Output size: the longer of the opposite edges' arc lengths.

    Returns (image, H): H is the homography of the 4 corners to the output corners. It is exact for straight
    edges and approximate otherwise (the pipeline warns `geometry_dewarp_nonlinear`).
    """
    import cv2
    top, right, bottom, left = [np.asarray(e, np.float64) for e in edges]
    bottom, left = bottom[::-1], left[::-1]                      # bl->br, tl->bl
    length = lambda c: float(np.linalg.norm(np.diff(c, axis=0), axis=1).sum())
    out_w = max(2, int(round(max(length(top), length(bottom)))) + 1)
    out_h = max(2, int(round(max(length(left), length(right)))) + 1)
    T, B = _resample(top, out_w), _resample(bottom, out_w)
    L, R = _resample(left, out_h), _resample(right, out_h)
    u = np.linspace(0.0, 1.0, out_w)[None, :, None]
    v = np.linspace(0.0, 1.0, out_h)[:, None, None]
    p00, p10, p01, p11 = top[0], top[-1], bottom[0], bottom[-1]
    grid = ((1 - v) * T[None] + v * B[None] + (1 - u) * L[:, None] + u * R[:, None]
            - ((1 - u) * (1 - v) * p00 + u * (1 - v) * p10 + (1 - u) * v * p01 + u * v * p11)).astype(np.float32)
    image = cv2.remap(img_bgr, grid[..., 0], grid[..., 1], cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    H = cv2.getPerspectiveTransform(np.float32([p00, p10, p11, p01]),
                                    np.float32([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]]))
    if with_boundaries:
        return image, H.astype(float), (T, B, L, R)
    return image, H.astype(float)


def auto_corners(img_bgr: np.ndarray, config: dict | None, info: dict | None = None):
    """The trusted paper quad when `auto_corners` is "paper", else None. Detector details go into `info`."""
    if (config or {}).get('auto_corners') != 'paper':
        return None
    from .page_detect import detect_page
    quad, detail = detect_page(img_bgr)
    if info is not None:
        info['auto'] = detail
    return quad


def _prepare_outline(img_bgr, rotation, config, model, uvdoc, edges=None, source_sink=None):
    """T091 path (auto outline); None when it is not trusted (the caller then uses the whole photo).
    T099: `edges` given = the user's outline, used as is (corners_source user)."""
    source, detail = 'user', None
    if edges is None:
        from .page_detect import detect_outline
        edges, detail = detect_outline(img_bgr)
        source = 'auto'
        if edges is None:
            return None
    edges = [np.asarray(e, np.float64) for e in edges]
    with_uvdoc = bool(config.get('outline_uvdoc', True)) and config.get('dewarp', 'none') == 'uvdoc'
    if with_uvdoc and model is None:
        raise ValueError('UVDoc model is required when geometry.dewarp is "uvdoc".')
    h, w = img_bgr.shape[:2]
    margin = float(config.get('user_corner_margin', 0.0)) if with_uvdoc else 0.0
    widened = expand_outline(edges, margin, w, h)
    image, matrix, boundaries = coons_warp(img_bgr, widened, with_boundaries=True)
    if with_uvdoc:
        image = _flatten(image, model, uvdoc, source_sink, (w, h), matrix, rotation, boundaries)
    elif source_sink is not None:
        source_sink(SourceMap((w, h), image.shape[1::-1], matrix, rotation, boundaries))
    image, matrix = _rotate(image, matrix, int(rotation))
    info = {'dewarp': 'uvdoc' if with_uvdoc else 'outline', 'corners_source': source, 'crop': 'outline',
            'margin': margin, 'auto': detail, 'rotation': int(rotation),
            'quad': [e[0].round(2).tolist() for e in widened],
            'outline': [e.round(2).tolist() for e in widened]}
    return np.ascontiguousarray(image), matrix / matrix[2, 2], info


def prepare_page(img_bgr: np.ndarray, corners, rotation: int, config: dict | None, model=None, _uvdoc=None,
                 outline=None, *, source_sink=None):
    """Return (image, H_source_to_output, info). `model` is the loaded UVDoc net (required for 'uvdoc').
    `outline` (T099): the user's 4 edges; the page is cut along them instead of the quad of `corners`.

    `source_sink` optionally receives the transient SourceMap. Never include it in logged info.
    `_uvdoc` replaces src/dewarp.dewarp_uvdoc in unit tests only."""
    config = config or {}
    if outline is not None:
        return _prepare_outline(img_bgr, rotation, config, model, _uvdoc, edges=outline, source_sink=source_sink)
    if config.get('dewarp', 'none') == 'uvdoc' and corners is None and config.get('auto_corners') == 'outline':
        done = _prepare_outline(img_bgr, rotation, config, model, _uvdoc, source_sink=source_sink)
        if done is not None:
            return done
    if config.get('dewarp', 'none') != 'uvdoc':
        image, matrix, info = rectify(img_bgr, corners, rotation, auto=corners is None)
        if source_sink is not None:
            source_sink(SourceMap(img_bgr.shape[1::-1], image.shape[1::-1], matrix))
        info['dewarp'] = 'none'
        return image, matrix, info
    if model is None:
        raise ValueError('UVDoc model is required when geometry.dewarp is "uvdoc".')
    h, w = img_bgr.shape[:2]
    info = {'dewarp': 'uvdoc', 'corners_source': 'none', 'quad': None}
    source = 'user'
    if corners is None:
        corners = auto_corners(img_bgr, config, info)
        source = 'auto'
    if corners is not None:
        margin = float(config.get('user_corner_margin', 0.0))
        widened = expand_quad(corners, margin, w, h)
        image, matrix, _ = rectify(img_bgr, widened.tolist(), 0, auto=False)
        info.update(corners_source=source, margin=margin, quad=widened.round(2).tolist())
    else:
        image, matrix = img_bgr, np.eye(3)
    image = _flatten(image, model, _uvdoc, source_sink, (w, h), matrix, rotation)
    image, matrix = _rotate(image, matrix, int(rotation))
    info['rotation'] = int(rotation)
    return np.ascontiguousarray(image), matrix / matrix[2, 2], info
