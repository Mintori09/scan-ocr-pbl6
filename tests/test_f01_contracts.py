"""Synthetic contract fixtures only; no model, database or network execution."""
from copy import deepcopy
from contextlib import redirect_stdout
import csv
import importlib.util
import io
import json
import math
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
import yaml


CONTRACTS = Path(__file__).resolve().parents[1] / "docs/requirements/contracts"
SPEC = importlib.util.spec_from_file_location("f01_contracts", CONTRACTS / "validate_contracts.py")
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)


class IrContractTests(unittest.TestCase):
    def setUp(self):
        self.ir = json.loads((CONTRACTS / "document_ir.example.json").read_text(encoding="utf-8"))
        self.page = self.ir["pages"][0]

    def test_self_parent_is_rejected(self):
        self.page["elements"][0]["parent_id"] = "e1"
        self.page["reading_order"] = ["e2"]
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_outside_polygon_is_rejected(self):
        self.page["elements"][0]["polygon"] = [[-1, 90], [1300, 90], [120, 160]]
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_cell_outside_table_is_rejected(self):
        self.page["elements"][1]["table"]["cells"][0]["bbox"][0] = 50
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_failed_page_without_warning_is_rejected(self):
        self.page["status"] = "failed"
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_long_parent_cycle_is_rejected(self):
        self.page["elements"][0]["parent_id"] = "e2"
        self.page["elements"][1]["parent_id"] = "e1"
        self.page["reading_order"] = []
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_nonfinite_polygon_is_rejected(self):
        for number in (math.nan, math.inf, -math.inf):
            with self.subTest(number=number):
                self.page["elements"][0]["polygon"] = [[number, 90], [1300, 90], [120, 160]]
                with self.assertRaises((ValueError, ValidationError)):
                    validator.validate_semantics(self.ir)

    def test_polygon_must_be_contained_by_its_bbox(self):
        self.page["elements"][0]["polygon"] = [[119, 90], [1300, 90], [120, 160]]
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_polygon_requires_three_unique_vertices_and_positive_area(self):
        polygons = ([[120, 90], [120, 90], [120, 90]],
                    [[120, 90], [1300, 90], [120, 90]],
                    [[120, 90], [710, 125], [1300, 160]])
        for polygon in polygons:
            with self.subTest(polygon=polygon):
                self.page["elements"][0]["polygon"] = polygon
                with self.assertRaisesRegex(ValueError, "polygon"):
                    validator.validate_semantics(self.ir)

    def test_polygon_orientation_does_not_change_validity(self):
        polygon = [[120, 90], [1300, 90], [1300, 160], [120, 160]]
        for vertices in (polygon, polygon[::-1]):
            with self.subTest(vertices=vertices):
                self.page["elements"][0]["polygon"] = vertices
                validator.validate_semantics(self.ir)

    def test_polygon_area_must_be_finite(self):
        self.page.update(width_px=10**161, height_px=10**161,
                         elements=self.page["elements"][:1], reading_order=["e1"])
        self.page["elements"][0].update(
            bbox=[0.0, 0.0, 1e160, 1e160],
            polygon=[[0.0, 0.0], [1e160, 0.0], [1e160, 1e160], [0.0, 1e160]])
        with self.assertRaisesRegex(ValueError, "polygon.*area"):
            validator.validate_semantics(self.ir)

    def test_duplicate_reading_order_is_rejected(self):
        self.page["reading_order"].append("e1")
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_cell_line_geometry_is_validated(self):
        self.page["elements"][1]["table"]["cells"][0]["lines"] = [
            {"line_id": "line1", "bbox": [99, 300, 120, 330], "text_raw": "", "confidence": None}
        ]
        with self.assertRaises((ValueError, ValidationError)):
            validator.validate_semantics(self.ir)

    def test_existing_synthetic_fixture_is_valid_and_immutable(self):
        original = deepcopy(self.ir)
        validator.validate_ir_schema(self.ir)
        validator.validate_semantics(self.ir)
        self.assertEqual(self.ir, original)

    def test_valid_polygons_lines_and_parent_chain(self):
        heading = self.page["elements"][0]
        heading["polygon"] = [[120, 90], [1300, 90], [1300, 160], [120, 160]]
        heading["lines"] = [{"line_id": "l1", "bbox": [120, 90, 1300, 160],
                             "polygon": heading["polygon"], "text_raw": "", "confidence": None}]
        child = {**heading, "element_id": "child", "parent_id": "e1", "lines": []}
        self.page["elements"].append(child)
        validator.validate_semantics(self.ir)

    def test_failed_empty_page_with_warning_is_valid(self):
        self.page.update(status="failed", elements=[], reading_order=[], warnings=["OCR_FAILED"])
        validator.validate_semantics(self.ir)

    def test_invalid_page_and_element_relations(self):
        changes = (
            lambda ir: ir.update(page_order=[]),
            lambda ir: ir["pages"][0].update(page_index=1),
            lambda ir: ir["pages"][0]["elements"][0].update(element_id="e2"),
            lambda ir: ir["pages"][0]["elements"][0].update(parent_id="missing"),
            lambda ir: ir["pages"][0]["elements"][0].update(attributes={"caption_for": "missing"}),
            lambda ir: ir["pages"][0]["elements"][0].update(kind="figure"),
            lambda ir: ir["pages"][0]["elements"][1].update(table=None),
            lambda ir: ir["pages"][0].update(status="failed", warnings=["   "]),
        )
        for index, change in enumerate(changes):
            with self.subTest(change=index):
                ir = deepcopy(self.ir)
                change(ir)
                with self.assertRaises(ValueError):
                    validator.validate_semantics(ir)

    def test_invalid_table_geometry_and_topology(self):
        for field, value in (("cell_id", "c2"), ("row", 2), ("colspan", 4), ("col", 1)):
            with self.subTest(field=field):
                ir = deepcopy(self.ir)
                ir["pages"][0]["elements"][1]["table"]["cells"][0][field] = value
                with self.assertRaises(ValueError):
                    validator.validate_semantics(ir)
        self.page["elements"][1]["table"]["cells"].pop()
        with self.assertRaisesRegex(ValueError, "cover every grid slot"):
            validator.validate_semantics(self.ir)

    def test_review_table_allows_unresolved_grid_but_requires_containment(self):
        table = self.page["elements"][1]["table"]
        table.update(status="needs_review", cells=table["cells"][:1])
        validator.validate_semantics(self.ir)
        table["cells"][0]["bbox"][0] = 99
        with self.assertRaisesRegex(ValueError, "container"):
            validator.validate_semantics(self.ir)

    def test_large_valid_grid_does_not_expand_logical_slots(self):
        table = self.page["elements"][1]["table"]
        cell = {**table["cells"][0], "row": 0, "col": 0,
                "rowspan": 10**9, "colspan": 10**9,
                "bbox": self.page["elements"][1]["bbox"][:]}
        table.update(rows=10**9, cols=10**9, cells=[cell])

        def bounded_range(*arguments):
            sequence = range(*arguments)
            if len(sequence) > 10_000:
                self.fail("validator attempted to enumerate a huge logical grid")
            return sequence

        with patch.object(validator, "range", side_effect=bounded_range, create=True):
            validator.validate_semantics(self.ir)

    def test_line_bbox_and_polygon_stay_within_container(self):
        for bbox, polygon in (([0, 0, 10, 10], [[0, 0], [10, 0], [0, 10]]),
                              ([120, 90, 1300, 160], [[119, 90], [1300, 90], [120, 160]])):
            with self.subTest(bbox=bbox, polygon=polygon):
                self.page["elements"][0]["lines"] = [
                    {"line_id": "line1", "bbox": bbox, "polygon": polygon,
                     "text_raw": "", "confidence": None}]
                with self.assertRaisesRegex(ValueError, "bbox|polygon"):
                    validator.validate_semantics(self.ir)

    def test_missing_required_geometry_is_schema_error(self):
        del self.page["elements"][0]["bbox"]
        with self.assertRaises(ValidationError):
            validator.validate_ir_schema(self.ir)

    def test_nonfinite_bbox_and_transform_are_rejected(self):
        for field in ("bbox", "transform"):
            for number in (math.nan, math.inf, -math.inf):
                with self.subTest(field=field, number=number):
                    ir = deepcopy(self.ir)
                    if field == "bbox":
                        ir["pages"][0]["elements"][0]["bbox"][0] = number
                    else:
                        ir["pages"][0]["transform"]["source_to_canonical"][0] = number
                    with self.assertRaisesRegex(ValueError, "finite"):
                        validator.validate_semantics(ir)

    def test_noninverse_and_singular_homographies_are_rejected(self):
        for matrix in ([0] * 9, [2, 0, 0, 0, 1, 0, 0, 0, 1], [1e308] * 9):
            with self.subTest(matrix=matrix):
                self.page["transform"]["source_to_canonical"] = matrix
                with self.assertRaisesRegex(ValueError, "transform"):
                    validator.validate_semantics(self.ir)

    def test_eval_template_has_23_columns_and_no_measured_results(self):
        path = CONTRACTS.parent / "configs/eval_runs.template.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(len(rows[0]), 23)
        for row in rows[1:]:
            with self.subTest(run=row[0]):
                self.assertEqual(len(row), 23)
                record = dict(zip(rows[0], row))
                self.assertEqual(record["status"], "NOT_EVALUATED")
                self.assertEqual(record["p95_seconds"], "")
                self.assertTrue(all(record[key] == "" for key in rows[0][3:21]))


class ApiSchemaRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
        cls.examples = json.loads((CONTRACTS / "api_examples.json").read_text(encoding="utf-8"))

    def validate(self, name, value):
        wrapper = {"$ref": f"#/components/schemas/{name}", "components": self.api["components"]}
        Draft202012Validator(wrapper).validate(value)

    def test_export_format_and_pdf_kind_follow_sql_constraint(self):
        for format_name, pdf_kind in (("docx", "image"), ("docx", "searchable"), ("pdf", None)):
            with self.subTest(format=format_name, pdf_kind=pdf_kind):
                value = {**self.examples["ExportCreate"], "format": format_name, "pdf_kind": pdf_kind}
                with self.assertRaises(ValidationError):
                    self.validate("ExportCreate", value)

    def test_missing_metric_value_requires_reason(self):
        value = {**self.examples["Metric"], "value": None, "reason": None}
        with self.assertRaises(ValidationError):
            self.validate("Metric", value)

    def test_missing_metric_fields_are_not_nullable_defaults(self):
        for field in ("value", "reason", "ci_low", "ci_high"):
            with self.subTest(field=field):
                value = deepcopy(self.examples["Metric"])
                del value[field]
                with self.assertRaises(ValidationError):
                    self.validate("Metric", value)

    def test_metric_ci_bounds_cannot_be_reversed(self):
        value = {**self.examples["Metric"], "ci_low": 0.2, "ci_high": 0.1}
        with self.assertRaisesRegex(ValueError, "ci_low"):
            validator.validate_api_semantics("Metric", value)

    def test_metric_nullable_bounds_follow_sql_semantics(self):
        for low, high in ((None, None), (None, 0.1), (0.1, None), (0.1, 0.1), (0.1, 0.2)):
            with self.subTest(low=low, high=high):
                value = {**self.examples["Metric"], "ci_low": low, "ci_high": high}
                validator.validate_api_semantics("Metric", value)

    def test_valid_export_combinations(self):
        for format_name, pdf_kind in (("docx", None), ("pdf", "image"), ("pdf", "searchable")):
            with self.subTest(format=format_name, pdf_kind=pdf_kind):
                value = {**self.examples["ExportCreate"], "format": format_name, "pdf_kind": pdf_kind}
                validator.validate_api_semantics("ExportCreate", value)

    def test_metric_unavailable_value_keeps_reason_and_is_immutable(self):
        value = {**self.examples["Metric"], "value": None, "reason": "NOT_EVALUATED",
                 "ci_low": None, "ci_high": None}
        original = deepcopy(value)
        validator.validate_api_semantics("Metric", value)
        self.assertEqual(value, original)

    def test_metric_numeric_fields_must_be_finite(self):
        for field in ("value", "ci_low", "ci_high"):
            for number in (math.nan, math.inf, -math.inf):
                with self.subTest(field=field, number=number):
                    value = {**self.examples["Metric"], field: number}
                    with self.assertRaisesRegex(ValueError, "finite"):
                        validator.validate_api_semantics("Metric", value)

    def test_api_and_existing_sql_check_expressions_agree(self):
        """Exercise actual portable CHECK expressions; this is not PostgreSQL migration testing."""
        sql = (CONTRACTS / "schema.sql").read_text(encoding="utf-8")
        export_check = sql.split("CHECK((format='docx'", 1)[1].split(",FOREIGN KEY", 1)[0]
        metric_checks = sql.split("reason text,", 1)[1].split(",UNIQUE", 1)[0]
        with sqlite3.connect(":memory:") as database:
            database.execute("CREATE TABLE exports(format text, pdf_kind text, CHECK((format='docx'"
                             + export_check + ")")
            database.execute("CREATE TABLE metrics(value real, reason text, ci_low real, ci_high real, "
                             + metric_checks + ")")
            for format_name, pdf_kind, valid in (("docx", None, True), ("pdf", "image", True),
                                                 ("pdf", "searchable", True), ("docx", "image", False),
                                                 ("pdf", None, False)):
                with self.subTest(format=format_name, pdf_kind=pdf_kind):
                    if valid:
                        database.execute("INSERT INTO exports VALUES (?, ?)", (format_name, pdf_kind))
                    else:
                        with self.assertRaises(sqlite3.IntegrityError):
                            database.execute("INSERT INTO exports VALUES (?, ?)", (format_name, pdf_kind))
            for value, reason, low, high, valid in ((None, None, None, None, False),
                                                   (None, "NOT_EVALUATED", None, None, True),
                                                   (0.1, None, 0.2, 0.1, False),
                                                   (0.1, None, None, 0.1, True)):
                metric = {**self.examples["Metric"], "value": value, "reason": reason,
                          "ci_low": low, "ci_high": high}
                with self.subTest(metric=metric):
                    if valid:
                        database.execute("INSERT INTO metrics VALUES (?, ?, ?, ?)", (value, reason, low, high))
                        validator.validate_api_semantics("Metric", metric)
                    else:
                        with self.assertRaises(sqlite3.IntegrityError):
                            database.execute("INSERT INTO metrics VALUES (?, ?, ?, ?)", (value, reason, low, high))
                        with self.assertRaises((ValueError, ValidationError)):
                            validator.validate_api_semantics("Metric", metric)


class EntrypointTests(unittest.TestCase):
    def test_import_does_not_read_fixtures_or_print_results(self):
        with patch.object(Path, "read_text", side_effect=AssertionError("unexpected fixture read")):
            with redirect_stdout(io.StringIO()) as output:
                SPEC.loader.exec_module(importlib.util.module_from_spec(SPEC))
        self.assertEqual(output.getvalue(), "")

    def test_main_validates_all_existing_examples(self):
        with redirect_stdout(io.StringIO()) as output:
            validator.main()
        self.assertIn("35 API component examples; 40 operations", output.getvalue())


if __name__ == "__main__":
    unittest.main()
