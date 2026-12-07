"""Run with Python 3.11, openpyxl, and a working LibreOffice on PATH."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.packaging.relationship import Relationship
from openpyxl.workbook.external_link.external import ExternalBook, ExternalLink, ExternalSheetNames


def snapshot(path):
    with ZipFile(path) as package:
        return {name: package.read(name) for name in package.namelist()}


def read_values(path, *, data_only):
    workbook = load_workbook(path, data_only=data_only, read_only=True)
    try:
        sheet = workbook.active
        return {cell: sheet[cell].value for cell in ("A3", "A4", "B1", "B2", "B3", "C1")}
    finally:
        workbook.close()


def run_case(entry, directory, name):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "汇总"
    sheet["A1"] = 2
    sheet["A2"] = 3
    sheet["A3"] = "=SUM(A1:A2)"
    sheet["A4"] = "=A3*2"
    sheet["C1"] = "Keep this value"
    if name in {"unsupported", "external"}:
        if name == "unsupported":
            sheet["B1"] = "=_xlfn.TRIMRANGE(A1:A2)"
        else:
            book = ExternalBook(id="rId1", sheetNames=ExternalSheetNames(sheetName=["Sheet1"]))
            link = ExternalLink(externalBook=book)
            link.file_link = Relationship(
                type="externalLinkPath",
                Target=(directory / "deliberately-missing-source.xlsx").as_uri(),
                TargetMode="External",
            )
            workbook._external_links.append(link)
            sheet["B1"] = "='[1]Sheet1'!A1"
        sheet["B2"] = "=B1+1"
    if name == "formula-error":
        sheet["B3"] = "=1/0"
    path = directory / f"{name}.xlsx"
    workbook.save(path)
    workbook.close()

    formulas = read_values(path, data_only=False)
    before = snapshot(path)
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, str(entry), str(path), "18"], capture_output=True, text=True, timeout=35,
    )
    print(f"{name}: {time.monotonic() - started:.1f}s {result.stdout.strip()} {result.stderr.strip()}", flush=True)
    if result.returncode:
        assert before == snapshot(path), "failing CLI changed the original package"
        raise RuntimeError(f"{name}: recalc CLI exited {result.returncode}")
    report = json.loads(result.stdout)
    expected_status = "success" if name in {"basic", "external"} else "errors_found"
    assert report["status"] == expected_status, report
    after = snapshot(path)
    assert before.keys() == after.keys()
    assert {key for key in before if before[key] != after[key]} == {"xl/worksheets/sheet1.xml"}
    assert formulas == read_values(path, data_only=False)
    values = read_values(path, data_only=True)
    assert (values["A3"], values["A4"], values["C1"]) == (5, 10, "Keep this value"), values
    if name in {"unsupported", "external"}:
        assert report["not_computed"]["locations"] == ["汇总!B1"], report
        assert values["B1"] is None, values
        if name == "unsupported":
            assert report["error_summary"]["#NAME?"]["locations"] == ["汇总!B2"], report
        else:
            print(f"external dependent B2 cached as {values['B2']!r}; source unavailable", flush=True)
    elif name == "formula-error":
        assert report["error_summary"]["#DIV/0!"]["locations"] == ["汇总!B3"], report
        assert values["B3"] == "#DIV/0!", values


if __name__ == "__main__":
    entry = Path(__file__).resolve().parents[1] / "skills" / "xlsx" / "scripts" / "recalc.py"
    with tempfile.TemporaryDirectory(prefix="xlsx-roundtrip-") as scratch:
        for case in ("basic", "unsupported", "external", "formula-error"):
            run_case(entry, Path(scratch), case)
