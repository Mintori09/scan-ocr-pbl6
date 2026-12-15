import 'package:flutter/material.dart';

import '../theme/app_theme.dart';
import 'scan_store.dart';

typedef OpenSaved = Future<void> Function(BuildContext context, SavedScan scan, bool export);

void showStorageError(BuildContext context, Exception error) {
  final message = error is ScanStoreException ? error.message : 'Không thể truy cập tài liệu trên thiết bị.';
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
}

class SavedScanScreen extends StatefulWidget {
  const SavedScanScreen({super.key, required this.store, required this.initial, required this.onOpen});

  final ScanStore store;
  final SavedScan initial;
  final OpenSaved? onOpen;

  @override
  State<SavedScanScreen> createState() => _SavedScanScreenState();
}

class _SavedScanScreenState extends State<SavedScanScreen> {
  late SavedScan _scan = widget.initial;
  bool _busy = false;

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } on Exception catch (error) {
      if (mounted) showStorageError(context, error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _refresh() async {
    final updated = await widget.store.open(_scan.id);
    if (mounted) setState(() => _scan = updated);
  }

  Future<void> _rename() => _run(() async {
    final title = await Navigator.of(
      context,
    ).push<String>(MaterialPageRoute(builder: (_) => _RenameScreen(initial: _scan.title)));
    if (!mounted || title == null || title == _scan.title) return;
    await widget.store.rename(_scan.id, title);
    await _refresh();
  });

  Future<void> _delete() => _run(() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        scrollable: true,
        icon: const Icon(Icons.delete_outline, color: AppTheme.danger),
        title: Text('Xóa “${_scan.title}”?'),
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
    if (!mounted || confirmed != true) return;
    await widget.store.delete(_scan.id);
    if (mounted) Navigator.pop(context);
  });

  Future<void> _open(bool export) => _run(() async {
    await widget.onOpen!(context, _scan, export);
    if (mounted) await _refresh();
  });

  @override
  Widget build(BuildContext context) {
    final disabled = _busy || widget.onOpen == null;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Tài liệu đã lưu'),
        actions: [
          IconButton(
            tooltip: 'Đổi tên',
            onPressed: _busy ? null : _rename,
            icon: const Icon(Icons.edit_outlined),
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(18),
        children: [
          Text(_scan.title, style: const TextStyle(fontSize: 23, fontWeight: FontWeight.bold)),
          const SizedBox(height: 6),
          Text(
            '${_scan.pages.length} trang · Đã lưu trên thiết bị',
            style: const TextStyle(color: AppTheme.muted),
          ),
          const SizedBox(height: 16),
          ClipRRect(
            borderRadius: BorderRadius.circular(16),
            child: ColoredBox(
              color: const Color(0xFF132C32),
              child: SizedBox(
                height: (MediaQuery.sizeOf(context).height * 0.42).clamp(200, 500).toDouble(),
                child: Image.memory(
                  _scan.pages.first.bytes,
                  fit: BoxFit.contain,
                  semanticLabel: 'Ảnh gốc',
                  cacheWidth: 1024,
                  errorBuilder: (_, __, ___) => const Center(
                    child: Text('Không đọc được ảnh.', style: TextStyle(color: Colors.white)),
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            spacing: 6,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: disabled ? null : () => _open(false),
                icon: const Icon(Icons.document_scanner_outlined),
                label: const Text('Xem kết quả'),
              ),
              TextButton.icon(
                style: TextButton.styleFrom(foregroundColor: AppTheme.danger),
                onPressed: _busy ? null : _delete,
                icon: const Icon(Icons.delete_outline),
                label: const Text('Xóa'),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Text('Có sẵn ngoại tuyến · ${_scan.formats.join(', ').toUpperCase()}'),
        ],
      ),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: FilledButton.icon(
            onPressed: disabled ? null : () => _open(true),
            icon: const Icon(Icons.file_download_outlined),
            label: const Text('Xuất bản sao'),
          ),
        ),
      ),
    );
  }
}

class _RenameScreen extends StatefulWidget {
  const _RenameScreen({required this.initial});
  final String initial;

  @override
  State<_RenameScreen> createState() => _RenameScreenState();
}

class _RenameScreenState extends State<_RenameScreen> {
  final _key = GlobalKey<FormState>();
  late String _name = widget.initial;

  void _save() {
    if (_key.currentState!.validate()) Navigator.pop(context, _name.trim());
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Đổi tên')),
    body: Form(
      key: _key,
      child: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          TextFormField(
            autofocus: true,
            initialValue: widget.initial,
            decoration: const InputDecoration(labelText: 'Tên tài liệu', border: OutlineInputBorder()),
            validator: ScanStore.validateTitle,
            onChanged: (value) => _name = value,
            onFieldSubmitted: (_) => _save(),
          ),
          const SizedBox(height: 16),
          const Text(
            'Tên mới chỉ áp dụng cho bản lưu trong DocScan.',
            style: TextStyle(color: AppTheme.muted),
          ),
        ],
      ),
    ),
    bottomNavigationBar: SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: FilledButton(onPressed: _save, child: const Text('Lưu tên mới')),
      ),
    ),
  );
}
