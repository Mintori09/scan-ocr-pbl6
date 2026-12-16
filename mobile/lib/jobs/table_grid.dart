// APP-TABLE-01: one table drawn with the Word file's column proportions and merged cells. Flutter's Table has no
// row/column spans, so cells are measured and placed by hand; wide tables scroll sideways.
import 'dart:math';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../theme/app_theme.dart';

class TableGrid extends StatelessWidget {
  const TableGrid({super.key, required this.table, this.selectedLineId, required this.onTap});

  final TableBlock table;
  final String? selectedLineId;
  final ValueChanged<TableCellBlock> onTap;

  static const _pad = EdgeInsets.symmetric(horizontal: 4, vertical: 6);
  static const _minRow = 40.0;

  @override
  Widget build(BuildContext context) {
    final scaler = MediaQuery.textScalerOf(context);
    final base = DefaultTextStyle.of(context).style.copyWith(fontSize: 14, height: 1.3);
    final bold = base.copyWith(fontWeight: FontWeight.w700);
    // Word pt -> logical px, so that a column holds about as many letters here as in the Word file.
    final scale = scaler.scale(14) / table.fontPt;
    TextPainter laid(String text, TextStyle style, [double maxWidth = double.infinity]) => TextPainter(
          text: TextSpan(text: text, style: style),
          textDirection: Directionality.of(context),
          textScaler: scaler,
        )..layout(maxWidth: maxWidth);
    // As in Word, a column is never narrower than its longest word (the app font is wider than Word's).
    final widths = [for (final width in table.colWidths) width * scale];
    for (final c in table.cells.where((c) => c.colspan == 1)) {
      for (final word in c.text.split(' ')) {
        final painter = laid(word, c.header ? bold : base);
        // at most ~8 letters wide, so that a URL or a misread cannot starve the screen
        widths[c.col] = max(widths[c.col], min(painter.width, scaler.scale(14) * 8) + _pad.horizontal + 2);
        painter.dispose();
      }
    }
    final x = [0.0];
    for (final width in widths) {
      x.add(x.last + width);
    }
    double width(TableCellBlock c) => x[c.col + c.colspan] - x[c.col];
    double needed(TableCellBlock c) {
      final painter = laid(c.text, c.header ? bold : base, max(1, width(c) - _pad.horizontal - 1));
      final height = painter.height + _pad.vertical + 1;
      painter.dispose();
      return height;
    }

    final heights = List<double>.filled(table.rows, _minRow);
    for (final c in table.cells.where((c) => c.rowspan == 1)) {
      heights[c.row] = max(heights[c.row], needed(c));
    }
    for (final c in table.cells.where((c) => c.rowspan > 1)) {
      final have = heights.sublist(c.row, c.row + c.rowspan).fold(0.0, (a, b) => a + b);
      heights[c.row + c.rowspan - 1] += max(0, needed(c) - have);
    }
    final y = [0.0];
    for (final height in heights) {
      y.add(y.last + height);
    }

    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: SizedBox(
        width: x.last + 1,
        height: y.last + 1,
        child: Stack(
          children: [
            for (final c in table.cells)
              Positioned(
                left: x[c.col],
                top: y[c.row],
                width: width(c),
                height: y[c.row + c.rowspan] - y[c.row],
                child: Material(
                  color: c.lineIds.contains(selectedLineId) ? AppTheme.primarySoft : Colors.transparent,
                  shape: const Border.fromBorderSide(BorderSide(color: AppTheme.border)),
                  child: InkWell(
                    onTap: c.lineIds.isEmpty ? null : () => onTap(c),
                    child: Padding(padding: _pad, child: Text(c.text, style: c.header ? bold : base)),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
