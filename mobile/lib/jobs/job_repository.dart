// Upload -> corners (op 5) -> server quality check (op 6, FR-003) -> process -> export DOCX -> download, with
// idempotency keys kept for resends (edge case: network loss). A quality warning pauses before processing so the
// user can retake the photo or go on (T048).
import 'dart:async';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../api/client.dart';

class PageImage {
  PageImage(this.bytes, this.mime, this.name, {this.corners, this.outline, this.preview, this.rotation = 0});
  final int rotation;

  /// The original photo, uploaded as is (the server keeps it and rectifies with [corners]).
  final Uint8List bytes;
  final String mime;
  final String name;

  /// Page corners in [bytes] pixels, TL-TR-BR-BL; null = the server detects them.
  final List<List<double>>? corners;

  /// T099: the page outline (4 edges of points, top tl->tr, right, bottom, left) when the user bent an edge;
  /// its ends are [corners]. Null = cut the quad.
  final List<List<List<double>>>? outline;

  /// On-device rectified preview (JPEG) shown in the page grid; never uploaded.
  final Uint8List? preview;
}

/// Quality flags of one page, for the warning banner.
class PageQualityIssue {
  const PageQualityIssue(this.pageIndex, this.flags, this.severity);
  final int pageIndex;
  final List<String> flags;
  final String severity;
}

enum JobStage { uploading, checkingQuality, qualityReview, processing, exporting, done, failed, cancelled }

class JobViewState {
  const JobViewState(this.stage, {this.progress = 0, this.message, this.filePath, this.lowConfidence = const [],
      this.recognizedLines = const [], this.tables = const [], this.elapsedSeconds, this.warnings = const [], this.qualityIssues = const []});
  final JobStage stage;
  final int progress;
  final String? message;
  final String? filePath;
  final List<LowConfidenceLine> lowConfidence;
  final List<RecognizedLine> recognizedLines;
  final List<TableBlock> tables;
  final double? elapsedSeconds;
  final List<String> warnings;
  final List<PageQualityIssue> qualityIssues;
}

typedef SaveFile = Future<String> Function(String name, List<int> bytes);

const _networkMessage = 'Mất kết nối tới máy chủ. Ảnh vẫn được giữ trên máy; hãy bấm "Thử lại".';

class JobRepository {
  JobRepository({required this.api, required this.save, this.pollInterval = const Duration(seconds: 1), this.checkpoint});
  final ScanApi api;
  final SaveFile save;
  final Duration pollInterval;

  /// Called with [snapshot] whenever the request state changes, so it can be written to disk (T068).
  final void Function(Map<String, Object?> snapshot)? checkpoint;
  bool _cancelled = false;

  /// APP-FLOW-03: the user chose the enhancement, so the server reads that picture.
  bool useEnhanced = false;
  bool get cancelled => _cancelled;

  Map<String, Object?> snapshot() => {
    'documentId': _documentId,
    'jobId': _jobId,
    'jobKey': _jobKey,
    'revisionId': _revisionId,
    'qualityChecked': _qualityChecked,
    'useEnhanced': useEnhanced,
    'pageKeys': {for (final e in _pageKeys.entries) '${e.key}': e.value},
    'pageIds': {for (final e in _pageIds.entries) '${e.key}': e.value},
    'uploaded': _uploaded.toList(),
    'prepared': _prepared.toList(),
  };

  /// Continue from a [snapshot] written before the app stopped; then call [retry].
  void restore(Map<String, Object?> s) {
    _documentId = s['documentId'] as String?;
    _jobId = s['jobId'] as String?;
    _jobKey = s['jobKey'] as String?;
    _revisionId = s['revisionId'] as String?;
    _qualityChecked = s['qualityChecked'] as bool? ?? false;
    useEnhanced = s['useEnhanced'] as bool? ?? false;
    for (final e in ((s['pageKeys'] as Map?) ?? const {}).entries) {
      _pageKeys[int.parse(e.key as String)] = e.value as String;
    }
    for (final e in ((s['pageIds'] as Map?) ?? const {}).entries) {
      _pageIds[int.parse(e.key as String)] = e.value as String;
    }
    _uploaded.addAll([for (final i in (s['uploaded'] as List?) ?? const []) i as int]);
    _prepared.addAll([for (final i in (s['prepared'] as List?) ?? const []) i as int]);
  }

  void _save() => checkpoint?.call(snapshot());

  String? _documentId;
  String? _jobId;
  final _pageKeys = <int, String>{};
  final _uploaded = <int>{};
  final _pageIds = <int, String>{};
  final _prepared = <int>{};
  bool _qualityChecked = false;
  String? _jobKey;
  String? _revisionId;
  bool _partial = false;
  String? get documentId => _documentId;
  String? get revisionId => _revisionId;
  bool get isPartial => _partial;

  void resumeExport(String document, String revision, {required bool partial}) {
    _documentId = document;
    _revisionId = revision;
    _partial = partial;
  }

  /// Upload and prepare without reading, so the server's pictures of the pages can be shown first (APP-FLOW-02).
  /// [run] later skips what was already sent.
  Future<void> send(List<PageImage> pages, {String title = 'Bản quét'}) => _send(pages, title: title).drain<void>();

  Stream<JobViewState> _send(List<PageImage> pages, {String title = 'Bản quét'}) async* {
    yield const JobViewState(JobStage.uploading);
    if (_documentId == null) {
      _documentId = await api.createDocument(title);
      _save();
    }
    for (var i = 0; i < pages.length; i++) {
      if (_uploaded.contains(i)) continue;
      final page = pages[i];
      final key = _pageKeys.putIfAbsent(i, newIdempotencyKey);
      _save();                                    // the key is on disk before the request leaves
      final ids = await api.uploadPage(_documentId!, page.bytes, page.name, page.mime, idempotencyKey: key);
      _pageIds[i] = ids.single;
      _uploaded.add(i);
      _save();
      yield JobViewState(JobStage.uploading, progress: (10 * (i + 1) / pages.length).round());
    }
    for (var i = 0; i < pages.length; i++) {
      final page = pages[i];
      if (_prepared.contains(i) || (page.corners == null && page.rotation == 0)) continue;
      await api.setPrepare(_documentId!, _pageIds[i]!, corners: page.corners, outline: page.outline, rotation: page.rotation);
      _prepared.add(i);
      _save();
    }
  }

  /// Upload every page not yet uploaded (same keys on resend), then process and export.
  Stream<JobViewState> run(List<PageImage> pages, {String title = 'Bản quét'}) async* {
    try {
      await for (final state in _send(pages, title: title)) {
        yield state;
      }
      if (!_qualityChecked) {
        yield const JobViewState(JobStage.checkingQuality, progress: 15);
        final issues = await _checkQuality(pages.length);
        _qualityChecked = true;
        _save();
        if (issues.isNotEmpty) {
          yield JobViewState(JobStage.qualityReview, progress: 15, qualityIssues: issues);
          return;                                   // wait for proceed() or a retake
        }
      }
      await for (final state in _process()) {
        yield state;
      }
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail.isEmpty ? 'Lỗi máy chủ (${problem.code}).' : problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  /// The user saw the quality warning and chose to process anyway.
  Stream<JobViewState> proceed() async* {
    try {
      await for (final state in _process()) {
        yield state;
      }
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail.isEmpty ? 'Lỗi máy chủ (${problem.code}).' : problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  Stream<JobViewState> _process() async* {
    if (_jobKey == null) {
      _jobKey = newIdempotencyKey();
      _save();
    }
    final job = await api.createJob(_documentId!, idempotencyKey: _jobKey!, useEnhanced: useEnhanced);
    _jobId = job.id;
    _save();
    yield* _follow(job);
  }

  /// Server quality check of every uploaded page. A server without calibrated thresholds answers 503: the check is
  /// then skipped (the IR keeps its `quality_not_evaluated` warning); any other error stops the flow.
  Future<List<PageQualityIssue>> _checkQuality(int pageCount) async {
    final issues = <PageQualityIssue>[];
    for (var i = 0; i < pageCount; i++) {
      final pageId = _pageIds[i]!;
      try {
        await _waitFor(await api.requestQuality(_documentId!, pageId));
      } on ApiProblem catch (problem) {
        if (problem.status == 503) return const [];
        rethrow;
      }
      final quality = await api.getQuality(_documentId!, pageId);
      if (quality.ready && quality.flags.isNotEmpty) issues.add(PageQualityIssue(i, quality.flags, quality.severity));
    }
    return issues;
  }

  // `yield*` forwards a delegate's error past the try/catch around it, so errors from _process/_follow are re-yielded
  // with `await for` to reach the network-message handler below.

  /// Retry: a failed job gets a server-side retry; an interrupted upload resends with the same keys.
  Stream<JobViewState> retry(List<PageImage> pages) async* {
    if (_jobId == null) {
      yield* run(pages);
      return;
    }
    try {
      final current = await api.getJob(_jobId!);
      if (!const {'FAILED', 'CANCELLED'}.contains(current.status)) {
        await for (final state in _follow(current)) {
          yield state;
        }
        return;
      }
      final child = await api.retryJob(_jobId!, idempotencyKey: newIdempotencyKey());
      _jobId = child.id;
      _save();
      await for (final state in _follow(child)) {
        yield state;
      }
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  Future<void> cancel() async {
    _cancelled = true;
    if (_jobId != null) await api.cancelJob(_jobId!);
  }

  Stream<JobInfo> _poll(JobInfo job) async* {
    final watch = Stopwatch()..start();
    while (!job.finished) {
      if (watch.elapsed >= const Duration(minutes: 15)) {
        throw ApiProblem(408, 'POLL_TIMEOUT', 'Chưa nhận được kết quả. Hãy thử lại để kiểm tra tác vụ.');
      }
      await Future<void>.delayed(pollInterval);
      job = await api.getJob(job.id);
      yield job;
    }
  }

  Future<JobInfo> _waitFor(JobInfo job) async {
    await for (final event in _poll(job)) {
      job = event;
    }
    return job;
  }

  Stream<JobViewState> _follow(JobInfo job) async* {
    final sw = Stopwatch()..start();
    var progress = 15 + (job.progress.clamp(0, 100) * .75).round();
    yield JobViewState(JobStage.processing, progress: progress);
    await for (final event in _poll(job)) {
      job = event;
      progress = (15 + (job.progress * .75).round()).clamp(progress, 90);
      yield JobViewState(JobStage.processing, progress: progress);
    }
    if (job.status == 'CANCELLED') {
      yield const JobViewState(JobStage.cancelled, message: 'Đã hủy.');
      return;
    }
    if (job.status == 'FAILED' || job.revisionId == null) {
      yield JobViewState(JobStage.failed,
          message: job.warnings.isNotEmpty ? job.warnings.join('\n') : 'Xử lý thất bại. Hãy thử lại.');
      return;
    }
    _revisionId = job.revisionId;
    _partial = job.status == 'PARTIAL';
    _save();
    yield const JobViewState(JobStage.exporting, progress: 95);
    var export = await api.createDocxExport(_documentId!, job.revisionId!,
        idempotencyKey: newIdempotencyKey(), allowPartial: job.status == 'PARTIAL');
    export = await _waitFor(export);
    if (export.status != 'SUCCEEDED' || export.outputId == null) {
      yield const JobViewState(JobStage.failed, message: 'Không tạo được file Word. Hãy thử lại.');
      return;
    }
    final info = await api.getExport(export.outputId!);
    final bytes = await api.download(info.id);
    final path = await save('scan-${info.id}.docx', bytes);
    sw.stop();
    final elapsed = info.elapsedSeconds ?? (sw.elapsedMilliseconds / 1000.0);
    yield JobViewState(JobStage.done, progress: 100, filePath: path, lowConfidence: info.lowConfidence,
        recognizedLines: info.recognizedLines, tables: info.tables, elapsedSeconds: elapsed,
        warnings: [...job.warnings, ...info.warnings]);
  }

  /// Export and save the processed document in `format`: docx, md, png, jpg, or pdf (the scanned pages with an invisible text layer, US4). -> saved path.
  Future<String> exportAs(String format) async {
    if (!const {'docx', 'md', 'png', 'jpg', 'pdf'}.contains(format)) {
      throw ArgumentError.value(format, 'format');
    }
    if (_documentId == null || _revisionId == null) throw StateError('Chưa xử lý xong tài liệu.');
    final isPdf = format == 'pdf';
    final isImg = format == 'png' || format == 'jpg';
    var export = await api.createExport(_documentId!, _revisionId!,
        format: format,
        mode: isImg ? 'high_fidelity' : 'editable',
        pdfKind: isPdf ? 'searchable' : null,
        idempotencyKey: newIdempotencyKey(),
        allowPartial: _partial);
    export = await _waitFor(export);
    if (export.status != 'SUCCEEDED' || export.outputId == null) {
      throw StateError('Không tạo được file $format. Hãy thử lại.');
    }
    final bytes = await api.download(export.outputId!);
    return save('scan-${export.outputId!}.$format', bytes);
  }

  /// The searchable PDF of the processed document, saved next to the Word file. -> saved path.
  Future<String> scanPdf() => exportAs('pdf');
}
