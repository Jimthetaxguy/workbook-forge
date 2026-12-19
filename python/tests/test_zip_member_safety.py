"""Python .xlsx intake and export refuse the same ZIP members as the Rust reader.

Rust ``Package::from_bytes`` rejects a leading ``/``, a backslash, a ``.``,
``..``, or empty path segment, a directory entry, and an encrypted member.
These tests build those packages in a temporary directory and check that
Python now refuses them with a path-free message, while a valid workbook
still opens and re-exports.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from workbook_forge.canonical_xlsx import export_canonical, import_canonical
from workbook_forge.intake import intake_workbook_model
from workbook_forge.model import hydrate
from workbook_forge.toolkit import operating_scenario
from workbook_forge.workbook import (
    UNSAFE_ZIP_ENTRY_MESSAGE,
    UnsupportedWorkbook,
    Workbook,
    require_safe_zip_info,
    require_safe_zip_member_name,
)
from workbook_forge.xlsx import export_xlsx, import_xlsx

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "corpus"
TOKEN = "private-home-7f3a9c"

SAFE_PARTS = {
    "[Content_Types].xml": b"""<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="bin" ContentType="application/octet-stream"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>""",
    "_rels/.rels": b"""<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>""",
    "xl/workbook.xml": b"""<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>""",
    "xl/_rels/workbook.xml.rels": b"""<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>""",
    "xl/worksheets/sheet1.xml": b"""<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>hello</t></is></c></row></sheetData></worksheet>""",
}

UNSAFE_NAMES = (
    "../escape.xml",
    "/abs.xml",
    r"xl\win.xml",
    "xl/./dot.xml",
    "xl//empty.xml",
    "xl/worksheets/../../escape2.xml",
    "xl/worksheets/",
)


def write_package(path: Path, extra_name: str | None = None, extra_data: bytes = b"<x/>") -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in SAFE_PARTS.items():
            archive.writestr(name, data)
        if extra_name is not None:
            archive.writestr(extra_name, extra_data)
    return path


def set_encrypted_flag(path: Path, member: str) -> None:
    data = bytearray(path.read_bytes())
    patched = 0
    index = 0
    while True:
        local = data.find(b"PK\x03\x04", index)
        if local < 0:
            break
        name_len = struct.unpack_from("<H", data, local + 26)[0]
        name = bytes(data[local + 30 : local + 30 + name_len]).decode("utf-8")
        if name == member:
            flag = struct.unpack_from("<H", data, local + 6)[0]
            struct.pack_into("<H", data, local + 6, flag | 0x1)
            patched += 1
        index = local + 4
    index = 0
    while True:
        central = data.find(b"PK\x01\x02", index)
        if central < 0:
            break
        name_len = struct.unpack_from("<H", data, central + 28)[0]
        name = bytes(data[central + 46 : central + 46 + name_len]).decode("utf-8")
        if name == member:
            flag = struct.unpack_from("<H", data, central + 8)[0]
            struct.pack_into("<H", data, central + 8, flag | 0x1)
            patched += 1
        index = central + 4
    if patched != 2:
        raise AssertionError(f"encrypted flag was not written on both ZIP headers: {patched}")
    path.write_bytes(data)


def refuse_open(path: Path) -> UnsupportedWorkbook:
    with pytest.raises(UnsupportedWorkbook) as caught:
        Workbook.open(path)
    assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE
    return caught.value


@pytest.fixture
def private_dir(tmp_path):
    folder = tmp_path / TOKEN
    folder.mkdir()
    return folder


def test_helper_refuses_every_unsafe_name_pattern():
    for name in UNSAFE_NAMES:
        with pytest.raises(UnsupportedWorkbook) as caught:
            require_safe_zip_member_name(name)
        assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE
    require_safe_zip_member_name("xl/worksheets/sheet1.xml")
    require_safe_zip_member_name("[Content_Types].xml")
    require_safe_zip_member_name("_rels/.rels")


def test_helper_refuses_encrypted_zipinfo():
    info = zipfile.ZipInfo("custom/secret.bin")
    info.flag_bits |= 0x1
    with pytest.raises(UnsupportedWorkbook) as caught:
        require_safe_zip_info(info)
    assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE


@pytest.mark.parametrize("name", UNSAFE_NAMES)
def test_open_refuses_unsafe_member_names(private_dir, name):
    source = write_package(private_dir / "unsafe.xlsx", name)
    error = refuse_open(source)
    message = str(error)
    assert TOKEN not in message
    assert name not in message
    assert "/" not in message
    assert "\\" not in message


def test_open_refuses_encrypted_member(private_dir):
    source = write_package(private_dir / "encrypted.xlsx", "custom/secret.bin", b"secret")
    set_encrypted_flag(source, "custom/secret.bin")
    with zipfile.ZipFile(source) as archive:
        assert archive.getinfo("custom/secret.bin").flag_bits & 0x1
    error = refuse_open(source)
    assert TOKEN not in str(error)
    assert "custom/secret.bin" not in str(error)


def test_open_and_save_accept_a_valid_workbook(private_dir):
    source = write_package(private_dir / "valid.xlsx")
    target = private_dir / "valid-out.xlsx"
    with Workbook.open(source) as book:
        assert book.get("Sheet1", "A1").value == "hello"
        book.save_as(target)
    with zipfile.ZipFile(target) as archive:
        assert "xl/worksheets/sheet1.xml" in archive.namelist()
        assert all(not (info.flag_bits & 0x1) for info in archive.infolist())
    with Workbook.open(target) as again:
        assert again.get("Sheet1", "A1").value == "hello"


def test_corpus_workbooks_have_no_unsafe_or_directory_members():
    files = sorted(path for path in CORPUS.iterdir() if path.suffix.lower() in {".xlsx", ".xlsm"})
    assert len(files) == 91
    for path in files:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                require_safe_zip_info(info)


def test_corpus_minimal_workbook_still_opens_and_exports(private_dir):
    source = CORPUS / "hb_minimal_no_optional_parts.xlsx"
    target = private_dir / "corpus-out.xlsx"
    with Workbook.open(source) as book:
        book.save_as(target)
    with Workbook.open(target) as again:
        assert again.sheet_names


def test_import_xlsx_intake_and_canonical_refuse_unsafe_members(private_dir):
    source = write_package(private_dir / "unsafe.xlsx", "../escape.xml")
    with pytest.raises(UnsupportedWorkbook) as caught:
        import_xlsx(source)
    assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE
    with pytest.raises(UnsupportedWorkbook) as caught:
        import_canonical(source)
    assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE
    with pytest.raises(UnsupportedWorkbook) as caught:
        intake_workbook_model(source)
    assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE


def test_save_as_refuses_an_unsafe_member_injected_after_open(private_dir):
    source = write_package(private_dir / "valid.xlsx")
    target = private_dir / "out.xlsx"
    with Workbook.open(source) as book:
        injected = zipfile.ZipInfo("../escape.xml")
        book._archive.filelist.append(injected)
        book._parts["../escape.xml"] = b"<x/>"
        with pytest.raises(UnsupportedWorkbook) as caught:
            book.save_as(target)
        assert str(caught.value) == UNSAFE_ZIP_ENTRY_MESSAGE
        assert TOKEN not in str(caught.value)
    assert not target.exists()


def test_export_xlsx_and_canonical_still_write_valid_packages(private_dir):
    scenario = operating_scenario()
    exported = export_xlsx(scenario, private_dir / "fresh.xlsx")
    with zipfile.ZipFile(exported) as archive:
        for info in archive.infolist():
            require_safe_zip_info(info)
    imported = import_xlsx(exported)
    assert imported.to_dict()["sheets"]

    canonical = hydrate(
        (ROOT / "fixtures" / "operating-scenario.workbook.json").read_text(encoding="utf-8")
    )
    canonical_out = export_canonical(canonical, private_dir / "canonical.xlsx")
    with zipfile.ZipFile(canonical_out) as archive:
        for info in archive.infolist():
            require_safe_zip_info(info)
    roundtrip = import_canonical(canonical_out)
    assert roundtrip.sheets


@pytest.fixture(scope="module")
def rust_corpus_roundtrip():
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("Rust toolchain is unavailable; ZIP member parity was not run")
    target = ROOT / "rust" / "target"
    result = subprocess.run(
        [
            cargo,
            "build",
            "--manifest-path",
            str(ROOT / "rust/Cargo.toml"),
            "--locked",
            "--offline",
            "--example",
            "corpus_roundtrip",
        ],
        env=dict(os.environ, CARGO_TARGET_DIR=str(target)),
        text=True,
        capture_output=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    binary = target / "debug" / "examples" / (
        "corpus_roundtrip.exe" if os.name == "nt" else "corpus_roundtrip"
    )

    def run(source: Path, destination: Path):
        return subprocess.run(
            [str(binary), str(source), str(destination)],
            text=True,
            capture_output=True,
            timeout=30,
        )

    return run


@pytest.mark.parametrize("name", UNSAFE_NAMES)
def test_rust_reader_also_refuses_unsafe_member_names(tmp_path, rust_corpus_roundtrip, name):
    source = write_package(tmp_path / "unsafe.xlsx", name)
    completed = rust_corpus_roundtrip(source, tmp_path / "out.xlsx")
    assert completed.returncode != 0
    combined = completed.stdout + completed.stderr
    assert "unsafe, encrypted, or directory ZIP entry" in combined


def test_rust_reader_also_refuses_encrypted_member(tmp_path, rust_corpus_roundtrip):
    source = write_package(tmp_path / "encrypted.xlsx", "custom/secret.bin", b"secret")
    set_encrypted_flag(source, "custom/secret.bin")
    completed = rust_corpus_roundtrip(source, tmp_path / "out.xlsx")
    assert completed.returncode != 0
    combined = completed.stdout + completed.stderr
    # The zip crate asks for a password before the reader's encrypted() check.
    assert "refused" in combined
    assert not (tmp_path / "out.xlsx").exists()
