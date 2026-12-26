import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Stores the configurable F03 server base URL across app restarts.
abstract class ServerUrlStore {
  Future<String?> read();
  Future<void> write(String? url);
}

class SecureServerUrlStore implements ServerUrlStore {
  SecureServerUrlStore([FlutterSecureStorage? storage])
      : _storage = storage ?? const FlutterSecureStorage();
  final FlutterSecureStorage _storage;
  static const _key = 'server_base_url';

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String? url) =>
      url == null ? _storage.delete(key: _key) : _storage.write(key: _key, value: url);
}

/// Parses and normalizes a user-supplied HTTP/HTTPS server URL.
/// Returns `null` if the input is not a valid absolute `http`/`https` URL.
Uri? normalizeServerBaseUrl(String raw) {
  var text = raw.trim();
  if (text.isEmpty) return null;
  if (!text.contains('://')) {
    text = 'http://$text';
  }
  while (text.endsWith('/') && text.length > 'https://'.length) {
    text = text.substring(0, text.length - 1);
  }
  final uri = Uri.tryParse(text);
  if (uri == null || !uri.hasScheme || (uri.scheme != 'http' && uri.scheme != 'https')) {
    return null;
  }
  if (uri.host.isEmpty) return null;
  final path = (uri.path.isEmpty || uri.path == '/') ? '/api/v1' : uri.path;
  return uri.replace(path: path);
}

/// Shows a dialog allowing the user to configure or reset the server base URL.
Future<void> showServerUrlDialog(
  BuildContext context, {
  required Uri currentUrl,
  required Uri defaultUrl,
  required Future<void> Function(Uri url) onSave,
}) async {
  final controller = TextEditingController(text: currentUrl.toString());
  String? error;
  var saving = false;

  await showDialog<void>(
    context: context,
    builder: (dialogContext) => StatefulBuilder(
      builder: (context, setState) {
        Future<void> submit() async {
          final parsed = normalizeServerBaseUrl(controller.text);
          if (parsed == null) {
            setState(() => error = 'URL không hợp lệ. Ví dụ: http://192.168.1.10:8000/api/v1');
            return;
          }
          setState(() {
            saving = true;
            error = null;
          });
          await onSave(parsed);
          if (dialogContext.mounted) Navigator.of(dialogContext).pop();
        }

        return AlertDialog(
          title: const Text('Cấu hình máy chủ'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: controller,
                keyboardType: TextInputType.url,
                autocorrect: false,
                autofocus: true,
                enabled: !saving,
                decoration: InputDecoration(
                  labelText: 'Địa chỉ API server',
                  hintText: 'http://192.168.1.10:8000/api/v1',
                  helperText: 'Tự thêm http:// và /api/v1 nếu bỏ trống.',
                  helperMaxLines: 2,
                  errorText: error,
                  border: const OutlineInputBorder(),
                ),
                onSubmitted: (_) => submit(),
              ),
              const SizedBox(height: 8),
              Text(
                'Mặc định: $defaultUrl',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: saving
                  ? null
                  : () {
                      controller.text = defaultUrl.toString();
                      setState(() => error = null);
                    },
              child: const Text('Mặc định'),
            ),
            TextButton(
              onPressed: saving ? null : () => Navigator.of(dialogContext).pop(),
              child: const Text('Hủy'),
            ),
            FilledButton(
              onPressed: saving ? null : submit,
              child: const Text('Lưu'),
            ),
          ],
        );
      },
    ),
  );
  controller.dispose();
}
