import 'package:docscan/capture/capture_screen.dart';
import 'package:docscan/capture/live_capture_screen.dart';
import 'package:docscan/crop/crop_editor_screen.dart';
import 'package:docscan/crop/quad.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../crop/crop_editor_screen_test.dart' show draft;

void main() {
  testWidgets('Camera controls keep gallery access when the shutter is unavailable', (tester) async {
    bool opened = false;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: CameraActions(onGallery: () => opened = true, onShoot: null, busy: false)),
      ),
    );
    expect(find.byKey(const Key('shutter')), findsOneWidget);
    await tester.tap(find.byTooltip('Chọn ảnh'));
    expect(opened, isTrue);
  });

  for (final width in [320.0, 360.0, 393.0]) {
    testWidgets('Home and empty library at $width dp, large font', (tester) async {
      tester.view.physicalSize = Size(width, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.light(),
          home: MediaQuery(
            data: MediaQueryData(size: Size(width, 740), textScaler: TextScaler.linear(1.35)),
            child: CaptureScreen(onSubmit: (_, __) => fail('no implicit upload')),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Quét tài liệu'), findsOneWidget);
      expect(find.text('Chụp ảnh đơn'), findsOneWidget);
      expect(find.text('Chụp hàng loạt'), findsOneWidget);
      expect(find.text('Chọn ảnh'), findsOneWidget);
      expect(find.text('Gần đây'), findsNothing);
      await tester.tap(find.text('Đã lưu'));
      await tester.pumpAndSettle();
      expect(find.text('Chưa có tài liệu'), findsOneWidget);
      await tester.tap(find.text('Quét'));
      await tester.pumpAndSettle();
      expect(find.text('Quét tài liệu'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('Reset restores the original outline after dragging a corner', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: CropEditorScreen(draft: draft(), name: 'p.png'),
      ),
    );
    final corner = find.byKey(const Key('corner-0'));
    final start = tester.getCenter(corner);
    await tester.drag(corner, const Offset(60, 50));
    await tester.pumpAndSettle();
    expect(tester.getCenter(corner), isNot(start));
    await tester.tap(find.byTooltip('Đặt lại'));
    await tester.pumpAndSettle();
    expect(tester.getCenter(corner), start);
  });

  testWidgets('Rotate sends a separate clockwise angle and preserves raw corners and bytes', (tester) async {
    final source = draft(detected: Quad.full(400, 600));
    PageImage? page;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async => page = await Navigator.of(context).push<PageImage>(
              MaterialPageRoute(
                builder: (_) => CropEditorScreen(draft: source, name: 'p.png'),
              ),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Xoay'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Xong'));
    await tester.pumpAndSettle();
    expect(page!.rotation, 90);
    expect(page!.corners, source.detected!.toJson());
    expect(page!.bytes, same(source.upload));
  });
}
