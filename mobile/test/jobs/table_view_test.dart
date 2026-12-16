// APP-TABLE-01: the "Văn bản" tab draws tables as the Word file lays them out.
import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/recognized_details_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

RecognizedLine line(String id, String text) => RecognizedLine.fromJson({'line_id': id, 'page_index': 0, 'text': text});

Map<String, dynamic> cell(int row, int col, String text, List<String> ids, {int colspan = 1, bool header = false}) =>
    {'row': row, 'col': col, 'rowspan': 1, 'colspan': colspan, 'header': header, 'text': text, 'line_ids': ids};

final tableJson = {
  'page_index': 0, 'rows': 3, 'cols': 2, 'font_pt': 12, 'col_widths': [100, 350],
  'cells': [
    cell(0, 0, 'TT', ['h1'], header: true),
    cell(0, 1, 'Họ và tên', ['h2'], header: true),
    cell(1, 0, '1', ['c1']),
    cell(1, 1, 'Nguyễn Thái', ['c2', 'c3']),
    cell(2, 0, 'Tổng cộng', ['c4'], colspan: 2),
  ],
};

final lines = [
  line('t', 'BẢNG PHÂN CÔNG'), line('h1', 'TT'), line('h2', 'Họ và tên'), line('c1', '1'), line('c2', 'Nguyễn'),
  line('c3', 'Thái'), line('c4', 'Tổng cộng'), line('after', 'Hết'),
];

Future<void> open(WidgetTester tester, List<TableBlock> tables) async {
  await tester.pumpWidget(MaterialApp(
      home: Scaffold(
          body: ListView(children: [
    RecognizedDetailsView(
        pages: [PageImage(File('test/fixtures/crop/page_dark_desk.png').readAsBytesSync(), 'image/png', 'p.png')],
        lines: lines,
        tables: tables),
  ]))));
  await tester.tap(find.text('Văn bản'));
  await tester.pumpAndSettle();
}

Size box(WidgetTester tester, String text) =>
    tester.getSize(find.ancestor(of: find.text(text), matching: find.byType(InkWell)).first);

void main() {
  testWidgets('cells sit in a grid with Word column proportions, merges and reading order', (tester) async {
    await open(tester, [TableBlock.fromJson(tableJson)]);
    expect(find.text('Nguyễn Thái'), findsOneWidget);
    expect(find.text('Nguyễn'), findsNothing, reason: 'the cell text replaces its lines');
    expect(box(tester, 'Nguyễn Thái').width, closeTo(box(tester, '1').width * 3.5, .5));
    expect(box(tester, 'Tổng cộng').width, closeTo(box(tester, '1').width * 4.5, .5));
    expect(tester.getTopLeft(find.text('1')).dy, tester.getTopLeft(find.text('Nguyễn Thái')).dy);
    expect(tester.getTopLeft(find.text('1')).dx, lessThan(tester.getTopLeft(find.text('Nguyễn Thái')).dx));
    expect(tester.getTopLeft(find.text('BẢNG PHÂN CÔNG')).dy, lessThan(tester.getTopLeft(find.text('TT')).dy));
    expect(tester.getTopLeft(find.text('Tổng cộng')).dy, lessThan(tester.getTopLeft(find.text('Hết')).dy));
    expect(tester.takeException(), isNull);
  });

  testWidgets('a course code stays on one line in a column sized for the Word font', (tester) async {
    await open(tester, [TableBlock.fromJson({...tableJson, 'font_pt': 9, 'col_widths': [35.5, 415.8], 'cells': [
      cell(0, 0, '1022970', ['c1']),
      cell(1, 0, '1', ['c2']),
    ]})]);
    expect(tester.getSize(find.text('1022970')).height, tester.getSize(find.text('1')).height);
  });

  testWidgets('copy keeps table columns with tabs', (tester) async {
    String? copied;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
    await open(tester, [TableBlock.fromJson(tableJson)]);
    await tester.tap(find.text('Sao chép'));
    await tester.pumpAndSettle();
    expect(copied, 'BẢNG PHÂN CÔNG\nTT\tHọ và tên\n1\tNguyễn Thái\nTổng cộng\nHết');
  });

  testWidgets('a cell outside the grid drops the table and keeps the lines', (tester) async {
    final bad = {...tableJson, 'cells': [cell(5, 0, 'x', ['c1'])]};
    await open(tester, [for (final t in [TableBlock.tryParse(bad)]) if (t != null) t]);
    expect(find.text('Nguyễn'), findsOneWidget);
    expect(TableBlock.tryParse(tableJson)!.toJson(), tableJson);
  });
}
