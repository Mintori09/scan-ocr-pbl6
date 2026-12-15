"""T098: reading runs on the unenhanced page; the M4 enhancement is the app's scan feature, an image PDF export
(format pdf, pdf_kind image: raster pages, not searchable; SDD export spec). These tests load no model: the
enhancement is a stand-in function, or mode raw."""
import io
import re
import unittest

import numpy as np
from PIL import Image

from .support import temp_settings
from scan_service.api import export_problem
from scan_service.export.image_pdf import write_image_pdf
from scan_service.pipeline import Processor
from scan_service.store import Store


def png(color, size=(400, 566)):
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


def pages_of(pdf):
    return len(re.findall(rb'/Type\s*/Page\b', pdf))


def stub_ir(ids):
    """Only what the image PDF needs: page order, status and the selected / original artifacts."""
    pages = []
    for index, (status, selected, original) in enumerate(ids):
        pages.append({'page_index': index, 'status': status, 'selected': {'artifact_id': selected},
                      'original': {'artifact_id': original}})
    return {'pages': pages}


class ImagePdfTests(unittest.TestCase):
    def test_one_pdf_page_per_page_and_only_ready_pages_are_enhanced(self):
        blobs = {'s0': png((200, 200, 200)), 's1': png((180, 180, 180)), 'o2': png((90, 90, 90))}
        seen = []

        def enhance(img):
            seen.append(img.shape)
            return np.full_like(img, 255)
        data, info = write_image_pdf(stub_ir([('ready', 's0', 'o0'), ('ready', 's1', 'o1'), ('failed', 'o2', 'o2')]),
                                     blobs.__getitem__, enhance)
        self.assertTrue(data.startswith(b'%PDF'))
        self.assertEqual(pages_of(data), 3)
        self.assertEqual(len(seen), 2, 'the failed page is printed from its original, not enhanced')
        self.assertEqual(info, {'pages': 3, 'enhanced': 2})

    def test_pages_are_a4_wide(self):
        data, _info = write_image_pdf(stub_ir([('ready', 's0', 'o0')]), {'s0': png((255, 255, 255))}.__getitem__)
        box = re.search(rb'/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)', data)
        self.assertAlmostEqual(float(box.group(1)), 595.4, delta=1.0)     # 8.27 in x 72 pt
        self.assertAlmostEqual(float(box.group(2)) / float(box.group(1)), 566 / 400, delta=0.01)


class ExportJobTests(unittest.TestCase):
    def test_image_pdf_export_job(self):
        settings, _ = temp_settings(profile_overrides={'scan': {'enhance': 'raw'}})
        store = Store(settings)
        full = settings.profile()
        proc = Processor(store, settings, {}, full, store.ensure_profile(full))
        user = {'id': store.create_user()}
        doc = store.create_document(user['id'], 'Scan')
        art = store.put_artifact(doc['id'], 'selected', png((210, 210, 210)), 'image/png', 400, 566)
        job = store.create_job(doc['id'], user['id'], 'process', {})
        revision = store.create_revision(doc['id'], job['id'], stub_ir([('ready', art['id'], art['id'])]), user['id'])
        export_job = store.create_job(doc['id'], user['id'], 'export',
                                      {'revision_id': revision['id'], 'format': 'pdf', 'mode': 'editable',
                                       'pdf_kind': 'image', 'allow_partial': False})
        out = proc.export(export_job, None)
        self.assertEqual(out['status'], 'SUCCEEDED')
        export = store.get_export(out['output_id'])
        self.assertEqual((export['format'], export['pdf_kind']), ('pdf', 'image'))
        stored = store.get_artifact(export['artifact_id'])
        self.assertEqual(stored['mime'], 'application/pdf')
        self.assertTrue(store.read_artifact(stored['id']).startswith(b'%PDF'))


class ExportRequestTests(unittest.TestCase):
    def test_docx_and_image_pdf_are_accepted(self):
        self.assertIsNone(export_problem('docx', 'editable', None))
        self.assertIsNone(export_problem('pdf', 'editable', 'image'))
        self.assertIsNone(export_problem('pdf', 'high_fidelity', 'image'))

    def test_unknown_and_mismatched_pdf_kinds_are_refused(self):
        self.assertIsNotNone(export_problem('pdf', 'editable', 'scanned'))
        self.assertIsNotNone(export_problem('docx', 'editable', 'image'))
        self.assertIsNotNone(export_problem('pdf', 'editable', None))
        self.assertIsNotNone(export_problem('docx', 'high_fidelity', None))


class ProfileTests(unittest.TestCase):
    def test_reading_is_raw_and_the_scan_feature_uses_m4(self):
        settings, _ = temp_settings(lock_profiles=None)
        profile = settings.profile()
        self.assertEqual(profile['enhance']['mode'], 'raw')
        self.assertEqual(profile['scan']['enhance'], 'm4')
        self.assertIn('originalM4', settings.locked_profile_ids(), 'M4 stays hash-locked for the scan feature')


if __name__ == '__main__':
    unittest.main()
