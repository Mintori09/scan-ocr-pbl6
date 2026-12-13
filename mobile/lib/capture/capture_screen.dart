// FR-001/FR-002: take photos with the live page outline (US2) or pick from the gallery; every page goes through the
// automatic crop and the 4-corner editor before it is added.
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../crop/crop_editor_screen.dart';
import '../crop/crop_pipeline.dart';
import '../jobs/job_repository.dart';
import '../theme/app_theme.dart';
import 'live_capture_screen.dart';

typedef OpenJob = void Function(BuildContext context, List<PageImage> pages);

class CaptureScreen extends StatefulWidget {
  const CaptureScreen({super.key, required this.onSubmit, ImagePicker? picker}) : _picker = picker;
  final OpenJob onSubmit;
  final ImagePicker? _picker;

  @override
  State<CaptureScreen> createState() => _CaptureScreenState();
}

class _CaptureScreenState extends State<CaptureScreen> {
  static const maxPages = 40;
  final _pages = <PageImage>[];
  late final ImagePicker _picker = widget._picker ?? ImagePicker();

  Future<void> _camera() async {
    if (_pages.length >= maxPages) return;
    final page = await Navigator.of(context).push<PageImage>(
        MaterialPageRoute(builder: (_) => LiveCaptureScreen(pageNumber: _pages.length + 1)));
    if (page != null && mounted) setState(() => _pages.add(page));
  }

  Future<void> _gallery() async {
    final files = await _picker.pickMultiImage(limit: maxPages - _pages.length);
    for (final file in files) {
      if (_pages.length >= maxPages || !mounted) break;
      final mime = file.name.toLowerCase().endsWith('.png') ? 'image/png' : 'image/jpeg';
      final CaptureDraft draft;
      try {
        draft = await prepareCapture(await file.readAsBytes(), mime);
      } on FormatException {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Không đọc được ảnh ${file.name}.')));
        }
        continue;
      }
      if (!mounted) return;
      final page = await Navigator.of(context).push<PageImage>(
          MaterialPageRoute(builder: (_) => CropEditorScreen(draft: draft, name: file.name)));
      if (page != null && mounted) setState(() => _pages.add(page));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('DocScan'),
        actions: [
          if (_pages.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: Center(
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: AppTheme.primarySoft,
                    borderRadius: BorderRadius.circular(20),
                  ),
                  child: Text(
                    '${_pages.length} trang',
                    style: const TextStyle(color: AppTheme.primary, fontWeight: FontWeight.w700, fontSize: 12),
                  ),
                ),
              ),
            ),
        ],
      ),
      body: _pages.isEmpty
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Card(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Container(
                          width: 56,
                          height: 56,
                          decoration: BoxDecoration(
                            color: AppTheme.primarySoft,
                            borderRadius: BorderRadius.circular(16),
                          ),
                          child: const Icon(Icons.document_scanner_outlined, color: AppTheme.primary, size: 28),
                        ),
                        const SizedBox(height: 16),
                        const Text('Chụp hoặc chọn ảnh tài liệu',
                            style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: AppTheme.ink)),
                        const SizedBox(height: 6),
                        const Text(
                          'Tự động cắt trang, làm nét và trích xuất văn bản tiếng Việt sang Word, Markdown, Ảnh hoặc PDF.',
                          textAlign: TextAlign.center,
                          style: TextStyle(fontSize: 13.5, color: AppTheme.muted, height: 1.4),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            )
          : GridView.builder(
              padding: const EdgeInsets.all(14),
              gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                crossAxisCount: 2,
                mainAxisSpacing: 12,
                crossAxisSpacing: 12,
                childAspectRatio: 0.74,
              ),
              itemCount: _pages.length,
              itemBuilder: (context, i) => Card(
                clipBehavior: Clip.antiAlias,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    Image.memory(_pages[i].preview ?? _pages[i].bytes, fit: BoxFit.cover),
                    Positioned(
                      right: 6,
                      top: 6,
                      child: IconButton.filled(
                        style: IconButton.styleFrom(
                          backgroundColor: Colors.black.withValues(alpha: 0.55),
                          foregroundColor: Colors.white,
                          minimumSize: const Size(32, 32),
                        ),
                        tooltip: 'Bỏ trang',
                        icon: const Icon(Icons.close, size: 18),
                        onPressed: () => setState(() => _pages.removeAt(i)),
                      ),
                    ),
                    Positioned(
                      left: 8,
                      bottom: 8,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.65),
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Text('Trang ${i + 1}',
                            style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w600)),
                      ),
                    ),
                  ],
                ),
              ),
            ),
      bottomNavigationBar: SafeArea(
        child: Container(
          decoration: const BoxDecoration(
            color: AppTheme.card,
            border: Border(top: BorderSide(color: AppTheme.border)),
          ),
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
          child: Row(children: [
            Expanded(
              child: OutlinedButton.icon(
                onPressed: _camera,
                icon: const Icon(Icons.photo_camera_outlined, size: 18),
                label: const Text('Chụp'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: OutlinedButton.icon(
                onPressed: _gallery,
                icon: const Icon(Icons.photo_library_outlined, size: 18),
                label: const Text('Thư viện'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: FilledButton.icon(
                onPressed: _pages.isEmpty ? null : () => widget.onSubmit(context, List.of(_pages)),
                icon: const Icon(Icons.auto_awesome_outlined, size: 18),
                label: Text('Xử lý (${_pages.length})'),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}
