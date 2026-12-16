// US2: camera with the live page outline (T044); the shutter returns the cropped page (T045) via the crop editor.
// SC-005/SC-006 timings go to LatencyLog for the on-device integration test (T042).
import 'dart:async';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../crop/crop_editor_screen.dart';
import '../crop/crop_pipeline.dart';
import '../crop/latency.dart';
import '../crop/quad.dart';
import '../documents/document_screen.dart' show maxDocumentPages;
import '../jobs/job_repository.dart';
import 'edge_overlay.dart';

/// A shot taken as it is: the corners found on the device (null = the server finds them), adjustable later.
PageImage pageFromDraft(CaptureDraft draft, String name) => PageImage(
      draft.upload, draft.mime, name, corners: draft.detected?.toJson(), preview: draft.preview);

class LiveCaptureScreen extends StatefulWidget {
  const LiveCaptureScreen({super.key, required this.pageNumber, this.onGallery, this.batch = false});
  final int pageNumber;

  /// Shoot page after page and pop a `List<PageImage>`; otherwise one shot, the corner editor, and one [PageImage].
  final bool batch;
  final VoidCallback? onGallery;

  @override
  State<LiveCaptureScreen> createState() => _LiveCaptureScreenState();
}

class _LiveCaptureScreenState extends State<LiveCaptureScreen> {
  CameraController? _controller;
  final _worker = EdgeDetectorWorker();
  Quad? _quad;
  (int, int) _frame = (1, 1);
  String? _error;
  bool _shooting = false;
  bool _flash = false;
  bool _changingFlash = false;
  final _taken = <PageImage>[];

  @override
  void initState() {
    super.initState();
    _open();
  }

  Future<void> _open() async {
    CameraController? pending;
    try {
      final cameras = await availableCameras();
      if (!mounted) return;
      if (cameras.isEmpty) {
        setState(() => _error = 'Không tìm thấy máy ảnh. Bạn có thể chọn ảnh trên thiết bị.');
        return;
      }
      final back = cameras.firstWhere(
        (c) => c.lensDirection == CameraLensDirection.back,
        orElse: () => cameras.first,
      );
      final controller = CameraController(
        back,
        ResolutionPreset.veryHigh,
        enableAudio: false,
        imageFormatGroup: ImageFormatGroup.yuv420,
      );
      pending = controller;
      await controller.initialize();
      if (!mounted) return;
      try {
        await controller.setFlashMode(FlashMode.off);
      } on CameraException {
        if (mounted) _flash = controller.value.flashMode != FlashMode.off;
      }
      if (!mounted) return;
      await _worker.start();
      if (!mounted) {
        _worker.dispose();
        return;
      }
      await controller.startImageStream((frame) => _onFrame(frame, back.sensorOrientation));
      if (!mounted) return;
      pending = null;
      setState(() => _controller = controller);
    } on Exception {
      if (mounted) {
        setState(() => _error = 'Không mở được máy ảnh. Hãy cấp quyền máy ảnh hoặc chọn ảnh từ thư viện.');
      }
    } finally {
      await pending?.dispose();
    }
  }

  Future<void> _toggleFlash() async {
    final controller = _controller;
    if (controller == null || _changingFlash || _shooting) return;
    setState(() => _changingFlash = true);
    try {
      await controller.setFlashMode(_flash ? FlashMode.off : FlashMode.always);
      if (mounted) setState(() => _flash = !_flash);
    } on CameraException {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('Thiết bị không hỗ trợ thay đổi đèn flash.')));
      }
    } finally {
      if (mounted) setState(() => _changingFlash = false);
    }
  }

  Future<void> _onFrame(CameraImage frame, int sensorOrientation) async {
    if (_worker.busy || _shooting) return;
    final y = frame.planes.first;
    final result = await _worker.detect(y.bytes, frame.width, frame.height, y.bytesPerRow);
    if (result == null || !mounted) return;
    LatencyLog.instance.edgeFrameMs.add(result.elapsedMs);
    final q = result.quad;
    setState(() {
      _frame = uprightSize(frame.width, frame.height, sensorOrientation);
      _quad = q == null
          ? null
          : Quad([for (final p in q.points) frameToUpright(p, frame.width, frame.height, sensorOrientation)]);
    });
  }

  Future<void> _shoot() async {
    final controller = _controller;
    if (controller == null || _shooting) return;
    setState(() => _shooting = true);
    final watch = Stopwatch()..start();
    try {
      await controller.stopImageStream();
      final file = await controller.takePicture();
      final draft = await prepareCapture(await file.readAsBytes(), 'image/jpeg');
      if (!mounted) return;
      LatencyLog.instance.cropShownMs.add(watch.elapsedMilliseconds);
      if (widget.batch) {
        setState(() => _taken.add(pageFromDraft(draft, 'trang-${widget.pageNumber + _taken.length}.jpg')));
        if (_taken.length >= maxDocumentPages) {
          Navigator.of(context).pop(_taken);
        } else {
          await controller.startImageStream((frame) => _onFrame(frame, controller.description.sensorOrientation));
        }
        return;
      }
      final page = await Navigator.of(context).push<PageImage>(
        MaterialPageRoute(
          builder: (_) => CropEditorScreen(draft: draft, name: 'trang-${widget.pageNumber}.jpg'),
        ),
      );
      if (!mounted) return;
      if (page != null) {
        Navigator.of(context).pop(page);
        return;
      }
      await controller.startImageStream((frame) => _onFrame(frame, controller.description.sensorOrientation));
    } on Exception {
      if (mounted) {
        setState(() => _error = 'Chụp không thành công. Hãy mở lại máy ảnh hoặc chọn ảnh trên thiết bị.');
      }
    } finally {
      if (mounted) setState(() => _shooting = false);
    }
  }

  @override
  void dispose() {
    _worker.dispose();
    _controller?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final controller = _controller;
    return PopScope(
      canPop: _taken.isEmpty, // leaving a batch keeps the shots already taken
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) Navigator.of(context).pop(_taken);
      },
      child: Scaffold(
      backgroundColor: const Color(0xff102528),
      appBar: AppBar(
        backgroundColor: const Color(0xff102528),
        foregroundColor: Colors.white,
        title: Text(widget.batch ? 'Chụp hàng loạt' : 'Chụp ảnh đơn', style: const TextStyle(color: Colors.white)),
        actions: [
          IconButton(
            tooltip: _flash ? 'Tắt đèn flash' : 'Bật đèn flash',
            onPressed: controller == null || _error != null || _changingFlash || _shooting
                ? null
                : _toggleFlash,
            icon: Icon(_flash ? Icons.flash_on : Icons.flash_off),
          ),
        ],
      ),
      body: _error != null
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Text(_error!, style: const TextStyle(color: Colors.white)),
              ),
            )
          : controller == null
          ? const Center(child: CircularProgressIndicator())
          : Center(
              child: AspectRatio(
                aspectRatio: _frame != (1, 1) ? _frame.$1 / _frame.$2 : 1 / controller.value.aspectRatio,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    CameraPreview(controller),
                    EdgeOverlay(quad: _quad, frameSize: _frame),
                  ],
                ),
              ),
            ),
      bottomNavigationBar: SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_error == null)
              Padding(
                padding: const EdgeInsets.all(8),
                child: Text(
                  _quad == null ? 'Đưa cả trang giấy vào khung hình' : 'Đã tìm thấy viền trang',
                  style: TextStyle(color: _quad == null ? Colors.white : const Color(0xff58f2c7)),
                ),
              ),
            if (widget.batch && _taken.isNotEmpty)
              FilledButton(
                onPressed: _shooting ? null : () => Navigator.of(context).pop(_taken),
                child: Text('Xong (${_taken.length})'),
              ),
            CameraActions(
              busy: _shooting,
              onShoot: controller == null || _shooting || _changingFlash || _error != null ? null : _shoot,
              onGallery: widget.onGallery == null || _shooting
                  ? null
                  : () {
                      widget.onGallery!();
                      Navigator.pop(context);
                    },
            ),
          ],
        ),
      ),
      ),
    );
  }
}

class CameraActions extends StatelessWidget {
  const CameraActions({super.key, required this.onGallery, required this.onShoot, required this.busy});

  final VoidCallback? onGallery, onShoot;
  final bool busy;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(16, 8, 16, 18),
    child: Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        IconButton(
          tooltip: 'Chọn ảnh',
          color: Colors.white,
          onPressed: onGallery,
          icon: const Icon(Icons.photo_library_outlined),
        ),
        DecoratedBox(
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            border: Border.all(color: Colors.white, width: 2),
          ),
          child: Padding(
            padding: const EdgeInsets.all(5),
            child: IconButton.filled(
              key: const Key('shutter'),
              tooltip: 'Chụp ảnh',
              onPressed: onShoot,
              style: IconButton.styleFrom(
                backgroundColor: Colors.white,
                disabledBackgroundColor: Colors.white54,
                fixedSize: const Size.square(60),
              ),
              icon: busy ? const CircularProgressIndicator() : const SizedBox.shrink(),
            ),
          ),
        ),
        const SizedBox.square(dimension: 48),
      ],
    ),
  );
}
