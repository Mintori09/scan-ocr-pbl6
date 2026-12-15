// T045: crop review and 4-corner editor (FR-002, US2-AS2). Pure widget tests: the rectifier is passed in, so no
// native OpenCV is needed here (the real one is covered by corner_detector_test.dart).
import 'dart:typed_data';

import 'package:docscan/crop/crop_editor_screen.dart';
import 'package:docscan/crop/crop_pipeline.dart';
import 'package:docscan/crop/outline.dart';
import 'package:docscan/crop/quad.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

// 1x1 white PNG
final png1x1 = Uint8List.fromList(const [
  0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00,
  0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53, 0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49,
  0x44, 0x41, 0x54, 0x08, 0xD7, 0x63, 0xF8, 0xFF, 0xFF, 0x3F, 0x00, 0x05, 0xFE, 0x02, 0xFE, 0xA7, 0x35, 0x81, 0x84,
  0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
]);

CaptureDraft draft({Quad? detected}) => CaptureDraft(upload: png1x1, mime: 'image/png', width: 400, height: 600,
    detected: detected, preview: detected == null ? null : png1x1, elapsedMs: 5);

Future<PageImage?> openEditor(WidgetTester tester, CaptureDraft d, {List<Outline>? rectified,
    void Function(PageImage?)? onResult}) async {
  PageImage? result;
  await tester.pumpWidget(MaterialApp(home: Builder(builder: (context) => TextButton(
      onPressed: () async {
        result = await Navigator.of(context).push<PageImage>(MaterialPageRoute(builder: (_) => CropEditorScreen(
            draft: d, name: 'p.png', rectifier: (bytes, outline) async {
              rectified?.add(outline);
              return png1x1;
            })));
        onResult?.call(result);
      },
      child: const Text('open')))));
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  return result;
}

void main() {
  final found = Quad(const [Pt(40, 50), Pt(360, 40), Pt(370, 560), Pt(30, 570)]);

  testWidgets('page found: shows the cropped preview; accept returns the photo with its corners', (tester) async {
    PageImage? page;
    await tester.pumpWidget(MaterialApp(home: Builder(builder: (context) => TextButton(
        onPressed: () async => page = await Navigator.of(context).push<PageImage>(
            MaterialPageRoute(builder: (_) => CropEditorScreen(draft: draft(detected: found), name: 'p.png'))),
        child: const Text('open')))));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text('Ảnh đã cắt'), findsOneWidget);
    expect(find.byKey(const Key('cropped-preview')), findsOneWidget);
    await tester.tap(find.text('Xử lý'));
    await tester.pumpAndSettle();
    expect(page!.corners, found.toJson());
    expect(page!.outline, isNull, reason: 'straight edges keep the 4-corner contract');
    expect(page!.bytes, same(png1x1), reason: 'the original photo is uploaded, the preview is not');
  });

  testWidgets('US2-AS2: no page found -> whole image, hint, user drags a corner, then crops', (tester) async {
    final rectified = <Outline>[];
    await openEditor(tester, draft(), rectified: rectified);
    expect(find.text('Chỉnh mép trang'), findsOneWidget);
    expect(find.textContaining('Không tìm thấy mép trang'), findsOneWidget);
    await tester.drag(find.byKey(const Key('corner-0')), const Offset(30, 30));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cắt theo viền'));
    await tester.pumpAndSettle();
    expect(rectified, hasLength(1));
    expect(rectified.single.corners.tl.x, greaterThan(0), reason: 'TL moved inwards from (0, 0)');
    expect(rectified.single.corners.tl.y, greaterThan(0));
    expect(find.text('Ảnh đã cắt'), findsOneWidget);
  });

  testWidgets('an invalid quad shows the server rule and blocks cropping', (tester) async {
    await openEditor(tester, draft());
    // drag TL far past BR: the quad is no longer convex / ordered
    await tester.drag(find.byKey(const Key('corner-0')), const Offset(2000, 2000));
    await tester.pumpAndSettle();
    expect(find.textContaining('TL-TR-BR-BL'), findsOneWidget);
    final button = tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Cắt theo viền'));
    expect(button.onPressed, isNull);
  });

  testWidgets('T099: drag the middle of the top edge to follow curled paper; the outline goes with the page',
      (tester) async {
    final rectified = <Outline>[];
    PageImage? page;
    await openEditor(tester, draft(detected: found), rectified: rectified, onResult: (p) => page = p);
    await tester.tap(find.text('Chỉnh góc'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('mid-0')), findsOneWidget, reason: 'one handle in the middle of each edge');
    expect(find.byKey(const Key('mid-3')), findsOneWidget);
    await tester.drag(find.byKey(const Key('mid-0')), const Offset(0, -20));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cắt theo viền'));
    await tester.pumpAndSettle();
    expect(rectified.single.isStraight, isFalse, reason: 'the preview is cut along the bent edge');
    await tester.tap(find.text('Xử lý'));
    await tester.pumpAndSettle();
    final outline = page!.outline!;
    expect(outline, hasLength(4));
    expect(outline[0].first, page!.corners![0]);
    expect(outline[2].first, page!.corners![2]);
    final top = outline[0];
    expect(top[top.length ~/ 2][1], lessThan((50 + 40) / 2 - 5), reason: 'the top edge bulges upwards');
  });
}
