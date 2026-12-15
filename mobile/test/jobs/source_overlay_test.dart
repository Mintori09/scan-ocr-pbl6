import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/bbox_overlay_view.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/recognized_details_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

final source = File('test/fixtures/crop/page_dark_desk.png').readAsBytesSync();
final preview = File('test/fixtures/crop/page_small_grey.png').readAsBytesSync();

const polygon = [
  [240, 640],
  [480, 320],
  [720, 640],
  [480, 960],
];
RecognizedLine line(String text, {Object? points = polygon, int width = 960, double? score}) =>
    RecognizedLine.fromJson({
      'text': text,
      'line_id': text,
      'confidence': score,
      'bbox': [1, 2, 30, 40],
      'page_width': 100,
      'page_height': 200,
      'source_polygon': points,
      'source_width': width,
      'source_height': 1280,
    });

Future<void> show(
  WidgetTester tester,
  List<RecognizedLine> lines, {
  double width = 360,
  double scale = 1,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: Align(
          alignment: Alignment.topLeft,
          child: SizedBox(
            width: width,
            child: ListView(
              children: [
                MediaQuery(
                  data: MediaQueryData(textScaler: TextScaler.linear(scale)),
                  child: RecognizedDetailsView(
                    pages: [PageImage(source, 'image/png', 'source.png', preview: preview)],
                    lines: lines,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
  final context = tester.element(find.byType(RecognizedDetailsView));
  await tester.runAsync(() => precacheImage(MemoryImage(source), context));
  await tester.pumpAndSettle();
}

Future<void> tap(WidgetTester tester, String text) async {
  await tester.ensureVisible(find.text(text));
  await tester.tap(find.text(text));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('page-wide lines show scores below the page, never on top of it', (tester) async {
    await show(tester, [
      line(
        'wide',
        score: .886,
        points: [
          [0, 400],
          [959, 400],
          [959, 430],
          [0, 430],
        ],
      ),
    ], width: 288);
    final photo = tester.getRect(find.byType(InteractiveViewer));
    expect(find.text('Dòng 1 · 88.6%'), findsOneWidget);
    expect(tester.getTopLeft(find.text('Dòng 1 · 88.6%')).dy, greaterThanOrEqualTo(photo.bottom));
    expect(tester.getRect(find.byTooltip('Phóng to')).overlaps(photo), isFalse);
    expect(
      tester
          .widget<IconButton>(
            find.ancestor(of: find.byTooltip('Dòng sau'), matching: find.byType(IconButton)),
          )
          .onPressed,
      isNull,
    );
    expect(
      tester
          .widget<IconButton>(
            find.ancestor(of: find.byTooltip('Dòng trước'), matching: find.byType(IconButton)),
          )
          .onPressed,
      isNull,
    );
    await tap(tester, 'Độ tin cậy');
    expect(find.textContaining('88.6%'), findsNothing);
    expect(find.text('wide'), findsOneWidget);
  });

  testWidgets('all 226 table cells have stroke-only outlines without badges or leaders', (tester) async {
    final lines = [
      for (var i = 0; i < 226; i++)
        line(
          'row $i',
          points: [
            [10 + i % 8 * 118, 15 + i ~/ 8 * 40],
            [117 + i % 8 * 118, 15 + i ~/ 8 * 40],
            [117 + i % 8 * 118, 44 + i ~/ 8 * 40],
            [10 + i % 8 * 118, 44 + i ~/ 8 * 40],
          ],
          score: i == 0 ? null : .913,
        ),
    ];
    await show(tester, lines, width: 288, scale: 1.5);
    final layer = find.byKey(const Key('source-polygons'));
    final canvas = TestRecordingCanvas();
    tester.widget<CustomPaint>(layer).painter!.paint(canvas, tester.getSize(layer));
    final draws = canvas.invocations
        .map((c) => c.invocation)
        .where((c) => c.memberName.toString().contains('draw'));
    expect(draws, hasLength(lines.length));
    for (final call in draws) {
      expect(call.memberName, #drawPath);
      expect((call.positionalArguments[1] as Paint).style, PaintingStyle.stroke);
    }
    expect(find.text('Dòng 1 · —'), findsOneWidget);
    await tester.tap(find.byTooltip('Dòng sau'));
    await tester.pumpAndSettle();
    expect(find.text('row 1'), findsOneWidget);
    expect(find.text('Dòng 2 · 91.3%'), findsOneWidget);
    await tester.tap(find.byTooltip('Dòng trước'));
    await tester.pumpAndSettle();
    expect(find.text('row 0'), findsOneWidget);
    await tester.tapAt(tester.getRect(layer).center);
    await tester.pumpAndSettle();
    expect(find.byType(InteractiveViewer), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  test('source metadata round-trips and invalid polygons are not persisted', () {
    final valid = line('A', score: .7);
    expect(RecognizedLine.fromJson(valid.toJson()).toJson(), valid.toJson());
    expect(valid.sourcePolygon, polygon);
    for (final invalid in [
      [
        [0, 0],
        [0, 1],
        [1, 1],
        [double.nan, 0],
      ],
      [
        [0, 0],
        [0, 1],
        [1, 1],
        [960, 0],
      ],
      [
        [0, 0],
        [0, 1],
        [1, 1],
        [1],
      ],
    ]) {
      expect(line('bad', points: invalid).toJson(), isNot(contains('source_polygon')));
    }
  });

  testWidgets('original upload is shown, never the crop preview', (tester) async {
    await show(tester, [line('Ảnh')]);
    expect(tester.widget<BboxOverlayView>(find.byType(BboxOverlayView)).imageBytes, same(source));
    expect(tester.widget<Image>(find.byType(Image)).fit, BoxFit.contain);
  });

  testWidgets('legacy, malformed and mismatched geometry never draws canonical boxes', (tester) async {
    await show(tester, [
      line('legacy', points: null),
      line('mismatch', width: 400),
      line(
        'bad',
        points: [
          [0, 0],
          [1, 1],
          [2, double.nan],
        ],
      ),
      line(
        'missing',
        points: [
          [0, 0],
          [1],
          [2, 3],
        ],
      ),
      line(
        'outside',
        points: [
          [0, 0],
          [0, 3],
          [1000, 20],
        ],
      ),
    ]);
    expect(find.textContaining('Chưa có tọa độ trên ảnh gốc'), findsOneWidget);
    expect(find.byKey(const Key('source-polygons')), findsNothing);
    await tap(tester, 'Chi tiết');
    expect(find.text('[1, 2, 30, 40]'), findsNWidgets(5));
    expect(find.text('—'), findsNWidgets(5));
  });

  testWidgets('polygon hit testing, highlighted row, and original reading order agree', (tester) async {
    await show(tester, [
      line(
        'First',
        score: .99,
        points: [
          [0, 0],
          [100, 0],
          [100, 100],
          [0, 100],
        ],
      ),
      line('Zeta', score: .72),
      line('Alpha', points: null),
    ]);
    final view = tester.getRect(find.byType(InteractiveViewer));
    await tester.tapAt(view.center - const Offset(60, 70));
    await tester.pumpAndSettle();
    expect(
      find.textContaining('Dòng 1 ·'),
      findsOneWidget,
      reason: 'outside the diamond, within its bounding box',
    );
    await tester.tapAt(view.center);
    await tester.pumpAndSettle();
    expect(find.text('Dòng 2 · 72.0%'), findsOneWidget);
    await tap(tester, 'Dòng 2 · 72.0%');
    expect(find.text('72.0%'), findsOneWidget);
    expect(find.textContaining('trang đã nắn'), findsOneWidget);
    await tap(tester, 'Văn bản');
    expect(tester.getTopLeft(find.text('Zeta')).dy, lessThan(tester.getTopLeft(find.text('Alpha')).dy));
    await tap(tester, 'Alpha');
    expect(find.byType(InteractiveViewer), findsOneWidget);
    expect(find.text('Dòng 3 · —'), findsOneWidget);
  });

  testWidgets('toggle hides polygons, zoom applies equally to source and overlay', (tester) async {
    await show(tester, [line('Test', score: .9)]);
    const layer = Key('source-polygons');
    expect(find.byKey(layer), findsOneWidget);
    await tap(tester, 'Khung chữ');
    expect(find.byKey(layer), findsNothing);
    await tap(tester, 'Khung chữ');
    await tap(tester, 'Độ tin cậy');
    await tester.tap(find.byTooltip('Phóng to'));
    await tester.pumpAndSettle();
    final viewer = tester.widget<InteractiveViewer>(find.byType(InteractiveViewer));
    expect(viewer.transformationController!.value.getMaxScaleOnAxis(), greaterThan(1));
    expect(tester.getRect(find.byKey(layer)), tester.getRect(find.byType(Image)));
    await tester.tapAt(tester.getCenter(find.byType(InteractiveViewer)));
    await tester.pumpAndSettle();
    expect(find.text('Dòng 1'), findsOneWidget);
  });

  for (final width in [320.0, 360.0, 393.0]) {
    testWidgets('tabs on width $width at 150% text', (tester) async {
      await show(tester, [line('Văn bản trên ảnh gốc')], width: width - 32, scale: 1.5);
      for (final label in ['Văn bản', 'Chi tiết', 'Ảnh gốc']) {
        await tap(tester, label);
        expect(tester.takeException(), isNull);
      }
    });
  }
}
