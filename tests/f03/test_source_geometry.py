"""TC-G01: source coordinates must follow the same sampling path as the image."""
import unittest

import cv2
import numpy as np

from scan_service.adapters.dewarp import prepare_page
from scan_service.adapters.geometry import _rotation_matrix


class SyntheticGrid:
    """A known non-affine warp. Only the model is synthetic, not the sampler."""

    def __init__(self):
        self.calls = 0

    def __call__(self, image):
        import torch
        self.calls += 1
        y, x = torch.meshgrid(torch.linspace(-1, 1, 5), torch.linspace(-1, 1, 3), indexing='ij')
        return torch.stack((x * 0.9, y * 0.75 + 0.2 * (1 - x.abs())))[None], None


class SourceGeometryTests(unittest.TestCase):
    def setUp(self):
        y, x = np.indices((157, 201), dtype=np.uint8)
        self.photo = np.stack((x, y, x * 0), axis=-1)
        self.quad = [[14, 15], [175, 7], [188, 149], [21, 140]]
        self.edges = [[self.quad[i], self.quad[(i + 1) % 4]] for i in range(4)]
        self.edges[0].insert(1, [95, 32])
        self.edges[3].insert(1, [34, 77])

    def prepare(self, **options):
        maps = []
        image, matrix, info = prepare_page(self.photo, source_sink=maps.append, **options)
        self.assertEqual(len(maps), 1)
        self.assertNotIn('grid', info)
        return image, matrix, maps[0]

    def assert_pixels(self, mapping, image, matrix, scale=1.0):
        y, x = np.mgrid[2:image.shape[0]-2:5, 2:image.shape[1]-2:7]
        points = np.column_stack((x.ravel(), y.ravel()))
        source = mapping.project(points, matrix, scale)
        error = np.linalg.norm(source - image[y, x, :2].reshape(-1, 2), axis=1)
        self.assertLessEqual(error.max(), 2.0)

    def test_quad_rotations_resize_pixel_centres_and_deskew(self):
        for rot in (0, 90, 180, 270):
            with self.subTest(rotation=rot):
                image, matrix, mapping = self.prepare(corners=self.quad, rotation=rot, config={})
                scale = 0.35
                small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                h, w = small.shape[:2]
                post = _rotation_matrix(270, w, h)
                combined = post @ np.diag([scale, scale, 1]) @ matrix
                self.assert_pixels(mapping, cv2.rotate(small, cv2.ROTATE_90_COUNTERCLOCKWISE), combined, scale)
                deskew = np.vstack((cv2.getRotationMatrix2D((h/2, w/2), 2.3, 1), [0, 0, 1]))
                point = np.array([14., 19., 1.])
                result = mapping.project([(deskew @ point)[:2]], deskew @ combined, scale)
                expected = np.linalg.inv(post) @ point
                expected[:2] = (expected[:2] + 0.5) / scale - 0.5
                original = np.linalg.inv(matrix) @ expected
                np.testing.assert_allclose(result[0], original[:2] / original[2], atol=1e-6)

    def test_curved_outline_uses_the_actual_boundary(self):
        image, matrix, mapping = self.prepare(corners=None, rotation=0, config={}, outline=self.edges)
        self.assert_pixels(mapping, image, matrix)
        top = mapping.project([[image.shape[1] / 2, 0]], matrix)
        self.assertGreater(top[0, 1], 30)

    def test_uvdoc_captured_once_with_outline_quad_or_whole_page(self):
        for corners, outline in ((None, self.edges), (self.quad, None), (None, None)):
            for rot in (0, 90, 180, 270):
                with self.subTest(rot=rot, outline=bool(outline), quad=bool(corners)):
                    model = SyntheticGrid()
                    opts = dict(corners=corners, outline=outline, rotation=rot,
                                config={'dewarp': 'uvdoc', 'user_corner_margin': 0.06})
                    image, matrix, mapping = self.prepare(model=model, **opts)
                    self.assertEqual(model.calls, 1)
                    reference, _, _ = prepare_page(self.photo, model=SyntheticGrid(), **opts)
                    np.testing.assert_array_equal(image, reference)
                    self.assert_pixels(mapping, image, matrix)
                    scale = 0.4
                    resized = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                    self.assert_pixels(mapping, resized, np.diag([scale, scale, 1]) @ matrix, scale)

    def test_source_polygon_follows_bent_line_and_stays_inside_original(self):
        _, matrix, mapping = self.prepare(corners=None, rotation=0, config={'dewarp': 'uvdoc'},
                                         model=SyntheticGrid())
        fields = mapping.fields([0, 0, 201, 157], matrix)
        self.assertEqual((fields['source_width'], fields['source_height']), (201, 157))
        polygon = np.array(fields['source_polygon'])
        self.assertGreater(len(polygon), 4)
        self.assertTrue(((polygon >= 0) & (polygon <= [200, 156])).all())
        self.assertLess(np.linalg.norm(polygon - [100, 35.1], axis=1).min(), 2)

    def test_unusable_mapping_omits_fields(self):
        _, matrix, mapping = self.prepare(corners=self.quad, rotation=0, config={})
        for box in (None, [1, 2], [1, 3, 1, 2], [np.nan, 0, 5, 7]):
            self.assertEqual(mapping.fields(box, matrix), {})
        self.assertEqual(mapping.fields([1, 2, 3, 4], np.zeros((3, 3))), {})
        self.assertEqual(mapping.fields([1, 2, 3, 4], matrix, 0), {})
        maps = []
        prepare_page(self.photo, None, 0, {'dewarp': 'uvdoc'}, model=object(),
                     _uvdoc=lambda image, model: image, source_sink=maps.append)
        self.assertEqual(maps, [])
