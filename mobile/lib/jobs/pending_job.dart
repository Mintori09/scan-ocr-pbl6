// The document being processed, kept on disk so an app restart can go on where it stopped (US4, T068):
// the page photos plus the request state of JobRepository (document, uploaded pages, idempotency keys, job).
import 'dart:convert';
import 'dart:io';

import 'package:path_provider/path_provider.dart';

import 'job_repository.dart';

class PendingJob {
  PendingJob(this.pages, this.snapshot, this.title);
  final List<PageImage> pages;
  final Map<String, Object?> snapshot;
  final String title;
}

class PendingStore {
  PendingStore({Directory? root}) : _root = root;
  final Directory? _root;

  Future<Directory> _dir() async => Directory('${(_root ?? await getApplicationDocumentsDirectory()).path}/pending-job');

  /// Replaces any earlier pending document with [pages].
  Future<void> start(List<PageImage> pages, {String title = 'Bản quét'}) async {
    await clear();
    final dir = await _dir();
    await dir.create(recursive: true);
    for (var i = 0; i < pages.length; i++) {
      await File('${dir.path}/page-$i.bin').writeAsBytes(pages[i].bytes, flush: true);
    }
    await _write(dir, {
      'title': title,
      'pages': [
        for (final p in pages)
          {'name': p.name, 'mime': p.mime, 'corners': p.corners, 'outline': p.outline, 'rotation': p.rotation},
      ],
      'snapshot': <String, Object?>{},
    });
  }

  // Checkpoints arrive without being awaited: write them one at a time, and a failed write (disk full) only loses
  // the ability to resume, never the processing itself.
  Future<void> _queue = Future.value();
  Future<void> update(Map<String, Object?> snapshot) =>
      _queue = _queue.then((_) => _update(snapshot)).catchError((Object _) {});

  Future<void> _update(Map<String, Object?> snapshot) async {
    final dir = await _dir();
    final file = File('${dir.path}/state.json');
    if (!await file.exists()) return;
    final state = jsonDecode(await file.readAsString()) as Map<String, dynamic>;
    await _write(dir, {...state, 'snapshot': snapshot});
  }

  // Write then rename, so a kill mid-write leaves the previous state readable.
  Future<void> _write(Directory dir, Map<String, Object?> state) async {
    final tmp = File('${dir.path}/state.json.tmp');
    await tmp.writeAsString(jsonEncode(state), flush: true);
    await tmp.rename('${dir.path}/state.json');
  }

  /// The pending document, or null when there is none; an unreadable one is removed.
  Future<PendingJob?> load() async {
    final dir = await _dir();
    final file = File('${dir.path}/state.json');
    if (!await file.exists()) return null;
    try {
      final state = jsonDecode(await file.readAsString()) as Map<String, dynamic>;
      final specs = state['pages'] as List;
      final pages = <PageImage>[];
      for (var i = 0; i < specs.length; i++) {
        final s = specs[i] as Map<String, dynamic>;
        pages.add(PageImage(
          await File('${dir.path}/page-$i.bin').readAsBytes(),
          s['mime'] as String,
          s['name'] as String,
          corners: (s['corners'] as List?)
              ?.map((p) => [for (final v in p as List) (v as num).toDouble()])
              .toList(),
          outline: (s['outline'] as List?)
              ?.map((edge) => [
                    for (final p in edge as List) [for (final v in p as List) (v as num).toDouble()],
                  ])
              .toList(),
          rotation: s['rotation'] as int? ?? 0,
        ));
      }
      if (pages.isEmpty) throw const FormatException('no pages');
      return PendingJob(pages, Map<String, Object?>.from(state['snapshot'] as Map), state['title'] as String? ?? 'Bản quét');
    } on Object {
      await clear();
      return null;
    }
  }

  Future<void> clear() async {
    final dir = await _dir();
    if (await dir.exists()) await dir.delete(recursive: true);
  }
}
