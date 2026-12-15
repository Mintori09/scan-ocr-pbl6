// Opt-in CPU smoke test. The only allowed destination is a local F03 server.
import 'dart:io';
import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

class _Tokens implements TokenStore {
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String? token) async => value = token;
}

void main() {
  final input = Platform.environment['F03_LOOPBACK_PNG'];
  if (input == null) return;
  test('Local server: upload, OCR, all exports and offline reopen', () async {
    final client = http.Client();
    addTearDown(client.close);
    final root = await Directory.systemTemp.createTemp('f03-scan-test-');
    addTearDown(() => root.delete(recursive: true));
    final store = ScanStore(root: root);
    final repository = JobRepository(
      api: ScanApi(baseUrl: Uri.parse('http://127.0.0.1:18749/api/v1'), client: client, tokens: _Tokens()),
      save: (name, bytes) async {
        expect(name, matches(RegExp(r'^scan-[0-9a-fA-F-]{36}\.(docx|md|png|jpg|pdf)$')));
        final file = await File('${root.path}/$name').writeAsBytes(bytes);
        return file.path;
      },
    );
    final page = PageImage(await File(input).readAsBytes(), 'image/png', 'page.png');
    final events = await repository.run([page]).toList();
    if (events.last.stage == JobStage.qualityReview) {
      events.addAll(await repository.proceed().toList());
    }
    final result = events.last;
    expect(result.stage, JobStage.done);
    expect(result.recognizedLines, isNotEmpty);
    expect(result.recognizedLines.every((l) => l.sourcePolygon.isNotEmpty), isTrue);
    final progress = events.map((e) => e.progress).toList();
    expect(progress, [...progress]..sort());
    final saved = await store.save(
      title: 'Bản thử',
      pages: [page],
      state: result,
      files: {'docx': result.filePath!},
      documentId: repository.documentId!,
      revisionId: repository.revisionId!,
    );
    for (final f in ['md', 'png', 'jpg', 'pdf']) {
      await store.addFile(saved.id, f, await repository.exportAs(f));
    }
    client.close();
    final offline = await ScanStore(root: root).open(saved.id);
    expect(offline.files.length, 5);
    expect(offline.pages.single.bytes, page.bytes);
    expect(
      offline.state.recognizedLines.map((l) => l.toJson()),
      result.recognizedLines.map((l) => l.toJson()),
    );
    for (final file in offline.files.values) {
      expect(await File(file).length(), greaterThan(0));
    }
  }, timeout: const Timeout(Duration(minutes: 15)));
}
