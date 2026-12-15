import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../theme/app_theme.dart';

/// Overlay vertices are in upload pixels. Only the viewport fit is applied on device.
class BboxOverlayView extends StatefulWidget {
  const BboxOverlayView({
    super.key,
    required this.imageBytes,
    required this.lines,
    required this.pageIndex,
    this.selected,
    this.onSelect,
    this.onDetails,
  });

  final Uint8List imageBytes;
  final List<RecognizedLine> lines;
  final int pageIndex;
  final RecognizedLine? selected;
  final ValueChanged<RecognizedLine>? onSelect;
  final ValueChanged<RecognizedLine>? onDetails;

  @override
  State<BboxOverlayView> createState() => _BboxOverlayViewState();
}

class _BboxOverlayViewState extends State<BboxOverlayView> {
  final _viewportKey = GlobalKey();
  final _zoom = TransformationController();
  late final _listener = ImageStreamListener(_decoded, onError: _failed);
  late ImageStream _stream;
  Size? _pixels;
  bool _unreadable = false;
  bool _showBoxes = true;
  bool _showScores = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    _stream = MemoryImage(widget.imageBytes).resolve(ImageConfiguration.empty);
    _stream.addListener(_listener);
  }

  void _decoded(ImageInfo info, bool synchronous) {
    final pixels = Size(info.image.width.toDouble(), info.image.height.toDouble());
    info.dispose();
    if (synchronous) {
      _pixels = pixels;
    } else if (mounted) {
      setState(() => _pixels = pixels);
    }
  }

  void _failed(Object error, StackTrace? trace) {
    if (mounted) setState(() => _unreadable = true);
  }

  @override
  void didUpdateWidget(BboxOverlayView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.imageBytes != widget.imageBytes) {
      _stream.removeListener(_listener);
      _pixels = null;
      _unreadable = false;
      _zoom.value = Matrix4.identity();
      _load();
    }
  }

  @override
  void dispose() {
    _stream.removeListener(_listener);
    _zoom.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_unreadable) return const Text('Không đọc được ảnh gốc.');
    final lines = widget.lines.where((l) => l.pageIndex == widget.pageIndex);
    final mapped = lines
        .where(
          (l) =>
              l.sourcePolygon.isNotEmpty &&
              l.sourceWidth == _pixels?.width &&
              l.sourceHeight == _pixels?.height,
        )
        .toList();
    final pageLines = lines.toList();
    final current = pageLines.contains(widget.selected) ? widget.selected : mapped.firstOrNull;
    final missing = lines.length - mapped.length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(16),
          child: ColoredBox(
            color: AppTheme.surface,
            child: ConstrainedBox(
              constraints: BoxConstraints(
                maxHeight: (MediaQuery.sizeOf(context).height - 398).clamp(205.0, 600.0),
              ),
              child: AspectRatio(
                aspectRatio: .94,
                child: LayoutBuilder(builder: (_, constraints) => _viewport(constraints.biggest, mapped)),
              ),
            ),
          ),
        ),
        if (current != null && _showBoxes) _reader(pageLines, current),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          children: [
            if (mapped.isNotEmpty)
              _toggle('Khung chữ', _showBoxes, (value) => setState(() => _showBoxes = value)),
            if (mapped.isNotEmpty)
              _toggle(
                'Độ tin cậy',
                _showScores,
                !_showBoxes ? null : (value) => setState(() => _showScores = value),
              ),
            _zoomButton(),
          ],
        ),
        if (_pixels != null && missing > 0)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              'Chưa có tọa độ trên ảnh gốc cho $missing dòng.',
              style: const TextStyle(color: AppTheme.muted),
            ),
          ),
      ],
    );
  }

  Widget _toggle(String label, bool selected, ValueChanged<bool>? change) => TextButton.icon(
    style: TextButton.styleFrom(
      minimumSize: const Size(48, 48),
      padding: const EdgeInsets.symmetric(horizontal: 4),
    ),
    onPressed: change == null ? null : () => change(!selected),
    icon: Icon(selected ? Icons.check_box : Icons.check_box_outline_blank, size: 20),
    label: Semantics(checked: selected, child: Text(label)),
  );

  Widget _viewport(Size size, List<RecognizedLine> mapped) {
    final shapes = {for (final line in mapped) line: _project(line, size)};
    final draw = _showBoxes && shapes.isNotEmpty;
    return Stack(
      fit: StackFit.expand,
      children: [
        InteractiveViewer(
          key: _viewportKey,
          transformationController: _zoom,
          maxScale: 6,
          child: GestureDetector(
            onTapUp: draw
                ? (event) {
                    for (final entry in shapes.entries.toList().reversed) {
                      if (entry.value.contains(event.localPosition)) {
                        widget.onSelect?.call(entry.key);
                        break;
                      }
                    }
                  }
                : null,
            child: Stack(
              fit: StackFit.expand,
              children: [
                Image.memory(
                  widget.imageBytes,
                  fit: BoxFit.contain,
                  semanticLabel: 'Ảnh tài liệu gốc',
                  errorBuilder: (_, _, _) => const SizedBox.shrink(),
                ),
                if (draw)
                  CustomPaint(
                    key: const Key('source-polygons'),
                    painter: _SourcePainter(shapes, widget.selected ?? mapped.firstOrNull, _showScores),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _zoomButton() => ValueListenableBuilder<Matrix4>(
    valueListenable: _zoom,
    builder: (_, transform, _) {
      final enlarged = transform.getMaxScaleOnAxis() > 1.001;
      return IconButton(
        tooltip: enlarged ? 'Thu nhỏ' : 'Phóng to',
        icon: Icon(enlarged ? Icons.zoom_out : Icons.zoom_in),
        onPressed: () {
          final size = _viewportKey.currentContext?.size;
          if (size == null) return;
          _zoom.value = enlarged
              ? Matrix4.identity()
              : (Matrix4.diagonal3Values(2, 2, 1)..setTranslationRaw(-size.width / 2, -size.height / 2, 0));
        },
      );
    },
  );

  Widget _reader(List<RecognizedLine> lines, RecognizedLine current) {
    final index = lines.indexOf(current);
    final number = widget.lines.indexOf(current) + 1;
    final score = current.confidence;
    final value = score == null ? '—' : '${(score * 100).toStringAsFixed(1)}%';
    void step(int delta) {
      _zoom.value = Matrix4.identity();
      widget.onSelect?.call(lines[index + delta]);
    }

    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Material(
        color: AppTheme.primarySoft,
        borderRadius: BorderRadius.circular(12),
        child: Row(
          children: [
            IconButton(
              tooltip: 'Dòng trước',
              onPressed: index > 0 ? () => step(-1) : null,
              icon: const Icon(Icons.chevron_left),
            ),
            Expanded(
              child: InkWell(
                onTap: () => widget.onDetails?.call(current),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _showScores ? 'Dòng $number · $value' : 'Dòng $number',
                        style: const TextStyle(fontWeight: FontWeight.w700, color: AppTheme.ink),
                      ),
                      Text(current.text, maxLines: 1, overflow: TextOverflow.ellipsis),
                    ],
                  ),
                ),
              ),
            ),
            IconButton(
              tooltip: 'Dòng sau',
              onPressed: index + 1 < lines.length ? () => step(1) : null,
              icon: const Icon(Icons.chevron_right),
            ),
          ],
        ),
      ),
    );
  }

  Path _project(RecognizedLine line, Size viewport) {
    final source = _pixels!;
    final fitted = applyBoxFit(BoxFit.contain, source, viewport);
    final rect = Alignment.center.inscribe(fitted.destination, Offset.zero & viewport);
    return Path()..addPolygon([
      for (final point in line.sourcePolygon)
        Offset(
          rect.left + point.first * rect.width / source.width,
          rect.top + point.last * rect.height / source.height,
        ),
    ], true);
  }
}

class _SourcePainter extends CustomPainter {
  _SourcePainter(this.paths, this.selected, this.showScores);

  final Map<RecognizedLine, Path> paths;
  final RecognizedLine? selected;
  final bool showScores;

  @override
  void paint(Canvas canvas, Size size) {
    for (final entry in paths.entries) {
      final active = entry.key == selected;
      final color = active
          ? AppTheme.secondary
          : showScores
          ? AppTheme.confidenceColor(entry.key.confidence)
          : AppTheme.primary;
      canvas.drawPath(
        entry.value,
        Paint()
          ..color = color.withValues(alpha: active ? 1 : .72)
          ..style = PaintingStyle.stroke
          ..strokeWidth = active ? 1.6 : .55,
      );
    }
  }

  @override
  bool shouldRepaint(_SourcePainter old) =>
      old.paths != paths || old.showScores != showScores || old.selected != selected;
}
