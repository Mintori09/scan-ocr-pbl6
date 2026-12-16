// The "Đoạn văn" tab joins the lines Word joins and keeps the breaks of a code block.
import 'dart:io';

import 'package:docscan/api/client.dart';
import 'package:docscan/jobs/job_repository.dart';
import 'package:docscan/jobs/recognized_details_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

RecognizedLine line(String id, String text, [String? paragraph, bool keep = false]) => RecognizedLine.fromJson({
      'line_id': id, 'page_index': 0, 'text': text, if (paragraph != null) 'paragraph': paragraph,
      if (keep) 'keep_line': true,
    });

void main() {
  testWidgets('lines of one paragraph are joined, copied as paragraphs', (tester) async {
    String? copied;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: ListView(children: [
      RecognizedDetailsView(
          pages: [PageImage(File('test/fixtures/crop/page_dark_desk.png').readAsBytesSync(), 'image/png', 'p.png')],
          lines: [
            line('t', 'TIÊU ĐỀ', 'e1'),
            line('a', 'Nguyên lý không', 'e2'), line('b', 'phải là giá trị.', 'e2'),
            line('c', 'if x:', 'e3', true), line('d', '  return', 'e3', true),
            line('old', 'Máy chủ cũ'),
          ]),
    ]))));
    await tester.tap(find.text('Đoạn văn'));
    await tester.pumpAndSettle();
    expect(find.text('Nguyên lý không phải là giá trị.'), findsOneWidget);
    expect(find.text('if x:\n  return'), findsOneWidget);
    expect(find.text('Máy chủ cũ'), findsOneWidget);
    await tester.tap(find.text('Sao chép'));
    await tester.pumpAndSettle();
    expect(copied, 'TIÊU ĐỀ\n\nNguyên lý không phải là giá trị.\n\nif x:\n  return\n\nMáy chủ cũ');
  });
}
