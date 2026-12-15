import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';

import '../api/client.dart';
import '../jobs/job_repository.dart';

part 'scan_manifest.dart';

class ScanStoreException implements Exception {
  const ScanStoreException(this.message);
  final String message;
  @override
  String toString() => message;
}

class ScanSummary {
  const ScanSummary({required this.id, required this.title, required this.createdAt, required this.formats});
  final String id, title;
  final DateTime createdAt;
  final List<String> formats;

  bool get expired => !DateTime.now().isBefore(createdAt.add(const Duration(hours: 24)));
}

class SavedScan extends ScanSummary {
  const SavedScan({
    required super.id,
    required super.title,
    required super.createdAt,
    required super.formats,
    required this.documentId,
    required this.revisionId,
    required this.pages,
    required this.state,
    required this.files,
    this.isPartial = false,
  });
  final String documentId, revisionId;
  final bool isPartial;
  final List<PageImage> pages;
  final JobViewState state;
  final Map<String, String> files;
}

const _formats = {'docx', 'md', 'png', 'jpg', 'pdf'};
final _localId = RegExp(r'^[a-f0-9]{32}$');
const _unreadable = ScanStoreException('Không đọc được tài liệu. Tệp có thể bị thiếu hoặc hỏng.');

Future<bool> _regular(File file) async =>
    await FileSystemEntity.type(file.path, followLinks: false) == FileSystemEntityType.file;

/// The UI never supplies a path component for a library entry. The manifest
/// refers to formats and page indices only; it cannot redirect reads elsewhere.
class ScanStore {
  ScanStore({Directory? root}) : _root = root;
  final Directory? _root;
  static const _channel = MethodChannel('vn.pbl6.docscan/export');
  static final _invalid = RegExp(r'[<>:"/\\|?*\x00-\x1f\x7f]');

  static String? validateTitle(String? value) {
    final name = value?.trim() ?? '';
    if (name.isEmpty) return 'Nhập tên tài liệu.';
    if (name.runes.length > 64 || utf8.encode(name).length > 240) return 'Tên tài liệu quá dài.';
    if (_invalid.hasMatch(name) || name.endsWith('.')) return 'Tên tài liệu không hợp lệ.';
    return null;
  }

  static String _title(String value) {
    final error = validateTitle(value);
    if (error != null) throw ScanStoreException(error);
    return value.trim();
  }

  Future<Directory> _base() async {
    final root = _root ?? await getApplicationDocumentsDirectory();
    final base = Directory('${root.path}/scan-library');
    await base.create(recursive: true);
    if (await FileSystemEntity.type(base.path, followLinks: false) != FileSystemEntityType.directory) {
      throw _unreadable;
    }
    return base;
  }

  Future<Directory> _existing(String id) async {
    if (!_localId.hasMatch(id)) throw _unreadable;
    final dir = Directory('${(await _base()).path}/$id');
    if (await FileSystemEntity.type(dir.path, followLinks: false) != FileSystemEntityType.directory) {
      throw _unreadable;
    }
    return dir;
  }

  Future<File> _source(String path, String format) async {
    if (!_formats.contains(format) || !path.endsWith('.$format')) throw _unreadable;
    final file = File(path);
    if (!await _regular(file) || await file.length() == 0) throw _unreadable;
    final absolute = await file.resolveSymbolicLinks();
    final roots = _root == null
        ? [await getApplicationDocumentsDirectory(), await getTemporaryDirectory()]
        : [_root];
    for (final dir in roots) {
      final base = await dir.resolveSymbolicLinks();
      if (absolute.startsWith('$base${Platform.pathSeparator}')) return File(absolute);
    }
    throw _unreadable;
  }

  Future<T> _guard<T>(Future<T> Function() action) async {
    try {
      return await action();
    } on ScanStoreException {
      rethrow;
    } on FileSystemException {
      throw const ScanStoreException('Không truy cập được tệp. Hãy kiểm tra dung lượng và thử lại.');
    } on PlatformException {
      throw const ScanStoreException('Không ghi được tệp. Kiểm tra quyền và dung lượng ở nơi lưu.');
    } on MissingPluginException {
      throw const ScanStoreException('Thiết bị này chưa hỗ trợ chọn nơi lưu.');
    } on FormatException {
      throw _unreadable;
    } on TypeError {
      throw _unreadable;
    }
  }

  // Serialize manifest updates across screens sharing this isolate. In particular,
  // a rename must not drop an export that just finished downloading.
  static Future<void> _pending = Future.value();
  Future<T> _write<T>(Future<T> Function() action) {
    final next = _pending.then((_) => _guard(action));
    _pending = next.then<void>((_) {}, onError: (Object _) {});
    return next;
  }

  Future<List<ScanSummary>> list() => _guard(() async {
    final entries = <ScanSummary>[];
    await for (final entity in (await _base()).list(followLinks: false)) {
      if (entity is! Directory) continue;
      final id = entity.path.split(Platform.pathSeparator).last;
      if (!_localId.hasMatch(id)) continue;
      try {
        final data = await _guard(() => _readManifest(entity));
        entries.add(await _summary(entity, id, data));
      } on ScanStoreException {
        // Keep a damaged record visible and deletable, without losing the rest of the list.
        entries.add(
          ScanSummary(
            id: id,
            title: 'Tài liệu không đọc được',
            createdAt: (await entity.stat()).modified,
            formats: const [],
          ),
        );
      }
    }
    return entries..sort((a, b) => b.createdAt.compareTo(a.createdAt));
  });

  Future<SavedScan> open(String id) => _guard(() async {
    final dir = await _existing(id);
    final data = await _readManifest(dir);
    return _restore(dir, await _summary(dir, id, data), data);
  });

  Future<SavedScan> save({
    required String title,
    required List<PageImage> pages,
    required JobViewState state,
    required Map<String, String> files,
    required String documentId,
    required String revisionId,
    DateTime? createdAt,
    bool isPartial = false,
  }) => _write(() async {
    final data = _manifest(
      _title(title),
      pages,
      state,
      files.keys.toList(),
      documentId,
      revisionId,
      createdAt ?? DateTime.now(),
      isPartial,
    );
    final base = await _base();
    final random = Random.secure();
    final id = List.generate(32, (_) => random.nextInt(16).toRadixString(16)).join();
    final stage = await base.createTemp('.saving-');
    try {
      for (var i = 0; i < pages.length; i++) {
        await File('${stage.path}/page-$i').writeAsBytes(pages[i].bytes, flush: true);
      }
      for (final entry in files.entries) {
        final file = await _source(entry.value, entry.key);
        await file.copy('${stage.path}/saved.${entry.key}');
      }
      await _commit(stage, data);
      await stage.rename('${base.path}/$id');
    } finally {
      if (await stage.exists()) await stage.delete(recursive: true);
    }
    return open(id);
  });

  Future<void> rename(String id, String title) => _write(() async {
    final dir = await _existing(id);
    final data = await _readManifest(dir);
    await _commit(dir, {...data, 'title': _title(title)});
  });

  Future<void> delete(String id) => _write(() async {
    final dir = await _existing(id);
    await dir.delete(recursive: true);
  });

  Future<SavedScan> addFile(String id, String format, String path) => _write(() async {
    if (!_formats.contains(format)) throw _unreadable;
    final dir = await _existing(id);
    final data = await _readManifest(dir);
    final destination = File('${dir.path}/saved.$format');
    final available = List<String>.from(data['formats']);
    if (!await _regular(destination)) {
      final input = await _source(path, format);
      final stage = await dir.createTemp('.export-');
      try {
        final temp = await input.copy('${stage.path}/copy');
        await temp.rename(destination.path);
      } finally {
        await stage.delete(recursive: true);
      }
    }
    if (!available.contains(format)) {
      await _commit(dir, {
        ...data,
        'formats': [...available, format],
      });
    }
    return open(id);
  });

  /// false means the user dismissed Android's system document picker.
  Future<bool> exportCopy(String path, String suggestedName) => _guard(() async {
    final dot = suggestedName.lastIndexOf('.');
    if (dot <= 0) throw _unreadable;
    final name = _title(suggestedName.substring(0, dot));
    final format = suggestedName.substring(dot + 1);
    final input = await _source(path, format);
    final result = await _channel.invokeMethod<bool>('saveCopy', {
      'name': '$name.$format',
      'path': input.path,
    });
    if (result == null) throw const ScanStoreException('Chưa xác nhận được tệp đã lưu.');
    return result;
  });
}
