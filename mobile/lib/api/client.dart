// Client for the F03 server /api/v1 (specs/003-scan-to-word/contracts/api-v1-subset.md).
// The device bearer token is kept in secure storage; errors arrive as application/problem+json.
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

class ApiProblem implements Exception {
  ApiProblem(this.status, this.code, this.detail);
  final int status;
  final String code;
  final String detail;
  @override
  String toString() => 'ApiProblem($status $code)';
}

abstract class TokenStore {
  Future<String?> read();
  Future<void> write(String? token);
}

class SecureTokenStore implements TokenStore {
  SecureTokenStore([FlutterSecureStorage? storage]) : _storage = storage ?? const FlutterSecureStorage();
  final FlutterSecureStorage _storage;
  static const _key = 'device_token';
  @override
  Future<String?> read() => _storage.read(key: _key);
  @override
  Future<void> write(String? token) =>
      token == null ? _storage.delete(key: _key) : _storage.write(key: _key, value: token);
}

String newIdempotencyKey() {
  final random = Random.secure();
  return List.generate(24, (_) => random.nextInt(16).toRadixString(16)).join();
}

class JobInfo {
  JobInfo.fromJson(Map<String, dynamic> j)
      : id = j['id'] as String,
        kind = j['kind'] as String,
        status = j['status'] as String,
        progress = j['progress'] as int,
        warnings = List<String>.from(j['warnings'] as List),
        revisionId = j['revision_id'] as String?,
        outputId = j['output_id'] as String?,
        errorCode = j['error_code'] as String?;
  final String id, kind, status;
  final int progress;
  final List<String> warnings;
  final String? revisionId, outputId, errorCode;
  bool get finished => const {'SUCCEEDED', 'PARTIAL', 'FAILED', 'CANCELLED'}.contains(status);
}

class LowConfidenceLine {
  LowConfidenceLine.fromJson(Map<String, dynamic> j)
      : pageIndex = j['page_index'] as int,
        lineId = j['line_id'] as String,
        text = j['text'] as String,
        confidence = (j['confidence'] as num?)?.toDouble();
  final int pageIndex;
  final String lineId, text;
  final double? confidence;
}

class RecognizedLine {
  RecognizedLine.fromJson(Map<String, dynamic> j)
      : pageIndex = j['page_index'] as int? ?? 0,
        lineId = j['line_id'] as String? ?? '',
        text = j['text'] as String? ?? '',
        confidence = _score(j['confidence']),
        paragraph = j['paragraph'] as String?,
        keepLine = j['keep_line'] == true,
        bbox = _box(j['bbox']),
        pageWidth = (j['page_width'] as num?)?.toDouble(),
        pageHeight = (j['page_height'] as num?)?.toDouble(),
        sourceWidth = _dimension(j['source_width']),
        sourceHeight = _dimension(j['source_height']),
        sourcePolygon = _polygon(j);

  final int pageIndex;
  final String lineId;
  final String text;
  final double? confidence;
  final String? paragraph; // lines Word joins share it; null from an older server and in table cells
  final bool keepLine; // code: keep the break after this line
  final List<double> bbox;
  final double? pageWidth;
  final double? pageHeight;

  // These describe the upright, uncropped upload. bbox always belongs to the rectified page.
  final int? sourceWidth;
  final int? sourceHeight;
  final List<List<double>> sourcePolygon;

  static int? _dimension(Object? value) => value is int && value > 0 ? value : null;

  static double? _score(Object? value) =>
      value is num && value >= 0 && value <= 1 ? value.toDouble() : null;

  static List<double> _box(Object? box) {
    if (box is! List || box.length != 4 || box.any((v) => v is! num || !v.isFinite)) return const [];
    return List.unmodifiable(box.cast<num>().map((v) => v.toDouble()));
  }

  static List<List<double>> _polygon(Map<String, dynamic> json) {
    final w = _dimension(json['source_width']);
    final h = _dimension(json['source_height']);
    final points = json['source_polygon'];
    if (w == null || h == null || points is! List || points.length < 4 || points.length > 256) return const [];
    final result = <List<double>>[];
    for (final point in points) {
      if (point is! List || point.length != 2) return const [];
      final x = point[0], y = point[1];
      if (x is! num || !x.isFinite || x < 0 || x > w - 1 || y is! num || !y.isFinite || y < 0 || y > h - 1) {
        return const [];
      }
      result.add(List<double>.unmodifiable([x.toDouble(), y.toDouble()]));
    }
    return List.unmodifiable(result);
  }

  Map<String, dynamic> toJson() => {
    'page_index': pageIndex, 'line_id': lineId, 'text': text, 'confidence': confidence,
    'bbox': bbox, 'page_width': pageWidth, 'page_height': pageHeight,
    if (sourcePolygon.isNotEmpty) ...{
      'source_width': sourceWidth, 'source_height': sourceHeight, 'source_polygon': sourcePolygon,
    },
  };
}

class TableCellBlock {
  TableCellBlock.fromJson(Map<String, dynamic> j)
      : row = j['row'] as int,
        col = j['col'] as int,
        rowspan = j['rowspan'] as int,
        colspan = j['colspan'] as int,
        header = j['header'] as bool,
        text = j['text'] as String,
        lineIds = List<String>.from(j['line_ids'] as List);
  final int row, col, rowspan, colspan;
  final bool header;
  final String text;
  final List<String> lineIds;

  Map<String, dynamic> toJson() => {
    'row': row, 'col': col, 'rowspan': rowspan, 'colspan': colspan, 'header': header, 'text': text,
    'line_ids': lineIds,
  };
}

/// A table as the Word export lays it out (column widths in pt at [fontPt]).
class TableBlock {
  TableBlock.fromJson(Map<String, dynamic> j)
      : pageIndex = j['page_index'] as int,
        rows = j['rows'] as int,
        cols = j['cols'] as int,
        fontPt = j['font_pt'] as num,
        colWidths = List<num>.from(j['col_widths'] as List),
        cells = [for (final c in j['cells'] as List) TableCellBlock.fromJson(Map<String, dynamic>.from(c as Map))];
  final int pageIndex, rows, cols;
  final num fontPt;
  final List<num> colWidths;
  final List<TableCellBlock> cells;

  /// Null for a table that cannot be drawn; its lines are then listed as plain text.
  static TableBlock? tryParse(Object? json) {
    try {
      final t = TableBlock.fromJson(Map<String, dynamic>.from(json as Map));
      final drawable = t.rows >= 1 && t.rows <= 500 && t.cols >= 1 && t.cols <= 100 && t.fontPt > 0 &&
          t.colWidths.length == t.cols && t.colWidths.every((w) => w > 0 && w.isFinite) &&
          t.cells.every((c) => c.row >= 0 && c.col >= 0 && c.rowspan >= 1 && c.colspan >= 1 &&
              c.row + c.rowspan <= t.rows && c.col + c.colspan <= t.cols);
      return drawable ? t : null;
    } on TypeError {
      return null;
    }
  }

  Map<String, dynamic> toJson() => {
    'page_index': pageIndex, 'rows': rows, 'cols': cols, 'font_pt': fontPt, 'col_widths': colWidths,
    'cells': [for (final c in cells) c.toJson()],
  };

  static List<TableBlock> listFrom(Object? json) =>
      [for (final item in (json as List? ?? const [])) if (tryParse(item) case final table?) table];
}

class ExportInfo {
  ExportInfo.fromJson(Map<String, dynamic> j)
      : id = j['id'] as String,
        format = j['format'] as String,
        sha256 = j['sha256'] as String,
        warnings = List<String>.from(j['warnings'] as List),
        elapsedSeconds = ((j['diagnostics'] as Map?)?['elapsed_seconds'] as num?)?.toDouble(),
        lowConfidence = [
          for (final line in ((j['diagnostics'] as Map?)?['low_confidence_lines'] as List? ?? const []))
            LowConfidenceLine.fromJson(Map<String, dynamic>.from(line as Map))
        ],
        recognizedLines = [
          for (final line in ((j['diagnostics'] as Map?)?['recognized_lines'] as List? ?? const []))
            RecognizedLine.fromJson(Map<String, dynamic>.from(line as Map))
        ],
        tables = TableBlock.listFrom((j['diagnostics'] as Map?)?['tables']);
  final String id, format, sha256;
  final List<String> warnings;
  final double? elapsedSeconds;
  final List<LowConfidenceLine> lowConfidence;
  final List<RecognizedLine> recognizedLines;
  final List<TableBlock> tables;
}

/// Server quality report (operation 6, openapi `Quality`).
class QualityInfo {
  QualityInfo({required this.pageId, required this.status, required this.flags, required this.severity});
  factory QualityInfo.fromJson(Map<String, dynamic> j) => QualityInfo(
      pageId: j['page_id'] as String,
      status: j['status'] as String,
      flags: [for (final f in (j['flags'] as List? ?? const [])) f as String],
      severity: j['severity'] as String? ?? 'unknown');
  final String pageId;
  final String status;
  final List<String> flags;
  final String severity;
  bool get ready => status == 'ready';
}

/// One uploaded page and what preprocessing did to it (null/empty until it has been processed).
class PageInfo {
  PageInfo.fromJson(Map<String, dynamic> json)
      : id = json['id'] as String,
        cornersSource = (json['processing'] as Map?)?['corners_source'] as String?,
        dewarp = (json['processing'] as Map?)?['dewarp'] as String?,
        rotation = (json['processing'] as Map?)?['rotation'] as int? ?? 0,
        qualityFlags = [...((json['processing'] as Map?)?['quality_flags'] as List? ?? const []).cast<String>()];
  final String id;
  final String? cornersSource, dewarp;
  final int rotation;
  final List<String> qualityFlags;
}

class ScanApi {
  ScanApi({required Uri baseUrl, required this.client, required this.tokens,
      this.requestTimeout = const Duration(minutes: 2)})
      : _baseUrl = baseUrl;
  final Duration requestTimeout;
  Uri _baseUrl;
  Uri get baseUrl => _baseUrl;
  final http.Client client;
  final TokenStore tokens;

  /// Updates the server base URL and clears any cached device token if the server changed.
  Future<void> setBaseUrl(Uri url) async {
    if (_baseUrl == url) return;
    _baseUrl = url;
    await tokens.write(null);
  }

  Uri _url(String path) => _baseUrl.replace(path: '${_baseUrl.path}$path');

  Future<String> _token() async {
    final existing = await tokens.read();
    if (existing != null) return existing;
    final response = await client.post(_url('/auth/device'),
        headers: {'content-type': 'application/json'}, body: jsonEncode({'device_label': 'docscan'}));
    final body = _decode(response, 201) as Map<String, dynamic>;
    final token = body['token'] as String;
    await tokens.write(token);
    return token;
  }

  Object? _decode(http.Response response, int expected) {
    if (response.statusCode == expected) {
      return response.bodyBytes.isEmpty ? null : jsonDecode(utf8.decode(response.bodyBytes));
    }
    try {
      final p = jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>;
      throw ApiProblem(response.statusCode, p['code'] as String? ?? 'UNKNOWN', p['detail'] as String? ?? '');
    } on FormatException {
      throw ApiProblem(response.statusCode, 'UNKNOWN', 'Máy chủ trả lời không hợp lệ.');
    }
  }

  /// Sends with the device token; on 401 the token is dropped and a new one is requested once.
  Future<http.Response> _send(Future<http.Response> Function(Map<String, String> auth) call, {Duration? timeout}) =>
      _authorized(call).timeout(timeout ?? requestTimeout, onTimeout: () =>
        throw ApiProblem(408, 'TIMEOUT', 'Máy chủ chưa phản hồi. Hãy thử lại.'));

  Future<http.Response> _authorized(Future<http.Response> Function(Map<String, String> auth) call) async {
    var response = await call({'Authorization': 'Bearer ${await _token()}'});
    if (response.statusCode == 401) {
      await tokens.write(null);
      response = await call({'Authorization': 'Bearer ${await _token()}'});
    }
    return response;
  }

  Future<Map<String, dynamic>> _json(String method, String path, int expected,
      {Object? body, String? idempotencyKey}) async {
    final response = await _send((auth) {
      final request = http.Request(method, _url(path))
        ..headers.addAll({...auth, 'content-type': 'application/json'});
      if (idempotencyKey != null) request.headers['Idempotency-Key'] = idempotencyKey;
      if (body != null) request.bodyBytes = utf8.encode(jsonEncode(body));
      return client.send(request).then(http.Response.fromStream);
    });
    return _decode(response, expected) as Map<String, dynamic>;
  }

  Future<String> createDocument(String title) async =>
      (await _json('POST', '/documents', 201, body: {'title': title, 'locale': 'vi-VN'}))['id'] as String;

  Future<List<String>> uploadPage(String documentId, Uint8List bytes, String filename, String mime,
      {required String idempotencyKey}) async {
    final response = await _send((auth) {
      final request = http.MultipartRequest('POST', _url('/documents/$documentId/sources'))
        ..headers.addAll({...auth, 'Idempotency-Key': idempotencyKey})
        ..files.add(http.MultipartFile.fromBytes('files', bytes, filename: filename,
            contentType: http.MediaType.parse(mime)));
      return client.send(request).then(http.Response.fromStream);
    });
    final body = _decode(response, 201) as Map<String, dynamic>;
    return [for (final p in body['pages'] as List) (p as Map)['id'] as String];
  }

  /// Operation 5: corners in ORIGINAL image pixels, TL-TR-BR-BL (null = let the server find them), rotation clockwise.
  /// T099: [outline] = 4 edges of points (top tl->tr, right, bottom, left) whose ends are [corners]; the server
  /// then cuts along the curve. Left out when null (the quad contract).
  Future<Map<String, dynamic>> setPrepare(String documentId, String pageId,
          {required List<List<double>>? corners, List<List<List<double>>>? outline, int rotation = 0}) =>
      _json('PATCH', '/documents/$documentId/pages/$pageId/prepare', 200,
          body: {'rotation': rotation, 'corners': corners, if (outline != null) 'outline': outline});

  /// Operation 6 (POST): queue the server-side quality check (FR-003).
  Future<JobInfo> requestQuality(String documentId, String pageId) async =>
      JobInfo.fromJson(await _json('POST', '/documents/$documentId/pages/$pageId/quality', 202));

  /// Operation 6 (GET): pending until the quality job has run.
  Future<QualityInfo> getQuality(String documentId, String pageId) async =>
      QualityInfo.fromJson(await _json('GET', '/documents/$documentId/pages/$pageId/quality', 200));

  Future<JobInfo> createJob(String documentId, {required String idempotencyKey, bool useEnhanced = false}) async => JobInfo.fromJson(
      await _json('POST', '/documents/$documentId/jobs', 202,
          body: {'profile_id': 'auto-v1', if (useEnhanced) 'use_enhanced': true}, idempotencyKey: idempotencyKey));

  Future<JobInfo> getJob(String jobId) async => JobInfo.fromJson(await _json('GET', '/jobs/$jobId', 200));

  Future<JobInfo> cancelJob(String jobId) async => JobInfo.fromJson(await _json('POST', '/jobs/$jobId/cancel', 202));

  Future<JobInfo> retryJob(String jobId, {required String idempotencyKey}) async => JobInfo.fromJson(
      await _json('POST', '/jobs/$jobId/retry', 202, body: {'failed_pages_only': true}, idempotencyKey: idempotencyKey));

  Future<JobInfo> createExport(String documentId, String revisionId,
      {required String format, String mode = 'editable', String? pdfKind, required String idempotencyKey,
      bool allowPartial = false}) async => JobInfo.fromJson(await _json('POST', '/documents/$documentId/exports', 202,
      body: {'revision_id': revisionId, 'format': format, 'mode': mode, 'pdf_kind': pdfKind,
        'allow_partial': allowPartial, 'include_unreviewed': true},
      idempotencyKey: idempotencyKey));

  Future<JobInfo> createDocxExport(String documentId, String revisionId, {required String idempotencyKey,
      bool allowPartial = false}) => createExport(documentId, revisionId, format: 'docx', mode: 'editable',
      pdfKind: null, idempotencyKey: idempotencyKey, allowPartial: allowPartial);

  /// Image PDF of the flattened pages after the server's scan enhancement (raster only; the app exports searchable PDFs).
  Future<JobInfo> createScanPdfExport(String documentId, String revisionId, {required String idempotencyKey,
      bool allowPartial = false}) => createExport(documentId, revisionId, format: 'pdf', mode: 'editable',
      pdfKind: 'image', idempotencyKey: idempotencyKey, allowPartial: allowPartial);

  Future<List<PageInfo>> listPages(String documentId) async {
    final url = _url('/documents/$documentId/pages').replace(queryParameters: {'limit': '100'});
    final response = await _send((auth) => client.get(url, headers: auth));
    final body = _decode(response, 200) as Map<String, dynamic>;
    return [for (final p in body['items'] as List) PageInfo.fromJson(p as Map<String, dynamic>)];
  }

  /// [stage] 'processed' (cut, flattened, turned) or 'enhanced' (scan enhancement; the server computes it on the
  /// first request, which can take minutes on a CPU).
  Future<Uint8List> pageImage(String documentId, String pageId, String stage) async {
    final response = await _send(
        (auth) => client.get(_url('/documents/$documentId/pages/$pageId/images/$stage'), headers: auth),
        timeout: const Duration(minutes: 10));
    if (response.statusCode != 200) _decode(response, 200);
    return response.bodyBytes;
  }

  Future<ExportInfo> getExport(String exportId) async =>
      ExportInfo.fromJson(await _json('GET', '/exports/$exportId', 200));

  Future<Uint8List> download(String exportId) async {
    final response = await _send((auth) => client.get(_url('/exports/$exportId/download'), headers: auth));
    if (response.statusCode != 200) _decode(response, 200);
    return response.bodyBytes;
  }
}
