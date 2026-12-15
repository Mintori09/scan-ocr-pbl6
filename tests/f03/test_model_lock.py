"""T007: served weights must match the research manifest; tampered copies are refused (FR-017, SC-011)."""
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from . import ROOT
from scan_service import model_lock

M4 = 'originalM4'
VIETOCR = 'deployedVietOCRInheritedStage3'


class ModelLockTests(unittest.TestCase):
    def test_manifest_profiles_match_real_checkpoints(self):
        locked = model_lock.verify_profiles((M4, VIETOCR))
        self.assertEqual(set(locked), {M4, VIETOCR})
        self.assertTrue(locked[M4]['sha256'].startswith('b9ff6d2a'))
        self.assertTrue(locked[VIETOCR]['sha256'].startswith('77bc3964'))
        self.assertEqual(locked[M4]['ref'], f"{M4}@sha256:{locked[M4]['sha256']}")

    def test_tampered_temporary_copy_is_refused_and_original_untouched(self):
        original = ROOT / 'models/retrain/m4_nafnet_all/best.pt'
        before = model_lock.sha256_file(original)
        folder = Path(tempfile.mkdtemp(prefix='f03-lock-'))
        try:
            copy = folder / 'best.pt'
            shutil.copyfile(original, copy)
            with copy.open('r+b') as stream:
                stream.seek(1024)
                byte = stream.read(1)
                stream.seek(1024)
                stream.write(bytes([byte[0] ^ 0xFF]))
            with self.assertRaises(model_lock.ModelLockError):
                model_lock.verify_checkpoint(copy, before)
            model_lock.verify_checkpoint(original, before)
        finally:
            shutil.rmtree(folder)
        self.assertEqual(model_lock.sha256_file(original), before)

    def test_unknown_profile_is_refused(self):
        with self.assertRaises(model_lock.ModelLockError):
            model_lock.verify_profiles(('notAProfile',))

    def test_locked_m4_loads_with_restricted_loader(self):
        from scan_service.adapters import enhance
        model = enhance.load_locked('m4')
        self.assertFalse(model.training)

    def test_serving_code_never_trains(self):
        forbidden = re.compile(r'\.backward\(|optimizer|\.train\(|requires_grad_\(True\)|load_state_dict\([^)]*strict=False')
        for path in (ROOT / 'src/scan_service').rglob('*.py'):
            with self.subTest(path=path.name):
                self.assertIsNone(forbidden.search(path.read_text(encoding='utf-8')))


if __name__ == '__main__':
    unittest.main()
