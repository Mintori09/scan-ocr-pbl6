import 'package:docscan/crop/corner_detector.dart';
import 'package:docscan/crop/quad.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  const width = 600, height = 800;
  final merged = Quad(const [Pt(120, 75), Pt(590, 160), Pt(496, 760), Pt(0, 730)]);
  final page = Quad(const [Pt(126, 87), Pt(456, 224), Pt(483, 740), Pt(86, 624)]);
  final small = Quad(const [Pt(200, 210), Pt(390, 240), Pt(400, 500), Pt(165, 470)]);
  final shifted = Quad(const [Pt(40, 10), Pt(420, 20), Pt(430, 515), Pt(40, 500)]);

  test('a hollow hull touching the frame yields to the overlapping solid page', () {
    final outer = PageContour(merged, 0.65);
    expect(outer.needsRefinement(width, height), isTrue);
    expect(outer.accepts(PageContour(page, 0.94), width, height), isTrue);
    expect(outer.accepts(PageContour(small, 0.99), width, height), isFalse);
    expect(outer.accepts(PageContour(shifted, 0.98), width, height), isFalse);
    expect(outer.accepts(PageContour(page, 0.75), width, height), isFalse);
    expect(outer.accepts(PageContour(merged, 0.98), width, height), isFalse);
  });

  test('leave complete pages and contours away from the frame unchanged', () {
    expect(PageContour(merged, 0.99).needsRefinement(width, height), isFalse);
    expect(PageContour(page, 0.62).needsRefinement(width, height), isFalse);
  });
  test('prefer a padded paper rectangle over a desk edge or a narrow bright gutter', () {
    final paper = PaperRectangle(page, .9);
    expect(paper.proposal(merged, width, height)!.area, greaterThan(page.area));
    expect(paper.proposal(small, width, height), isNull, reason: 'preserve interior detection');
    expect(PaperRectangle(page, .55).proposal(merged, width, height), isNull);
    expect(PaperRectangle(Quad.full(width, height), .99).proposal(merged, width, height), isNull);
    expect(PaperRectangle(page, .72).proposal(null, width, height), isNotNull);
    expect(PaperRectangle(page, .72).proposal(merged, width, height), isNull);
    final gutter = Quad(const [Pt(0, 0), Pt(80, 20), Pt(290, 680), Pt(0, 792)]);
    expect(paper.proposal(gutter, width, height), isNotNull);
  });
}
