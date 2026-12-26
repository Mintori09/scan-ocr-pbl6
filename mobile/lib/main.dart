// F03 scan app. Server address: --dart-define=SCAN_API_BASE=https://<gpu-server>/api/v1 (HTTPS in production).
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

import 'api/client.dart';
import 'api/server_config.dart';
import 'capture/capture_screen.dart';
import 'jobs/job_repository.dart';
import 'jobs/job_screen.dart';
import 'jobs/pending_job.dart';
import 'library/scan_store.dart';
import 'theme/app_theme.dart';

const apiBase = String.fromEnvironment('SCAN_API_BASE', defaultValue: 'http://10.0.2.2:8000/api/v1');

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final defaultUrl = Uri.parse(apiBase);
  final serverStore = SecureServerUrlStore();
  final saved = await serverStore.read();
  final initialUrl = (saved == null ? null : normalizeServerBaseUrl(saved)) ?? defaultUrl;
  runApp(
    DocScanApp(
      api: ScanApi(baseUrl: initialUrl, client: http.Client(), tokens: SecureTokenStore()),
      serverStore: serverStore,
      defaultUrl: defaultUrl,
    ),
  );
}

class DocScanApp extends StatelessWidget {
  const DocScanApp({super.key, required this.api, this.serverStore, this.defaultUrl});
  final ScanApi api;
  final ServerUrlStore? serverStore;
  final Uri? defaultUrl;

  Future<void> _open(
    BuildContext context,
    ScanStore store,
    List<PageImage> pages, {
    SavedScan? saved,
    bool export = false,
    PendingJob? resume,
  }) async {
    Directory? session;
    var closed = false;
    Future<String> stage(String name, List<int> bytes) async {
      if (closed || !RegExp(r'^scan-[0-9a-fA-F-]{36}\.(docx|md|png|jpg|pdf)$').hasMatch(name)) {
        throw const ScanStoreException('Không thể tạo tệp tạm.');
      }
      session ??= await (await getTemporaryDirectory()).createTemp('docscan-');
      final file = File('${session!.path}/$name');
      await file.writeAsBytes(bytes, flush: true);
      return file.path;
    }

    // A new or resumed document is kept on disk until it is processed, cancelled or retaken (T068).
    var pending = saved == null ? PendingStore() : null;
    try {
      if (pending != null && resume == null) await pending.start(pages);
    } on FileSystemException {
      pending = null;                               // no room to keep it: process without resume support
    }
    if (!context.mounted) return;
    final repository = JobRepository(api: api, save: stage,
        checkpoint: pending?.update);
    if (resume != null) repository.restore(resume.snapshot);
    Object? result;
    try {
      result = await Navigator.of(context).push<Object>(
        MaterialPageRoute(
          builder: (_) => JobScreen(
            repository: repository,
            pages: pages,
            store: store,
            saved: saved,
            autoExport: export,
            resume: resume != null,
            askEnhance: saved == null && resume == null,
          ),
        ),
      );
    } finally {
      if (pending != null &&
          (repository.revisionId != null || repository.cancelled || result == JobScreen.retakeResult)) {
        await pending.clear();
      }
      closed = true;
      final directory = session;
      if (directory != null && await directory.exists()) {
        await directory.delete(recursive: true);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final store = ScanStore();
    return MaterialApp(
      title: 'DocScan',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.light(),
      home: Builder(
        builder: (homeContext) => CaptureScreen(
          store: store,
          onSubmit: (context, pages) => _open(context, store, pages),
          onOpenSaved: (context, scan, export) =>
              _open(context, store, scan.pages, saved: scan, export: export),
          pending: PendingStore(),
          onResume: (context, job) => _open(context, store, job.pages, resume: job),
          onConfigureServer: () => showServerUrlDialog(
            homeContext,
            currentUrl: api.baseUrl,
            defaultUrl: defaultUrl ?? Uri.parse(apiBase),
            onSave: (url) async {
              await api.setBaseUrl(url);
              await serverStore?.write(url.toString());
              if (!homeContext.mounted) return;
              ScaffoldMessenger.of(homeContext).showSnackBar(
                SnackBar(content: Text('Đã lưu máy chủ: $url')),
              );
            },
          ),
        ),
      ),
    );
  }
}
