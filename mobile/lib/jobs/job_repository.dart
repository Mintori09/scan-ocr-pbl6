// Upload -> corners (op 5) -> server quality check (op 6, FR-003) -> process -> export DOCX -> download, with
// idempotency keys kept for resends (edge case: network loss). A quality warning pauses before processing so the
// user can retake the photo or go on (T048).
import 'dart:async';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../api/client.dart';

class PageImage {
  PageImage(this.bytes, this.mime, this.name, {this.corners, this.outline, this.preview});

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
      this.recognizedLines = const [], this.elapsedSeconds, this.warnings = const [], this.qualityIssues = const []});
  final JobStage stage;
  final int progress;
  final String? message;
  final String? filePath;
  final List<LowConfidenceLine> lowConfidence;
  final List<RecognizedLine> recognizedLines;
  final double? elapsedSeconds;
  final List<String> warnings;
  final List<PageQualityIssue> qualityIssues;
}

typedef SaveFile = Future<String> Function(String name, List<int> bytes);

const _networkMessage = 'Mất kết nối tới máy chủ. Ảnh vẫn được giữ trên máy; hãy bấm "Thử lại".';

class JobRepository {
  JobRepository({required this.api, required this.save, this.pollInterval = const Duration(seconds: 1)});
  final ScanApi api;
  final SaveFile save;
  final Duration pollInterval;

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

  /// Upload every page not yet uploaded (same keys on resend), then process and export.
  Stream<JobViewState> run(List<PageImage> pages, {String title = 'Bản quét'}) async* {
    try {
      yield const JobViewState(JobStage.uploading);
      _documentId ??= await api.createDocument(title);
      for (var i = 0; i < pages.length; i++) {
        if (_uploaded.contains(i)) continue;
        final page = pages[i];
        final ids = await api.uploadPage(_documentId!, page.bytes, page.name, page.mime,
            idempotencyKey: _pageKeys.putIfAbsent(i, newIdempotencyKey));
        _pageIds[i] = ids.single;
        _uploaded.add(i);
        yield JobViewState(JobStage.uploading, progress: (100 * (i + 1) / pages.length).round());
      }
      for (var i = 0; i < pages.length; i++) {
        if (_prepared.contains(i) || pages[i].corners == null) continue;
        await api.setPrepare(_documentId!, _pageIds[i]!, corners: pages[i].corners, outline: pages[i].outline);
        _prepared.add(i);
      }
      if (!_qualityChecked) {
        yield const JobViewState(JobStage.checkingQuality);
        final issues = await _checkQuality(pages.length);
        _qualityChecked = true;
        if (issues.isNotEmpty) {
          yield JobViewState(JobStage.qualityReview, qualityIssues: issues);
          return;                                   // wait for proceed() or a retake
        }
      }
      yield* _process();
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail.isEmpty ? 'Lỗi máy chủ (${problem.code}).' : problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  /// The user saw the quality warning and chose to process anyway.
  Stream<JobViewState> proceed() async* {
    try {
      yield* _process();
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail.isEmpty ? 'Lỗi máy chủ (${problem.code}).' : problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  Stream<JobViewState> _process() async* {
    final job = await api.createJob(_documentId!, idempotencyKey: _jobKey ??= newIdempotencyKey());
    _jobId = job.id;
    yield* _follow(job);
  }

  /// Server quality check of every uploaded page. A server without calibrated thresholds answers 503: the check is
  /// then skipped (the IR keeps its `quality_not_evaluated` warning); any other error stops the flow.
  Future<List<PageQualityIssue>> _checkQuality(int pageCount) async {
    final issues = <PageQualityIssue>[];
    for (var i = 0; i < pageCount; i++) {
      final pageId = _pageIds[i]!;
      try {
        await _waitFor(await api.requestQuality(_documentId!, pageId), JobStage.checkingQuality, null);
      } on ApiProblem catch (problem) {
        if (problem.status == 503) return const [];
        rethrow;
      }
      final quality = await api.getQuality(_documentId!, pageId);
      if (quality.ready && quality.flags.isNotEmpty) issues.add(PageQualityIssue(i, quality.flags, quality.severity));
    }
    return issues;
  }

  /// Retry: a failed job gets a server-side retry; an interrupted upload resends with the same keys.
  Stream<JobViewState> retry(List<PageImage> pages) async* {
    if (_jobId == null) {
      yield* run(pages);
      return;
    }
    try {
      final child = await api.retryJob(_jobId!, idempotencyKey: newIdempotencyKey());
      _jobId = child.id;
      yield* _follow(child);
    } on ApiProblem catch (problem) {
      yield JobViewState(JobStage.failed, message: problem.detail);
    } on http.ClientException {
      yield const JobViewState(JobStage.failed, message: _networkMessage);
    }
  }

  Future<void> cancel() async {
    if (_jobId != null) await api.cancelJob(_jobId!);
  }

  Future<JobInfo> _waitFor(JobInfo job, JobStage stage, StreamController<JobViewState>? sink) async {
    while (!job.finished) {
      await Future<void>.delayed(pollInterval);
      job = await api.getJob(job.id);
      sink?.add(JobViewState(stage, progress: job.progress));
    }
    return job;
  }

  Stream<JobViewState> _follow(JobInfo job) async* {
    final sw = Stopwatch()..start();
    yield JobViewState(JobStage.processing, progress: job.progress);
    while (!job.finished) {
      await Future<void>.delayed(pollInterval);
      job = await api.getJob(job.id);
      yield JobViewState(JobStage.processing, progress: job.progress);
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
    yield const JobViewState(JobStage.exporting, progress: 95);
    var export = await api.createDocxExport(_documentId!, job.revisionId!,
        idempotencyKey: newIdempotencyKey(), allowPartial: job.status == 'PARTIAL');
    export = await _waitFor(export, JobStage.exporting, null);
    if (export.status != 'SUCCEEDED' || export.outputId == null) {
      yield const JobViewState(JobStage.failed, message: 'Không tạo được file Word. Hãy thử lại.');
      return;
    }
    final info = await api.getExport(export.outputId!);
    final bytes = await api.download(info.id);
    final path = await save('scan-${info.id.substring(0, 8)}.docx', bytes);
    sw.stop();
    final elapsed = info.elapsedSeconds ?? (sw.elapsedMilliseconds / 1000.0);
    yield JobViewState(JobStage.done, progress: 100, filePath: path, lowConfidence: info.lowConfidence,
        recognizedLines: info.recognizedLines, elapsedSeconds: elapsed,
        warnings: [...job.warnings, ...info.warnings]);
  }

  /// Export and save the processed document in `format`: docx, md, png, jpg, or pdf (scan image). -> saved path.
  Future<String> exportAs(String format) async {
    if (_documentId == null || _revisionId == null) throw StateError('Chưa xử lý xong tài liệu.');
    final isPdf = format == 'pdf';
    final isImg = format == 'png' || format == 'jpg';
    var export = await api.createExport(_documentId!, _revisionId!,
        format: format,
        mode: isImg ? 'high_fidelity' : 'editable',
        pdfKind: isPdf ? 'image' : null,
        idempotencyKey: newIdempotencyKey(),
        allowPartial: _partial);
    while (!export.finished) {
      await Future<void>.delayed(pollInterval);
      export = await api.getJob(export.id);
    }
    if (export.status != 'SUCCEEDED' || export.outputId == null) {
      throw StateError('Không tạo được file $format. Hãy thử lại.');
    }
    final bytes = await api.download(export.outputId!);
    return save('scan-${export.outputId!.substring(0, 8)}.$format', bytes);
  }

  /// T098 scan feature: the image PDF of the processed document, saved next to the Word file. -> saved path.
  Future<String> scanPdf() => exportAs('pdf');
}
