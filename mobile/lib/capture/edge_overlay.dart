// FR-002 / T044: live page outline over the camera preview (US2-AS1, SC-005 <= 0.1 s per update).
// Detection runs in one long-lived background isolate fed with the camera's luminance plane; frames that arrive while
// it is busy are dropped, so the UI thread never waits.
import 'dart:async';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../crop/corner_detector.dart';
import '../crop/crop_editor_screen.dart';
import '../crop/quad.dart';

/// Long side of the frame used for live detection. PROVISIONAL: research R2 says to fix it from measurements on the
/// test phone (SC-005); 480 keeps the work small. The captured photo is always re-detected at 800 (src/dewarp.py).
const livePreviewWorkSide = 480;

/// Map a point from the camera frame (sensor orientation) to the upright preview frame.
Pt frameToUpright(Pt p, int frameWidth, int frameHeight, int sensorOrientation) => switch (sensorOrientation % 360) {
      90 => Pt(frameHeight - 1 - p.y, p.x),
      180 => Pt(frameWidth - 1 - p.x, frameHeight - 1 - p.y),
      270 => Pt(p.y, frameWidth - 1 - p.x),
      _ => p,
    };

/// Size of the upright preview frame.
(int, int) uprightSize(int frameWidth, int frameHeight, int sensorOrientation) =>
    sensorOrientation % 180 == 90 ? (frameHeight, frameWidth) : (frameWidth, frameHeight);

class EdgeResult {
  EdgeResult(this.quad, this.elapsedMs);
  final Quad? quad;
  final int elapsedMs;
}

class _Job {
  _Job(this.plane, this.width, this.height, this.stride, this.reply);
  final TransferableTypedData plane;
  final int width, height, stride;
  final SendPort reply;
}

void _workerMain(SendPort handshake) {
  final inbox = ReceivePort();
  handshake.send(inbox.sendPort);
  const detector = CornerDetector(workSide: livePreviewWorkSide);
  inbox.listen((message) {
    if (message is! _Job) {
      inbox.close();
      return;
    }
    final watch = Stopwatch()..start();
    final bytes = message.plane.materialize().asUint8List();
    final quad = detector.detectGray(bytes, message.width, message.height, rowStride: message.stride);
    message.reply.send((quad?.toJson(), watch.elapsedMilliseconds));
  });
}

class EdgeDetectorWorker {
  Isolate? _isolate;
  SendPort? _port;
  bool _busy = false;

  bool get busy => _busy;

  Future<void> start() async {
    final handshake = ReceivePort();
    _isolate = await Isolate.spawn(_workerMain, handshake.sendPort, debugName: 'edge-detector');
    _port = await handshake.first as SendPort;
  }

  /// Returns null without work when the worker is still busy with the previous frame (frame dropped).
  Future<EdgeResult?> detect(Uint8List luma, int width, int height, int stride) async {
    final port = _port;
    if (port == null || _busy) return null;
    _busy = true;
    final reply = ReceivePort();
    try {
      port.send(_Job(TransferableTypedData.fromList([luma]), width, height, stride, reply.sendPort));
      final (points, ms) = await reply.first as (List<List<double>>?, int);
      return EdgeResult(points == null ? null : Quad([for (final p in points) Pt(p[0], p[1])]), ms);
    } finally {
      reply.close();
      _busy = false;
    }
  }

  void dispose() {
    _port?.send('stop');
    _isolate?.kill(priority: Isolate.beforeNextEvent);
    _isolate = null;
    _port = null;
  }
}

/// Draws the detected quad (in upright frame pixels) scaled to the preview widget.
class EdgeOverlay extends StatelessWidget {
  const EdgeOverlay({super.key, required this.quad, required this.frameSize});
  final Quad? quad;

  /// Upright frame size (width, height) the quad refers to.
  final (int, int) frameSize;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, box) {
      final (w, h) = frameSize;
      final q = quad;
      return CustomPaint(
        size: Size(box.maxWidth, box.maxHeight),
        painter: QuadPainter(q?.scale(box.maxWidth / w, box.maxHeight / h), fill: true,
            color: const Color(0xFF58F2C7)),
      );
    });
  }
}
