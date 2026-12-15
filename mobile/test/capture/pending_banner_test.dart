// T068: after a restart the home screen offers to go on with the document left in processing, or to drop it.
import 'dart:io';

import 'package:docscan/capture/capture_screen.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/pending_job.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../jobs/job_screen_test.dart' as flow;

void main() {
  late Directory root;
  setUp(() async => root = await Directory.systemTemp.createTemp('pending-banner-'));
  tearDown(() => root.delete(recursive: true));

  // File reads finish on the real event loop: pump until [done] (bounded), then once more.
  Future<void> settle(WidgetTester tester, [bool Function()? done]) async {
    for (var i = 0; i < 100 && !(done?.call() ?? false); i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
      await tester.pump();
      if (done == null && i >= 9) break;
    }
  }

  testWidgets('no pending document: no banner', (tester) async {
    await tester.pumpWidget(MaterialApp(
        home: CaptureScreen(onSubmit: (_, __) {}, pending: PendingStore(root: root), onResume: (_, __) {})));
    await settle(tester);
    expect(find.text('Tiếp tục xử lý'), findsNothing);
  });

  testWidgets('a pending document can be resumed with its pages, or dropped', (tester) async {
    final store = PendingStore(root: root);
    await tester.runAsync(() => store.start([
          PageImage(flow.pageBytes, 'image/png', 'a.png'),
          PageImage(flow.pageBytes, 'image/png', 'b.png'),
        ]));
    PendingJob? resumed;
    await tester.pumpWidget(MaterialApp(
        home: CaptureScreen(onSubmit: (_, __) {}, pending: store, onResume: (_, job) => resumed = job)));
    final banner = find.textContaining('2 trang đang xử lý dở');
    await settle(tester, () => banner.evaluate().isNotEmpty);
    expect(banner, findsOneWidget);
    await tester.tap(find.text('Tiếp tục xử lý'));
    await settle(tester, () => resumed != null);
    expect(resumed?.pages.map((p) => p.name), ['a.png', 'b.png']);

    await tester.tap(find.text('Bỏ'));
    await settle(tester, () => find.text('Tiếp tục xử lý').evaluate().isEmpty);
    expect(find.text('Tiếp tục xử lý'), findsNothing);
    expect(await tester.runAsync(store.load), isNull);
  });
}
