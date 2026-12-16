import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../library/scan_store.dart';
import '../theme/app_theme.dart';
import 'file_actions.dart';
import 'job_repository.dart';
import 'low_confidence_view.dart';
import 'processed_view.dart';
import 'processing_view.dart';
import 'recognized_details_view.dart';

class JobScreen extends StatefulWidget {
  const JobScreen({
    super.key,
    required this.repository,
    required this.pages,
    this.store,
    this.saved,
    this.autoExport = false,
    this.resume = false,
    this.askEnhance = false,
  });

  static const retakeResult = 'retake';
  final JobRepository repository;
  final List<PageImage> pages;
  final ScanStore? store;
  final SavedScan? saved;
  final bool autoExport;

  /// Go on with a document restored after a restart (T068): unsent pages are sent, a started job is followed.
  final bool resume;

  /// Offer the picture enhancement before a new document is read (APP-FLOW-02).
  final bool askEnhance;

  @override
  State<JobScreen> createState() => _JobScreenState();
}

class _JobScreenState extends State<JobScreen> {
  late final ScanStore _store = widget.store ?? ScanStore();
  late final JobRepository _repo = widget.repository;
  late SavedScan? _saved = widget.saved;
  late JobViewState _state;
  late DateTime _created;
  StreamSubscription<JobViewState>? _subscription;
  final Map<String, String> _files = {};
  final _clock = Stopwatch();
  String? _busy;

  /// Ask, show the enhanced pictures (they can be saved there), then read the pages.
  Future<void> _offerEnhance() async {
    while (mounted) {
      final enhance = await showDialog<bool>(
        context: context,
        barrierDismissible: false,
        builder: (dialog) => AlertDialog(
          title: const Text('Nâng cao chất lượng ảnh?'),
          content: const Text('Ảnh sáng và rõ hơn để lưu lại. Trên máy chủ CPU việc này mất vài phút. '
              'Chữ sẽ được đọc trên ảnh đã nâng chất lượng.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('Bỏ qua')),
            FilledButton(onPressed: () => Navigator.pop(dialog, true), child: const Text('Nâng chất lượng')),
          ],
        ),
      );
      if (!mounted) return;
      if (enhance == null) return Navigator.pop(context, JobScreen.retakeResult); // system back: leave
      if (enhance) {
        try {
          await _repo.send(widget.pages);
        } catch (error) {
          if (!mounted) return;
          ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(content: Text(error is ApiProblem ? error.detail : 'Không tải được ảnh lên. Hãy kiểm tra kết nối.')));
          continue;
        }
        if (!mounted || _repo.cancelled) return;
        final next = await Navigator.of(context).push<bool>(MaterialPageRoute(
            builder: (_) => ProcessedScreen(
                api: _repo.api, documentId: _repo.documentId!, originals: widget.pages,
                store: _store, stage: _repo.save, nextLabel: 'Nhận diện văn bản')));
        if (!mounted) return;
        if (next != true) continue;
      }
      _repo.useEnhanced = enhance;
      setState(() => _start(_repo.run(widget.pages)));
      return;
    }
  }

  @override
  void initState() {
    super.initState();
    final saved = _saved;
    if (saved == null) {
      if (widget.askEnhance) {
        _state = const JobViewState(JobStage.uploading);
        WidgetsBinding.instance.addPostFrameCallback((_) => _offerEnhance());
      } else {
        _start(widget.resume ? _repo.retry(widget.pages) : _repo.run(widget.pages));
      }
      return;
    }
    _repo.resumeExport(saved.documentId, saved.revisionId, partial: saved.isPartial);
    _state = saved.state;
    _created = saved.createdAt;
    _files.addAll(saved.files);
    if (widget.autoExport) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _export();
      });
    }
  }

  void _start(Stream<JobViewState> stream) {
    _created = DateTime.now();
    _state = const JobViewState(JobStage.uploading);
    _clock
      ..reset()
      ..start();
    _listen(stream);
  }

  void _listen(Stream<JobViewState> stream) {
    _subscription?.cancel();
    _subscription = stream.listen(
      (state) {
        if (!mounted) return;
        if (const {
          JobStage.done,
          JobStage.failed,
          JobStage.cancelled,
          JobStage.qualityReview,
        }.contains(state.stage)) {
          _clock.stop();
        }
        setState(() {
          _state = state;
          if (state.filePath != null) _files['docx'] = state.filePath!;
        });
      },
      onError: (Object error) {
        _clock.stop();
        if (mounted) setState(() => _state = JobViewState(JobStage.failed, message: _error(error)));
      },
    );
  }

  String _error(Object error) {
    if (error is ScanStoreException) return error.message;
    if (error is FileSystemException) return 'Không ghi được tệp. Hãy kiểm tra dung lượng thiết bị.';
    if (error is StateError) return error.message;
    return 'Không thể hoàn tất yêu cầu. Hãy kiểm tra kết nối và thử lại.';
  }

  void _notice(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _cancel() async {
    final confirmed = await confirmAction(
      context,
      'Dừng nhận diện?',
      'Kết quả đang xử lý sẽ không được lưu. Ảnh gốc vẫn còn trên máy.',
      'Dừng xử lý',
      dismiss: 'Tiếp tục',
    );
    if (!confirmed || !mounted || _state.stage != JobStage.processing) return;
    try {
      await _repo.cancel();
    } catch (_) {
      _notice('Chưa hủy được tác vụ. Hãy kiểm tra kết nối.');
    }
  }

  String get _title =>
      _saved?.title ?? 'Bản quét ${_created.toLocal().toString().substring(0, 16).replaceAll(':', '-')}';

  Future<void> _save() async {
    final title = await requestTitle(context, _title);
    if (title == null || !mounted) return;
    setState(() => _busy = 'Đang lưu tài liệu');
    try {
      final saved = await _store.save(
        title: title,
        pages: widget.pages,
        state: _state,
        files: Map.of(_files),
        documentId: _repo.documentId!,
        revisionId: _repo.revisionId!,
        createdAt: _created,
        isPartial: _repo.isPartial,
      );
      if (!mounted) return;
      _saved = saved;
      _files.addAll(saved.files);
      _notice('Đã lưu “$title” trên thiết bị.');
    } catch (error) {
      _notice(_error(error));
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  Future<void> _expired() async {
    setState(() => _busy = null);
    final agreed = await confirmAction(
      context,
      'Bản xử lý đã hết hạn',
      'Các tệp đã lưu vẫn mở được. Để tạo định dạng mới, bạn cần gửi lại ảnh gốc đến máy chủ.',
      'Gửi và xử lý lại',
    );
    if (!agreed || !mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute<Object>(
        builder: (_) => JobScreen(
          pages: widget.pages,
          store: _store,
          repository: JobRepository(api: _repo.api, save: _repo.save),
        ),
      ),
    );
  }

  Future<String?> _path(String format) async {
    final existing = _files[format];
    if (existing != null) return existing;
    if (DateTime.now().difference(_created) >= const Duration(hours: 24)) {
      await _expired();
      return null;
    }
    final String path;
    try {
      path = await _repo.exportAs(format);
    } on ApiProblem catch (problem) {
      if (problem.status != 410 && problem.status != 404) rethrow;
      if (mounted) await _expired();
      return null;
    }
    final saved = _saved;
    if (saved != null) {
      final updated = await _store.addFile(saved.id, format, path);
      _saved = updated;
      _files.addAll(updated.files);
    } else {
      _files[format] = path;
    }
    return _files[format];
  }

  Future<void> _export() async {
    final format = await chooseFormat(context, _files.keys);
    if (!mounted || format == null) return;
    setState(() => _busy = 'Đang chuẩn bị ${format.toUpperCase()}');
    var again = false;
    try {
      final path = await _path(format);
      if (!mounted || path == null) return;
      final name = '$_title.$format';
      final written = await _store.exportCopy(path, name);
      if (!mounted || !written) return;
      setState(() => _busy = null);
      again = await confirmAction(context, 'Đã lưu tệp', name, 'Xuất bản khác', dismiss: 'Xong');
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = null);
      again = await confirmAction(context, 'Không thể xuất tệp', _error(error), 'Thử lại');
    } finally {
      if (mounted) setState(() => _busy = null);
    }
    if (mounted && again) await _export();
  }

  @override
  void dispose() {
    _subscription?.cancel();
    _clock.stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_state.stage != JobStage.done) {
      return ProcessingView(
        state: _state,
        clock: _clock,
        page: widget.pages.first,
        cancel: _cancel,
        retry: () => setState(() => _start(_repo.retry(widget.pages))),
        retake: () => Navigator.pop(context, JobScreen.retakeResult),
        proceed: () {
          _clock.start();
          _listen(_repo.proceed());
        },
      );
    }
    return PopScope(
      canPop: _busy == null,
      child: Scaffold(
        appBar: AppBar(title: Text(_saved?.title ?? 'Kết quả', overflow: TextOverflow.ellipsis)),
        body: ListView(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
          children: [
            Row(
              children: [
                const Icon(Icons.check_circle, color: AppTheme.primary),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Hoàn tất xử lý', style: Theme.of(context).textTheme.titleMedium),
                      Text(
                        '${_state.recognizedLines.length} dòng',
                        style: const TextStyle(color: AppTheme.muted),
                      ),
                    ],
                  ),
                ),
                const Text(
                  '100%',
                  style: TextStyle(color: AppTheme.primary, fontWeight: FontWeight.w700),
                ),
              ],
            ),
            if (_state.elapsedSeconds != null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text('Thời gian xử lý: ${_state.elapsedSeconds!.toStringAsFixed(2)} giây'),
              ),
            OutlinedButton.icon(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) =>
                    ProcessedScreen(
                    api: _repo.api, documentId: _repo.documentId!, originals: widget.pages,
                    store: _store, stage: _repo.save),
              )),
              icon: const Icon(Icons.auto_fix_high),
              label: const Text('Xem ảnh đã xử lý'),
            ),
            const SizedBox(height: 8),
            RecognizedDetailsView(pages: widget.pages, lines: _state.recognizedLines, tables: _state.tables),
            const SizedBox(height: 12),
            for (final warning in _state.warnings)
              Text(warning, style: const TextStyle(color: AppTheme.warning)),
            LowConfidenceView(lines: _state.lowConfidence),
          ],
        ),
        bottomNavigationBar: SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: _busy != null
                ? Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [Text(_busy!), const SizedBox(height: 8), const LinearProgressIndicator()],
                  )
                : Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: _saved == null ? _save : null,
                          icon: Icon(_saved == null ? Icons.bookmark_border : Icons.check),
                          label: Text(_saved == null ? 'Lưu tài liệu' : 'Đã lưu'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: FilledButton.icon(
                          onPressed: _export,
                          icon: const Icon(Icons.download),
                          label: const Text('Xuất tệp'),
                        ),
                      ),
                    ],
                  ),
          ),
        ),
      ),
    );
  }
}
