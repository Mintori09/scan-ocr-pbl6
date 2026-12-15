import 'package:flutter/material.dart';
import '../library/scan_store.dart';

const _formats = {
  'docx': ('Word (.docx)', 'Văn bản và bảng sửa được', Icons.description_outlined),
  'md': ('Markdown (.md)', 'Văn bản có cấu trúc', Icons.code),
  'png': ('Ảnh PNG (.png)', 'Ảnh không mất dữ liệu', Icons.image_outlined),
  'jpg': ('Ảnh JPG (.jpg)', 'Ảnh dung lượng nhỏ', Icons.photo_outlined),
  'pdf': ('PDF tìm kiếm được (.pdf)', 'Ảnh trang kèm lớp chữ để tìm và sao chép', Icons.picture_as_pdf_outlined),
};

Future<String?> chooseFormat(BuildContext context, Iterable<String> local) {
  var selected = 'docx';
  return showModalBottomSheet<String>(
    context: context,
    useSafeArea: true,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (context) => StatefulBuilder(
      builder: (context, refresh) {
        final scheme = Theme.of(context).colorScheme;
        return SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text('Chọn định dạng', style: Theme.of(context).textTheme.titleLarge),
                const SizedBox(height: 12),
                for (final entry in _formats.entries)
                  ListTile(
                    selected: selected == entry.key,
                    selectedTileColor: scheme.primaryContainer,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                    leading: Icon(entry.value.$3),
                    title: Text(entry.value.$1),
                    subtitle: Text(entry.value.$2 + (local.contains(entry.key) ? ' · Có sẵn' : '')),
                    trailing: Icon(selected == entry.key ? Icons.check_circle : Icons.circle_outlined),
                    onTap: () => refresh(() => selected = entry.key),
                  ),
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: Text(
                    const {'pdf', 'png', 'jpg'}.contains(selected)
                        ? 'Ảnh được làm nét bằng NAFNet M4. Ảnh gốc được giữ riêng.${selected == 'pdf' ? ' Chữ do VietOCR đọc có thể sai nên tìm kiếm chưa tuyệt đối.' : ''}'
                        : 'Nội dung trích xuất bằng VietOCR.',
                  ),
                ),
                FilledButton.icon(
                  onPressed: () => Navigator.pop(context, selected),
                  icon: const Icon(Icons.folder_open),
                  label: const Text('Chọn nơi lưu'),
                ),
              ],
            ),
          ),
        );
      },
    ),
  );
}

Future<String?> requestTitle(BuildContext context, String initial) async {
  final form = GlobalKey<FormState>();
  var title = initial;
  return showDialog<String>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: const Text('Lưu tài liệu'),
      scrollable: true,
      content: Form(
        key: form,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextFormField(
              initialValue: initial,
              autofocus: true,
              maxLength: 64,
              decoration: const InputDecoration(labelText: 'Tên tài liệu'),
              onChanged: (text) => title = text.trim(),
              validator: ScanStore.validateTitle,
            ),
            const Text(
              'Lưu ảnh gốc, văn bản, khung chữ và các tệp đã tạo trên thiết bị để mở lại khi ngoại tuyến.',
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialog), child: const Text('Hủy')),
        FilledButton(
          onPressed: () {
            if (form.currentState!.validate()) Navigator.pop(dialog, title);
          },
          child: const Text('Lưu trên thiết bị'),
        ),
      ],
    ),
  );
}

Future<bool> confirmAction(
  BuildContext context,
  String title,
  String message,
  String action, {
  String dismiss = 'Quay lại',
}) async =>
    await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        title: Text(title),
        content: Text(message),
        scrollable: true,
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialog, false), child: Text(dismiss)),
          FilledButton(onPressed: () => Navigator.pop(dialog, true), child: Text(action)),
        ],
      ),
    ) ??
    false;
