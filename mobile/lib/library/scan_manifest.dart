part of 'scan_store.dart';

typedef _Json = Map<String, dynamic>;

_Json _manifest(
  String title,
  List<PageImage> pages,
  JobViewState state,
  List<String> formats,
  String documentId,
  String revisionId,
  DateTime createdAt,
  bool isPartial,
) {
  if (state.stage != JobStage.done || pages.any((p) => p.bytes.isEmpty)) throw _unreadable;
  final data = {
    'version': 1,
    'title': title,
    'createdAt': createdAt.toUtc().toIso8601String(),
    'documentId': documentId,
    'revisionId': revisionId,
    'isPartial': isPartial,
    'formats': formats,
    'pages': [
      for (final page in pages)
        {'mime': page.mime, 'rotation': page.rotation, 'corners': page.corners, 'outline': page.outline},
    ],
    'elapsedSeconds': state.elapsedSeconds,
    'warnings': state.warnings,
    'lines': [for (final line in state.recognizedLines) line.toJson()],
    'tables': [for (final table in state.tables) table.toJson()],
    'lowConfidence': [
      for (final line in state.lowConfidence)
        {
          'page_index': line.pageIndex,
          'line_id': line.lineId,
          'text': line.text,
          'confidence': line.confidence,
        },
    ],
  };
  _validate(data);
  return data;
}

bool _validPoints(Object? points, int min, int max) =>
    points is List &&
    points.length >= min &&
    points.length <= max &&
    points.every(
      (point) => point is List && point.length == 2 && point.every((v) => v is num && v.isFinite && v >= 0),
    );

void _validatePage(Object? page) {
  if (page is! Map ||
      !{'image/png', 'image/jpeg'}.contains(page['mime']) ||
      page['rotation'] is! int ||
      !{0, 90, 180, 270}.contains(page['rotation'])) {
    throw _unreadable;
  }
  final corners = page['corners'];
  final outline = page['outline'];
  if (corners != null && !_validPoints(corners, 4, 4)) throw _unreadable;
  if (outline != null &&
      (corners == null ||
          outline is! List ||
          outline.length != 4 ||
          !outline.every((edge) => _validPoints(edge, 2, 33)))) {
    throw _unreadable;
  }
}

void _validateLine(Object? line, int count) {
  if (line is! Map || line['text'] is! String || line['line_id'] is! String) throw _unreadable;
  final index = line['page_index'];
  final score = line['confidence'];
  if (index is! int || index < 0 || index >= count) throw _unreadable;
  if (score != null && (score is! num || !score.isFinite || score < 0 || score > 1)) {
    throw _unreadable;
  }
}

void _validate(_Json data) {
  final id = RegExp(r'^[a-zA-Z0-9_-]{1,128}$');
  final pages = data['pages'];
  final formats = data['formats'];
  if (data['version'] != 1 ||
      ScanStore.validateTitle(data['title']) != null ||
      !id.hasMatch(data['documentId']) ||
      !id.hasMatch(data['revisionId']) ||
      DateTime.tryParse(data['createdAt']) == null ||
      data['isPartial'] is! bool ||
      formats is! List ||
      formats.any((f) => !_formats.contains(f)) ||
      pages is! List ||
      pages.isEmpty ||
      pages.length > 40 ||
      data['lines'] is! List ||
      data['lowConfidence'] is! List ||
      data['warnings'] is! List) {
    throw _unreadable;
  }
  final seconds = data['elapsedSeconds'];
  if (seconds != null && (seconds is! num || !seconds.isFinite || seconds < 0)) throw _unreadable;
  for (final page in pages) {
    _validatePage(page);
  }
  for (final key in ['lines', 'lowConfidence']) {
    for (final line in data[key]) {
      _validateLine(line, pages.length);
    }
  }
}

Future<_Json> _readManifest(Directory dir) async {
  final file = File('${dir.path}/manifest.json');
  if (!await _regular(file)) throw _unreadable;
  final data = jsonDecode(await file.readAsString()) as _Json;
  _validate(data);
  return data;
}

Future<void> _commit(Directory dir, _Json data) async {
  final stage = await dir.createTemp('.update-');
  try {
    final file = await File('${stage.path}/manifest').writeAsString(jsonEncode(data), flush: true);
    await file.rename('${dir.path}/manifest.json');
  } finally {
    await stage.delete(recursive: true);
  }
}

Future<ScanSummary> _summary(Directory dir, String id, _Json data) async {
  final formats = <String>[];
  for (final format in data['formats']) {
    if (await _regular(File('${dir.path}/saved.$format'))) formats.add(format);
  }
  return ScanSummary(
    id: id,
    title: data['title'],
    createdAt: DateTime.parse(data['createdAt']).toLocal(),
    formats: List.unmodifiable(formats),
  );
}

List<List<double>> _points(List points) => [
  for (final point in points) [for (final v in point as List) (v as num).toDouble()],
];

Future<PageImage> _readPage(Directory dir, int i, _Json json) async {
  final file = File('${dir.path}/page-$i');
  if (!await _regular(file) || await file.length() == 0) throw _unreadable;
  final mime = json['mime'] as String;
  final extension = mime == 'image/png' ? 'png' : 'jpg';
  return PageImage(
    await file.readAsBytes(),
    mime,
    'page-$i.$extension',
    rotation: json['rotation'],
    corners: json['corners'] == null ? null : _points(json['corners']),
    outline: json['outline'] == null ? null : [for (final edge in json['outline']) _points(edge)],
  );
}

Future<SavedScan> _restore(Directory dir, ScanSummary summary, _Json data) async {
  final files = {for (final f in summary.formats) f: '${dir.path}/saved.$f'};
  final pages = data['pages'] as List;
  return SavedScan(
    id: summary.id,
    title: summary.title,
    createdAt: summary.createdAt,
    formats: summary.formats,
    documentId: data['documentId'],
    revisionId: data['revisionId'],
    isPartial: data['isPartial'],
    files: Map.unmodifiable(files),
    pages: List.unmodifiable([for (var i = 0; i < pages.length; i++) await _readPage(dir, i, pages[i])]),
    state: JobViewState(
      JobStage.done,
      progress: 100,
      elapsedSeconds: (data['elapsedSeconds'] as num?)?.toDouble(),
      warnings: List<String>.unmodifiable(data['warnings']),
      filePath: files['docx'],
      lowConfidence: List.unmodifiable([
        for (final line in data['lowConfidence']) LowConfidenceLine.fromJson(line),
      ]),
      recognizedLines: List.unmodifiable([for (final line in data['lines']) RecognizedLine.fromJson(line)]),
      // Optional: documents saved before APP-TABLE-01 have none.
      tables: List.unmodifiable(TableBlock.listFrom(data['tables'])),
    ),
  );
}
