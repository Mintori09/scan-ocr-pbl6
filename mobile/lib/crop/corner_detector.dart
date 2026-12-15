// FR-002 / T043: page corner detection on the device with opencv_dart (Apache-2.0).
// Baseline follows `find_page_quad` in src/dewarp.py: downscale to `workSide`,
// Gaussian blur, two masks (dilated Canny edges; Otsu threshold + closing), the 5 largest external contours, convex
// hull, approxPolyDP with eps 2/3/5 % of the perimeter, keep the largest 4-point polygon with 20 % < area < 98 %.
// The mobile editor also retries ambiguous border contours before suggesting editable corners.
// Returns null when no page is found (US2-AS2: the app then uses the whole image and asks for manual corners).
import 'dart:typed_data';

import 'package:opencv_dart/opencv_dart.dart' as cv;

import 'outline.dart';
import 'quad.dart';

bool _touchesFrame(Quad quad, int width, int height) =>
    quad.points.any((p) => p.x <= 1 || p.y <= 1 || p.x >= width - 2 || p.y >= height - 2);

/// A page hypothesis in working-image coordinates and its contour-to-hull area ratio.
class PageContour {
  const PageContour(this.quad, this.solidity);

  final Quad quad;
  final double solidity;

  // Edges from a hand or desk can join the paper and leave a large empty part of the hull.
  bool needsRefinement(int width, int height) => solidity < 0.8 && _touchesFrame(quad, width, height);

  bool accepts(PageContour candidate, int width, int height) {
    final page = candidate.quad;
    if (candidate.solidity < 0.90 || _touchesFrame(page, width, height)) {
      return false;
    }
    if (page.validate(width, height) != null || page.area >= quad.area) {
      return false;
    }
    // Do not switch to a small bright insert or a different object elsewhere in the image.
    return quadIoU(quad, page) >= 0.55;
  }
}

/// A low-saturation component and the fraction of its oriented rectangle occupied by paper.
class PaperRectangle {
  const PaperRectangle(this.box, this.fill);
  final Quad box;
  final double fill;

  Quad? proposal(Quad? previous, int width, int height) {
    final area = width * height;
    if (previous != null && !_touchesFrame(previous, width, height)) {
      return null;
    }
    if (fill < (previous == null ? .66 : .79) || box.area > .94 * area) {
      return null;
    }
    // Avoid replacing an existing substantial page with nearly the entire frame.
    if (previous != null && previous.area > .5 * area && box.area > .8 * area) {
      return null;
    }
    if (previous != null && box.area < .38 * previous.area) return null;
    final center = box.points.reduce((a, b) => a + b).scale(.25);
    Pt expand(Pt p) {
      final q = center + (p - center).scale(1.05);
      return Pt(q.x.clamp(0.0, width - 1.0), q.y.clamp(0.0, height - 1.0));
    }

    final padded = Quad(box.points.map(expand).toList());
    return padded.validate(width, height) == null ? padded : null;
  }
}

class CornerDetector {
  const CornerDetector({this.workSide = 800, this.minArea = 0.2});

  /// Long side of the working image (src/dewarp.py uses 800). Live preview frames may use less (SC-005).
  final int workSide;
  final double minArea;

  /// Encoded JPEG/PNG -> corners in the original image's pixels, or null.
  Quad? detectEncoded(Uint8List bytes) {
    final color = cv.imdecode(bytes, cv.IMREAD_COLOR);
    try {
      if (color.isEmpty) return null;
      return _detect(color, isGray: false);
    } finally {
      color.dispose();
    }
  }

  /// 8-bit luminance plane (e.g. the Y plane of a YUV420 camera frame) -> corners in that plane's pixels, or null.
  Quad? detectGray(Uint8List luma, int width, int height, {int? rowStride}) {
    final stride = rowStride ?? width;
    final Uint8List packed;
    if (stride == width) {
      packed = Uint8List.sublistView(luma, 0, width * height);
    } else {
      packed = Uint8List(width * height);
      for (var y = 0; y < height; y++) {
        packed.setRange(y * width, (y + 1) * width, luma, y * stride);
      }
    }
    final gray = cv.Mat.fromList(height, width, cv.MatType.CV_8UC1, packed);
    try {
      return _detect(gray, isGray: true);
    } finally {
      gray.dispose();
    }
  }

  Quad? _detect(cv.Mat img, {required bool isGray}) {
    final h = img.rows, w = img.cols;
    var s = workSide / (h > w ? h : w);
    final disposables = <cv.Mat>[];
    cv.Mat track(cv.Mat m) {
      disposables.add(m);
      return m;
    }

    try {
      final small = s < 1 ? track(cv.resize(img, (0, 0), fx: s, fy: s, interpolation: cv.INTER_AREA)) : img;
      if (s > 1) s = 1;
      final grayRaw = isGray ? small : track(cv.cvtColor(small, cv.COLOR_BGR2GRAY));
      final gray = track(cv.gaussianBlur(grayRaw, (5, 5), 0));
      final area = gray.rows * gray.cols;
      // Python's cv2 uses morphologyDefaultBorderValue (DBL_MAX) at the border; dartcv defaults to 0, which would
      // erode the image edge during closing and invent a full-frame "page".
      final edges = track(
        cv.dilate(
          track(cv.canny(gray, 50, 150)),
          track(cv.getStructuringElement(cv.MORPH_RECT, (5, 5))),
          borderValue: cv.Scalar.max,
        ),
      );
      final kernel = track(cv.getStructuringElement(cv.MORPH_RECT, (15, 15)));
      cv.Mat close(cv.Mat mask) =>
          track(cv.morphologyEx(track(mask), cv.MORPH_CLOSE, kernel, borderValue: cv.Scalar.max));
      final (threshold, otsu) = cv.threshold(gray, 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU);
      PageContour? best;
      for (final mask in [edges, close(otsu)]) {
        final page = _largestPage(mask, area);
        if (page != null && (best == null || page.quad.area > best.quad.area)) {
          best = page;
        }
      }

      if (best != null && best.needsRefinement(gray.cols, gray.rows)) {
        // Raise the adaptive cutoff towards white to separate paper from mid-tone background.
        final (_, bright) = cv.threshold(gray, threshold + (255 - threshold) * 0.4, 255, cv.THRESH_BINARY);
        final candidate = _largestPage(close(bright), area);
        if (candidate != null && best.accepts(candidate, gray.cols, gray.rows)) {
          best = candidate;
        }
      }
      final page = isGray ? best?.quad : _paper(small, best?.quad);
      return page?.scale(1 / s);
    } finally {
      for (final m in disposables) {
        if (!identical(m, img)) m.dispose();
      }
    }
  }

  // Use colour only for still captures. A shadow can split a page into several
  // brightness components while the paper remains less saturated than its surroundings.
  Quad? _paper(cv.Mat image, Quad? previous) {
    final w = image.cols, h = image.rows;
    if (previous != null && !_touchesFrame(previous, w, h)) {
      return previous;
    }
    final blurred = cv.gaussianBlur(image, (5, 5), 0);
    final hsv = cv.cvtColor(blurred, cv.COLOR_BGR2HSV);
    blurred.dispose();
    final longSide = w > h ? w : h;
    final bridge = (longSide * .011).round() | 1;
    final clean = (longSide * .065).round() | 1;
    final closeKernel = cv.getStructuringElement(cv.MORPH_RECT, (bridge, bridge));
    final openKernel = cv.getStructuringElement(cv.MORPH_RECT, (clean, clean));
    var best = previous;
    var quality = double.negativeInfinity;
    try {
      for (final (sat, value) in const [(28.0, 160.0), (42.0, 145.0), (60.0, 105.0), (90.0, 60.0)]) {
        final mask = cv.inRangebyScalar(hsv, cv.Scalar(0, 0, value), cv.Scalar(180, sat, 255));
        try {
          cv.morphologyEx(mask, cv.MORPH_CLOSE, closeKernel, dst: mask, borderValue: cv.Scalar.max);
          cv.morphologyEx(mask, cv.MORPH_OPEN, openKernel, dst: mask, borderValue: cv.Scalar.max);
          final candidate = _component(mask);
          if (candidate == null) continue;
          final quad = candidate.proposal(previous, w, h);
          if (quad == null) continue;
          final score = candidate.fill * (1 + .25 * candidate.box.area / (w * h)) - .00045 * sat;
          if (score > quality) {
            best = quad;
            quality = score;
          }
        } finally {
          mask.dispose();
        }
      }
      return best;
    } finally {
      openKernel.dispose();
      closeKernel.dispose();
      hsv.dispose();
    }
  }

  PaperRectangle? _component(cv.Mat mask) {
    final (contours, hierarchy) = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE);
    try {
      var largest = -1;
      var area = minArea * mask.rows * mask.cols;
      for (var i = 0; i < contours.length; i++) {
        final a = cv.contourArea(contours[i]);
        if (a > area) {
          area = a;
          largest = i;
        }
      }
      if (largest < 0) return null;
      final rect = cv.minAreaRect(contours[largest]);
      final points = cv.boxPoints(rect);
      try {
        final box = Quad.ordered([for (final p in points) Pt(p.x, p.y)]);
        if (box.area <= 0) return null;
        return PaperRectangle(box, area / box.area);
      } finally {
        points.dispose();
        rect.dispose();
      }
    } finally {
      contours.dispose();
      hierarchy.dispose();
    }
  }

  PageContour? _largestPage(cv.Mat mask, int area) {
    PageContour? best;
    final (contours, hierarchy) = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE);
    try {
      final sorted = [for (var i = 0; i < contours.length; i++) contours[i]]
        ..sort((a, b) => cv.contourArea(b).compareTo(cv.contourArea(a)));
      for (final c in sorted.take(5)) {
        final hullMat = cv.convexHull(c);
        final hull = cv.VecPoint.fromMat(hullMat);
        final peri = cv.arcLength(hull, true);
        for (final eps in const [0.02, 0.03, 0.05]) {
          final ap = cv.approxPolyDP(hull, eps * peri, true);
          if (ap.length == 4) {
            final a = cv.contourArea(ap);
            if (a > minArea * area && a < 0.98 * area && (best == null || a > best.quad.area)) {
              final quad = Quad.ordered([for (final p in ap) Pt(p.x.toDouble(), p.y.toDouble())]);
              if (quad.validate(mask.cols, mask.rows) == null) {
                best = PageContour(quad, cv.contourArea(c) / cv.contourArea(hull));
              }
            }
            ap.dispose();
            break;
          }
          ap.dispose();
        }
        hull.dispose();
        hullMat.dispose();
      }
      return best;
    } finally {
      contours.dispose();
      hierarchy.dispose();
    }
  }
}

/// Perspective-rectify an encoded image to the quad (on-device preview of the crop, SC-006). Returns JPEG bytes.
Uint8List rectifyEncoded(Uint8List bytes, Quad quad, {int jpegQuality = 92}) {
  final src = cv.imdecode(bytes, cv.IMREAD_COLOR);
  final (w, h) = quad.rectifiedSize;
  final from = cv.VecPoint2f.fromList([for (final p in quad.points) cv.Point2f(p.x, p.y)]);
  final to = cv.VecPoint2f.fromList([
    cv.Point2f(0, 0),
    cv.Point2f(w - 1.0, 0),
    cv.Point2f(w - 1.0, h - 1.0),
    cv.Point2f(0, h - 1.0),
  ]);
  final m = cv.getPerspectiveTransform2f(from, to);
  final out = cv.warpPerspective(src, m, (w, h), flags: cv.INTER_CUBIC, borderMode: cv.BORDER_REPLICATE);
  try {
    final (ok, encoded) = cv.imencode(
      '.jpg',
      out,
      params: cv.VecI32.fromList([cv.IMWRITE_JPEG_QUALITY, jpegQuality]),
    );
    if (!ok) throw StateError('JPEG encode failed');
    return encoded;
  } finally {
    for (final d in [src, m, out]) {
      d.dispose();
    }
    from.dispose();
    to.dispose();
  }
}

/// T099: cut an encoded image along a curved outline (Coons patch, as coons_warp on the server). Straight outlines
/// use [rectifyEncoded]. The preview is limited to [maxSide] pixels; the server cuts the full photo. Returns JPEG.
Uint8List rectifyOutlineEncoded(
  Uint8List bytes,
  Outline outline, {
  int maxSide = 1600,
  int jpegQuality = 92,
}) {
  final src = cv.imdecode(bytes, cv.IMREAD_COLOR);
  final width = src.cols, height = src.rows;
  if (outline.isStraight) {
    src.dispose();
    return rectifyEncoded(bytes, outline.corners, jpegQuality: jpegQuality);
  }
  final (fullW, fullH) = outline.outputSize(width, height);
  final f = [1.0, maxSide / fullW, maxSide / fullH].reduce((a, b) => a < b ? a : b);
  final w = (fullW * f).round().clamp(2, 1 << 15), h = (fullH * f).round().clamp(2, 1 << 15);
  final maps = coonsMaps(outline.edgesPts(width, height), w, h);
  final mapX = cv.Mat.fromList(h, w, cv.MatType.CV_32FC1, maps.x);
  final mapY = cv.Mat.fromList(h, w, cv.MatType.CV_32FC1, maps.y);
  final out = cv.remap(src, mapX, mapY, cv.INTER_LINEAR, borderMode: cv.BORDER_REPLICATE);
  try {
    final (ok, encoded) = cv.imencode(
      '.jpg',
      out,
      params: cv.VecI32.fromList([cv.IMWRITE_JPEG_QUALITY, jpegQuality]),
    );
    if (!ok) throw StateError('JPEG encode failed');
    return encoded;
  } finally {
    for (final d in [src, mapX, mapY, out]) {
      d.dispose();
    }
  }
}
