import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api/client.dart';
import '../theme/app_theme.dart';
import 'bbox_overlay_view.dart';
import 'job_repository.dart';

/// Displays recognized OCR output in 3 tabs: BBox overlay, reading-order text, and details table.
class RecognizedDetailsView extends StatefulWidget {
  const RecognizedDetailsView({super.key, required this.pages, required this.lines});

  final List<PageImage> pages;
  final List<RecognizedLine> lines;

  @override
  State<RecognizedDetailsView> createState() => _RecognizedDetailsViewState();
}

class _RecognizedDetailsViewState extends State<RecognizedDetailsView> {
  int _tab = 0;
  int _pageIndex = 0;

  @override
  Widget build(BuildContext context) {
    final fullText = widget.lines.map((l) => l.text).where((t) => t.isNotEmpty).join('\n');

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Text('Kết quả nhận diện',
                    style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: AppTheme.ink)),
                const Spacer(),
                if (widget.pages.length > 1)
                  DropdownButton<int>(
                    value: _pageIndex,
                    underline: const SizedBox.shrink(),
                    isDense: true,
                    items: [
                      for (var i = 0; i < widget.pages.length; i++)
                        DropdownMenuItem(value: i, child: Text('Trang ${i + 1}')),
                    ],
                    onChanged: (v) {
                      if (v != null) setState(() => _pageIndex = v);
                    },
                  ),
              ],
            ),
            const SizedBox(height: 10),
            SegmentedButton<int>(
              segments: const [
                ButtonSegment(value: 0, icon: Icon(Icons.crop_free, size: 16), label: Text('Khung chữ')),
                ButtonSegment(value: 1, icon: Icon(Icons.notes_rounded, size: 16), label: Text('Văn bản')),
                ButtonSegment(value: 2, icon: Icon(Icons.table_chart_outlined, size: 16), label: Text('Bảng chi tiết')),
              ],
              selected: {_tab},
              onSelectionChanged: (s) => setState(() => _tab = s.first),
            ),
            const SizedBox(height: 14),
            if (_tab == 0)
              widget.pages.isEmpty
                  ? const Text('Không có ảnh trang.', style: TextStyle(color: AppTheme.muted))
                  : BboxOverlayView(
                      imageBytes: widget.pages[_pageIndex].preview ?? widget.pages[_pageIndex].bytes,
                      lines: widget.lines,
                      pageIndex: _pageIndex,
                    ),
            if (_tab == 1) _TextOrderTab(fullText: fullText, count: widget.lines.length),
            if (_tab == 2) _DetailsTableTab(lines: widget.lines),
          ],
        ),
      ),
    );
  }
}

class _TextOrderTab extends StatelessWidget {
  const _TextOrderTab({required this.fullText, required this.count});
  final String fullText;
  final int count;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Text('Thứ tự đọc ($count dòng)', style: const TextStyle(fontSize: 13, color: AppTheme.muted)),
            const Spacer(),
            TextButton.icon(
              onPressed: fullText.isEmpty
                  ? null
                  : () {
                      Clipboard.setData(ClipboardData(text: fullText));
                      ScaffoldMessenger.of(context).showSnackBar(
                        const SnackBar(content: Text('Đã sao chép văn bản trích xuất.')),
                      );
                    },
              icon: const Icon(Icons.copy_rounded, size: 16),
              label: const Text('Sao chép'),
            ),
          ],
        ),
        Container(
          padding: const EdgeInsets.all(12),
          constraints: const BoxConstraints(maxHeight: 320),
          decoration: BoxDecoration(
            color: AppTheme.surface,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppTheme.border),
          ),
          child: SingleChildScrollView(
            child: SelectableText(
              fullText.isEmpty ? 'Chưa trích xuất được văn bản.' : fullText,
              style: const TextStyle(fontSize: 14, height: 1.5, color: AppTheme.ink),
            ),
          ),
        ),
      ],
    );
  }
}

class _DetailsTableTab extends StatelessWidget {
  const _DetailsTableTab({required this.lines});
  final List<RecognizedLine> lines;

  @override
  Widget build(BuildContext context) {
    if (lines.isEmpty) {
      return const Text('Không có dữ liệu dòng nhận diện.', style: TextStyle(color: AppTheme.muted));
    }
    return Container(
      constraints: const BoxConstraints(maxHeight: 360),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppTheme.border),
      ),
      child: SingleChildScrollView(
        scrollDirection: Axis.vertical,
        child: SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: DataTable(
            headingRowHeight: 40,
            dataRowMinHeight: 38,
            dataRowMaxHeight: 56,
            columnSpacing: 16,
            headingRowColor: WidgetStateProperty.all(AppTheme.surface),
            columns: const [
              DataColumn(label: Text('#', style: TextStyle(fontWeight: FontWeight.w700))),
              DataColumn(label: Text('text', style: TextStyle(fontWeight: FontWeight.w700))),
              DataColumn(label: Text('confidence', style: TextStyle(fontWeight: FontWeight.w700))),
              DataColumn(label: Text('bbox', style: TextStyle(fontWeight: FontWeight.w700))),
            ],
            rows: [
              for (var i = 0; i < lines.length; i++)
                DataRow(cells: [
                  DataCell(Text('${i + 1}', style: const TextStyle(fontFeatures: [FontFeature.tabularFigures()]))),
                  DataCell(ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 220),
                    child: Text(lines[i].text, maxLines: 2, overflow: TextOverflow.ellipsis),
                  )),
                  DataCell(
                    Text(
                      lines[i].confidence == null ? '—' : '${(lines[i].confidence! * 100).toStringAsFixed(1)}%',
                      style: TextStyle(
                        fontWeight: FontWeight.w600,
                        color: AppTheme.confidenceColor(lines[i].confidence),
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                  DataCell(Text(
                    lines[i].bbox.length == 4
                        ? '[${lines[i].bbox.map((v) => v.round()).join(', ')}]'
                        : '—',
                    style: const TextStyle(fontSize: 12, color: AppTheme.muted,
                        fontFeatures: [FontFeature.tabularFigures()]),
                  )),
                ]),
            ],
          ),
        ),
      ),
    );
  }
}
