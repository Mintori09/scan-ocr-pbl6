// US4 / T069 (quickstart V10): the network drops while a document is being sent. The pages already uploaded stay
// uploaded, the interrupted request is resent with the SAME Idempotency-Key, and no document, page or job is created twice.
import 'package:docscan/jobs/job_repository.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:flutter_test/flutter_test.dart';

import 'job_screen_test.dart' as flow;

/// Wraps the fake server and records every request. The Nth request matching [dropWhen] fails like a dead network:
/// before the server sees it ([lostResponse] false) or after it processed it but before the answer came back.
class Flaky {
  Flaky(this.dropWhen, {this.dropNth = 1, this.lostResponse = false}) {
    final inner = flow.fakeServer(processStates: flow.doneStates, seen: seen);
    client = MockClient((request) async {
      final label = '${request.method} ${request.url.path.replaceFirst('/api/v1', '')}';
      final key = request.headers['Idempotency-Key'];
      sent.add((label, key));
      var drop = false;
      if (dropWhen(label) && ++matching == dropNth) drop = true;
      if (drop && !lostResponse) throw http.ClientException('network down');
      final copy = http.Request(request.method, request.url)
        ..headers.addAll(request.headers)
        ..bodyBytes = request.bodyBytes;
      final response = await http.Response.fromStream(await inner.send(copy));
      if (drop) throw http.ClientException('response lost');
      return response;
    });
  }
  final bool Function(String label) dropWhen;
  final int dropNth;
  final bool lostResponse;
  final seen = <String>[];
  final sent = <(String, String?)>[];
  var matching = 0;
  late final MockClient client;

  List<String?> keysOf(String label) => [for (final s in sent) if (s.$1 == label) s.$2];
  int count(String label) => sent.where((s) => s.$1 == label).length;
}

JobRepository repoOver(Flaky flaky) => JobRepository(
    api: flow.repo(flaky.client).api, pollInterval: Duration.zero, save: (name, _) async => '/docs/$name');

List<PageImage> pages(int n) => [for (var i = 0; i < n; i++) PageImage(flow.pageBytes, 'image/png', 'p$i.png')];

void main() {
  const sources = 'POST /documents/${flow.docId}/sources';

  test('network lost while uploading page 2: retry sends only page 2, with the same key, into the same document', () async {
    final flaky = Flaky((l) => l == sources, dropNth: 2);
    final repository = repoOver(flaky);
    final input = pages(3);
    final first = await repository.run(input).last;
    expect(first.stage, JobStage.failed);
    expect(first.message, contains('Mất kết nối'));
    expect(flaky.count(sources), 2);                       // page 1 went through, page 2 hit the dead network
    final second = await repository.retry(input).last;
    expect(second.stage, JobStage.done);
    expect(flaky.count('POST /documents'), 1);             // one document, never a second
    expect(flaky.count(sources), 4);                       // page 1 once + page 2 twice + page 3 once
    final keys = flaky.keysOf(sources);
    expect(keys[1], keys[2]);                              // the resent page 2 carries the key of the dropped try
    expect(keys.toSet(), hasLength(3));                    // three pages, three distinct keys
    expect(flaky.count('POST /documents/${flow.docId}/jobs'), 1);
  });

  test('response lost after the server stored page 1: the resend reuses the key so the server can deduplicate', () async {
    final flaky = Flaky((l) => l == sources, lostResponse: true);
    final repository = repoOver(flaky);
    final input = pages(2);
    expect((await repository.run(input).last).stage, JobStage.failed);
    expect((await repository.retry(input).last).stage, JobStage.done);
    final keys = flaky.keysOf(sources);
    expect(keys.length, 3);                                // page 1 twice (same key), page 2 once
    expect(keys[0], keys[1]);
    expect(keys[2], isNot(keys[0]));
  });

  test('network lost when starting processing: the retry starts the job with the same key, once', () async {
    final jobs = 'POST /documents/${flow.docId}/jobs';
    final flaky = Flaky((l) => l == jobs, lostResponse: true);
    final repository = repoOver(flaky);
    final input = pages(1);
    expect((await repository.run(input).last).stage, JobStage.failed);
    final uploadsBefore = flaky.count(sources);
    expect((await repository.retry(input).last).stage, JobStage.done);
    expect(flaky.count(sources), uploadsBefore);           // nothing re-uploaded
    final keys = flaky.keysOf(jobs);
    expect(keys.length, 2);
    expect(keys[0], keys[1]);
  });
}
