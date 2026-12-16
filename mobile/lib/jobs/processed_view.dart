// APP-PREP-01: what the server did to each photo, step by step: original -> cut and flattened -> enhanced (M4).
// Text is read on the flattened page; the enhancement is only for pictures and exported images (T098).
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../api/client.dart';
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
  const ProcessedScreen({super.key, required this.api, required this.documentId, required this.originals});
  final ScanApi api;
  final String documentId;
  final List<PageImage> originals;

  @override
  State<ProcessedScreen> createState() => _ProcessedScreenState();
}

class _ProcessedScreenState extends State<ProcessedScreen> {
  int _page = 0;
  String _step = 'original';
  Future<List<PageInfo>>? _pages;
  final _images = <String, Future<Uint8List>>{};

  Future<List<PageInfo>> get _info => _pages ??= widget.api.listPages(widget.documentId);

  Future<Uint8List> _image(int page, String step) => _images['$page/$step'] ??=
      _info.then((pages) => widget.api.pageImage(widget.documentId, pages[page].id, step));

  void _retry() => setState(() {
        _pages = null;
        _images.remove('$_page/$_step');
      });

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
            if (_step == 'processed')
              FutureBuilder<List<PageInfo>>(
                future: _info,
                builder: (context, snapshot) => Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(snapshot.hasData ? describeProcessing(snapshot.data![_page]) : '',
                      textAlign: TextAlign.center, style: const TextStyle(color: AppTheme.muted)),
                ),
              ),
            if (_step == 'enhanced')
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text('Ảnh này dùng khi xuất PNG, JPG và PDF. Chữ được đọc trên ảnh đã làm phẳng.',
                    textAlign: TextAlign.center, style: TextStyle(color: AppTheme.muted)),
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
