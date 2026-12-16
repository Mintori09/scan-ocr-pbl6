// T038: single-page flow. The fake server lives ONLY in this test's HTTP layer (package:http/testing.dart);
// production code talks to the real /api/v1 server.
import 'dart:convert';
import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/job_screen.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

class TestPicker extends ScanStore {
  @override
  Future<bool> exportCopy(String path, String suggestedName) async {
    expect(path, endsWith('.pdf'));
    expect(suggestedName, endsWith('.pdf'));
    return true;
  }
}

class MemoryTokens implements TokenStore {
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String? token) async => value = token;
}

const docId = '00000000-0000-4000-8000-000000000001';
const pageId = '00000000-0000-4000-8000-000000000002';
const jobId = '00000000-0000-4000-8000-000000000003';
const revId = '00000000-0000-4000-8000-000000000004';
const exportJobId = '00000000-0000-4000-8000-000000000005';
const exportId = '00000000-0000-4000-8000-000000000006';

Map<String, dynamic> job(String id, String status, {int progress = 0, List<String> warnings = const [],
    String? revision, String? output, String? error}) => {
      'id': id, 'kind': id == exportJobId ? 'export' : 'process', 'status': status, 'progress': progress,
      'document_id': docId, 'warnings': warnings, 'revision_id': revision, 'output_id': output, 'error_code': error,
    };

const qualityJobId = '00000000-0000-4000-8000-000000000007';

MockClient fakeServer({required List<Map<String, dynamic>> processStates, required List<String> seen,
    List<String> qualityFlags = const [], int? qualityPostStatus, List<Map<String, dynamic>>? prepareBodies, bool imageError = false, List<Object> tables = const [], List<String>? jobBodies}) {

  var poll = 0;
  return MockClient((request) async {
    final path = request.url.path.replaceFirst('/api/v1', '');
    seen.add('${request.method} $path');
    if (path.endsWith('/jobs') && request.method == 'POST') jobBodies?.add(request.body);
    if (path != '/auth/device') {
      expect(request.headers['Authorization'], 'Bearer tok-123');
    }
    http.Response json(Object body, int status) => http.Response.bytes(utf8.encode(jsonEncode(body)), status,
        headers: {'content-type': 'application/json'});
    switch ('${request.method} $path') {
      case 'POST /auth/device':
        return json({'token': 'tok-123', 'expires_at': '2026-12-11T00:00:00Z', 'user_id': 'u'}, 201);
      case 'POST /documents':
        return json({'id': docId, 'title': 'Bản quét', 'locale': 'vi-VN', 'lifecycle': 'ACTIVE', 'state': 'DRAFT',
          'current_revision_id': null, 'created_at': 'x', 'updated_at': 'x'}, 201);
      case 'POST /documents/$docId/sources':
        expect(request.headers['Idempotency-Key'], isNotNull);
        return json({'source_ids': ['s'], 'pages': [{'id': pageId, 'page_index': 0, 'width_px': 960, 'height_px': 1280,
          'original_artifact_id': 'a', 'prepare': {}}], 'warnings': []}, 201);
      case 'PATCH /documents/$docId/pages/$pageId/prepare':
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        prepareBodies?.add(body);
        return json({'id': pageId, 'page_index': 0, 'width_px': 960, 'height_px': 1280, 'original_artifact_id': 'a',
          'prepare': body}, 200);
      case 'POST /documents/$docId/pages/$pageId/quality':
        if (qualityPostStatus != null) {
          return json({'type': 'x', 'title': 'SERVICE_UNAVAILABLE', 'status': qualityPostStatus,
            'code': 'SERVICE_UNAVAILABLE', 'detail': 'no thresholds', 'request_id': 'r', 'errors': []}, qualityPostStatus);
        }
        return json({...job(qualityJobId, 'QUEUED'), 'kind': 'quality'}, 202);
      case 'GET /jobs/$qualityJobId':
        return json({...job(qualityJobId, 'SUCCEEDED', progress: 100), 'kind': 'quality'}, 200);
      case 'GET /documents/$docId/pages/$pageId/quality':
        return json({'page_id': pageId, 'status': 'ready', 'features': {'sharpness': 0.2}, 'flags': qualityFlags,
          'severity': qualityFlags.isEmpty ? 'clean' : 'mild'}, 200);
      case 'POST /documents/$docId/jobs':
        return json(job(jobId, 'QUEUED'), 202);
      case 'GET /jobs/$jobId':
        final state = processStates[poll < processStates.length ? poll : processStates.length - 1];
        poll++;
        return json(state, 200);
      case 'POST /jobs/$jobId/retry':
        return json(job(jobId, 'QUEUED'), 202);
      case 'POST /documents/$docId/exports':
        return json(job(exportJobId, 'QUEUED'), 202);
      case 'GET /jobs/$exportJobId':
        return json(job(exportJobId, 'SUCCEEDED', progress: 100, revision: revId, output: exportId), 200);
      case 'GET /exports/$exportId':
        return json({'id': exportId, 'document_id': docId, 'revision_id': revId, 'format': 'docx', 'mode': 'editable',
          'pdf_kind': null, 'sha256': 'a' * 64, 'warnings': [], 'diagnostics': {
            'elapsed_seconds': 12.34,
            'tables': tables,
            'recognized_lines': [
              {'page_index': 0, 'line_id': 'p0-e1-l2', 'text': 'Độc lập - Tự do', 'confidence': 0.42,
                'bbox': [200, 240, 600, 290], 'page_width': 960, 'page_height': 1280,
                'source_width': 960, 'source_height': 1280,
                'source_polygon': [[200,240],[600,240],[600,290],[200,290]]}
            ],
            'low_confidence_lines': [
            {'page_index': 0, 'line_id': 'p0-e1-l2', 'text': 'Độc lập - Tự do', 'confidence': 0.42}]}}, 200);
      case 'GET /documents/$docId/pages':
        return json({'items': [{'id': pageId, 'page_index': 0, 'width_px': 960, 'height_px': 1280,
          'original_artifact_id': 'a', 'prepare': {}, 'processing': {'corners_source': 'auto', 'dewarp': 'uvdoc',
          'rotation': 180, 'quality_flags': ['blur']}}], 'next_cursor': null}, 200);
      case 'GET /documents/$docId/pages/$pageId/images/processed':
      case 'GET /documents/$docId/pages/$pageId/images/enhanced':
        if (imageError) {
          return json({'type': 'x', 'title': 'STATE_CONFLICT', 'status': 409, 'code': 'STATE_CONFLICT',
            'detail': 'Trang chưa được xử lý.', 'request_id': 'r', 'errors': []}, 409);
        }
        return http.Response.bytes(pageBytes, 200, headers: {'content-type': 'image/png'});
      case 'GET /exports/$exportId/download':
        return http.Response.bytes([80, 75, 3, 4], 200);
    }
    return json({'type': 'urn:x', 'title': 'NOT_FOUND', 'status': 404, 'code': 'NOT_FOUND', 'detail': 'no',
      'request_id': 'r', 'errors': []}, 404);
  });
}

final pageBytes = File('test/fixtures/crop/page_dark_desk.png').readAsBytesSync();
final pageImage = PageImage(pageBytes, 'image/png', 'page.png');

Widget app(JobRepository repository, {List<List<double>>? corners, List<List<List<double>>>? outline}) => MaterialApp(
    home: JobScreen(repository: repository, store: TestPicker(),
        pages: [PageImage(pageBytes, 'image/png', 'page.png', corners: corners, outline: outline)]));

JobRepository repo(MockClient client) => JobRepository(
    api: ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'), client: client, tokens: MemoryTokens()),
    pollInterval: Duration.zero,
    save: (name, bytes) async => '/docs/$name');

final doneStates = [job(jobId, 'SUCCEEDED', progress: 100, revision: revId)];

void main() {
  testWidgets('one page: upload, process, export, show low-confidence line', (tester) async {
    final seen = <String>[];
    final saved = <String, List<int>>{};
    final repository = JobRepository(
      api: ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'),
          client: fakeServer(seen: seen, processStates: [
            job(jobId, 'RUNNING', progress: 40),
            job(jobId, 'SUCCEEDED', progress: 100, revision: revId),
          ]),
          tokens: MemoryTokens()),
      pollInterval: Duration.zero,
      save: (name, bytes) async { saved[name] = bytes; return '/docs/$name'; },
    );
    await tester.pumpWidget(app(repository));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(find.text('Lưu tài liệu'), findsOneWidget);
    expect(find.text('Xuất tệp'), findsOneWidget);
    expect(find.text('Ảnh gốc'), findsOneWidget);
    expect(find.textContaining('/docs/'), findsNothing);
    expect(find.text('100%'), findsOneWidget);
    expect(find.text('Thời gian xử lý: 12.34 giây'), findsOneWidget);
    expect(find.text('1 dòng'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Độc lập - Tự do'), 240,
        scrollable: find.byType(Scrollable).first);
    expect(find.text('Độc lập - Tự do'), findsOneWidget);
    expect(find.text('Trang 1 · độ tin cậy 42%'), findsOneWidget);
    expect(saved.values.single, [80, 75, 3, 4]);
    expect(seen, containsAllInOrder(['POST /auth/device', 'POST /documents', 'POST /documents/$docId/sources',
      'POST /documents/$docId/pages/$pageId/quality', 'GET /documents/$docId/pages/$pageId/quality',
      'POST /documents/$docId/jobs', 'GET /jobs/$jobId', 'POST /documents/$docId/exports',
      'GET /exports/$exportId/download']));
    expect(seen, isNot(contains('PATCH /documents/$docId/pages/$pageId/prepare')), reason: 'no corners -> server finds them');
  });

  test('APP-TABLE-01: tables of the export reach the result state', () async {
    const table = {'page_index': 0, 'rows': 1, 'cols': 1, 'font_pt': 12, 'col_widths': [451.3], 'cells': [
      {'row': 0, 'col': 0, 'rowspan': 1, 'colspan': 1, 'header': false, 'text': 'Ô', 'line_ids': ['p0-e1-l2']}]};
    final done = await repo(fakeServer(processStates: doneStates, seen: <String>[], tables: [table]))
        .run([pageImage]).last;
    expect(done.tables.single.cells.single.text, 'Ô');
  });

  testWidgets('T045: corners from the crop editor go to operation 5 before processing', (tester) async {
    final seen = <String>[];
    await tester.pumpWidget(app(repo(fakeServer(processStates: doneStates, seen: seen)),
        corners: [[1, 1], [3, 1], [3, 3], [1, 3]]));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(seen, containsAllInOrder(['POST /documents/$docId/sources', 'PATCH /documents/$docId/pages/$pageId/prepare',
      'POST /documents/$docId/pages/$pageId/quality', 'POST /documents/$docId/jobs']));
  });

  testWidgets('T099: the curved outline from the crop editor goes to operation 5 with its corners', (tester) async {
    final seen = <String>[];
    final bodies = <Map<String, dynamic>>[];
    final outline = [
      [[1.0, 1.0], [2.0, 0.5], [3.0, 1.0]],
      [[3.0, 1.0], [3.0, 3.0]],
      [[3.0, 3.0], [1.0, 3.0]],
      [[1.0, 3.0], [1.0, 1.0]],
    ];
    await tester.pumpWidget(app(repo(fakeServer(processStates: doneStates, seen: seen, prepareBodies: bodies)),
        corners: [[1, 1], [3, 1], [3, 3], [1, 3]], outline: outline));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(bodies.single['outline'], outline);
    expect(bodies.single['corners'], [[1, 1], [3, 1], [3, 3], [1, 3]]);
  });

  testWidgets('T048: quality warning pauses before processing; "Vẫn xử lý" continues', (tester) async {
    final seen = <String>[];
    await tester.pumpWidget(app(repo(fakeServer(processStates: doneStates, seen: seen, qualityFlags: ['blur', 'glare']))));
    await tester.pumpAndSettle();
    expect(find.text('Trang 1: ảnh bị mờ, ảnh bị lóa sáng'), findsOneWidget);
    expect(find.widgetWithText(FilledButton, 'Chụp lại'), findsOneWidget);
    expect(seen, isNot(contains('POST /documents/$docId/jobs')), reason: 'nothing is processed before the user decides');
    await tester.tap(find.text('Vẫn xử lý'));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    expect(seen, contains('POST /documents/$docId/jobs'));
  });

  testWidgets('T048: "Chụp lại" returns to the capture screen without processing', (tester) async {
    final seen = <String>[];
    Object? popped;
    await tester.pumpWidget(MaterialApp(home: Builder(builder: (context) => TextButton(
        onPressed: () async {
          popped = await Navigator.of(context).push(MaterialPageRoute<Object>(builder: (_) => JobScreen(
              repository: repo(fakeServer(processStates: doneStates, seen: seen, qualityFlags: ['dark'])),
              pages: [PageImage(pageBytes, 'image/png', 'page.png')])));
        },
        child: const Text('open')))));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text('Trang 1: ảnh quá tối'), findsOneWidget);
    await tester.tap(find.text('Chụp lại'));
    await tester.pumpAndSettle();
    expect(popped, JobScreen.retakeResult);
    expect(seen, isNot(contains('POST /documents/$docId/jobs')));
  });

  testWidgets('server without calibrated thresholds (503): quality check skipped, processing goes on', (tester) async {
    await tester.pumpWidget(app(repo(fakeServer(processStates: doneStates, seen: <String>[], qualityPostStatus: 503))));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
  });

  testWidgets('failed job shows Vietnamese message and retry button', (tester) async {
    final repository = JobRepository(
      api: ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'),
          client: fakeServer(processStates: [
            job(jobId, 'FAILED', warnings: ['Không đọc được ảnh trang 1: tệp hỏng.'], error: 'ALL_PAGES_FAILED'),
          ], seen: <String>[]),
          tokens: MemoryTokens()),
      pollInterval: Duration.zero,
      save: (name, bytes) async => '/docs/$name',
    );
    await tester.pumpWidget(app(repository));
    await tester.pumpAndSettle();
    expect(find.textContaining('Không đọc được ảnh trang 1'), findsOneWidget);
    expect(find.widgetWithText(FilledButton, 'Thử lại'), findsOneWidget);
  });

  testWidgets('US4: "PDF tìm kiếm được (.pdf)" asks for the searchable PDF and saves it', (tester) async {
    final seen = <String>[];
    final bodies = <String>[];
    final saved = <String, List<int>>{};
    final inner = fakeServer(processStates: doneStates, seen: seen);
    final client = MockClient((request) async {
      if (request.method == 'POST' && request.url.path.endsWith('/exports')) bodies.add(request.body);
      final copy = http.Request(request.method, request.url)
        ..headers.addAll(request.headers)
        ..bodyBytes = request.bodyBytes;
      return http.Response.fromStream(await inner.send(copy));
    });
    final repository = JobRepository(
        api: ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'), client: client, tokens: MemoryTokens()),
        pollInterval: Duration.zero,
        save: (name, bytes) async { saved[name] = bytes; return '/docs/$name'; });
    await tester.pumpWidget(app(repository));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    await tester.tap(find.text('Xuất tệp'));
    await tester.pumpAndSettle();
    for (final format in ['Word (.docx)', 'Markdown (.md)', 'Ảnh PNG (.png)', 'Ảnh JPG (.jpg)', 'PDF tìm kiếm được (.pdf)']) {
      expect(find.text(format), findsOneWidget);
    }
    await tester.ensureVisible(find.text('PDF tìm kiếm được (.pdf)'));
    await tester.tap(find.text('PDF tìm kiếm được (.pdf)'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Chọn nơi lưu'));
    await tester.pumpAndSettle();
    final pdf = jsonDecode(bodies.last) as Map<String, dynamic>;
    expect([pdf['format'], pdf['pdf_kind']], ['pdf', 'searchable']);
    expect(saved.keys.where((name) => name.endsWith('.pdf')), hasLength(1));
    expect(find.text('Đã lưu tệp'), findsOneWidget);
  });

  test('problem+json becomes ApiProblem with code', () async {
    final api = ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'),
        client: MockClient((r) async => http.Response.bytes(utf8.encode(jsonEncode({'type': 'x', 'title': 'AUTH_REQUIRED',
          'status': 401, 'code': 'AUTH_REQUIRED', 'detail': 'Cần token', 'request_id': 'r', 'errors': []})), 401,
          headers: {'content-type': 'application/problem+json'})),
        tokens: MemoryTokens()..value = 'old');
    await expectLater(api.getJob(jobId), throwsA(isA<ApiProblem>().having((p) => p.code, 'code', 'AUTH_REQUIRED')));
  });
}
