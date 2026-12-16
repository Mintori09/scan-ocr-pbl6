// FR-002 / T045: show the cropped page; let the user drag the 4 corners when the automatic crop is wrong or missing
// (US2-AS2). T099: one more handle in the middle of each edge bends that edge for curled paper; a bent outline goes
// to operation 5 as `outline` (the server cuts along it), a straight one as the 4 corners only. The on-device warp
// is only the preview.
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../jobs/job_repository.dart';
import '../theme/app_theme.dart';
import 'crop_pipeline.dart';
import 'outline.dart';
import 'quad.dart';

typedef Rectifier = Future<Uint8List> Function(Uint8List bytes, Outline outline);

class CropEditorScreen extends StatefulWidget {
  const CropEditorScreen({
    super.key,
    required this.draft,
    required this.name,
    this.initial,
    this.rectifier = rectifyInBackground,
  });
  final CaptureDraft draft;
  final String name;

  /// The page as it was accepted before, when its corners are changed again from the page list.
  final PageImage? initial;
  final Rectifier rectifier;

  @override
  State<CropEditorScreen> createState() => _CropEditorScreenState();
}

class _CropEditorScreenState extends State<CropEditorScreen> {
  late Outline _outline = _restored() ?? _found();
  late int _turns = (widget.initial?.rotation ?? 0) ~/ 90;
  late bool _touched = widget.initial != null; // untouched: the preview made at capture is still right
  bool _busy = false;

  Outline _found() =>
      Outline.straight(widget.draft.detected ?? Quad.full(widget.draft.width, widget.draft.height));

  Outline? _restored() {
    final corners = widget.initial?.corners;
    if (corners == null) return null;
    var outline = Outline.straight(Quad([for (final c in corners) Pt(c[0], c[1])]));
    final curve = widget.initial!.outline;
    for (var i = 0; curve != null && i < 4; i++) {
      final mid = curve[i][curve[i].length ~/ 2];
      outline = outline.withMid(i, Pt(mid[0], mid[1]));
    }
    return outline;
  }

  void _change(Outline outline) {
    if (_busy) return;
    setState(() {
      _outline = outline;
      _touched = true;
    });
  }

  void _reset() => setState(() {
    _turns = 0;
    _outline = _found();
    _touched = widget.initial != null;
  });

  String? get _error => _outline.validate(widget.draft.width, widget.draft.height);

  /// Cuts the preview when the corners changed, then returns the page: there is no second confirmation.
  Future<void> _done() async {
    final d = widget.draft;
    var preview = !_touched && d.detected != null ? d.preview : null;
    if (preview == null) {
      setState(() => _busy = true);
      try {
        preview = await widget.rectifier(d.upload, _outline);
      } on Exception {
        if (mounted) {
          setState(() => _busy = false);
          ScaffoldMessenger.of(
            context,
          ).showSnackBar(const SnackBar(content: Text('Không thể cắt ảnh. Hãy chỉnh lại viền.')));
        }
        return;
      }
      if (!mounted) return;
    }
    Navigator.of(context).pop(
      PageImage(
        widget.initial?.bytes ?? d.upload,
        d.mime,
        widget.name,
        rotation: _turns * 90,
        corners: _outline.corners.toJson(),
        outline: _outline.isStraight ? null : _outline.toJson(d.width, d.height),
        preview: preview,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final missing = widget.draft.detected == null && widget.initial == null;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Chỉnh góc'),
        actions: [
          IconButton(
            tooltip: 'Xoay',
            onPressed: _busy ? null : () => setState(() => _turns = (_turns + 1) % 4),
            icon: const Icon(Icons.rotate_right),
          ),
          IconButton(tooltip: 'Đặt lại', onPressed: _busy ? null : _reset, icon: const Icon(Icons.undo)),
        ],
      ),
      body: Column(
        children: [
          if (missing)
            const MaterialBanner(
              content: Text(
                'Không tìm thấy mép trang. Hãy kéo 4 góc vào đúng mép trang giấy; giấy cong thì kéo điểm giữa cạnh.',
              ),
              leading: Icon(Icons.crop_free),
              actions: [SizedBox.shrink()],
            ),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: RotatedBox(
                quarterTurns: _turns,
                child: CornerEditor(
                  image: widget.draft.upload,
                  width: widget.draft.width,
                  height: widget.draft.height,
                  outline: _outline,
                  onChanged: _change,
                ),
              ),
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
            ),
        ],
      ),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: _busy
                      ? null
                      : () => _change(Outline.straight(Quad.full(widget.draft.width, widget.draft.height))),
                  child: const Text('Cả ảnh'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton(
                  onPressed: _error != null || _busy ? null : _done,
                  child: _busy
                      ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Text('Xong'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The photo with the outline drawn on top, 4 corner handles and 4 edge-middle handles. Coordinates stay in image
/// pixels.
class CornerEditor extends StatelessWidget {
  const CornerEditor({
    super.key,
    required this.image,
    required this.width,
    required this.height,
    required this.outline,
    required this.onChanged,
  });
  final Uint8List image;
  final int width;
  final int height;
  final Outline outline;
  final ValueChanged<Outline> onChanged;

  static const handleSize = 44.0; // Material minimum touch target

  Pt _clamp(Pt p) => Pt(p.x.clamp(0, width - 1.0).toDouble(), p.y.clamp(0, height - 1.0).toDouble());

  Widget _handle(
    BuildContext context,
    Key key,
    Pt at,
    double scale, {
    required bool corner,
    required void Function(Pt delta) onDrag,
  }) {
    final color = Theme.of(context).colorScheme.primary;
    return Positioned(
      left: at.x * scale - handleSize / 2,
      top: at.y * scale - handleSize / 2,
      child: GestureDetector(
        key: key,
        behavior: HitTestBehavior.opaque,
        onPanUpdate: (d) => onDrag(Pt(d.delta.dx / scale, d.delta.dy / scale)),
        child: SizedBox.square(
          dimension: handleSize,
          child: Center(
            child: Container(
              width: corner ? 22 : 18,
              height: corner ? 22 : 18,
              decoration: BoxDecoration(
                color: corner ? Colors.white : color.withValues(alpha: 0.85),
                shape: corner ? BoxShape.circle : BoxShape.rectangle,
                borderRadius: corner ? null : BorderRadius.circular(4),
                border: Border.all(color: corner ? color : Colors.white, width: corner ? 3 : 2),
              ),
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, box) {
        final scale = [box.maxWidth / width, box.maxHeight / height].reduce((a, b) => a < b ? a : b);
        final shown = Size(width * scale, height * scale);
        return Center(
          child: SizedBox.fromSize(
            size: shown,
            child: Stack(
              clipBehavior: Clip.none,
              children: [
                Positioned.fill(child: Image.memory(image, fit: BoxFit.fill, gaplessPlayback: true)),
                Positioned.fill(
                  child: CustomPaint(painter: OutlinePainter(outline.edgesPts(width, height), scale)),
                ),
                for (var i = 0; i < 4; i++)
                  _handle(
                    context,
                    Key('mid-$i'),
                    outline.mid(i),
                    scale,
                    corner: false,
                    onDrag: (d) => onChanged(outline.withMid(i, _clamp(outline.mid(i) + d))),
                  ),
                for (var i = 0; i < 4; i++)
                  _handle(
                    context,
                    Key('corner-$i'),
                    outline.corners.points[i],
                    scale,
                    corner: true,
                    onDrag: (d) => onChanged(outline.withCorner(i, _clamp(outline.corners.points[i] + d))),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// The 4 edges (image pixels) drawn as one closed path, scaled to the shown photo.
class OutlinePainter extends CustomPainter {
  OutlinePainter(this.edges, this.scale, {this.color = AppTheme.primary});
  final List<List<Pt>> edges;
  final double scale;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final pts = [for (final e in edges) ...e.take(e.length - 1)];
    if (pts.isEmpty) return;
    final path = Path()..moveTo(pts.first.x * scale, pts.first.y * scale);
    for (final p in pts.skip(1)) {
      path.lineTo(p.x * scale, p.y * scale);
    }
    path.close();
    canvas.drawPath(path, Paint()..color = color.withValues(alpha: 0.15));
    canvas.drawPath(
      path,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = 3,
    );
  }

  @override
  bool shouldRepaint(OutlinePainter old) => old.edges != edges || old.scale != scale || old.color != color;
}

class QuadPainter extends CustomPainter {
  QuadPainter(this.quad, {this.fill = false, this.color = const Color(0xFF3F51B5)});
  final Quad? quad;
  final bool fill;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final q = quad;
    if (q == null) return;
    final path = Path()..moveTo(q.tl.x, q.tl.y);
    for (final p in q.points.skip(1)) {
      path.lineTo(p.x, p.y);
    }
    path.close();
    if (fill) canvas.drawPath(path, Paint()..color = color.withValues(alpha: 0.15));
    canvas.drawPath(
      path,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = 3,
    );
  }

  @override
  bool shouldRepaint(QuadPainter old) => old.quad != quad || old.fill != fill || old.color != color;
}
