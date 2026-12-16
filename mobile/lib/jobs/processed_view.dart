// APP-PREP-01: what the server did to each photo, step by step: original -> cut and flattened -> enhanced (M4).
// Text is read on the flattened page; the enhancement is only for pictures and exported images (T098).
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../library/scan_store.dart';
import '../quality/quality_banner.dart';
import '../theme/app_theme.dart';
import 'job_repository.dart';

const _steps = {'original': 'Ảnh gốc', 'processed': 'Cắt và làm phẳng', 'enhanced': 'Nâng chất lượng'};

String describeProcessing(PageInfo page) => [
      if (page.cornersSource == 'user') 'Cắt theo góc bạn chọn',
      if (page.cornersSource == 'auto') 'Tự cắt viền',
      if (page.cornersSource == 'none') 'Không tìm thấy viền, giữ toàn ảnh',
      if (page.dewarp == 'uvdoc' || page.dewarp == 'outline') 'Đã làm phẳng',
      if (page.rotation != 0) 'Xoay ${page.rotation}°',
      page.qualityFlags.isEmpty
          ? 'Không có cảnh báo chất lượng'
          : 'Cảnh báo: ${page.qualityFlags.map((f) => qualityFlagText[f] ?? f).join(', ')}',
    ].join(' · ');

class ProcessedScreen extends StatefulWidget {
  const ProcessedScreen(
      {super.key, required this.api, required this.documentId, required this.originals,
      required this.store, required this.stage, this.nextLabel});
  final ScanApi api;
  final String documentId;
  final List<PageImage> originals;
  final ScanStore store;
  final Future<String> Function(String name, List<int> bytes) stage;   // a temporary file for the system save dialog

  /// Shown before the page is read (APP-FLOW-02): opens on the enhanced picture and pops true when tapped.
  final String? nextLabel;

  @override
  State<ProcessedScreen> createState() => _ProcessedScreenState();
}

class _ProcessedScreenState extends State<ProcessedScreen> {
  int _page = 0;
  late String _step = widget.nextLabel == null ? 'original' : 'enhanced';
  Future<List<PageInfo>>? _pages;
  final _images = <String, Future<Uint8List>>{};

  Future<List<PageInfo>> get _info => _pages ??= widget.api.listPages(widget.documentId);

  Future<Uint8List> _image(int page, String step) => _images['$page/$step'] ??=
      _info.then((pages) => widget.api.pageImage(widget.documentId, pages[page].id, step));

  void _retry() => setState(() {
        _pages = null;
        _images.remove('$_page/$_step');
      });

  bool _saving = false;

  /// The picture on screen, copied where the user chooses (Android's document picker).
  Future<void> _save() async {
    final page = _page, step = _step;
    setState(() => _saving = true);
    String? message;
    try {
      final bytes = await _image(page, step);
      final format = bytes.length > 1 && bytes[0] == 0xFF && bytes[1] == 0xD8 ? 'jpg' : 'png';
      final path = await widget.stage('scan-${widget.documentId}.$format', bytes);
      final written = await widget.store.exportCopy(path, 'Trang ${page + 1} ${_steps[step]!.toLowerCase()}.$format');
      if (written) message = 'Đã lưu ảnh.';
    } catch (error) {
      message = error is ScanStoreException ? error.message : _error(error);
    }
    if (!mounted) return;
    setState(() => _saving = false);
    if (message != null) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
  }

  String _error(Object error) {
    if (error is ApiProblem && (error.status == 404 || error.status == 410)) {
      return 'Bản xử lý trên máy chủ đã hết hạn.';
    }
    if (error is ApiProblem) return error.detail;
    return 'Không tải được ảnh. Hãy kiểm tra kết nối.';
  }

  Widget _picture(Uint8List bytes) => InteractiveViewer(
        maxScale: 6,
        child: Image.memory(bytes, fit: BoxFit.contain, gaplessPlayback: true),
      );

  Widget _saveButton() => FutureBuilder<Uint8List>(
        key: ValueKey('save/$_page/$_step'),
        future: _image(_page, _step),
        builder: (context, snapshot) => snapshot.hasData
            ? Padding(
                padding: const EdgeInsets.only(top: 8),
                child: FilledButton.icon(
                  onPressed: _saving ? null : _save,
                  icon: const Icon(Icons.save_alt),
                  label: const Text('Lưu ảnh'),
                ),
              )
            : const SizedBox.shrink(),
      );

  Widget _content() {
    if (_step == 'original') return _picture(widget.originals[_page].bytes);
    return FutureBuilder<Uint8List>(
      key: ValueKey('$_page/$_step'),
      future: _image(_page, _step),
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return Column(mainAxisSize: MainAxisSize.min, children: [
            const CircularProgressIndicator(),
            if (_step == 'enhanced')
              const Padding(
                padding: EdgeInsets.all(12),
                child: Text('Đang nâng chất lượng. Lần đầu có thể mất vài phút.', textAlign: TextAlign.center),
              ),
          ]);
        }
        if (snapshot.hasError) {
          return Column(mainAxisSize: MainAxisSize.min, children: [
            Padding(padding: const EdgeInsets.all(12), child: Text(_error(snapshot.error!), textAlign: TextAlign.center)),
            OutlinedButton(onPressed: _retry, child: const Text('Thử lại')),
          ]);
        }
        return _picture(snapshot.data!);
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final count = widget.originals.length;
    return Scaffold(
      appBar: AppBar(title: const Text('Ảnh đã xử lý')),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(children: [
            SegmentedButton<String>(
              showSelectedIcon: false,
              segments: [
                for (final step in _steps.entries)
                  ButtonSegment(value: step.key, label: Text(step.value, textAlign: TextAlign.center)),
              ],
              selected: {_step},
              onSelectionChanged: (choice) => setState(() => _step = choice.single),
            ),
            const SizedBox(height: 10),
            Expanded(child: Center(child: _content())),
            if (_step == 'processed' && widget.nextLabel == null)
              FutureBuilder<List<PageInfo>>(
                future: _info,
                builder: (context, snapshot) => Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(snapshot.hasData ? describeProcessing(snapshot.data![_page]) : '',
                      textAlign: TextAlign.center, style: const TextStyle(color: AppTheme.muted)),
                ),
              ),
            if (_step == 'enhanced')
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text('Ảnh này dùng khi xuất PNG, JPG và PDF.${widget.nextLabel == null ? '' : ' Chữ sẽ được đọc trên ảnh này.'}',
                    textAlign: TextAlign.center, style: TextStyle(color: AppTheme.muted)),
              ),
            if (_step != 'original') _saveButton(),
            if (widget.nextLabel != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: SizedBox(
                  width: double.infinity,
                  child: FilledButton(onPressed: () => Navigator.pop(context, true), child: Text(widget.nextLabel!)),
                ),
              ),
            if (count > 1)
              Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                IconButton(
                  tooltip: 'Trang trước',
                  onPressed: _page > 0 ? () => setState(() => _page--) : null,
                  icon: const Icon(Icons.chevron_left),
                ),
                Text('Trang ${_page + 1}/$count'),
                IconButton(
                  tooltip: 'Trang sau',
                  onPressed: _page < count - 1 ? () => setState(() => _page++) : null,
                  icon: const Icon(Icons.chevron_right),
                ),
              ]),
          ]),
        ),
      ),
    );
  }
}
