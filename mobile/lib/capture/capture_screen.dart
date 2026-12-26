import 'dart:async';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../crop/crop_editor_screen.dart';
import '../crop/crop_pipeline.dart';
import '../documents/document_screen.dart';
import '../jobs/job_repository.dart';
import '../jobs/pending_job.dart';
import '../library/library_screen.dart';
import '../library/scan_store.dart';
import '../theme/app_theme.dart';
import 'live_capture_screen.dart';

typedef OpenJob = FutureOr<void> Function(BuildContext context, List<PageImage> pages);
typedef ResumeJob = FutureOr<void> Function(BuildContext context, PendingJob job);

enum ScanMode { single, batch, gallery }

class CaptureScreen extends StatefulWidget {
  const CaptureScreen({super.key, required this.onSubmit, this.store, this.onOpenSaved, this.pending, this.onResume,
      this.onConfigureServer, ImagePicker? picker})
    : _picker = picker;
  final OpenJob onSubmit;
  final ScanStore? store;
  final OpenSaved? onOpenSaved;

  /// The document left in processing when the app stopped (T068); offered on the home screen.
  final PendingStore? pending;
  final ResumeJob? onResume;
  final VoidCallback? onConfigureServer;
  final ImagePicker? _picker;

  @override
  State<CaptureScreen> createState() => _CaptureScreenState();
}

class _CaptureScreenState extends State<CaptureScreen> {
  bool _library = false;
  bool _busy = false;
  int _version = 0;
  PendingJob? _pendingJob;

  @override
  void initState() {
    super.initState();
    _loadPending();
  }

  Future<void> _loading = Future.value();
  Future<void> _loadPending() => _loading = _loading.then((_) async {
    final job = await widget.pending?.load();
    if (mounted) setState(() => _pendingJob = job);
  });

  Future<void> _resume() async {
    final job = _pendingJob;
    if (job == null || _busy) return;
    setState(() => _busy = true);
    try {
      await widget.onResume?.call(context, job);
    } finally {
      if (mounted) setState(() => _busy = false);
      await _loadPending();
    }
  }

  Future<void> _dropPending() async {
    await _loading;                                 // a load still reading the pages must not race the delete
    await widget.pending?.clear();
    if (mounted) setState(() => _pendingJob = null);
  }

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

  Future<PageImage?> _edit(PageImage page) async {
    final draft = await prepareCapture(page.bytes, page.mime);
    if (!mounted) return null;
    return Navigator.of(context).push<PageImage>(
      MaterialPageRoute(builder: (_) => CropEditorScreen(draft: draft, name: page.name, initial: page)),
    );
  }

  Future<List<PageImage>?> _review(List<PageImage> first) {
    var count = first.length;
    return Navigator.of(context).push<List<PageImage>>(
      MaterialPageRoute(
        builder: (_) => DocumentScreen(pages: first, addPage: (camera) => _pick(camera, ++count), editPage: _edit),
      ),
    );
  }

  /// One photo goes straight on; a batch or gallery pictures are reviewed as a list first.
  Future<void> _capture(ScanMode mode) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      List<PageImage>? pages;
      switch (mode) {
        case ScanMode.single:
          var gallery = false;
          final page = await Navigator.of(context).push<PageImage>(MaterialPageRoute(
              builder: (_) => LiveCaptureScreen(pageNumber: 1, onGallery: () => gallery = true)));
          if (mounted && gallery) {
            final picked = await _gallery();
            if (mounted && picked != null) pages = await _review([picked]);
          } else if (page != null) {
            pages = [page];
          }
        case ScanMode.batch:
          final shots = await Navigator.of(context).push<List<PageImage>>(
              MaterialPageRoute(builder: (_) => const LiveCaptureScreen(pageNumber: 1, batch: true)));
          if (mounted && shots != null && shots.isNotEmpty) pages = await _review(List.of(shots));
        case ScanMode.gallery:
          final picked = await _gallery();
          if (mounted && picked != null) pages = await _review([picked]);
      }
      if (mounted && pages != null && pages.isNotEmpty) await widget.onSubmit(context, pages);
      await _loadPending();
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
      actions: [
        if (widget.onConfigureServer != null)
          IconButton(
            icon: const Icon(Icons.dns_outlined),
            tooltip: 'Cấu hình máy chủ',
            onPressed: widget.onConfigureServer,
          ),
      ],
    ),
    body: LibraryScreen(
      key: ValueKey((_library, _version)),
      store: widget.store,
      onOpenSaved: widget.onOpenSaved,
      onScan: () => _capture(ScanMode.single),
      onShowAll: () => setState(() => _library = true),
      homeHeader: _library
          ? null
          : Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_pendingJob != null)
                  _PendingBanner(pages: _pendingJob!.pages.length, resume: _busy ? null : _resume, drop: _dropPending),
                _ScanHeader(capture: _busy ? null : _capture),
              ],
            ),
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

class _PendingBanner extends StatelessWidget {
  const _PendingBanner({required this.pages, required this.resume, required this.drop});
  final int pages;
  final VoidCallback? resume;
  final VoidCallback drop;

  @override
  Widget build(BuildContext context) => Card(
    margin: const EdgeInsets.fromLTRB(16, 16, 16, 0),
    child: Padding(
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(Icons.pending_actions, color: AppTheme.primary),
              const SizedBox(width: 10),
              Expanded(child: Text('Có tài liệu $pages trang đang xử lý dở.')),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            alignment: WrapAlignment.end,
            spacing: 8,
            children: [
              TextButton(onPressed: drop, child: const Text('Bỏ')),
              FilledButton(onPressed: resume, child: const Text('Tiếp tục xử lý')),
            ],
          ),
        ],
      ),
    ),
  );
}

class _ScanHeader extends StatelessWidget {
  const _ScanHeader({required this.capture});
  final void Function(ScanMode)? capture;

  @override
  Widget build(BuildContext context) {
    Widget button(ScanMode mode, IconData icon, String label, {bool filled = false}) {
      final onPressed = capture == null ? null : () => capture!(mode);
      final shape = (filled ? FilledButton.styleFrom : OutlinedButton.styleFrom)(
          backgroundColor: filled ? null : AppTheme.card,
          padding: const EdgeInsets.all(10),
          minimumSize: const Size(0, 48));
      return filled
          ? FilledButton.icon(onPressed: onPressed, icon: Icon(icon, size: 18), label: Text(label), style: shape)
          : OutlinedButton.icon(onPressed: onPressed, icon: Icon(icon, size: 18), label: Text(label), style: shape);
    }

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
          button(ScanMode.single, Icons.camera_alt_outlined, 'Chụp ảnh đơn', filled: true),
          const SizedBox(height: 8),
          button(ScanMode.batch, Icons.burst_mode_outlined, 'Chụp hàng loạt', filled: true),
          const SizedBox(height: 8),
          button(ScanMode.gallery, Icons.image_outlined, 'Chọn ảnh'),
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
