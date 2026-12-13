// FR-010: progress %, elapsed time, cancel/retry, multi-format export (DOCX, MD, PNG, JPG, PDF), BBox & details.
import 'dart:async';

import 'package:flutter/material.dart';

import '../quality/quality_banner.dart';
import '../theme/app_theme.dart';
import 'job_repository.dart';
import 'low_confidence_view.dart';
import 'recognized_details_view.dart';

class JobScreen extends StatefulWidget {
  /// Pops with [retakeResult] when the user chooses to retake after a quality warning.
  const JobScreen({super.key, required this.repository, required this.pages});
  static const retakeResult = 'retake';
  final JobRepository repository;
  final List<PageImage> pages;

  @override
  State<JobScreen> createState() => _JobScreenState();
}

class _JobScreenState extends State<JobScreen> {
  JobViewState _state = const JobViewState(JobStage.uploading);
  StreamSubscription<JobViewState>? _subscription;
  Timer? _ticker;
  final Stopwatch _stopwatch = Stopwatch();
  double _liveSeconds = 0;

  String? _exportingFormat;
  final Map<String, String> _savedPaths = {};
  String? _exportError;

  @override
  void initState() {
    super.initState();
    _startRun(widget.repository.run(widget.pages));
  }

  void _startRun(Stream<JobViewState> stream) {
    _stopwatch
      ..reset()
      ..start();
    _ticker?.cancel();
    _ticker = Timer.periodic(const Duration(milliseconds: 200), (_) {
      if (mounted && _stopwatch.isRunning) {
        setState(() => _liveSeconds = _stopwatch.elapsedMilliseconds / 1000.0);
      }
    });
    _listen(stream);
  }

  void _listen(Stream<JobViewState> stream) {
    _subscription?.cancel();
    _subscription = stream.listen((state) {
      if (!mounted) return;
      if (const {JobStage.done, JobStage.failed, JobStage.cancelled}.contains(state.stage)) {
        _stopwatch.stop();
        _ticker?.cancel();
      }
      setState(() {
        _state = state;
        if (state.stage == JobStage.done && state.filePath != null) {
          _savedPaths['docx'] = state.filePath!;
        }
      });
    });
  }

  Future<void> _exportFormat(String format) async {
    setState(() {
      _exportingFormat = format;
      _exportError = null;
    });
    try {
      final path = await widget.repository.exportAs(format);
      if (mounted) {
        setState(() => _savedPaths[format] = path);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Đã lưu $format: $path')),
        );
      }
    } catch (error) {
      if (mounted) {
        setState(() => _exportError = error is StateError ? error.message : 'Không tạo được file $format.');
      }
    } finally {
      if (mounted) setState(() => _exportingFormat = null);
    }
  }

  @override
  void dispose() {
    _ticker?.cancel();
    _subscription?.cancel();
    super.dispose();
  }

  String get _label => switch (_state.stage) {
        JobStage.uploading => 'Đang tải ảnh lên…',
        JobStage.checkingQuality => 'Đang kiểm tra chất lượng ảnh…',
        JobStage.qualityReview => 'Cần bạn xem lại ảnh',
        JobStage.processing => 'Đang nhận diện & dựng bố cục…',
        JobStage.exporting => 'Đang tạo file kết quả…',
        JobStage.done => 'Hoàn tất xử lý',
        JobStage.failed => 'Xử lý gặp lỗi',
        JobStage.cancelled => 'Đã hủy',
      };

  int get _displayPercent => switch (_state.stage) {
        JobStage.done => 100,
        JobStage.checkingQuality => 15,
        JobStage.exporting => 95,
        _ => _state.progress.clamp(0, 100),
      };

  @override
  Widget build(BuildContext context) {
    final busy = const {JobStage.uploading, JobStage.checkingQuality, JobStage.processing, JobStage.exporting}
        .contains(_state.stage);
    final elapsed = _state.elapsedSeconds ?? _liveSeconds;

    return Scaffold(
      appBar: AppBar(title: const Text('Kết quả & Xuất file')),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          if (_state.stage == JobStage.qualityReview) ...[
            QualityBanner(
              issues: _state.qualityIssues,
              onRetake: () => Navigator.of(context).pop(JobScreen.retakeResult),
              onProceed: () => _listen(widget.repository.proceed()),
            ),
            const SizedBox(height: 12),
          ],
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(_label,
                            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppTheme.ink)),
                      ),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: _state.stage == JobStage.failed
                              ? AppTheme.danger.withValues(alpha: 0.12)
                              : AppTheme.primarySoft,
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: Text(
                          '$_displayPercent%',
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w700,
                            color: _state.stage == JobStage.failed ? AppTheme.danger : AppTheme.primary,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(8),
                    child: LinearProgressIndicator(
                      minHeight: 8,
                      value: busy && const {JobStage.checkingQuality}.contains(_state.stage)
                          ? null
                          : _displayPercent / 100.0,
                      backgroundColor: AppTheme.border,
                      color: _state.stage == JobStage.failed ? AppTheme.danger : AppTheme.primary,
                    ),
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      const Icon(Icons.timer_outlined, size: 15, color: AppTheme.muted),
                      const SizedBox(width: 5),
                      Text(
                        'Thời gian xử lý: ${elapsed.toStringAsFixed(2)} giây',
                        style: const TextStyle(
                          fontSize: 13,
                          color: AppTheme.muted,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                      if (_state.stage == JobStage.done) ...[
                        const Spacer(),
                        Text(
                          '${_state.recognizedLines.length} dòng',
                          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AppTheme.secondary),
                        ),
                      ],
                    ],
                  ),
                  if (_state.message != null) ...[
                    const SizedBox(height: 10),
                    Text(_state.message!, style: const TextStyle(color: AppTheme.danger, fontSize: 13.5)),
                  ],
                  if (_state.stage == JobStage.processing) ...[
                    const SizedBox(height: 12),
                    OutlinedButton(onPressed: widget.repository.cancel, child: const Text('Hủy xử lý')),
                  ],
                  if (_state.stage == JobStage.failed || _state.stage == JobStage.cancelled) ...[
                    const SizedBox(height: 12),
                    FilledButton(
                      onPressed: () => _startRun(widget.repository.retry(widget.pages)),
                      child: const Text('Thử lại'),
                    ),
                  ],
                ],
              ),
            ),
          ),
          if (_state.stage == JobStage.done) ...[
            const SizedBox(height: 12),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text('Lưu trữ & Xuất file',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: AppTheme.ink)),
                    const SizedBox(height: 4),
                    const Text(
                      'Chọn định dạng muốn lưu. Bản ảnh & PDF được làm nét bằng NAFNet M4.',
                      style: TextStyle(fontSize: 12.5, color: AppTheme.muted),
                    ),
                    const SizedBox(height: 12),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        _ExportChip(
                          label: 'Word (.docx)',
                          icon: Icons.description_outlined,
                          busy: _exportingFormat == 'docx',
                          saved: _savedPaths.containsKey('docx'),
                          onTap: _exportingFormat != null ? null : () => _exportFormat('docx'),
                        ),
                        _ExportChip(
                          label: 'Markdown (.md)',
                          icon: Icons.code_rounded,
                          busy: _exportingFormat == 'md',
                          saved: _savedPaths.containsKey('md'),
                          onTap: _exportingFormat != null ? null : () => _exportFormat('md'),
                        ),
                        _ExportChip(
                          label: 'Ảnh nét (.png)',
                          icon: Icons.image_outlined,
                          busy: _exportingFormat == 'png',
                          saved: _savedPaths.containsKey('png'),
                          onTap: _exportingFormat != null ? null : () => _exportFormat('png'),
                        ),
                        _ExportChip(
                          label: 'Ảnh nét (.jpg)',
                          icon: Icons.photo_outlined,
                          busy: _exportingFormat == 'jpg',
                          saved: _savedPaths.containsKey('jpg'),
                          onTap: _exportingFormat != null ? null : () => _exportFormat('jpg'),
                        ),
                        _ExportChip(
                          label: 'PDF Scan (.pdf)',
                          icon: Icons.picture_as_pdf_outlined,
                          busy: _exportingFormat == 'pdf',
                          saved: _savedPaths.containsKey('pdf'),
                          onTap: _exportingFormat != null ? null : () => _exportFormat('pdf'),
                        ),
                      ],
                    ),
                    if (_exportError != null) ...[
                      const SizedBox(height: 10),
                      Text(_exportError!, style: const TextStyle(color: AppTheme.danger, fontSize: 13)),
                    ],
                    for (final entry in _savedPaths.entries) ...[
                      const SizedBox(height: 8),
                      Text(
                        '${entry.key.toUpperCase()}: ${entry.value}',
                        style: const TextStyle(fontSize: 12, color: AppTheme.muted),
                      ),
                    ],
                    for (final warning in _state.warnings) ...[
                      const SizedBox(height: 6),
                      Text(warning, style: const TextStyle(fontSize: 12.5, color: AppTheme.warning)),
                    ],
                  ],
                ),
              ),
            ),
            const SizedBox(height: 12),
            RecognizedDetailsView(pages: widget.pages, lines: _state.recognizedLines),
            const SizedBox(height: 12),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: LowConfidenceView(lines: _state.lowConfidence),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _ExportChip extends StatelessWidget {
  const _ExportChip({
    required this.label,
    required this.icon,
    required this.busy,
    required this.saved,
    required this.onTap,
  });

  final String label;
  final IconData icon;
  final bool busy;
  final bool saved;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return ActionChip(
      avatar: busy
          ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
          : Icon(saved ? Icons.check_circle_outline : icon,
              size: 18, color: saved ? AppTheme.primary : AppTheme.ink),
      label: Text(label),
      backgroundColor: saved ? AppTheme.primarySoft : AppTheme.surface,
      side: BorderSide(color: saved ? AppTheme.primary : AppTheme.border),
      onPressed: onTap,
    );
  }
}
