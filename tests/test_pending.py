"""New rows go to a separate workbook; the original is only read."""
import os
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from app import pending

SRC = Path(os.getenv("TEST_XLSX", "/data/input/GastosSuécia.xlsx"))
pytestmark = pytest.mark.skipif(not SRC.exists(), reason=f"workbook not mounted at {SRC}")


def _values(item, sek, q=1.0, talao=999):
    return {"Data": date(2026, 11, 8), "Comerciante": "Lidl", "# talão": talao, "Categoria": "Supermercado",
            "Item Sueco": item, "Item": item, "Quantidade": q, "Unidade": "Un.", "SEK": sek, "FX": 0.09}


@pytest.fixture
def out(tmp_path, monkeypatch):
    p = tmp_path / "NovosGastos.xlsx"
    monkeypatch.setenv("PENDING_PATH", str(p))
    return p


def test_append_creates_file_with_table_headers_and_no_formulas(out):
    original = SRC.read_bytes()
    cols = pending.table_columns(SRC)
    assert pending.append(SRC, [_values("A", 10.0), _values("B", 20.0, 2)]) == [2, 3]
    assert pending.append(SRC, [_values("C", 30.0)]) == [4]

    ws = openpyxl.load_workbook(out).active
    assert [c.value for c in ws[1]] == [name for name, _ in cols]          # same column names, same order
    hdr = {c.value: c.column for c in ws[1]}
    for name, formula in cols:
        col_vals = [ws.cell(r, hdr[name]).value for r in (2, 3, 4)]
        if formula:
            assert col_vals == [None, None, None], name                     # formula columns left empty
        assert not any(isinstance(v, str) and v.startswith("=") for v in col_vals)
    assert ws.cell(3, hdr["Item"]).value == "B" and ws.cell(3, hdr["SEK"]).value == 20.0
    assert ws.cell(2, hdr["Data"]).value.date() == date(2026, 11, 8)       # a real date, not text
    assert SRC.read_bytes() == original                                     # original untouched


def test_read_and_archive(out):
    pending.append(SRC, [_values("A", 10.0, 2, talao=5)])
    df = pending.read(SRC)
    assert len(df) == 1 and df.loc[0, "SEK Unit"] == 5.0 and df.loc[0, "# talão"] == 5
    name = pending.archive(SRC)
    assert name and (out.parent / "backups" / name).exists() and not out.exists()
    assert len(pending.read(SRC)) == 0
    assert pending.archive(SRC) is None
