// F03 scan app. Server address: --dart-define=SCAN_API_BASE=https://<gpu-server>/api/v1 (HTTPS in production).
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

import 'api/client.dart';
import 'capture/capture_screen.dart';
import 'jobs/job_repository.dart';
import 'jobs/job_screen.dart';
import 'theme/app_theme.dart';

const apiBase = String.fromEnvironment('SCAN_API_BASE', defaultValue: 'http://10.0.2.2:8000/api/v1');

void main() {
  runApp(DocScanApp(api: ScanApi(baseUrl: Uri.parse(apiBase), client: http.Client(), tokens: SecureTokenStore())));
}

Future<String> saveToDocuments(String name, List<int> bytes) async {
  final folder = await getApplicationDocumentsDirectory();
  final file = File('${folder.path}${Platform.pathSeparator}$name');
  await file.writeAsBytes(bytes, flush: true);
  return file.path;
}

class DocScanApp extends StatelessWidget {
  const DocScanApp({super.key, required this.api});
  final ScanApi api;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'DocScan',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.light(),
      home: CaptureScreen(
        onSubmit: (context, pages) => Navigator.of(context).push(MaterialPageRoute<void>(
          builder: (_) => JobScreen(repository: JobRepository(api: api, save: saveToDocuments), pages: pages),
        )),
      ),
    );
  }
}
