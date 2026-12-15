"""US4 / T065: several pages in one document, listed in order and re-orderable (FR-011, data-model
document_pages.page_index: unique per document, at most 40). Re-ordering applies to the next processing job; a
finished revision is a snapshot and keeps the order it was made in (openapi: "snapshot unaffected").
No model is loaded: the worker is off, jobs stay QUEUED."""
import sys
import unittest

from fastapi.testclient import TestClient

from .support import ROOT, png_bytes, temp_settings
from scan_service.api import create_app
from scan_service.store import Store, StoreError

CONTRACTS = ROOT / 'docs/requirements/contracts'
sys.path.insert(0, str(CONTRACTS))
from validate_contracts import validate_api_schema  # noqa: E402

PREFIX = '/api/v1'


def start(pages=3):
    settings, _ = temp_settings()
    client = TestClient(create_app(settings, start_worker=False))
    token = client.post(f'{PREFIX}/auth/device', json={}).json()['token']
    headers = {'Authorization': f'Bearer {token}'}
    doc = client.post(f'{PREFIX}/documents', json={'title': 'Nhiều trang', 'locale': 'vi-VN'}, headers=headers).json()
    upload = client.post(f"{PREFIX}/documents/{doc['id']}/sources", headers=headers,
                         files=[('files', (f'p{i}.png', png_bytes(), 'image/png')) for i in range(pages)])
    assert upload.status_code == 201, upload.text
    return client, headers, doc['id'], [p['id'] for p in upload.json()['pages']]


def order_of(client, headers, doc_id):
    body = client.get(f'{PREFIX}/documents/{doc_id}/pages?limit=100', headers=headers).json()
    return [p['id'] for p in body['items']], [p['page_index'] for p in body['items']]


class PageOrderApiTests(unittest.TestCase):
    def test_pages_are_listed_in_order_and_match_the_contract(self):
        client, headers, doc_id, ids = start(3)
        response = client.get(f'{PREFIX}/documents/{doc_id}/pages', headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        validate_api_schema('PageList', response.json())
        self.assertEqual(order_of(client, headers, doc_id), (ids, [0, 1, 2]))
        self.assertIsNone(response.json()['next_cursor'])

    def test_listing_pages_follows_limit_and_cursor(self):
        client, headers, doc_id, ids = start(5)
        first = client.get(f'{PREFIX}/documents/{doc_id}/pages?limit=2', headers=headers).json()
        self.assertEqual([p['id'] for p in first['items']], ids[:2])
        self.assertIsNotNone(first['next_cursor'])
        second = client.get(f"{PREFIX}/documents/{doc_id}/pages?limit=2&cursor={first['next_cursor']}", headers=headers).json()
        self.assertEqual([p['id'] for p in second['items']], ids[2:4])
        last = client.get(f"{PREFIX}/documents/{doc_id}/pages?limit=2&cursor={second['next_cursor']}", headers=headers).json()
        self.assertEqual([p['id'] for p in last['items']], ids[4:])
        self.assertIsNone(last['next_cursor'])

    def test_reorder_returns_the_new_order_and_keeps_indexes_contiguous(self):
        client, headers, doc_id, ids = start(4)
        new = [ids[2], ids[0], ids[3], ids[1]]
        response = client.patch(f'{PREFIX}/documents/{doc_id}/pages/order', headers=headers, json={'page_ids': new})
        self.assertEqual(response.status_code, 200, response.text)
        validate_api_schema('PageList', response.json())
        self.assertEqual([p['id'] for p in response.json()['items']], new)
        self.assertEqual(order_of(client, headers, doc_id), (new, [0, 1, 2, 3]))

    def test_a_full_document_of_40_pages_can_be_reversed(self):
        client, headers, doc_id, ids = start(40)
        response = client.patch(f'{PREFIX}/documents/{doc_id}/pages/order', headers=headers,
                                json={'page_ids': ids[::-1]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(order_of(client, headers, doc_id), (ids[::-1], list(range(40))))

    def test_anything_but_a_permutation_of_the_current_pages_is_refused_and_changes_nothing(self):
        client, headers, doc_id, ids = start(3)
        for bad in ([ids[0], ids[1]], [ids[0], ids[1], ids[2], ids[2]], [ids[0], ids[1], 'not-a-page'],
                    [ids[0], ids[0], ids[1]], []):
            with self.subTest(bad=bad):
                response = client.patch(f'{PREFIX}/documents/{doc_id}/pages/order', headers=headers,
                                        json={'page_ids': bad})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(order_of(client, headers, doc_id), (ids, [0, 1, 2]))

    def test_someone_elses_document_is_not_found(self):
        client, headers, doc_id, ids = start(2)
        other = client.post(f'{PREFIX}/auth/device', json={}).json()['token']
        response = client.patch(f'{PREFIX}/documents/{doc_id}/pages/order',
                                headers={'Authorization': f'Bearer {other}'}, json={'page_ids': ids[::-1]})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(client.patch(f'{PREFIX}/documents/{doc_id}/pages/order', json={'page_ids': ids}).status_code, 401)

    def test_reorder_is_refused_while_a_processing_job_is_active(self):
        client, headers, doc_id, ids = start(2)
        job = client.post(f'{PREFIX}/documents/{doc_id}/jobs', headers={**headers, 'Idempotency-Key': 'order-job-1'},
                          json={'profile_id': 'auto-v1'})
        self.assertEqual(job.status_code, 202, job.text)
        response = client.patch(f'{PREFIX}/documents/{doc_id}/pages/order', headers=headers, json={'page_ids': ids[::-1]})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(order_of(client, headers, doc_id), (ids, [0, 1]))


class StoreReorderTests(unittest.TestCase):
    def test_reorder_pages_is_atomic_when_the_ids_do_not_match(self):
        settings, _ = temp_settings()
        store = Store(settings)
        user = store.create_user()
        doc = store.create_document(user, 'Nhiều trang')
        pages = []
        for i in range(3):
            art = store.put_artifact(doc['id'], 'original', png_bytes(), 'image/png', 64, 64)
            pages.append(store.add_page(doc['id'], art, f'p{i}')['id'])
        with self.assertRaises(StoreError):
            store.reorder_pages(doc['id'], [pages[1], pages[0], 'missing'])
        self.assertEqual([p['id'] for p in store.list_pages(doc['id'])], pages)
        store.reorder_pages(doc['id'], pages[::-1])
        self.assertEqual([(p['id'], p['page_index']) for p in store.list_pages(doc['id'])],
                         list(zip(pages[::-1], [0, 1, 2])))
        # the check constraints are back on after a reorder
        with self.assertRaises(StoreError):
            store._exec('UPDATE document_pages SET page_index=99 WHERE id=?', (pages[0],))


if __name__ == '__main__':
    unittest.main()
