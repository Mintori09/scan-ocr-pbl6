import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../theme/app_theme.dart';

/// Displays a scanned page with bounding boxes and confidence badges overlaid on the image.
class BboxOverlayView extends StatefulWidget {
  const BboxOverlayView({super.key, required this.imageBytes, required this.lines, required this.pageIndex});

  final Uint8List imageBytes;
  final List<RecognizedLine> lines;
  final int pageIndex;

  @override
  State<BboxOverlayView> createState() => _BboxOverlayViewState();
}

class _BboxOverlayViewState extends State<BboxOverlayView> {
  bool _showBoxes = true;
  bool _showScores = true;

  @override
  Widget build(BuildContext context) {
    final pageLines = widget.lines.where((l) => l.pageIndex == widget.pageIndex && l.bbox.length == 4).toList();
    final refW = pageLines.isNotEmpty ? (pageLines.first.pageWidth ?? 1.0) : 1.0;
    final refH = pageLines.isNotEmpty ? (pageLines.first.pageHeight ?? 1.0) : 1.0;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text('${pageLines.length} vùng chữ nhận diện',
                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AppTheme.muted)),
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                FilterChip(
                  label: const Text('Khung bbox'),
                  selected: _showBoxes,
                  selectedColor: AppTheme.primarySoft,
                  onSelected: (v) => setState(() => _showBoxes = v),
                ),
                const SizedBox(width: 6),
                FilterChip(
                  label: const Text('Confidence'),
                  selected: _showScores,
                  selectedColor: AppTheme.primarySoft,
                  onSelected: _showBoxes ? (v) => setState(() => _showScores = v) : null,
                ),
              ],
            ),
          ],
        ),
        const SizedBox(height: 10),
        ClipRRect(
          borderRadius: BorderRadius.circular(12),
          child: Container(
            decoration: BoxDecoration(
              color: const Color(0xFF0F172A),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppTheme.border),
            ),
            child: AspectRatio(
              aspectRatio: refW > 0 && refH > 0 ? refW / refH : 0.75,
              child: InteractiveViewer(
                minScale: 1.0,
                maxScale: 4.0,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    Image.memory(widget.imageBytes, fit: BoxFit.fill),
                    if (_showBoxes && pageLines.isNotEmpty)
                      CustomPaint(
                        painter: _BboxPainter(
                          lines: pageLines,
                          pageWidth: refW,
                          pageHeight: refH,
                          showScores: _showScores,
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _BboxPainter extends CustomPainter {
  _BboxPainter({required this.lines, required this.pageWidth, required this.pageHeight, required this.showScores});

  final List<RecognizedLine> lines;
  final double pageWidth;
  final double pageHeight;
  final bool showScores;

  @override
  void paint(Canvas canvas, Size size) {
    if (pageWidth <= 0 || pageHeight <= 0) return;
    final sx = size.width / pageWidth;
    final sy = size.height / pageHeight;

    for (final line in lines) {
      final b = line.bbox;
      final rect = Rect.fromLTRB(b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy);
      final color = AppTheme.confidenceColor(line.confidence);

      final fill = Paint()
        ..color = color.withValues(alpha: 0.10)
        ..style = PaintingStyle.fill;
      final stroke = Paint()
        ..color = color
        ..strokeWidth = 1.6
        ..style = PaintingStyle.stroke;

      canvas.drawRect(rect, fill);
      canvas.drawRect(rect, stroke);

      if (showScores && line.confidence != null) {
        final label = '${(line.confidence! * 100).round()}%';
        final tp = TextPainter(
          text: TextSpan(
            text: label,
            style: const TextStyle(color: Colors.white, fontSize: 9.5, fontWeight: FontWeight.w700),
          ),
          textDirection: TextDirection.ltr,
        )..layout();
        final badgeTop = (rect.top - tp.height - 2).clamp(0.0, size.height - tp.height - 2);
        final badgeRect = Rect.fromLTWH(rect.left, badgeTop, tp.width + 6, tp.height + 2);
        canvas.drawRRect(
          RRect.fromRectAndRadius(badgeRect, const Radius.circular(3)),
          Paint()..color = color,
        );
        tp.paint(canvas, Offset(badgeRect.left + 3, badgeRect.top + 1));
      }
    }
  }

  @override
  bool shouldRepaint(covariant _BboxPainter old) =>
      old.lines != lines || old.showScores != showScores || old.pageWidth != pageWidth || old.pageHeight != pageHeight;
}
