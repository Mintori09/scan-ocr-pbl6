// APP-FLOW-02: before the page is read the app offers the picture enhancement. The fake server is only HTTP.
import 'package:docscan/jobs/job_screen.dart';
import 'package:docscan/jobs/processed_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'job_screen_test.dart' as flow;

void main() {
  final jobs = <String>[];

  Future<List<String>> open(WidgetTester tester) async {
    jobs.clear();
    final seen = <String>[];
    await tester.pumpWidget(MaterialApp(
        home: JobScreen(
            repository: flow.repo(flow.fakeServer(processStates: flow.doneStates, seen: seen, jobBodies: jobs)),
            store: flow.TestPicker(),
            pages: [flow.pageImage],
            askEnhance: true)));
    await tester.pumpAndSettle();
    expect(find.text('Nâng cao chất lượng ảnh?'), findsOneWidget);
    expect(seen, isEmpty, reason: 'nothing is sent before the answer');
    return seen;
  }

  int first(List<String> seen, String end) => seen.indexWhere((s) => s.endsWith(end));

  testWidgets('skipping reads the page at once', (tester) async {
    final seen = await open(tester);
    await tester.tap(find.text('Bỏ qua'));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(seen.where((s) => s.contains('/images/')), isEmpty);
    expect(jobs.single, isNot(contains('use_enhanced')));
  });

  testWidgets('enhancing shows the picture to save first, then reads; the page is uploaded once', (tester) async {
    final seen = await open(tester);
    await tester.tap(find.text('Nâng chất lượng'));
    await tester.pumpAndSettle();
    expect(find.byType(ProcessedScreen), findsOneWidget);
    expect(find.text('Lưu ảnh'), findsOneWidget);
    expect(find.textContaining('Chữ sẽ được đọc trên ảnh này'), findsOneWidget);
    expect(find.textContaining('ảnh đã làm phẳng'), findsNothing);
    expect(first(seen, '/images/enhanced'), isNonNegative);
    expect(first(seen, '/jobs'), -1, reason: 'not read yet');
    await tester.tap(find.text('Nhận diện văn bản'));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(seen.where((s) => s.endsWith('/sources')), hasLength(1));
    expect(jobs.single, contains('"use_enhanced":true'), reason: 'the picture shown is the one read');
  });

  testWidgets('going back from the picture asks again', (tester) async {
    await open(tester);
    await tester.tap(find.text('Nâng chất lượng'));
    await tester.pumpAndSettle();
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('Nâng cao chất lượng ảnh?'), findsOneWidget);
  });
}
