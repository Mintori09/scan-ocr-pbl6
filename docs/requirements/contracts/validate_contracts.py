"""Offline design-contract checks; no API, database or model execution."""
from pathlib import Path
import json
import math

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
import yaml


ROOT = Path(__file__).resolve().parent
BASE = "https://example.invalid/contracts/openapi.json"


def _load_json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def _require(condition, path, message):
    if not condition:
        raise ValueError(f"{path}: {message}")


def _finite_numbers(value, path):
    if isinstance(value, float):
        _require(math.isfinite(value), path, "number must be finite")
    elif isinstance(value, dict):
        for key, child in value.items():
            _finite_numbers(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _finite_numbers(child, f"{path}[{index}]")


def validate_ir_schema(ir):
    """Validate DocumentIR structure and formats using only the local schema."""
    schema = _load_json("document_ir.schema.json")
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(ir)
    _finite_numbers(ir, "ir")


def _geometry(value, container, path):
    x1, y1, x2, y2 = value["bbox"]
    left, top, right, bottom = container
    _require(left <= x1 < x2 <= right and top <= y1 < y2 <= bottom,
             f"{path}.bbox", "must have positive area within its container")
    for index, (x, y) in enumerate(value.get("polygon", [])):
        _require(x1 <= x <= x2 and y1 <= y <= y2,
                 f"{path}.polygon[{index}]", "point must be inside its bbox")
    polygon = value.get("polygon")
    if polygon is not None:
        _require(len({tuple(point) for point in polygon}) >= 3,
                 f"{path}.polygon", "must have at least three unique vertices")
        twice_area = sum(x * polygon[(index + 1) % len(polygon)][1]
                         - y * polygon[(index + 1) % len(polygon)][0]
                         for index, (x, y) in enumerate(polygon))
        _require(twice_area != 0 and (isinstance(twice_area, int) or math.isfinite(twice_area)),
                 f"{path}.polygon", "must have finite nonzero area")


def _register_id(identifier, seen, path):
    _require(identifier not in seen, path, "duplicate ID in document revision")
    seen.add(identifier)


def _validate_source(points, width, height, path):
    _require(all(0 <= x <= width - 1 and 0 <= y <= height - 1 for x, y in points),
             path, "point outside the source image")
    _require(len(set(map(tuple, points))) >= 4, path, "expected at least four distinct points")
    twice_area = sum(x * ny - y * nx for (x, y), (nx, ny) in zip(points, points[1:] + points[:1]))
    _require(twice_area != 0, path, "source polygon must have nonzero area")


def _validate_lines(lines, container, seen, path, source_size):
    for index, line in enumerate(lines):
        line_path = f"{path}[{index}]"
        _register_id(line["line_id"], seen, f"{line_path}.line_id")
        _geometry(line, container, line_path)
        if "source_polygon" in line:
            _validate_source(line["source_polygon"], *source_size, f"{line_path}.source_polygon")


def _validate_parents(elements, path):
    parents = {element["element_id"]: element.get("parent_id") for element in elements}
    complete = set()
    for identifier in parents:
        chain = set()
        current = identifier
        while current is not None and current not in complete:
            _require(current in parents, path, "parent must reference an element on the same page")
            _require(current not in chain, path, "parent cycle is not allowed")
            chain.add(current)
            current = parents[current]
        complete.update(chain)


def _validate_table(element, seen, path, source_size):
    table = element.get("table")
    _require(table is not None, f"{path}.table", "table element requires a grid")
    rectangles = []
    covered_area = 0
    for index, cell in enumerate(table["cells"]):
        cell_path = f"{path}.table.cells[{index}]"
        _register_id(cell["cell_id"], seen, f"{cell_path}.cell_id")
        _geometry(cell, element["bbox"], cell_path)
        _validate_lines(cell.get("lines", []), cell["bbox"], seen, f"{cell_path}.lines", source_size)
        row_end, col_end = cell["row"] + cell["rowspan"], cell["col"] + cell["colspan"]
        _require(row_end <= table["rows"] and col_end <= table["cols"], cell_path,
                 "cell span extends outside the table grid")
        if table["status"] == "valid":
            overlaps = any(cell["row"] < previous_row_end and previous_row < row_end
                           and cell["col"] < previous_col_end and previous_col < col_end
                           for previous_row, previous_col, previous_row_end, previous_col_end
                           in rectangles)
            _require(not overlaps, cell_path, "cell spans overlap")
            rectangles.append((cell["row"], cell["col"], row_end, col_end))
            covered_area += cell["rowspan"] * cell["colspan"]
    if table["status"] == "valid":
        _require(covered_area == table["rows"] * table["cols"], f"{path}.table",
                 "valid table must cover every grid slot exactly once")


def _validate_transform(transform, path):
    h, inverse = transform["source_to_canonical"], transform["canonical_to_source"]
    product = [sum(h[3 * i + t] * inverse[3 * t + j] for t in range(3))
               for i in range(3) for j in range(3)]
    scale = product[8]
    _require(all(math.isfinite(number) for number in product) and abs(scale) > 1e-12,
             path, "transform pair must have a finite nonzero product scale")
    _require(all(abs(product[i] / scale - (1 if i in (0, 4, 8) else 0)) < 1e-5
                 for i in range(9)), path, "homography pair must be inverse up to scale")


def _validate_page(page, seen, path):
    elements = page["elements"]
    ids = {element["element_id"] for element in elements}
    order = page["reading_order"]
    expected = {element["element_id"] for element in elements if element.get("parent_id") is None}
    _require(len(order) == len(set(order)) and set(order) == expected,
             f"{path}.reading_order", "must contain every top-level element exactly once")
    if page["status"] == "failed":
        _require(any(warning.strip() for warning in page["warnings"]),
                 f"{path}.warnings", "failed page requires a nonempty warning")
    _validate_parents(elements, f"{path}.elements.parent_id")
    container = (0, 0, page["width_px"], page["height_px"])
    source_size = (page["source_width_px"], page["source_height_px"])
    for index, element in enumerate(elements):
        element_path = f"{path}.elements[{index}]"
        _register_id(element["element_id"], seen, f"{element_path}.element_id")
        _geometry(element, container, element_path)
        _validate_lines(element.get("lines", []), element["bbox"], seen, f"{element_path}.lines", source_size)
        caption_for = element.get("attributes", {}).get("caption_for")
        _require(caption_for is None or caption_for in ids, f"{element_path}.attributes.caption_for",
                 "caption must reference an element on the same page")
        if element["kind"] == "figure":
            _require(element.get("image_ref") is not None, f"{element_path}.image_ref",
                     "figure requires an image reference")
        if element["kind"] == "table":
            _validate_table(element, seen, element_path, source_size)
    _validate_transform(page["transform"], f"{path}.transform")


def validate_semantics(ir):
    """Validate schema and cross-field IR invariants, raising explicit errors."""
    validate_ir_schema(ir)
    pages = ir["pages"]
    page_ids = [page["page_id"] for page in pages]
    _require(page_ids == ir["page_order"], "ir.page_order", "must match pages in canonical order")
    _require([page["page_index"] for page in pages] == list(range(len(pages))),
             "ir.pages.page_index", "must be consecutive in canonical order")
    seen = set()
    for index, page in enumerate(pages):
        _register_id(page["page_id"], seen, f"ir.pages[{index}].page_id")
        _validate_page(page, seen, f"ir.pages[{index}]")


def validate_api_schema(name, value):
    """Validate one OpenAPI component against local resources, without fetching refs."""
    api = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
    schema = _load_json("document_ir.schema.json")
    registry = Registry().with_resource(
        "https://example.invalid/contracts/document_ir.schema.json", Resource.from_contents(schema))
    wrapper = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": BASE,
               "$ref": f"#/components/schemas/{name}", "components": api["components"]}
    Draft202012Validator.check_schema(wrapper)
    Draft202012Validator(wrapper, registry=registry, format_checker=FormatChecker()).validate(value)
    _finite_numbers(value, name)


def validate_api_semantics(name, value):
    """Validate a component and cross-field rules not expressible by JSON Schema."""
    validate_api_schema(name, value)
    if name == "Metric":
        low, high = value["ci_low"], value["ci_high"]
        _require(low is None or high is None or low <= high, "Metric.ci_low",
                 "must not exceed ci_high when both bounds are numeric")
    elif name == "IR":
        validate_semantics(value)
    elif name == "Export":
        for index, line in enumerate(value["diagnostics"].get("recognized_lines", [])):
            if "source_polygon" in line:
                _validate_source(line["source_polygon"], line["source_width"], line["source_height"],
                                 f"Export.diagnostics.recognized_lines[{index}].source_polygon")


def main():
    validate_semantics(_load_json("document_ir.example.json"))
    examples = _load_json("api_examples.json")
    count = 0
    for name, example in examples.items():
        if name == "IR":
            continue
        validate_api_semantics(name, example)
        count += 1
    api = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
    methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    operations = sum(key in methods for item in api["paths"].values() for key in item)
    _require(operations == 40, "openapi.paths",
             "expected 40 HTTP operations (38 baseline + F03 POST /auth/device + GET page image)")
    print(f"PASS: IR JSON Schema + semantic fixture; {count} API component examples; "
          f"{operations} operations. SQL/runtime/model tests NOT RUN.")


if __name__ == "__main__":
    main()
