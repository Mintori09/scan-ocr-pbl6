"""Automatic page crop from the colour of the paper (T090, SC-003). Used only when the user gave no corners.

src/dewarp.find_page_quad (edges + Otsu) often returns the whole frame on a cluttered desk. Here:
  1. downscale to `WORK` px; the paper is bright and unsaturated, measured in the centre of the photo
     (the user frames the page there): mask = sat < max(35, s_paper + 22) and val > 0.72 * v_paper;
  2. close/open, keep the component that covers most of the central window, fill its holes;
  3. quad = approxPolyDP of the hull (eps raised until 4 points), each side refitted with a Huber line on the
     contour points along it, corners = intersections of neighbouring lines;
  4. trust gate: the quad must be mostly paper (`fill` >= MIN_FILL) and big enough (>= MIN_AREA of the photo);
     otherwise None and the caller keeps its old behaviour.

Exploratory numbers (13 demo photos vs hand corners, outputs/f03/us3_2026-12-06/BAO_CAO_CAT_TRANG.md):
mean IoU 0.802 vs 0.545 for find_page_quad. Thresholds were tuned on those 13 photos (overfitting risk).

T091 `detect_outline`: the same corners, but each edge follows the paper as EDGE_POINTS points, so a curled sheet
is not cut where it bulges past the straight edge (paper outside the quad on 3032: 11.0% -> 4.2%, exploratory).
"""
from __future__ import annotations

import numpy as np

WORK = 800
MIN_FILL = 0.90
MIN_AREA = 0.10
EDGE_POINTS = 9          # T091: points per edge, corners included
EDGE_DEGREE = 3
EDGE_MAX_OFFSET = 0.08   # share of the edge length
CORNER_SNAP = 0.05       # share of the quad diagonal
MIN_OPPOSITE = 0.5       # shorter / longer of each pair of opposite sides; a sheet in perspective stays above it


def order_corners(quad) -> np.ndarray:
    """tl, tr, br, bl: sort by angle about the centroid, start at the smallest x + y."""
    q = np.asarray(quad, np.float32).reshape(4, 2)
    c = q.mean(0)
    q = q[np.argsort(np.arctan2(q[:, 1] - c[1], q[:, 0] - c[0]))]
    return np.roll(q, -int(np.argmin(q.sum(1))), axis=0)


def paper_mask(small: np.ndarray) -> np.ndarray:
    import cv2
    hsv = cv2.cvtColor(cv2.GaussianBlur(small, (5, 5), 0), cv2.COLOR_BGR2HSV)
    sat, val = hsv[..., 1].astype(np.float32), hsv[..., 2].astype(np.float32)
    h, w = sat.shape
    centre = (slice(int(h * .35), int(h * .65)), slice(int(w * .35), int(w * .65)))
    low = sat[centre] < 45
    if low.sum() > 50:
        v_paper, s_paper = np.percentile(val[centre][low], 75), np.percentile(sat[centre][low], 50)
    else:
        v_paper, s_paper = np.percentile(val, 80), 15.0
    return ((sat < max(35.0, s_paper + 22)) & (val > 0.72 * v_paper)).astype(np.uint8) * 255


def central_blob(mask: np.ndarray):
    """The component covering most of the central window, holes filled; None if absent or too small."""
    import cv2
    h, w = mask.shape
    m = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m)
    if n < 2:
        return None
    window = lab[int(h * .3):int(h * .7), int(w * .3):int(w * .7)]
    counts = np.bincount(window.ravel(), minlength=n)
    counts[0] = 0
    k = int(np.argmax(counts))
    if counts[k] == 0 or stats[k, cv2.CC_STAT_AREA] < MIN_AREA * m.size:
        return None
    contours, _ = cv2.findContours((lab == k).astype(np.uint8) * 255, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    filled = np.zeros_like(m)
    cv2.drawContours(filled, contours, -1, 255, -1)
    return filled


def _intersect(p1, d1, p2, d2, fallback):
    try:
        s = np.linalg.solve(np.array([d1, -d2]).T, p2 - p1)
    except np.linalg.LinAlgError:
        return fallback
    return p1 + s[0] * d1


def quad_from_blob(blob: np.ndarray) -> np.ndarray:
    import cv2
    contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contour = max(contours, key=cv2.contourArea)
    hull = cv2.convexHull(contour)
    perimeter = cv2.arcLength(hull, True)
    for eps in np.linspace(0.01, 0.1, 19):
        approx = cv2.approxPolyDP(hull, eps * perimeter, True)
        if len(approx) <= 4:
            break
    if len(approx) != 4:
        return order_corners(cv2.boxPoints(cv2.minAreaRect(hull)))
    q = order_corners(approx.reshape(4, 2))
    pts = contour.reshape(-1, 2).astype(np.float32)
    lines = []
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        length = float(np.linalg.norm(b - a))
        u = (b - a) / length
        rel = pts - a
        t, dist = rel @ u, np.abs(rel @ np.array([-u[1], u[0]]))
        near = pts[(t > 0.1 * length) & (t < 0.9 * length) & (dist < 0.04 * length + 3)]
        if len(near) < 10:
            lines.append((a, u))
            continue
        vx, vy, x0, y0 = cv2.fitLine(near, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    out = np.float32([_intersect(*lines[i - 1], *lines[i], q[i]) for i in range(4)])
    return order_corners(out) if cv2.contourArea(out) > 0.5 * cv2.contourArea(q) else q


def _detect(img_bgr: np.ndarray):
    """(quad in work pixels or None, info, blob, scale)."""
    import cv2
    h, w = img_bgr.shape[:2]
    scale = min(WORK / max(h, w), 1.0)
    small = cv2.resize(img_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img_bgr
    blob = central_blob(paper_mask(small))
    if blob is None:
        return None, {'reason': 'no_paper'}, None, scale
    quad = quad_from_blob(blob)
    qmask = np.zeros_like(blob)
    cv2.fillPoly(qmask, [np.int32(np.round(quad))], 255)
    quad_area = max(int(np.count_nonzero(qmask)), 1)
    fill = float(np.count_nonzero(qmask & blob)) / quad_area
    area = quad_area / blob.size
    info = {'fill': round(fill, 3), 'area': round(area, 3)}
    if fill < MIN_FILL:
        info['reason'] = 'not_one_sheet'
        return None, info, blob, scale
    if area < MIN_AREA:
        info['reason'] = 'too_small'
        return None, info, blob, scale
    return order_corners(quad), info, blob, scale


def detect_page(img_bgr: np.ndarray):
    """Return (quad in source pixels tl,tr,br,bl or None, info). info has 'fill', 'area' or a 'reason'."""
    quad, info, _, scale = _detect(img_bgr)
    return (None if quad is None else quad / scale), info


def edge_curve(contour: np.ndarray, a: np.ndarray, b: np.ndarray, n: int = EDGE_POINTS) -> np.ndarray:
    """n points from corner a to corner b following the paper contour (T091).

    The offset from the chord a->b is fitted as t(1-t)*poly(t) (zero at both corners) of degree EDGE_DEGREE by
    iteratively reweighted least squares, on the contour points near the chord (|offset| < EDGE_MAX_OFFSET * length),
    and clipped to that bound: a hand or a second sheet further out cannot pull the edge.
    """
    pts = contour.astype(np.float64)
    d = b - a
    length = float(np.linalg.norm(d))
    u = d / length
    normal = np.array([-u[1], u[0]])
    rel = pts - a
    t, off = rel @ u / length, rel @ normal
    near = (t > 0.02) & (t < 0.98) & (np.abs(off) < EDGE_MAX_OFFSET * length)
    ts = np.linspace(0.0, 1.0, n)
    if near.sum() < 20:
        return a + np.outer(ts, d)
    t, off = t[near], off[near]
    design = (t * (1 - t))[:, None] * np.vander(t, EDGE_DEGREE - 1)
    weight = np.ones_like(t)
    for _ in range(5):
        coef = np.linalg.lstsq(design * weight[:, None], off * weight, rcond=None)[0]
        resid = off - design @ coef
        spread = 1.5 * np.median(np.abs(resid)) + 1.0
        weight = 1.0 / np.maximum(1.0, np.abs(resid) / spread)
    bend = ts * (1 - ts) * (np.vander(ts, EDGE_DEGREE - 1) @ coef)
    bend = np.clip(bend, -EDGE_MAX_OFFSET * length, EDGE_MAX_OFFSET * length)
    return a + np.outer(ts, d) + np.outer(bend, normal)


def snap_corners(quad: np.ndarray, contour: np.ndarray, reach: float = CORNER_SNAP) -> np.ndarray:
    """Move each quad corner onto the paper contour: among contour points within `reach` x diagonal of it, the one
    furthest out in the corner's direction (from the quad centre).

    The quad's sides are straight lines fitted through curled edges, so their intersection can sit off the sheet
    or on a side short of the real corner; the outline must start at the sheet's corner.
    """
    quad = np.asarray(quad, np.float64)
    centre = quad.mean(axis=0)
    diagonal = float(np.linalg.norm(quad[2] - quad[0]))
    out = quad.copy()
    for i, corner in enumerate(quad):
        near = contour[np.linalg.norm(contour - corner, axis=1) <= reach * diagonal]
        if len(near):
            direction = (corner - centre) / np.linalg.norm(corner - centre)
            out[i] = near[int(np.argmax((near - centre) @ direction))]
    return out


def detect_outline(img_bgr: np.ndarray, n: int = EDGE_POINTS):
    """Return ([top tl->tr, right tr->br, bottom br->bl, left bl->tl] each (n, 2) in source pixels, or None, info).

    Same detection and trust gate as detect_page; the corners are the quad's, the edges follow the paper.
    """
    import cv2
    quad, info, blob, scale = _detect(img_bgr)
    if quad is None:
        return None, info
    contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contour = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(np.float64)
    corners = snap_corners(quad, contour)
    info['opposite'] = round(opposite_ratio(corners), 3)
    if info['opposite'] < MIN_OPPOSITE:
        # a lamp-lit wedge of an open book, not the sheet: 4 of 30 demo photos (0.03-0.44, good ones >= 0.67)
        info['reason'] = 'not_page_shape'
        return None, info
    edges = [edge_curve(contour, corners[i], corners[(i + 1) % 4], n) / scale for i in range(4)]
    info['bend'] = round(max(_bend(e) for e in edges), 4)
    return edges, info


def opposite_ratio(quad) -> float:
    """min over both pairs of opposite sides of shorter / longer (1 for a rectangle)."""
    q = np.asarray(quad, np.float64)
    side = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
    return min(min(side[0], side[2]) / max(side[0], side[2], 1e-9), min(side[1], side[3]) / max(side[1], side[3], 1e-9))


def _bend(edge):
    """Largest distance of an edge from its chord, as a share of the chord length."""
    a, b = edge[0], edge[-1]
    d = (b - a) / np.linalg.norm(b - a)
    return float(np.abs((edge - a) @ np.array([-d[1], d[0]])).max() / np.linalg.norm(b - a))
