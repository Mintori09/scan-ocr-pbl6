// APP-PREP-01: the result screen shows each processing step of a page. The fake server is only in the HTTP layer.
import 'package:docscan/jobs/processed_view.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'job_screen_test.dart' as flow;

class Copies extends ScanStore {
  final saved = <String>[];
  @override
  Future<bool> exportCopy(String path, String suggestedName) async {
    saved.add('$path -> $suggestedName');
    return true;
  }
}

void main() {
  late Copies store;
  Future<List<String>> open(WidgetTester tester, {bool failImages = false}) async {
    final seen = <String>[];
    final repo = flow.repo(flow.fakeServer(processStates: flow.doneStates, seen: seen, imageError: failImages));
    store = Copies();
    await tester.pumpWidget(MaterialApp(
        home: ProcessedScreen(
            api: repo.api, documentId: flow.docId, originals: [flow.pageImage], store: store, stage: repo.save)));
    await tester.pumpAndSettle();
    return seen;
  }

  testWidgets('original first, then the cut page and the enhanced page, each fetched once', (tester) async {
    final seen = await open(tester);
    const image = '/documents/${flow.docId}/pages/${flow.pageId}/images';
    expect(find.byType(Image), findsOneWidget);
    expect(seen.where((s) => s.contains('/images/')), isEmpty, reason: 'the original is already on the phone');
    await tester.tap(find.text('Cắt và làm phẳng'));
    await tester.pumpAndSettle();
    expect(find.text('Tự cắt viền · Đã làm phẳng · Xoay 180° · Cảnh báo: ảnh bị mờ'), findsOneWidget);
    await tester.tap(find.text('Nâng chất lượng'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cắt và làm phẳng'));
    await tester.pumpAndSettle();
    expect(seen.where((s) => s.contains('/images/')), ['GET $image/processed', 'GET $image/enhanced']);
    expect(find.byType(Image), findsOneWidget);
  });

  testWidgets('the cut and the enhanced picture can be saved to the phone', (tester) async {
    await open(tester);
    expect(find.text('Lưu ảnh'), findsNothing, reason: 'the original is already a file on the phone');
    await tester.tap(find.text('Nâng chất lượng'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Lưu ảnh'));
    await tester.pumpAndSettle();
    expect(store.saved, ['/docs/scan-${flow.docId}.png -> Trang 1 nâng chất lượng.png']);
    expect(find.text('Đã lưu ảnh.'), findsOneWidget);
  });

  testWidgets('a server error is shown with a retry', (tester) async {
    final seen = await open(tester, failImages: true);
    await tester.tap(find.text('Nâng chất lượng'));
    await tester.pumpAndSettle();
    expect(find.text('Trang chưa được xử lý.'), findsOneWidget);
    await tester.tap(find.text('Thử lại'));
    await tester.pumpAndSettle();
    expect(seen.where((s) => s.endsWith('/images/enhanced')), hasLength(2));
  });

  testWidgets('the result screen opens the processing steps', (tester) async {
    await tester.pumpWidget(flow.app(flow.repo(flow.fakeServer(processStates: flow.doneStates, seen: <String>[]))));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Xem ảnh đã xử lý'));
    await tester.pumpAndSettle();
    expect(find.byType(ProcessedScreen), findsOneWidget);
  });
}
