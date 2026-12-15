import 'dart:async';
import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:http/testing.dart';
import 'package:flutter_test/flutter_test.dart';
import 'job_screen_test.dart' as flow;

void main() {
  test('Retry after Word write failure reuses successful OCR instead of a 409', () async {
    final seen = <String>[];
    var writes = 0;
    final repository = JobRepository(
      api: flow.repo(flow.fakeServer(seen: seen, processStates: flow.doneStates)).api,
      pollInterval: Duration.zero,
      save: (name, _) async {
        if (++writes == 1) throw StateError('write failed');
        return name;
      },
    );
    final pages = [PageImage(flow.pageBytes, 'image/png', 'page.png')];
    await expectLater(repository.run(pages).last, throwsStateError);
    expect((await repository.retry(pages).last).stage, JobStage.done);
    expect(seen.where((s) => s.endsWith('/retry')), isEmpty);
  });

  test('Unresponsive network requests fail within the request budget', () async {
    final api = ScanApi(
      baseUrl: Uri.parse('https://scan.test/api/v1'),
      tokens: flow.MemoryTokens()..value = 'test',
      client: MockClient((_) => Completer<Never>().future),
      requestTimeout: const Duration(milliseconds: 10),
    );
    await expectLater(
      api.getJob(flow.jobId),
      throwsA(isA<ApiProblem>().having((p) => p.status, 'status', 408)),
    );
  });
  test('Clockwise rotation is sent without altering the raw image', () async {
    final bodies = <Map<String, dynamic>>[];
    final repository = flow.repo(
      flow.fakeServer(seen: [], processStates: flow.doneStates, prepareBodies: bodies),
    );
    final page = PageImage(flow.pageBytes, 'image/png', 'page.png', rotation: 90);
    await repository.run([page]).last;
    expect(bodies.single['rotation'], 90);
    expect(page.bytes, same(flow.pageBytes));
    expect(repository.documentId, flow.docId);
    expect(repository.revisionId, flow.revId);
  });
  test('Progress is global and does not regress on stale server events', () async {
    final repository = flow.repo(
      flow.fakeServer(
        seen: [],
        processStates: [
          flow.job(flow.jobId, 'RUNNING', progress: 40),
          flow.job(flow.jobId, 'RUNNING', progress: 20),
          ...flow.doneStates,
        ],
      ),
    );
    final events = await repository.run([PageImage(flow.pageBytes, 'image/png', 'page.png')]).toList();
    expect(events.map((e) => e.progress), [0, 10, 15, 15, 45, 45, 90, 95, 100]);
    expect(events.last.filePath, endsWith('${flow.exportId}.docx'));
  });
}
