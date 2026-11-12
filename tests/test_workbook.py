"""Uploading a replacement workbook: validated first, old one backed up, bad files rejected."""
import io
import os
import shutil
from pathlib import Path

import openpyxl
import pytest

from app import workbook

SRC = Path(os.getenv("TEST_XLSX", "/data/input/GastosSuécia.xlsx"))
pytestmark = pytest.mark.skipif(not SRC.exists(), reason=f"workbook not mounted at {SRC}")


@pytest.fixture
def target(tmp_path):
    p = tmp_path / "GastosSuécia.xlsx"
    shutil.copy2(SRC, p)
    return p


def test_valid_upload_replaces_and_backs_up(target):
    before = target.read_bytes()
    out = workbook.replace(target, SRC.read_bytes())
    assert out["exists"] and out["rows"] == out["previous_rows"] and out["rows"] > 0
    backups = list((target.parent / "backups").glob("GastosSuécia-*.xlsx"))
    assert len(backups) == 1 and backups[0].read_bytes() == before
    assert oct(target.stat().st_mode)[-3:] == "644"


def test_first_upload_when_missing(tmp_path):
    p = tmp_path / "GastosSuécia.xlsx"
    out = workbook.replace(p, SRC.read_bytes())
    assert out["rows"] > 0 and out["previous_rows"] is None and p.exists()


@pytest.mark.parametrize("data, err", [
    (b"", "vazio"),
    (b"not a zip file at all", "válido"),
])
def test_garbage_rejected(target, data, err):
    before = target.read_bytes()
    with pytest.raises(workbook.InvalidWorkbook, match=err):
        workbook.replace(target, data)
    assert target.read_bytes() == before
    assert not list(target.parent.glob("*.upload.xlsx"))          # temp file cleaned up


def test_xlsx_without_table_rejected(target):
    buf = io.BytesIO()
    wb = openpyxl.Workbook(); wb.active.append(["Data", "Item"]); wb.save(buf)
    before = target.read_bytes()
    with pytest.raises(workbook.InvalidWorkbook, match="T_Gastos"):
        workbook.replace(target, buf.getvalue())
    assert target.read_bytes() == before
    assert not (target.parent / "backups").exists()
