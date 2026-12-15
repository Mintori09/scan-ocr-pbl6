// Progress survives an app restart: the pages and the request state (document, uploaded pages, keys, job) are written
// to disk while a document is being processed; a new repository restored from them goes on without a second document,
// a second upload of a sent page or a second job.
import 'dart:io';
import 'dart:typed_data';

import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/pending_job.dart';
import 'package:flutter_test/flutter_test.dart';

import 'job_screen_test.dart' as flow;
import 'offline_queue_test.dart' show Flaky;

List<PageImage> pages(int n) => [
  for (var i = 0; i < n; i++)
    PageImage(Uint8List.fromList([...flow.pageBytes, i]), 'image/png', 'p$i.png',
        corners: i == 0 ? null : [[1, 2], [30, 2], [30, 40], [1, 40]], rotation: i == 2 ? 90 : 0),
];

void main() {
  late Directory root;
  setUp(() async => root = await Directory.systemTemp.createTemp('pending-test-'));
  tearDown(() => root.delete(recursive: true));

  test('pages, crop data and the request snapshot round-trip; clear removes them', () async {
    final store = PendingStore(root: root);
    expect(await store.load(), isNull);
    final input = pages(3);
    await store.start(input, title: 'Hồ sơ');
    await store.update({'documentId': flow.docId, 'uploaded': [0]});
    final loaded = (await PendingStore(root: root).load())!;
    expect(loaded.title, 'Hồ sơ');
    expect(loaded.snapshot['documentId'], flow.docId);
    expect([for (final p in loaded.pages) p.bytes], [for (final p in input) p.bytes]);
    expect([for (final p in loaded.pages) p.name], ['p0.png', 'p1.png', 'p2.png']);
    expect(loaded.pages[0].corners, isNull);
    expect(loaded.pages[1].corners, input[1].corners);
    expect(loaded.pages[2].rotation, 90);
    await store.clear();
    expect(await store.load(), isNull);
  });

  test('an unreadable saved state is dropped instead of crashing the app', () async {
    final store = PendingStore(root: root);
    await store.start(pages(1));
    await File('${root.path}/pending-job/state.json').writeAsString('{not json');
    expect(await store.load(), isNull);
    expect(Directory('${root.path}/pending-job').existsSync(), isFalse);
  });

  Future<(Flaky, Map<String, Object?>)> killWhen(bool Function(JobViewState) when, List<PageImage> input) async {
    final flaky = Flaky((_) => false);
    Map<String, Object?> last = const {};
    final first = JobRepository(api: flow.repo(flaky.client).api, pollInterval: Duration.zero,
        save: (name, _) async => '/docs/$name', checkpoint: (s) => last = s);
    await first.run(input).firstWhere(when);          // the app is killed here: the stream is dropped
    return (flaky, last);
  }

  JobRepository restored(Flaky flaky, Map<String, Object?> snapshot) =>
      JobRepository(api: flow.repo(flaky.client).api, pollInterval: Duration.zero,
          save: (name, _) async => '/docs/$name')..restore(snapshot);

  const sources = 'POST /documents/${flow.docId}/sources';

  test('killed after page 1 of 3 was sent: the restored repository sends pages 2 and 3 only, into the same document', () async {
    final input = pages(3);
    final (flaky, snapshot) = await killWhen((s) => s.stage == JobStage.uploading && s.progress > 0, input);
    expect(flaky.count(sources), 1);
    final end = await restored(flaky, snapshot).retry(input).last;
    expect(end.stage, JobStage.done);
    expect(flaky.count('POST /documents'), 1);
    expect(flaky.count(sources), 3);
    expect(flaky.count('POST /documents/${flow.docId}/jobs'), 1);
  });

  test('killed while the server processes: the restored repository follows the same job, nothing is resent', () async {
    final input = pages(2);
    final (flaky, snapshot) = await killWhen((s) => s.stage == JobStage.processing, input);
    final jobs = flaky.count('POST /documents/${flow.docId}/jobs');
    expect(jobs, 1);
    final end = await restored(flaky, snapshot).retry(input).last;
    expect(end.stage, JobStage.done);
    expect(flaky.count('POST /documents'), 1);
    expect(flaky.count(sources), 2);
    expect(flaky.count('POST /documents/${flow.docId}/jobs'), 1);
    expect(flaky.count('POST /jobs/${flow.jobId}/retry'), 0);
  });
}
