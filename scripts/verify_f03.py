"""Verify F03 with explicit non-training modules (F01 + F02 + tests/f03); never test discovery.

Checks:
  unit       -> unittest on the safelisted modules (default)
  coverage   -> same run under coverage; core src/scan_service must reach >= 80 %
  contracts  -> docs/requirements/contracts/validate_contracts.py
  decode-equivalence -> tests/f03/test_recognizer_equivalence.py with F03_RUN_HEAVY=1 (555 N2 val crops)
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))
from dataset_contracts import write_json_new
from verify_f02 import DENIED, F01_TESTS, F02_TESTS

F03_TESTS = ('f03.test_model_lock', 'f03.test_store', 'f03.test_auth', 'f03.test_contracts',
             'f03.test_jobs', 'f03.test_retention', 'f03.test_geometry', 'f03.test_ir_builder',
             'f03.test_docx_writer', 'f03.test_job_failures', 'f03.test_low_confidence',
             'f03.test_recognizer_equivalence', 'f03.test_pipeline_single_page', 'f03.test_verify_f03',
             'f03.test_quality', 'f03.test_orientation', 'f03.test_dewarp', 'f03.test_text_detector',
             'f03.test_pipeline_lines', 'f03.test_tables', 'f03.test_docx_structure', 'f03.test_layout',
             'f03.test_reading_order', 'f03.test_page_detect', 'f03.test_page_outline',
             'f03.test_line_straighten', 'f03.test_structure', 'f03.test_text_fix',
             'f03.test_scan_pdf', 'f03.test_pdf_writer', 'f03.test_multipage', 'f03.test_page_views', 'f03.test_user_outline', 'f03.test_paragraph_style', 'f03.test_code_block',
             'f03.test_paragraph_spacing', 'f03.test_code_block_o3', 'f03.test_code_block_o4',
             'f03.test_multiformat_export', 'f03.test_source_geometry', 'f03.test_source_polygon_export')
CORE_MIN_COVERAGE = 80.0
REPORT_DIR = ROOT / 'outputs/f03'
ENV = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1'}


def _run(command, cwd, env=None, timeout=3600):
    try:
        result = subprocess.run(command, cwd=cwd, env=env or ENV, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=timeout)
        return {'passed': result.returncode == 0, 'exit_code': result.returncode,
                'command': ' '.join(map(str, command[1:])),
                'stdout_tail': result.stdout[-4000:], 'stderr_tail': result.stderr[-8000:]}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'passed': False, 'error_type': type(error).__name__}


def select_modules(f03_only=False):
    modules = F03_TESTS if f03_only else F01_TESTS + F02_TESTS + F03_TESTS
    if {name.rsplit('.', 1)[-1] for name in modules} & DENIED:
        raise ValueError('Training/discovery is forbidden in F03 verification')
    return modules


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--f03-only', action='store_true')
    parser.add_argument('--check', choices=('unit', 'coverage', 'contracts', 'decode-equivalence'),
                        action='append')
    parser.add_argument('--list-tests', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    modules = select_modules(args.f03_only)
    if args.report:
        target = args.report.resolve()
        if not target.is_relative_to(REPORT_DIR.resolve()) or target.exists():
            print(json.dumps({'passed': False, 'error': 'Report must be a new file under outputs/f03'}))
            return 1
    if args.list_tests:
        print(json.dumps({'test_modules': modules}))
        return 0
    checks = {}
    wanted = args.check or ['coverage', 'contracts']
    unittest = ['-B', '-X', 'utf8', '-m', 'unittest', '-v', *modules]
    if 'unit' in wanted:
        checks['unit'] = _run([sys.executable, *unittest], ROOT / 'tests')
    if 'coverage' in wanted:
        data = REPORT_DIR / '.coverage.verify'
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        env = {**ENV, 'COVERAGE_FILE': str(data)}
        run = _run([sys.executable, '-m', 'coverage', 'run', f'--source={ROOT / "src/scan_service"}',
                    *unittest[3:]], ROOT / 'tests', env)
        summary = _run([sys.executable, '-m', 'coverage', 'report', '--precision=1', '--format=total'],
                       ROOT / 'tests', env)
        try:
            percent = float(summary['stdout_tail'].strip()) if summary.get('passed') else None
        except ValueError:
            percent = None
        checks['unit'] = run
        checks['coverage'] = {'passed': run['passed'] and percent is not None and percent >= CORE_MIN_COVERAGE,
                              'core': 'src/scan_service', 'percent': percent, 'minimum': CORE_MIN_COVERAGE}
    if 'contracts' in wanted:
        checks['contracts'] = _run([sys.executable, '-B', '-X', 'utf8', 'validate_contracts.py'],
                                   ROOT / 'docs/requirements/contracts')
    if 'decode-equivalence' in wanted:
        checks['decode_equivalence'] = _run(
            [sys.executable, '-B', '-X', 'utf8', '-m', 'unittest', '-v', 'f03.test_recognizer_equivalence'],
            ROOT / 'tests', {**ENV, 'F03_RUN_HEAVY': '1'}, timeout=7200)
    report = {'passed': all(item['passed'] for item in checks.values()), 'test_modules': modules,
              'checks': checks, 'selection': 'explicit_nontraining_only',
              'real_independent_gold': 'NOT_SUPPLIED', 'accuracy_claimed': False}
    if args.report:
        write_json_new(args.report, report)
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
