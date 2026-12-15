import 'dart:async';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../crop/crop_editor_screen.dart';
import '../crop/crop_pipeline.dart';
import '../documents/document_screen.dart';
import '../jobs/job_repository.dart';
import '../library/library_screen.dart';
import '../library/scan_store.dart';
import '../theme/app_theme.dart';
import 'live_capture_screen.dart';

typedef OpenJob = FutureOr<void> Function(BuildContext context, List<PageImage> pages);

class CaptureScreen extends StatefulWidget {
  const CaptureScreen({super.key, required this.onSubmit, this.store, this.onOpenSaved, ImagePicker? picker})
    : _picker = picker;
  final OpenJob onSubmit;
  final ScanStore? store;
  final OpenSaved? onOpenSaved;
  final ImagePicker? _picker;

  @override
  State<CaptureScreen> createState() => _CaptureScreenState();
}

class _CaptureScreenState extends State<CaptureScreen> {
  bool _library = false;
  bool _busy = false;
  int _version = 0;

  Future<PageImage?> _gallery() async {
    final file = await (widget._picker ?? ImagePicker()).pickImage(source: ImageSource.gallery);
    if (!mounted || file == null) return null;
    final png = file.name.toLowerCase().endsWith('.png');
    final draft = await prepareCapture(await file.readAsBytes(), png ? 'image/png' : 'image/jpeg');
    if (!mounted) return null;
    return Navigator.of(context).push<PageImage>(
      MaterialPageRoute(
        builder: (_) => CropEditorScreen(draft: draft, name: png ? 'trang.png' : 'trang.jpg'),
      ),
    );
  }

  /// One page from the camera (falling back to the gallery on request) or straight from the gallery; null if cancelled.
  Future<PageImage?> _pick(bool camera, int pageNumber) async {
    var gallery = !camera;
    PageImage? page;
    if (camera) {
      page = await Navigator.of(context).push<PageImage>(
        MaterialPageRoute(
          builder: (_) => LiveCaptureScreen(pageNumber: pageNumber, onGallery: () => gallery = true),
        ),
      );
    }
    if (mounted && gallery) page = await _gallery();
    return page;
  }

  Future<void> _capture(bool camera) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final first = await _pick(camera, 1);
      if (!mounted || first == null) return;
      var count = 1;
      final pages = await Navigator.of(context).push<List<PageImage>>(
        MaterialPageRoute(
          builder: (_) => DocumentScreen(pages: [first], addPage: (camera) => _pick(camera, ++count)),
        ),
      );
      if (mounted && pages != null && pages.isNotEmpty) await widget.onSubmit(context, pages);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Không thể mở ảnh. Hãy kiểm tra quyền truy cập hoặc chọn ảnh khác.')),
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _version++;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: _library
          ? const Text('Tài liệu đã lưu')
          : const Row(
              children: [
                Icon(Icons.document_scanner_outlined, color: AppTheme.primary, size: 27),
                SizedBox(width: 10),
                Text('DocScan'),
              ],
            ),
    ),
    body: LibraryScreen(
      key: ValueKey((_library, _version)),
      store: widget.store,
      onOpenSaved: widget.onOpenSaved,
      onScan: () => _capture(true),
      onShowAll: () => setState(() => _library = true),
      homeHeader: _library ? null : _ScanHeader(capture: _busy ? null : _capture),
    ),
    bottomNavigationBar: NavigationBar(
      selectedIndex: _library ? 1 : 0,
      onDestinationSelected: (i) => setState(() => _library = i == 1),
      indicatorColor: AppTheme.primarySoft,
      backgroundColor: AppTheme.card,
      destinations: const [
        NavigationDestination(icon: Icon(Icons.center_focus_strong), label: 'Quét'),
        NavigationDestination(icon: Icon(Icons.folder_outlined), label: 'Đã lưu'),
      ],
    ),
  );
}

class _ScanHeader extends StatelessWidget {
  const _ScanHeader({required this.capture});
  final void Function(bool)? capture;

  @override
  Widget build(BuildContext context) {
    final camera = FilledButton.icon(
      onPressed: capture == null ? null : () => capture!(true),
      icon: const Icon(Icons.camera_alt_outlined, size: 18),
      label: const Text('Chụp ảnh'),
      style: FilledButton.styleFrom(padding: const EdgeInsets.all(10), minimumSize: const Size(0, 48)),
    );
    final gallery = OutlinedButton.icon(
      onPressed: capture == null ? null : () => capture!(false),
      icon: const Icon(Icons.image_outlined, size: 18),
      label: const Text('Chọn ảnh'),
      style: OutlinedButton.styleFrom(
        backgroundColor: AppTheme.card,
        padding: const EdgeInsets.all(10),
        minimumSize: const Size(0, 48),
      ),
    );
    return Container(
      margin: const EdgeInsets.all(16),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(color: const Color(0xffdcf7f0), borderRadius: BorderRadius.circular(24)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: 136, child: CustomPaint(painter: _PageIllustration())),
          const SizedBox(height: 14),
          const Text(
            'Quét tài liệu',
            style: TextStyle(
              fontSize: 24,
              letterSpacing: -0.7,
              color: Color(0xff10483f),
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 14),
          LayoutBuilder(
            builder: (context, constraints) {
              final size = MediaQuery.textScalerOf(context).scale(14);
              if (constraints.maxWidth < 18 * size + 24) {
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [camera, const SizedBox(height: 8), gallery],
                );
              }
              return Row(
                children: [
                  Expanded(child: camera),
                  const SizedBox(width: 8),
                  Expanded(child: gallery),
                ],
              );
            },
          ),
          if (capture == null) const LinearProgressIndicator(),
        ],
      ),
    );
  }
}

class _PageIllustration extends CustomPainter {
  const _PageIllustration();

  @override
  void paint(Canvas canvas, Size size) {
    canvas.translate(size.width / 2, size.height / 2);
    final ink = Paint()
      ..color = AppTheme.primary
      ..strokeWidth = 2
      ..strokeCap = StrokeCap.round;
    for (final x in [-1.0, 1.0]) {
      for (final y in [-1.0, 1.0]) {
        canvas.save();
        canvas.scale(x, y);
        canvas.drawLine(const Offset(65, 53), const Offset(83, 53), ink);
        canvas.drawLine(const Offset(83, 53), const Offset(83, 35), ink);
        canvas.restore();
      }
    }
    canvas.save();
    canvas.rotate(-.15);
    final sheet = RRect.fromRectAndRadius(const Rect.fromLTWH(-44, -54, 88, 108), const Radius.circular(5));
    canvas.drawRRect(sheet.shift(const Offset(6, 5)), Paint()..color = const Color(0xff73cab9));
    canvas.drawRRect(sheet, Paint()..color = AppTheme.card);
    canvas.drawRect(const Rect.fromLTWH(-31, -39, 44, 8), Paint()..color = AppTheme.ink);
    for (var i = 0; i < 7; i++) {
      canvas.drawRect(
        Rect.fromLTWH(-31, -20.0 + i * 10, i == 6 ? 36 : 62, 2),
        Paint()..color = const Color(0xff96adb4),
      );
    }
    canvas.restore();
    canvas.drawLine(const Offset(-91, 0), const Offset(91, 0), ink);
  }

  @override
  bool shouldRepaint(_PageIllustration oldDelegate) => false;
}
