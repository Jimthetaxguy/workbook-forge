"""XML parsing suite: ZIP decompress, quick-xml, lxml, ElementTree, Forge parser."""

from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from tools.bench.fixtures import ensure_fixture, fixture_specs
from tools.bench.harness import TimedResult, ensure_rust_example, measure, skipped, summarize


def _optional_lxml():
    try:
        from lxml import etree

        return etree
    except ImportError:
        return None


def _forge_parse(data: bytes) -> int:
    from workbook_forge.workbook import _safe_xml

    root = _safe_xml(data, "xl/worksheets/sheet1.xml")
    return sum(1 for _ in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"))


def _elementtree_parse(data: bytes) -> int:
    root = ET.fromstring(data)
    return sum(1 for _ in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"))


def _lxml_parse(etree: Any, data: bytes) -> int:
    root = etree.fromstring(data)
    return sum(1 for _ in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"))


def _zip_decompress(xlsx: Path) -> bytes:
    with zipfile.ZipFile(xlsx) as archive:
        return archive.read("xl/worksheets/sheet1.xml")


def _quick_xml_scan(binary: Path, xml_path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [str(binary), str(xml_path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return json.loads(result.stdout)


def run(
    *,
    fixture_dir: Path,
    warmup: int,
    repeats: int,
    smoke: bool = False,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    names = ["grid-smoke"] if smoke else ["grid-10000", "grid-100000"]
    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xml_scan")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("quick-xml.build", "xml", f"rust example unavailable: {exc}"))

    etree = _optional_lxml()
    for name in names:
        meta = ensure_fixture(name, fixture_dir, smoke=smoke)
        xlsx = Path(meta["xlsx"])
        xml_path = Path(meta.get("xml") or xlsx.with_suffix(".sheet1.xml"))
        if not xml_path.is_file():
            from tools.bench.fixtures import write_worksheet_xml

            write_worksheet_xml(xlsx, xml_path)

        expected = fixture_specs(smoke=smoke)[name].cells

        def decompress(path=xlsx):
            return _zip_decompress(path)

        samples, payload = measure(decompress, warmup=warmup, repeats=repeats)
        ok = isinstance(payload, (bytes, bytearray)) and len(payload) > 0
        results.append(
            summarize(
                f"{name}.zip-decompress",
                "xml",
                samples,
                ok=ok,
                detail={"bytes": len(payload) if ok else 0, "fingerprint": meta["fingerprint"]},
            )
        )
        xml_bytes = xml_path.read_bytes()

        def et_parse(data=xml_bytes):
            return _elementtree_parse(data)

        samples, count = measure(et_parse, warmup=warmup, repeats=repeats)
        results.append(
            summarize(
                f"{name}.elementtree",
                "xml",
                samples,
                ok=count == expected,
                detail={"cells": count, "expected": expected},
            )
        )

        def forge_parse(data=xml_bytes):
            return _forge_parse(data)

        samples, count = measure(forge_parse, warmup=warmup, repeats=repeats)
        results.append(
            summarize(
                f"{name}.forge-python-xml",
                "xml",
                samples,
                ok=count == expected,
                detail={"cells": count, "expected": expected},
            )
        )

        if etree is None:
            results.append(skipped(f"{name}.lxml", "xml", "lxml not installed"))
        else:

            def lxml_parse(data=xml_bytes, parser=etree):
                return _lxml_parse(parser, data)

            samples, count = measure(lxml_parse, warmup=warmup, repeats=repeats)
            results.append(
                summarize(
                    f"{name}.lxml",
                    "xml",
                    samples,
                    ok=count == expected,
                    detail={"cells": count, "expected": expected},
                )
            )

        if rust_bin is None:
            continue

        def rust_scan(bin_path=rust_bin, path=xml_path):
            return _quick_xml_scan(bin_path, path)

        samples, payload = measure(rust_scan, warmup=warmup, repeats=repeats)
        cells = int(payload.get("cells", -1))
        # Prefer the example's internal elapsed when present; still keep wall samples.
        detail = {"cells": cells, "expected": expected, "rust_payload": payload}
        results.append(
            summarize(
                f"{name}.quick-xml",
                "xml",
                samples,
                ok=cells == expected,
                detail=detail,
            )
        )
    return results
