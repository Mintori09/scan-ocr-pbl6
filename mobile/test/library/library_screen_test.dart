import 'package:docscan/capture/capture_screen.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:docscan/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../crop/crop_editor_screen_test.dart' show png1x1;

class _Library extends ScanStore {
  String? title = 'Kế hoạch học tập';
  bool failOpen = false;
  bool failList = false;
  String? deletedId;
  int openAttempts = 0;

  @override
  Future<List<ScanSummary>> list() async {
    if (failList) throw const ScanStoreException('Không thể xem danh sách.');
    return [
      if (title != null)
        ScanSummary(id: '1', title: title!, createdAt: DateTime.utc(2026, 12, 6), formats: const ['docx']),
    ];
  }

  @override
  Future<SavedScan> open(String id) async {
    openAttempts++;
    if (failOpen) throw const ScanStoreException('Tài liệu không còn trên máy.');
    return SavedScan(
      id: id,
      title: title!,
      createdAt: DateTime.utc(2026, 12, 6),
      formats: const ['docx'],
      documentId: 'document',
      revisionId: 'revision',
      state: const JobViewState(JobStage.done),
      pages: [PageImage(png1x1, 'image/png', 'p.png')],
      files: const {'docx': 'file.docx'},
    );
  }

  @override
  Future<void> rename(String id, String value) async => title = value;

  @override
  Future<void> delete(String id) async {
    deletedId = id;
    title = null;
  }
}

void main() {
  late _Library store;
  final opened = <bool>[];

  Future<void> start(WidgetTester tester) async {
    tester.view.physicalSize = const Size(360, 790);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light(),
        home: CaptureScreen(
          store: store,
          onSubmit: (_, __) => fail('offline operation must not send the photo'),
          onOpenSaved: (_, scan, export) async {
            expect(scan.id, '1');
            opened.add(export);
          },
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> tap(WidgetTester tester, Finder target) async {
    await tester.ensureVisible(target);
    await tester.tap(target);
    await tester.pumpAndSettle();
  }

  setUp(() {
    store = _Library();
    opened.clear();
  });

  testWidgets('Recent, search, open, export and rename without uploading', (tester) async {
    await start(tester);
    expect(find.text('Gần đây'), findsOneWidget);
    await tap(tester, find.text('Xem tất cả'));
    await tester.enterText(find.byType(TextField), 'Khác');
    await tester.pumpAndSettle();
    expect(find.text('Không tìm thấy tài liệu'), findsOneWidget);
    await tester.enterText(find.byType(TextField), 'HỌC');
    await tester.pumpAndSettle();
    await tap(tester, find.text(store.title!));
    await tap(tester, find.text('Xem kết quả'));
    await tap(tester, find.text('Xuất bản sao'));
    expect(opened, [false, true]);
    await tap(tester, find.byTooltip('Đổi tên'));
    await tester.enterText(find.byType(TextField), ' ');
    await tap(tester, find.text('Lưu tên mới'));
    expect(store.title, 'Kế hoạch học tập');
    await tester.enterText(find.byType(TextField), 'Học kỳ II');
    await tap(tester, find.text('Lưu tên mới'));
    expect(store.title, 'Học kỳ II');
    expect(find.text('Học kỳ II'), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('Học kỳ II'), findsOneWidget);
  });

  testWidgets('Delete requires confirmation and updates recent scans', (tester) async {
    await start(tester);
    await tap(tester, find.text(store.title!));
    await tap(tester, find.text('Xóa'));
    await tap(tester, find.text('Giữ lại'));
    expect(store.title, isNotNull);
    await tap(tester, find.text('Xóa'));
    await tap(tester, find.text('Xóa tài liệu'));
    expect(store.title, isNull);
    expect(find.text('Gần đây'), findsNothing);
  });

  testWidgets('Long press can delete damaged records after confirmation without opening them', (
    tester,
  ) async {
    store.failOpen = true;
    await start(tester);
    await tap(tester, find.text('Đã lưu'));
    final row = find.text(store.title!);
    await tester.longPress(row);
    await tester.pumpAndSettle();
    expect(find.text('Xóa tài liệu'), findsOneWidget);
    await tap(tester, find.text('Giữ lại'));
    expect(store.deletedId, isNull);
    await tester.longPress(row);
    await tester.pumpAndSettle();
    await tap(tester, find.text('Xóa tài liệu'));
    expect(store.deletedId, '1');
    expect(store.openAttempts, 0);
    expect(find.text('Chưa có tài liệu'), findsOneWidget);
  });

  testWidgets('List errors are recoverable, missing item displays a safe error', (tester) async {
    store.failList = true;
    await start(tester);
    store.failList = false;
    await tap(tester, find.text('Thử lại'));
    store.failOpen = true;
    await tap(tester, find.text(store.title!));
    expect(find.text('Tài liệu không còn trên máy.'), findsOneWidget);
    expect(opened, isEmpty);
  });
}
