// US4 / T068: the pages of one document before it is sent. Add (camera / gallery), drag to reorder, remove.
// The order shown is the upload order, hence the page order of the exported Word / PDF.
import 'package:flutter/material.dart';

import '../jobs/job_repository.dart';

const maxDocumentPages = 40;

class DocumentScreen extends StatefulWidget {
  const DocumentScreen({super.key, required this.pages, required this.addPage, this.editPage, this.maxPages = maxDocumentPages});
  final List<PageImage> pages;

  /// Captures or picks one more page; null when the user cancels.
  final Future<PageImage?> Function(bool camera) addPage;

  /// Opens the corners of a page again; null when the user leaves without accepting.
  final Future<PageImage?> Function(PageImage page)? editPage;
  final int maxPages;

  @override
  State<DocumentScreen> createState() => _DocumentScreenState();
}

class _DocumentScreenState extends State<DocumentScreen> {
  late final List<PageImage> _pages = [...widget.pages];
  bool _busy = false;

  bool get _full => _pages.length >= widget.maxPages;

  Future<void> _add(bool camera) async {
    setState(() => _busy = true);
    try {
      final page = await widget.addPage(camera);
      if (mounted && page != null) setState(() => _pages.add(page));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Puts a new picture in the place of [old] (taken again or re-cut).
  Future<void> _replace(PageImage old, Future<PageImage?> Function() next) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final page = await next();
      final at = _pages.indexOf(old);
      if (mounted && page != null && at >= 0) setState(() => _pages[at] = page);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final count = _pages.length;
    return Scaffold(
      appBar: AppBar(title: Text('Tài liệu · $count trang')),
      body: Column(
        children: [
          Expanded(
            child: ReorderableListView.builder(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
              buildDefaultDragHandles: false,
              itemCount: count,
              onReorder: (from, to) => setState(() {
                _pages.insert(to > from ? to - 1 : to, _pages.removeAt(from));
              }),
              itemBuilder: (context, i) {
                final page = _pages[i];
                return Card(
                  key: ObjectKey(page),
                  margin: const EdgeInsets.symmetric(vertical: 4),
                  child: ListTile(
                    leading: ClipRRect(
                      borderRadius: BorderRadius.circular(6),
                      child: Image.memory(page.preview ?? page.bytes, width: 44, height: 56, fit: BoxFit.cover,
                          errorBuilder: (_, __, ___) => const SizedBox(width: 44, height: 56, child: Icon(Icons.image_outlined))),
                    ),
                    title: Text('Trang ${i + 1}'),
                    onTap: widget.editPage == null ? null : () => _replace(page, () => widget.editPage!(page)),
                    trailing: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        IconButton(
                          tooltip: 'Chụp lại trang ${i + 1}',
                          icon: const Icon(Icons.camera_alt_outlined),
                          onPressed: _busy ? null : () => _replace(page, () => widget.addPage(true)),
                        ),
                        IconButton(
                          tooltip: 'Xóa trang ${i + 1}',
                          icon: const Icon(Icons.delete_outline),
                          onPressed: () => setState(() => _pages.removeAt(i)),
                        ),
                        ReorderableDragStartListener(
                          key: Key('drag-$i'),
                          index: i,
                          child: const Padding(padding: EdgeInsets.all(8), child: Icon(Icons.drag_handle)),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
          SafeArea(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (_full)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text('Tối đa ${widget.maxPages} trang', textAlign: TextAlign.center,
                          style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant)),
                    ),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: _busy || _full ? null : () => _add(true),
                          icon: const Icon(Icons.camera_alt_outlined, size: 18),
                          label: const Text('Chụp thêm'),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: _busy || _full ? null : () => _add(false),
                          icon: const Icon(Icons.image_outlined, size: 18),
                          label: const Text('Thêm ảnh'),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  FilledButton(
                    onPressed: _busy || count == 0 ? null : () => Navigator.of(context).pop(List<PageImage>.of(_pages)),
                    child: Text('Tiếp tục ($count trang)'),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
