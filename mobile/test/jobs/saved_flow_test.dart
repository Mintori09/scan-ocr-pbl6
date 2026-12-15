import 'package:docscan/jobs/job_screen.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'job_screen_test.dart' as flow;

class _Picker extends ScanStore {
  final copies = <String>[];
  SavedScan? local;
  @override
  Future<SavedScan> save({
    required String title, required List<PageImage> pages, required JobViewState state,
    required Map<String, String> files, required String documentId, required String revisionId,
    DateTime? createdAt, bool isPartial = false,
  }) async {
    return local = SavedScan(id:'local', title:title, pages:pages, state:state, files:files,
      formats:files.keys.toList(), createdAt:createdAt!, documentId:documentId, revisionId:revisionId);
  }
  bool fail = false;
  @override
  Future<bool> exportCopy(String path, String suggestedName) async {
    if (fail) throw const ScanStoreException('Không đủ dung lượng');
    copies.add(suggestedName);
    return false;
  }
}

void main() {
  final pages = [PageImage(flow.pageBytes, 'image/png', 'p.png')];
  final saved = SavedScan(
    id: 'a',
    title: 'Bản cũ',
    createdAt: DateTime.utc(2020),
    formats: const ['docx'],
    documentId: flow.docId,
    revisionId: flow.revId,
    pages: pages,
    files: const {'docx': 'local.docx'},
    state: const JobViewState(JobStage.done),
  );

  Future<void> open(WidgetTester tester, _Picker store, List<String> requests) async {
    await tester.pumpWidget(
      MaterialApp(
        home: JobScreen(
          repository: flow.repo(flow.fakeServer(processStates: flow.doneStates, seen: requests)),
          store: store,
          pages: pages,
          saved: saved,
          autoExport: true,
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> confirm(WidgetTester tester) async {
    await tester.ensureVisible(find.text('Chọn nơi lưu'));
    await tester.tap(find.text('Chọn nơi lưu'));
    await tester.pumpAndSettle();
  }

  testWidgets('Save requires a valid explicit name and retains the original OCR and Word', (tester) async {
    final store = _Picker();
    await tester.pumpWidget(MaterialApp(home: JobScreen(
      repository:flow.repo(flow.fakeServer(processStates:flow.doneStates, seen:[])),
      store:store, pages:pages,
    )));
    await tester.pumpAndSettle();
    expect(store.local, isNull);
    await tester.tap(find.text('Lưu tài liệu'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '../abc');
    await tester.tap(find.text('Lưu trên thiết bị'));
    await tester.pumpAndSettle();
    expect(store.local,isNull);
    await tester.enterText(find.byType(TextField),'Đề cương');
    await tester.tap(find.text('Lưu trên thiết bị'));
    await tester.pumpAndSettle();
    expect(store.local!.title,'Đề cương');
    expect(store.local!.pages.single.bytes, same(flow.pageBytes));
    expect(store.local!.state.recognizedLines.single.sourcePolygon, hasLength(4));
    expect(store.local!.files['docx'],endsWith('.docx'));
    expect(find.text('Đã lưu'),findsOneWidget);
  });

  testWidgets('Cancel the system picker offline without a false success', (tester) async {
    final store = _Picker();
    final requests = <String>[];
    await open(tester, store, requests);
    await confirm(tester);
    expect(store.copies, ['Bản cũ.docx']);
    expect(requests, isEmpty);
    expect(find.text('Đã lưu tệp'), findsNothing);
  });
  testWidgets('An expired new format requires consent before re-upload', (tester) async {
    final requests = <String>[];
    await open(tester, _Picker(), requests);
    await tester.tap(find.text('Markdown (.md)'));
    await tester.pumpAndSettle();
    await confirm(tester);
    expect(find.text('Bản xử lý đã hết hạn'), findsOneWidget);
    await tester.tap(find.text('Quay lại'));
    await tester.pumpAndSettle();
    expect(requests, isEmpty);
  });
  testWidgets('Show a failed save and permit another destination', (tester) async {
    final store = _Picker()..fail = true;
    await open(tester, store, []);
    await confirm(tester);
    expect(find.text('Không đủ dung lượng'), findsOneWidget);
    await tester.tap(find.text('Thử lại'));
    await tester.pumpAndSettle();
    expect(find.text('Chọn định dạng'), findsOneWidget);
  });
}
