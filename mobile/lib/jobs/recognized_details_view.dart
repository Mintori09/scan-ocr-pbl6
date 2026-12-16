import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api/client.dart';
import '../theme/app_theme.dart';
import 'bbox_overlay_view.dart';
import 'job_repository.dart';
import 'table_grid.dart';

/// The same line object links the source polygon, reading-order text and canonical bbox.
class RecognizedDetailsView extends StatefulWidget {
  const RecognizedDetailsView({super.key, required this.pages, required this.lines, this.tables = const []});

  final List<PageImage> pages;
  final List<RecognizedLine> lines;
  final List<TableBlock> tables;

  @override
  State<RecognizedDetailsView> createState() => _RecognizedDetailsViewState();
}

class _RecognizedDetailsViewState extends State<RecognizedDetailsView> {
  static const _tabs = ['Ảnh gốc', 'Văn bản', 'Đoạn văn', 'Chi tiết'];
  final _anchor = GlobalKey();
  int _tab = 0;
  int _page = 0;
  RecognizedLine? _selected;

  void _open(int tab, [RecognizedLine? line]) {
    setState(() {
      _tab = tab;
      if (line != null) {
        _selected = line;
        if (line.pageIndex >= 0 && line.pageIndex < widget.pages.length) {
          _page = line.pageIndex;
        }
      }
    });
    if (_selected != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final anchor = _anchor.currentContext;
        if (anchor != null) Scrollable.ensureVisible(anchor, alignment: .4);
      });
    }
  }

  @override
  void didUpdateWidget(RecognizedDetailsView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_page >= widget.pages.length) _page = 0;
    if (_selected != null && !widget.lines.contains(_selected)) {
      _selected = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _tabStrip(),
        const SizedBox(height: 12),
        if (_tab == 0) ..._imageTab(),
        if (_tab == 1) ..._textTab(),
        if (_tab == 2) ..._paragraphTab(),
        if (_tab == 3) ..._tableTab(),
        if (widget.lines.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: Text('Chưa trích xuất được văn bản.', style: TextStyle(color: AppTheme.muted)),
          ),
      ],
    );
  }

  Widget _tabStrip() => IntrinsicHeight(
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < _tabs.length; i++)
          Expanded(
            child: Semantics(
              selected: _tab == i,
              button: true,
              child: InkWell(
                onTap: () => _open(i),
                child: Container(
                  constraints: const BoxConstraints(minHeight: 48),
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    border: Border(
                      bottom: BorderSide(
                        width: _tab == i ? 2 : 1,
                        color: _tab == i ? AppTheme.primary : AppTheme.border,
                      ),
                    ),
                  ),
                  child: Text(
                    _tabs[i],
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                      color: _tab == i ? AppTheme.primary : AppTheme.muted,
                    ),
                  ),
                ),
              ),
            ),
          ),
      ],
    ),
  );

  List<Widget> _imageTab() {
    if (widget.pages.isEmpty) return const [Text('Không có ảnh trang.')];
    final selected = _selected;
    return [
      if (widget.pages.length > 1)
        DropdownButton<int>(
          value: _page,
          items: [
            for (var i = 0; i < widget.pages.length; i++)
              DropdownMenuItem(value: i, child: Text('Trang ${i + 1}')),
          ],
          onChanged: (value) {
            if (value == null) return;
            setState(() {
              _page = value;
              _selected = null;
            });
          },
        ),
      BboxOverlayView(
        key: _anchor,
        imageBytes: widget.pages[_page].bytes,
        lines: widget.lines,
        pageIndex: _page,
        selected: selected,
        onSelect: (line) => setState(() => _selected = line),
        onDetails: (line) => _open(3, line),
      ),
    ];
  }

  List<Widget> _textTab() => [
    if (widget.lines.isNotEmpty)
      Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text('Thứ tự đọc (${widget.lines.length} dòng)', style: const TextStyle(color: AppTheme.muted)),
          TextButton.icon(
            onPressed: () => _copy(_blocks().map((b) => b.$2 == null ? b.$1.text : _tableText(b.$2!)), '\n'),
            icon: const Icon(Icons.copy, size: 18),
            label: const Text('Sao chép'),
          ),
        ],
      ),
    for (final (line, table) in _blocks())
      if (table == null)
        _selectable(line, Text(line.text, style: const TextStyle(fontSize: 16, height: 1.5)))
      else
        TableGrid(
          table: table,
          selectedLineId: _selected?.pageIndex == table.pageIndex ? _selected?.lineId : null,
          onTap: (cell) => _open(
              0, widget.lines.firstWhere((l) => l.pageIndex == table.pageIndex && l.lineId == cell.lineIds.first)),
        ),
  ];

  /// Reading order with each table once, where its first line was (its other lines are inside it).
  Iterable<(RecognizedLine, TableBlock?)> _blocks() sync* {
    final owner = {
      for (final table in widget.tables)
        for (final cell in table.cells)
          for (final id in cell.lineIds) '${table.pageIndex}/$id': table,
    };
    final drawn = <TableBlock>{};
    for (final line in widget.lines) {
      final table = owner['${line.pageIndex}/${line.lineId}'];
      if (table == null || drawn.add(table)) yield (line, table);
    }
  }

  /// The reading order with each paragraph's lines joined as in the Word file; a table stays a table.
  Iterable<(String, RecognizedLine, TableBlock?)> _paragraphs() sync* {
    var text = '';
    RecognizedLine? first, last;
    for (final (line, table) in _blocks()) {
      final joins = table == null &&
          last != null && line.paragraph != null &&
          line.paragraph == last.paragraph && line.pageIndex == last.pageIndex;
      if (joins) {
        text += '${last.keepLine ? '\n' : ' '}${line.text}';
      } else {
        if (first != null) yield (text, first, null);
        first = null;
        if (table == null) {
          first = line;
          text = line.text;
        } else {
          yield (_tableText(table), line, table);
        }
      }
      last = table == null ? line : null;
    }
    if (first != null) yield (text, first, null);
  }

  List<Widget> _paragraphTab() => [
    if (widget.lines.isNotEmpty)
      Align(
        alignment: Alignment.centerRight,
        child: TextButton.icon(
          onPressed: () => _copy(_paragraphs().map((p) => p.$1), '\n\n'),
          icon: const Icon(Icons.copy, size: 18),
          label: const Text('Sao chép'),
        ),
      ),
    for (final (text, line, table) in _paragraphs())
      if (table == null)
        Padding(
          padding: const EdgeInsets.fromLTRB(4, 0, 4, 14),
          child: Text(text, style: const TextStyle(fontSize: 16, height: 1.5)),
        )
      else
        TableGrid(table: table, selectedLineId: null, onTap: (_) => _open(0, line)),
  ];

  static String _tableText(TableBlock table) {
    final rows = <int, List<TableCellBlock>>{};
    for (final cell in table.cells) {
      (rows[cell.row] ??= []).add(cell);
    }
    return [
      for (final row in rows.keys.toList()..sort())
        (rows[row]!..sort((a, b) => a.col - b.col)).map((c) => c.text).join('\t'),
    ].join('\n');
  }

  Future<void> _copy(Iterable<String> blocks, String between) async {
    final fullText = blocks.where((t) => t.isNotEmpty).join(between);
    try {
      await Clipboard.setData(ClipboardData(text: fullText));
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Đã sao chép văn bản.')));
      }
    } on PlatformException {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('Không thể sao chép văn bản.')));
      }
    }
  }

  Widget _selectable(RecognizedLine line, Widget child) => Material(
    key: _selected == line ? _anchor : null,
    color: _selected == line ? AppTheme.primarySoft : Colors.transparent,
    child: InkWell(
      onTap: () => _open(0, line),
      child: Container(
        constraints: const BoxConstraints(minHeight: 48),
        padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 10),
        alignment: Alignment.centerLeft,
        child: child,
      ),
    ),
  );

  String _score(RecognizedLine line) =>
      line.confidence == null ? '—' : '${(line.confidence! * 100).toStringAsFixed(1)}%';

  List<Widget> _tableTab() => [
    const Text('bbox theo pixel trên trang đã nắn', style: TextStyle(color: AppTheme.muted, fontSize: 13)),
    const SizedBox(height: 10),
    _columns(const Text('text'), const Text('confidence'), const Text('bbox')),
    const Divider(),
    for (final line in widget.lines) ...[
      _selectable(
        line,
        _columns(
          Text(line.text),
          Text(_score(line), style: const TextStyle(fontWeight: FontWeight.w600)),
          Text(line.bbox.isEmpty ? '—' : '[${line.bbox.map((v) => v.round()).join(', ')}]'),
        ),
      ),
      const Divider(height: 1),
    ],
  ];

  Widget _columns(Widget text, Widget confidence, Widget bbox) => LayoutBuilder(
    builder: (context, constraints) {
      final stacked = constraints.maxWidth < MediaQuery.textScalerOf(context).scale(300);
      final fields = Row(
        children: [
          Expanded(flex: 4, child: confidence),
          const SizedBox(width: 4),
          Expanded(flex: 5, child: bbox),
        ],
      );
      return DefaultTextStyle(
        style: const TextStyle(
          fontSize: 13,
          color: AppTheme.ink,
          fontFeatures: [FontFeature.tabularFigures()],
        ),
        child: stacked
            ? Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [text, const SizedBox(height: 4), fields],
              )
            : Row(
                children: [
                  Expanded(flex: 5, child: text),
                  const SizedBox(width: 6),
                  Expanded(flex: 9, child: fields),
                ],
              ),
      );
    },
  );
}
