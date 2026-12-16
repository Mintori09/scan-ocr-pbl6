import 'dart:convert';
import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channel = MethodChannel('vn.pbl6.docscan/export');
  const document = '11111111-2222-4000-8000-333333333333';
  const revision = '44444444-2222-4000-8000-333333333333';
  late Directory root;
  late ScanStore store;
  late File word;
  late PageImage page;
  final rejected = throwsA(isA<ScanStoreException>());
  final line = {
    'line_id': 'l1',
    'page_index': 0,
    'text': 'Đà Nẵng',
    'confidence': 0.42,
    'bbox': [0, 0, 9, 9],
    'page_width': 10,
    'page_height': 10,
    'source_width': 960,
    'source_height': 1280,
    'source_polygon': [
      [10, 20],
      [50, 20],
      [50, 30],
      [10, 30],
    ],
  };

  const table = {
    'page_index': 0, 'rows': 1, 'cols': 1, 'font_pt': 12, 'col_widths': [451.3],
    'cells': [{'row': 0, 'col': 0, 'rowspan': 1, 'colspan': 1, 'header': false, 'text': 'Đà Nẵng', 'line_ids': ['l1']}],
  };

  Future<SavedScan> save({String title = 'Đề cương', DateTime? createdAt, String? path}) => store.save(
    title: title,
    pages: [page],
    state: JobViewState(
      JobStage.done,
      progress: 100,
      elapsedSeconds: 12.3,
      lowConfidence: [LowConfidenceLine.fromJson(line)],
      recognizedLines: [
        RecognizedLine.fromJson(line),
        RecognizedLine.fromJson({...line, 'line_id': 'l2', 'text': 'Huế'}),
      ],
      warnings: const ['Kiểm tra lại dòng 1'],
      tables: TableBlock.listFrom([table]),
    ),
    files: {'docx': path ?? word.path},
    documentId: document,
    revisionId: revision,
    createdAt: createdAt,
    isPartial: true,
  );

  setUp(() async {
    root = await Directory.systemTemp.createTemp('docscan-test-');
    store = ScanStore(root: root);
    word = await File('${root.path}/test.docx').writeAsBytes([80, 75, 3, 4]);
    page = PageImage(
      await File('test/fixtures/crop/page_dark_desk.png').readAsBytes(),
      'image/png',
      'trang.png',
      rotation: 90,
      corners: [
        [0, 0],
        [30, 0],
        [30, 30],
        [0, 30],
      ],
      outline: [
        [
          [0, 0],
          [30, 0],
        ],
        [
          [30, 0],
          [30, 30],
        ],
        [
          [30, 30],
          [0, 30],
        ],
        [
          [0, 30],
          [0, 0],
        ],
      ],
    );
  });

  tearDown(() async {
    messenger.setMockMethodCallHandler(channel, null);
    await root.delete(recursive: true);
  });

  test('restart offline preserves source pixels, upload metadata and OCR order', () async {
    final scan = await save();
    await word.delete();
    final restarted = ScanStore(root: root);
    final summary = (await restarted.list()).single;
    expect(summary.id, scan.id);
    expect(summary.title, 'Đề cương');
    expect(summary.formats, ['docx']);
    expect(summary.expired, isFalse);
    final copy = await restarted.open(summary.id);
    expect(copy.isPartial, isTrue);
    expect([copy.documentId, copy.revisionId], [document, revision]);
    expect(copy.pages.single.bytes, page.bytes);
    expect(copy.pages.single.corners, page.corners);
    expect(copy.pages.single.outline, page.outline);
    expect(copy.pages.single.rotation, 90);
    expect(copy.state.stage, JobStage.done);
    expect(copy.state.progress, 100);
    expect(copy.state.warnings.single, 'Kiểm tra lại dòng 1');
    expect(copy.state.elapsedSeconds, 12.3);
    expect(copy.state.lowConfidence.single.text, 'Đà Nẵng');
    expect([for (final t in copy.state.tables) t.toJson()], [table]);
    expect(copy.state.recognizedLines.map((l) => l.text), ['Đà Nẵng', 'Huế']);
    for (final entry in line.entries) {
      expect(copy.state.recognizedLines.first.toJson()[entry.key], entry.value);
    }
    expect(await File(copy.state.filePath!).readAsBytes(), [80, 75, 3, 4]);
  });

  test('same title does not overwrite; deleting local copy leaves exports intact', () async {
    final old = await save(createdAt: DateTime.now().subtract(const Duration(hours: 25)));
    final recent = await save();
    expect((await store.list()).map((s) => s.id), [recent.id, old.id]);
    expect((await store.open(old.id)).expired, isTrue);
    await store.rename(recent.id, '  Báo cáo  ');
    expect((await store.open(recent.id)).title, 'Báo cáo');
    await store.delete(recent.id);
    expect((await store.list()).single.id, old.id);
    expect(await word.exists(), isTrue);
    expect(await File(recent.files['docx']!).exists(), isFalse);
    await expectLater(store.open(recent.id), rejected);
  });

  test('additional exports survive restart, and never replace original bytes', () async {
    final scan = await save();
    for (final format in ['pdf', 'png', 'jpg', 'md']) {
      final file = await File('${root.path}/test.$format').writeAsString('fixture $format');
      await store.addFile(scan.id, format, file.path);
      await file.delete();
    }
    final copy = await ScanStore(root: root).open(scan.id);
    expect(copy.files.keys, unorderedEquals(['docx', 'pdf', 'png', 'jpg', 'md']));
    await word.writeAsString('unexpected replacement');
    await store.addFile(scan.id, 'docx', word.path);
    expect(await File(copy.files['docx']!).readAsBytes(), [80, 75, 3, 4]);
    expect(await File(copy.files['md']!).readAsString(), 'fixture md');
  });

  test('reject unsafe names and IDs before any copy or deletion', () async {
    for (final name in ['', '  ', '..', '../unsafe', 'a:b', 'a' * 65]) {
      await expectLater(save(title: name), rejected);
    }
    for (final id in ['..', '../', 'a/b', '.', '']) {
      await expectLater(store.delete(id), rejected);
      await expectLater(store.open(id), rejected);
    }
    expect(await word.exists(), isTrue);
    expect(await store.list(), isEmpty);
  });

  test('failed save cannot publish an incomplete document or import external files', () async {
    await expectLater(save(path: '${root.path}/missing.docx'), rejected);
    await expectLater(save(path: File('pubspec.yaml').absolute.path), rejected);
    expect(await store.list(), isEmpty);
    final scan = await save();
    await expectLater(store.addFile(scan.id, '../image', word.path), rejected);
    await expectLater(store.rename(scan.id, ' '), rejected);
    await expectLater(store.addFile(scan.id, 'pdf', '${root.path}/missing.pdf'), rejected);
    expect((await store.open(scan.id)).formats, ['docx']);
  });

  test('missing local export does not prevent reading image or OCR', () async {
    final scan = await save();
    await File(scan.files['docx']!).delete();
    final reopened = await store.open(scan.id);
    expect(reopened.files, isEmpty);
    expect(reopened.state.filePath, isNull);
    expect(reopened.state.recognizedLines, hasLength(2));
  });

  test('a corrupt manifest cannot hide other entries or expose arbitrary files', () async {
    final first = await save();
    final second = await save();
    final folder = File(first.files['docx']!).parent;
    final manifest = File('${folder.path}/manifest.json');
    final data = jsonDecode(await manifest.readAsString()) as Map<String, dynamic>;
    await manifest.writeAsString(
      jsonEncode({
        ...data,
        'formats': ['../test'],
      }),
    );
    await expectLater(store.open(first.id), rejected);
    expect((await store.list()).map((s) => s.id), contains(second.id));
    await store.delete(first.id);
    expect(await word.exists(), isTrue);
  });

  test('Android chooser passes local path, reports cancel and translates write errors', () async {
    final scan = await save();
    final path = scan.files['docx']!;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (calls.length == 3) throw PlatformException(code: 'WRITE_FAILED', message: 'private path');
      return calls.length == 1;
    });
    await expectLater(store.exportCopy(path, '../test.docx'), rejected);
    await expectLater(store.exportCopy(path, 'test.pdf'), rejected);
    expect(await store.exportCopy(path, 'Bản sao.docx'), isTrue);
    expect(await store.exportCopy(path, 'Bản sao.docx'), isFalse);
    await expectLater(
      store.exportCopy(path, 'Bản sao.docx'),
      throwsA(isA<ScanStoreException>().having((e) => e.message, 'message', isNot(contains('private path')))),
    );
    expect(calls, hasLength(3));
    for (final call in calls) {
      expect(call.method, 'saveCopy');
      expect(call.arguments['path'], await File(path).resolveSymbolicLinks());
      expect(call.arguments['name'], 'Bản sao.docx');
    }
  });

  test('corrupt crop and page references cannot reach the re-upload flow', () async {
    final scan = await save();
    final folder = File(scan.files['docx']!).parent;
    final manifest = File('${folder.path}/manifest.json');
    final data = jsonDecode(await manifest.readAsString()) as Map<String, dynamic>;
    final first = Map<String, dynamic>.from(data['pages'][0]);
    for (final invalid in [
      {
        'pages': [
          {
            ...first,
            'corners': [
              [1, 2],
            ],
          },
        ],
      },
      {
        'pages': [
          {...first, 'outline': true},
        ],
      },
      {
        'pages': [
          {
            ...first,
            'outline': [
              [1, 2],
              [3, 4],
              [5, 6],
              [7, 8],
            ],
          },
        ],
      },
      {'elapsedSeconds': -1},
      {
        'lines': [
          {...line, 'page_index': 2},
        ],
      },
      {
        'lowConfidence': [
          {...line, 'confidence': 1.1},
        ],
      },
    ]) {
      await manifest.writeAsString(jsonEncode({...data, ...invalid}));
      await expectLater(store.open(scan.id), rejected);
    }
  });

  test('rename and export both persist when requested at the same time', () async {
    final scan = await save();
    final saved = await File('${root.path}/a.md').writeAsString('# Title');
    await Future.wait([store.rename(scan.id, 'Học kỳ 1'), store.addFile(scan.id, 'md', saved.path)]);
    final copy = await store.open(scan.id);
    expect(copy.title, 'Học kỳ 1');
    expect(copy.formats, contains('md'));
  });
}
