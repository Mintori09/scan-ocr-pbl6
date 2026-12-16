// US4 / T068: the pages of one document before it is sent. Several pages, reorderable, removable; the order on
// screen is the upload order, so it becomes the page order of the exported Word/PDF.
import 'dart:convert';

import 'package:docscan/documents/document_screen.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

// 1x1 PNG
final _png = base64Decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');
PageImage page(String name) => PageImage(_png, 'image/png', name);

ButtonStyleButton button(WidgetTester tester, String label) => tester.widget<ButtonStyleButton>(
    find.ancestor(of: find.text(label), matching: find.bySubtype<ButtonStyleButton>()));

List<String> names(List<PageImage>? pages) => [for (final p in pages ?? <PageImage>[]) p.name];

void main() {
  testWidgets('lists the pages with their numbers', (tester) async {
    final pages = [page('a'), page('b'), page('c')];
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.light(),
      home: DocumentScreen(pages: pages, addPage: (_) async => null),
    ));
    expect(find.text('Trang 1'), findsOneWidget);
    expect(find.text('Trang 3'), findsOneWidget);
    expect(find.text('Tiếp tục (3 trang)'), findsOneWidget);
  });

  testWidgets('dragging a page changes the order that is returned', (tester) async {
    List<PageImage>? out;
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.light(),
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async => out = await Navigator.of(context).push<List<PageImage>>(MaterialPageRoute(
              builder: (_) => DocumentScreen(pages: [page('a'), page('b'), page('c')], addPage: (_) async => null))),
          child: const Text('open'),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.drag(find.byKey(const Key('drag-0')), const Offset(0, 220));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Tiếp tục (3 trang)'));
    await tester.pumpAndSettle();
    expect(names(out), ['b', 'c', 'a']);
  });

  testWidgets('a page can be removed and the count follows', (tester) async {
    List<PageImage>? out;
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.light(),
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async => out = await Navigator.of(context).push<List<PageImage>>(MaterialPageRoute(
              builder: (_) => DocumentScreen(pages: [page('a'), page('b')], addPage: (_) async => null))),
          child: const Text('open'),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Xóa trang 1'));
    await tester.pumpAndSettle();
    expect(find.text('Tiếp tục (1 trang)'), findsOneWidget);
    await tester.tap(find.text('Tiếp tục (1 trang)'));
    await tester.pumpAndSettle();
    expect(names(out), ['b']);
  });

  testWidgets('Add page appends what the camera or gallery returns; a cancelled capture adds nothing', (tester) async {
    List<PageImage>? out;
    final asked = <bool>[];
    var next = 0;
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.light(),
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async => out = await Navigator.of(context).push<List<PageImage>>(MaterialPageRoute(
              builder: (_) => DocumentScreen(
                  pages: [page('a')],
                  addPage: (camera) async {
                    asked.add(camera);
                    return next++ == 0 ? null : page('new$next');
                  }))),
          child: const Text('open'),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Chụp thêm'));
    await tester.pumpAndSettle();
    expect(find.text('Tiếp tục (1 trang)'), findsOneWidget);
    await tester.tap(find.text('Thêm ảnh'));
    await tester.pumpAndSettle();
    expect(asked, [true, false]);
    expect(find.text('Tiếp tục (2 trang)'), findsOneWidget);
    await tester.tap(find.text('Tiếp tục (2 trang)'));
    await tester.pumpAndSettle();
    expect(names(out), ['a', 'new2']);
  });

  testWidgets('adding is disabled at the page limit, and an empty document cannot be processed', (tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.light(),
      home: DocumentScreen(pages: [page('a'), page('b')], addPage: (_) async => page('x'), maxPages: 2),
    ));
    expect(button(tester, 'Chụp thêm').onPressed, isNull);
    expect(find.text('Tối đa 2 trang'), findsOneWidget);
    await tester.tap(find.byTooltip('Xóa trang 1'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Xóa trang 1'));
    await tester.pumpAndSettle();
    expect(find.text('Tiếp tục (0 trang)'), findsOneWidget);
    expect(button(tester, 'Tiếp tục (0 trang)').onPressed, isNull);
  });

  for (final width in [320.0, 360.0]) {
    testWidgets('fits $width dp with large font and 40 pages', (tester) async {
      tester.view.physicalSize = Size(width, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MaterialApp(
        theme: AppTheme.light(),
        home: MediaQuery(
          data: MediaQueryData(size: Size(width, 740), textScaler: TextScaler.linear(1.35)),
          child: DocumentScreen(pages: [for (var i = 0; i < 40; i++) page('p$i')], addPage: (_) async => null),
        ),
      ));
      await tester.pumpAndSettle();
      expect(find.text('Tiếp tục (40 trang)'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('a page can be taken again or have its corners changed in place', (tester) async {
    List<PageImage>? sent;
    await tester.pumpWidget(MaterialApp(
        home: Builder(
            builder: (context) => TextButton(
                onPressed: () async => sent = await Navigator.of(context).push<List<PageImage>>(MaterialPageRoute(
                    builder: (_) => DocumentScreen(
                        pages: [page('a'), page('b')],
                        addPage: (_) async => page('retaken'),
                        editPage: (old) async => page('${old.name}-edited')))),
                child: const Text('open')))));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Chụp lại trang 1'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Trang 2'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Tiếp tục (2 trang)'));
    await tester.pumpAndSettle();
    expect(names(sent), ['retaken', 'b-edited']);
  });
}
