import 'package:flutter/material.dart';

import '../theme/app_theme.dart';
import 'saved_scan_screen.dart';
import 'scan_store.dart';

export 'saved_scan_screen.dart' show OpenSaved;

/// Both the recent list and library read metadata only, never a directory of full photos.
class LibraryScreen extends StatefulWidget {
  const LibraryScreen({
    super.key,
    required this.store,
    required this.onOpenSaved,
    required this.onScan,
    this.homeHeader,
    this.onShowAll,
  });

  final ScanStore? store;
  final OpenSaved? onOpenSaved;
  final VoidCallback onScan;
  final Widget? homeHeader;
  final VoidCallback? onShowAll;

  @override
  State<LibraryScreen> createState() => _LibraryScreenState();
}

class _LibraryScreenState extends State<LibraryScreen> {
  late Future<List<ScanSummary>> _records = _list();
  String _query = '';
  bool _opening = false;

  Future<List<ScanSummary>> _list() async => await widget.store?.list() ?? const [];
  void _refresh() {
    final next = _list();
    setState(() {
      _records = next;
    });
  }

  Future<void> _delete(ScanSummary summary) async {
    final store = widget.store;
    if (store == null || _opening) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        scrollable: true,
        title: Text('Xóa “${summary.title}”?'),
        content: const Text('Ảnh và kết quả trong DocScan sẽ bị xóa. Các tệp đã xuất ra ngoài vẫn còn.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('Giữ lại')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: AppTheme.danger),
            onPressed: () => Navigator.pop(dialog, true),
            child: const Text('Xóa tài liệu'),
          ),
        ],
      ),
    );
    if (!mounted || confirmed != true || _opening) return;
    setState(() => _opening = true);
    try {
      await store.delete(summary.id);
    } on Exception catch (error) {
      if (mounted) showStorageError(context, error);
    } finally {
      if (mounted) {
        setState(() => _opening = false);
        _refresh();
      }
    }
  }

  Future<void> _open(ScanSummary summary) async {
    final store = widget.store;
    if (store == null || _opening) return;
    setState(() => _opening = true);
    try {
      final scan = await store.open(summary.id);
      if (!mounted) return;
      await Navigator.of(context).push<void>(
        MaterialPageRoute(
          builder: (_) => SavedScanScreen(store: store, initial: scan, onOpen: widget.onOpenSaved),
        ),
      );
    } on Exception catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(error is ScanStoreException ? error.message : 'Không thể mở tài liệu trên thiết bị.'),
          action: SnackBarAction(
            label: 'Xóa',
            onPressed: () {
              if (mounted) _delete(summary);
            },
          ),
        ),
      );
    } finally {
      if (mounted) {
        setState(() => _opening = false);
        _refresh();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final header = widget.homeHeader;
    return CustomScrollView(
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      slivers: [
        SliverToBoxAdapter(child: header ?? _search()),
        if (_opening) const SliverToBoxAdapter(child: LinearProgressIndicator()),
        FutureBuilder<List<ScanSummary>>(
          future: _records,
          builder: (context, snapshot) {
            if (snapshot.hasError) {
              return SliverToBoxAdapter(
                child: Column(
                  children: [
                    const Text('Không mở được danh sách đã lưu.'),
                    TextButton(onPressed: _refresh, child: const Text('Thử lại')),
                  ],
                ),
              );
            }
            if (!snapshot.hasData) {
              return const SliverToBoxAdapter(child: LinearProgressIndicator());
            }
            final entries = snapshot.requireData;
            return header == null ? _library(entries) : _recent(entries);
          },
        ),
      ],
    );
  }

  Widget _search() => Padding(
    padding: const EdgeInsets.fromLTRB(16, 18, 16, 8),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          onChanged: (text) => setState(() => _query = text.trim().toLowerCase()),
          decoration: InputDecoration(
            filled: true,
            fillColor: AppTheme.card,
            hintText: 'Tìm theo tên tài liệu',
            prefixIcon: const Icon(Icons.search),
            border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
          ),
        ),
        const SizedBox(height: 14),
        const Text('Có thể mở khi ngoại tuyến', style: TextStyle(color: AppTheme.muted)),
      ],
    ),
  );

  Widget _recent(List<ScanSummary> entries) => SliverToBoxAdapter(
    child: entries.isEmpty
        ? const Padding(
            padding: EdgeInsets.all(32),
            child: Text(
              'Tài liệu bạn lưu sẽ hiện ở đây.',
              textAlign: TextAlign.center,
              style: TextStyle(color: AppTheme.muted),
            ),
          )
        : Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(18, 8, 6, 0),
                child: Row(
                  children: [
                    const Expanded(
                      child: Text('Gần đây', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                    ),
                    TextButton(onPressed: widget.onShowAll, child: const Text('Xem tất cả')),
                  ],
                ),
              ),
              ...entries.take(3).map(_row),
            ],
          ),
  );

  Widget _library(List<ScanSummary> entries) {
    if (entries.isEmpty) {
      return SliverFillRemaining(
        hasScrollBody: false,
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              const Icon(Icons.folder_open_rounded, color: AppTheme.primary, size: 52),
              const SizedBox(height: 16),
              const Text('Chưa có tài liệu', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
              const SizedBox(height: 8),
              const Text('Sau khi quét, chọn “Lưu tài liệu” để mở lại tại đây.', textAlign: TextAlign.center),
              const SizedBox(height: 24),
              FilledButton.icon(
                onPressed: widget.onScan,
                icon: const Icon(Icons.camera_alt_outlined),
                label: const Text('Quét trang đầu tiên'),
              ),
            ],
          ),
        ),
      );
    }
    final matches = entries.where((entry) => entry.title.toLowerCase().contains(_query)).toList();
    if (matches.isEmpty) {
      return const SliverToBoxAdapter(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('Không tìm thấy tài liệu', textAlign: TextAlign.center),
        ),
      );
    }
    return SliverList.builder(itemCount: matches.length, itemBuilder: (_, index) => _row(matches[index]));
  }

  Widget _row(ScanSummary summary) {
    final date = summary.createdAt.toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    final day = '${two(date.day)}/${two(date.month)}/${date.year}';
    final time = '${two(date.hour)}:${two(date.minute)}';
    final formats = summary.formats.map((f) => f.toUpperCase()).join(', ');
    return ListTile(
      key: ValueKey(summary.id),
      onTap: _opening ? null : () => _open(summary),
      onLongPress: _opening ? null : () => _delete(summary),
      leading: Container(
        width: 41,
        height: 50,
        decoration: BoxDecoration(
          color: AppTheme.card,
          border: Border.all(color: AppTheme.border),
          borderRadius: BorderRadius.circular(6),
        ),
        child: const Icon(Icons.article_outlined, size: 28, color: AppTheme.muted),
      ),
      title: Text(
        summary.title,
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
        style: const TextStyle(fontWeight: FontWeight.w600),
      ),
      subtitle: Text(
        '$day · $time${formats.isEmpty ? '' : ' · $formats'}',
        style: const TextStyle(fontSize: 12, color: AppTheme.muted),
      ),
      trailing: const Icon(Icons.chevron_right, color: AppTheme.muted),
    );
  }
}
