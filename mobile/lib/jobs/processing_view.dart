import 'dart:async';
import 'package:flutter/material.dart';

import '../quality/quality_banner.dart';
import '../theme/app_theme.dart';
import 'job_repository.dart';

class ProcessingView extends StatefulWidget {
  const ProcessingView({
    super.key,
    required this.state,
    required this.page,
    required this.clock,
    required this.retry,
    required this.cancel,
    required this.proceed,
    required this.retake,
  });
  final JobViewState state;
  final PageImage page;
  final Stopwatch clock;
  final VoidCallback retry, cancel, proceed, retake;
  @override
  State<ProcessingView> createState() => _ProcessingViewState();
}

class _ProcessingViewState extends State<ProcessingView> {
  late final Timer timer;
  int seconds = 0;

  @override
  void initState() {
    super.initState();
    timer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (widget.clock.isRunning) setState(() => seconds = widget.clock.elapsed.inSeconds);
    });
  }

  @override
  void dispose() {
    timer.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final state = widget.state;
    final stage = state.stage;
    final review = stage == JobStage.qualityReview;
    final failed = stage == JobStage.failed || stage == JobStage.cancelled;
    final processing = stage == JobStage.processing;
    final title = switch (stage) {
      JobStage.uploading => 'Đang tải ảnh lên',
      JobStage.checkingQuality => 'Kiểm tra chất lượng',
      JobStage.qualityReview => 'Kiểm tra ảnh',
      JobStage.processing => 'Đang nhận diện chữ',
      JobStage.exporting => 'Đang tạo file Word',
      JobStage.cancelled => 'Đã hủy xử lý',
      JobStage.failed => 'Xử lý gặp lỗi',
      JobStage.done => 'Hoàn tất',
    };
    return PopScope(
      canPop: review || failed,
      onPopInvokedWithResult: (popped, result) {
        if (!popped && processing) widget.cancel();
      },
      child: Scaffold(
        appBar: AppBar(
          automaticallyImplyLeading: review || failed,
          title: Text(review ? 'Kiểm tra ảnh' : 'Xử lý tài liệu'),
        ),
        body: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (!failed) ...[
              ClipRRect(
                borderRadius: BorderRadius.circular(16),
                child: ColoredBox(
                  color: const Color(0xff314749),
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: RotatedBox(
                      quarterTurns: widget.page.rotation ~/ 90,
                      child: Image.memory(
                        widget.page.preview ?? widget.page.bytes,
                        height: MediaQuery.sizeOf(context).height * .4,
                        fit: BoxFit.contain,
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 20),
            ],
            if (review)
              QualityBanner(issues: state.qualityIssues, onRetake: widget.retake, onProceed: widget.proceed)
            else if (failed) ...[
              const SizedBox(height: 60),
              const Icon(Icons.error_outline, size: 56, color: AppTheme.danger),
              const SizedBox(height: 20),
              Text(title, style: Theme.of(context).textTheme.headlineSmall, textAlign: TextAlign.center),
              const SizedBox(height: 12),
              Text(state.message ?? title, textAlign: TextAlign.center),
              const SizedBox(height: 24),
              FilledButton(onPressed: widget.retry, child: const Text('Thử lại')),
            ] else ...[
              Row(
                children: [
                  Expanded(child: Text(title, style: Theme.of(context).textTheme.titleMedium)),
                  Text(
                    '${state.progress}%',
                    style: const TextStyle(color: AppTheme.primary, fontWeight: FontWeight.bold),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              LinearProgressIndicator(
                value: state.progress / 100,
                minHeight: 8,
                borderRadius: BorderRadius.circular(8),
              ),
              const SizedBox(height: 14),
              Text('Đã chờ $seconds giây'),
              if (processing) ...[
                const SizedBox(height: 24),
                OutlinedButton(onPressed: widget.cancel, child: const Text('Hủy xử lý')),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
