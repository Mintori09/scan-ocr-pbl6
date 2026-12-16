// Screenshots of the real MVP screens for review: flutter test --update-goldens test/screenshots
// The fake server is test-only; fonts come from the Flutter SDK cache so Vietnamese text renders.
import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/capture/capture_screen.dart';
import 'package:docscan/crop/crop_editor_screen.dart';
import 'package:docscan/crop/crop_pipeline.dart';
import 'package:docscan/crop/quad.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/job_screen.dart';
import 'package:docscan/jobs/processed_view.dart';
import 'package:docscan/library/scan_store.dart';
import 'package:docscan/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../jobs/job_screen_test.dart' as flow;

final fontDir = '${Platform.environment['FLUTTER_ROOT'] ?? 'C:/flutter'}/bin/cache/artifacts/material_fonts';

Future<void> loadFonts() async {
  final roboto = FontLoader('Roboto');
  for (final f in ['roboto-regular.ttf', 'roboto-medium.ttf', 'roboto-bold.ttf']) {
    final file = File('$fontDir/$f');
    if (file.existsSync()) roboto.addFont(Future.value(ByteData.sublistView(file.readAsBytesSync())));
  }
  await roboto.load();
  final icons = FontLoader('MaterialIcons')
    ..addFont(Future.value(ByteData.sublistView(File('$fontDir/materialicons-regular.otf').readAsBytesSync())));
  await icons.load();
}

// The test engine uses square glyphs for custom styles without a font family.
ThemeData phoneTheme() {
  final theme = AppTheme.light();
  ButtonStyle roboto(ButtonStyle style) => style.copyWith(
    textStyle: WidgetStateProperty.resolveWith(
      (states) => style.textStyle?.resolve(states)?.copyWith(fontFamily: 'Roboto'),
    ),
  );
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle!.copyWith(fontFamily: 'Roboto'),
    ),
    chipTheme: theme.chipTheme.copyWith(labelStyle: theme.chipTheme.labelStyle!.copyWith(fontFamily: 'Roboto')),
    filledButtonTheme: FilledButtonThemeData(style: roboto(theme.filledButtonTheme.style!)),
    outlinedButtonTheme: OutlinedButtonThemeData(style: roboto(theme.outlinedButtonTheme.style!)),
  );
}

Widget frame(Widget home) => MaterialApp(
    debugShowCheckedModeBanner: false,
    theme: phoneTheme(),
    home: home);

JobRepository repo(List<Map<String, dynamic>> states, Duration poll, {List<String> qualityFlags = const []}) =>
    JobRepository(
    api: ScanApi(baseUrl: Uri.parse('https://scan.test/api/v1'),
        client: flow.fakeServer(processStates: states, seen: <String>[], qualityFlags: qualityFlags),
        tokens: flow.MemoryTokens()),
    pollInterval: poll,
    save: (name, bytes) async => '/storage/emulated/0/Documents/$name');

final pages = [PageImage(flow.pageBytes, 'image/png', 'page.png')];

void phone(WidgetTester tester) {
  tester.view.physicalSize = const Size(1080, 1920);
  tester.view.devicePixelRatio = 2.75;
  addTearDown(tester.view.reset);
}

void main() {
  setUpAll(loadFonts);

  testWidgets('01 capture', (tester) async {
    phone(tester);
    await tester.pumpWidget(frame(CaptureScreen(onSubmit: (_, __) {})));
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/01_capture.png'));
  });

  testWidgets('02 processing', (tester) async {
    phone(tester);
    await tester.pumpWidget(frame(JobScreen(
        repository: repo([flow.job(flow.jobId, 'RUNNING', progress: 40)], const Duration(milliseconds: 1)),
        pages: pages)));
    for (var i = 0; i < 30; i++) {
      await tester.pump(const Duration(milliseconds: 1));
    }
    await tester.runAsync(() => precacheImage(MemoryImage(flow.pageBytes), tester.element(find.byType(JobScreen))));
    await tester.pump();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/02_processing.png'));
    await tester.pumpWidget(const SizedBox());          // stop polling before the test ends
    await tester.pump(const Duration(seconds: 1));
  });

  testWidgets('03 done', (tester) async {
    phone(tester);
    await tester.pumpWidget(frame(JobScreen(
        repository: repo([flow.job(flow.jobId, 'SUCCEEDED', progress: 100, revision: flow.revId)], Duration.zero),
        pages: pages)));
    await tester.pumpAndSettle();
    expect(find.text('Hoàn tất xử lý'), findsOneWidget);
    await tester.runAsync(() => precacheImage(MemoryImage(flow.pageBytes), tester.element(find.byType(JobScreen))));
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/03_done.png'));
  });

  testWidgets('04 failed', (tester) async {
    phone(tester);
    await tester.pumpWidget(frame(JobScreen(
        repository: repo([
          flow.job(flow.jobId, 'FAILED',
              warnings: ['Không đọc được ảnh trang 1: tệp hỏng hoặc không phải JPEG/PNG. Hãy chụp lại rồi thử lại.'],
              error: 'ALL_PAGES_FAILED')
        ], Duration.zero),
        pages: pages)));
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/04_failed.png'));
  });

  testWidgets('05 quality warning', (tester) async {
    phone(tester);
    await tester.pumpWidget(frame(JobScreen(
        repository: repo([flow.job(flow.jobId, 'SUCCEEDED', progress: 100, revision: flow.revId)], Duration.zero,
            qualityFlags: ['blur', 'glare']),
        pages: pages)));
    await tester.pumpAndSettle();
    await tester.runAsync(() => precacheImage(MemoryImage(flow.pageBytes), tester.element(find.byType(JobScreen))));
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/05_quality_warning.png'));
  });

  testWidgets('06 corner editor', (tester) async {
    phone(tester);
    final bytes = File('test/fixtures/crop/page_dark_desk.png').readAsBytesSync();
    // corners as src/dewarp.py found them on this fixture (test/fixtures/crop/fixtures.json)
    final quad = Quad(const [Pt(126.4, 166.4), Pt(822.4, 116.8), Pt(883.2, 1132.8), Pt(86.4, 1182.4)]);
    final draft = CaptureDraft(upload: bytes, mime: 'image/png', width: 960, height: 1280, detected: quad,
        preview: bytes, elapsedMs: 0);
    await tester.pumpWidget(frame(CropEditorScreen(draft: draft, name: 'p.png')));
    await tester.tap(find.text('Chỉnh góc'));
    await tester.runAsync(() async {
      for (final element in find.byType(Image).evaluate()) {
        await precacheImage((element.widget as Image).image, element);
      }
    });
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/06_corner_editor.png'));
  });
  testWidgets('07 processing steps', (tester) async {
    phone(tester);
    final api = flow.repo(flow.fakeServer(processStates: flow.doneStates, seen: <String>[])).api;
    await tester.pumpWidget(frame(ProcessedScreen(
        api: api, documentId: flow.docId, originals: pages, store: ScanStore(), stage: (name, bytes) async => name)));
    await tester.tap(find.text('Cắt và làm phẳng'));
    await tester.pumpAndSettle();
    await tester.runAsync(() => precacheImage(tester.widget<Image>(find.byType(Image)).image, tester.element(find.byType(ProcessedScreen))));
    await tester.pumpAndSettle();
    await expectLater(find.byType(MaterialApp), matchesGoldenFile('goldens/07_processed.png'));
  });
}
