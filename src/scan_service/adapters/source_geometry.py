"""Transient page sampling geometry, from selected OCR pixels back to the uploaded image."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import _rotation_matrix


def _homography(points, matrix):
    mapped = points @ matrix[:2, :2].T + matrix[:2, 2]
    return mapped / (points @ matrix[2, :2] + matrix[2, 2])[:, None]


def _lerp(values, positions):
    start = positions.astype(int)
    weight = (positions - start)[:, None]
    return values[start] * (1 - weight) + values[np.minimum(start + 1, len(values) - 1)] * weight


def _coons(boundaries, points):
    """Sample the Coons remap using its four resampled curves instead of retaining a full-size grid."""
    top, bottom, left, right = boundaries
    x, y = points.T
    u, v = (x / (len(top) - 1))[:, None], (y / (len(left) - 1))[:, None]
    upper = _lerp(top, x) - ((1 - u) * top[0] + u * top[-1])
    lower = _lerp(bottom, x) - ((1 - u) * bottom[0] + u * bottom[-1])
    return (1 - v) * upper + v * lower + (1 - u) * _lerp(left, y) + u * _lerp(right, y)


def _uvdoc(grid, points, last):
    """Evaluate UVDoc's bilinear grid at these pixels with align_corners=True."""
    h, w = grid.shape[:2]
    xy = points / last * [w - 1, h - 1]
    x, y = np.minimum(xy.astype(int), [w - 2, h - 2]).T
    u, v = (xy - np.column_stack((x, y))).T[:, :, None]
    upper = (1 - u) * grid[y, x] + u * grid[y, x + 1]
    lower = (1 - u) * grid[y + 1, x] + u * grid[y + 1, x + 1]
    return ((1 - v) * upper + v * lower + 1) * last / 2


@dataclass(frozen=True, eq=False)
class SourceMap:
    source_size: tuple[int, int]
    plane_size: tuple[int, int]
    crop: np.ndarray
    rotation: int = 0
    boundaries: tuple | None = None
    grid: np.ndarray | None = None

    def project(self, points, matrix, scale=1.0):
        """Undo deskew, auto rotation, resize and user rotation before applying nonlinear maps.

        The legacy matrix includes crop even for nonlinear paths. Cancel that approximation
        first. OpenCV area resize samples about pixel centres, while the stored matrix scales
        the origin directly, so apply the half-pixel offset in the pre-rotation axes.
        """
        if not np.isfinite(scale) or scale <= 0:
            raise ValueError('Invalid canonical scale')
        last = np.subtract(self.plane_size, 1)
        undo = self.crop @ np.linalg.inv(matrix)
        plane = _homography(np.asarray(points, dtype=float), undo)
        axes = _rotation_matrix(self.rotation, *self.plane_size)[:2, :2]
        plane = np.clip(plane + (0.5 / scale - 0.5) * axes.sum(axis=0), 0, last)
        if self.grid is not None:
            plane = np.clip(_uvdoc(self.grid, plane, last), 0, last)
        if self.boundaries is not None:
            source = _coons(self.boundaries, plane)
        else:
            source = _homography(plane, np.linalg.inv(self.crop))
        return np.clip(source, 0, np.subtract(self.source_size, 1))

    def fields(self, bbox, matrix, scale=1.0):
        """Optional diagnostics only. Never substitute a linear estimate for missing geometry."""
        import cv2
        if bbox is None:
            return {}
        try:
            x0, y0, x1, y1 = np.asarray(bbox, dtype=float)
            corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
            if not np.isfinite(corners).all() or x1 <= x0 or y1 <= y0:
                return {}
            # Sample curved edges densely, then send only vertices needed to within 0.5 source px.
            if self.grid is not None or self.boundaries is not None:
                corners = np.linspace(corners, np.roll(corners, -1, axis=0), 64,
                                      endpoint=False, axis=1).reshape(-1, 2)
            with np.errstate(divide='raise', invalid='raise', over='raise'):
                points = self.project(corners, matrix, scale)
        except (ValueError, TypeError, FloatingPointError, np.linalg.LinAlgError):
            return {}
        if not np.isfinite(points).all():
            return {}
        polygon = cv2.approxPolyDP(points.astype(np.float32), 0.5, True).reshape(-1, 2)
        if len(polygon) < 4 or cv2.contourArea(polygon) < 1.0:
            return {}
        width, height = self.source_size
        return {'source_polygon': polygon.astype(float).round(2).tolist(),
                'source_width': width, 'source_height': height}
