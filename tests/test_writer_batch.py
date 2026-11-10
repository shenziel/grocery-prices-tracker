"""append_rows on a temporary copy of the real workbook (the original is never touched)."""
import os
import shutil
import zipfile
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from app import writer
from app.writer import _locate_table, append_rows

SRC = Path(os.getenv("TEST_XLSX", "/data/input/GastosSuécia.xlsx"))
pytestmark = pytest.mark.skipif(not SRC.exists(), reason=f"workbook not mounted at {SRC}")


def _row(item, sek, q=1.0):
    values = {"Data": date(2026, 11, 8), "Comerciante": "Lidl", "# talão": 999, "Categoria": "Supermercado",
              "Item Sueco": item, "Item": item, "Quantidade": q, "Unidade": "Un.", "SEK": sek, "FX": 0.09}
    computed = {"Mês": (date(2026, 11, 1) - date(1899, 12, 30)).days, "SEK Unit": sek / q,
                "EUR": sek * 0.09, "EUR Unit": sek * 0.09 / q}
    return values, computed


@pytest.fixture
def book(tmp_path):
    p = tmp_path / "book.xlsx"
    shutil.copy2(SRC, p)
    return p


def test_append_three_rows_in_one_rewrite(book):
    with zipfile.ZipFile(book) as z:
        t0 = _locate_table(z)
        before = {i.filename: z.read(i) for i in z.infolist()}

    rows = append_rows(book, [_row("Teste A", 10.0), _row("Teste B", 20.0, 2), _row("Teste C", 30.0)])
    assert rows == [t0.last_row + 1, t0.last_row + 2, t0.last_row + 3]

    with zipfile.ZipFile(book) as z:
        t1 = _locate_table(z)
        after = {i.filename: z.read(i) for i in z.infolist()}
        sheet = after[t1.sheet_part].decode()
    assert t1.last_row == t0.last_row + 3
    assert list(after) == list(before)                          # same parts, same order
    touched = {t1.sheet_part, t1.table_part, "xl/workbook.xml"} | {p for p in after if "pivotCacheDefinition" in p}
    for part in before:
        if part not in touched:
            assert before[part] == after[part], part              # everything else byte-identical
    # ranges that ended at the old last row (e.g. Categoria validation) now end at the new one
    old_sheet = before[t0.sheet_part].decode()
    for col in ("E",):
        if f"{col}{t0.header_row + 1}:{col}{t0.last_row}" in old_sheet:
            assert f"{col}{t0.header_row + 1}:{col}{t1.last_row}" in sheet

    # One backup for the whole batch
    assert len(list((book.parent / "backups").glob("book-*.xlsx"))) == 1

    # Values and formulas readable by openpyxl
    wb = openpyxl.load_workbook(book)
    ws = wb["Gastos"]
    hdr = {c.value: c.column for c in ws[t1.header_row]}
    r = t0.last_row + 2
    assert ws.cell(r, hdr["Item"]).value == "Teste B"
    assert ws.cell(r, hdr["SEK"]).value == 20.0
    assert str(ws.cell(r, hdr["SEK Unit"]).value).startswith("=")   # formula, not a constant
    f = str(ws.cell(r, hdr["SEK Unit"]).value)
    assert "#This Row" in f or str(r) in f                         # refers to its own row
    wb.close()


def test_clash_leaves_file_unchanged(book, monkeypatch):
    original = book.read_bytes()
    real = writer._row_cells
    with zipfile.ZipFile(book) as z:
        t = _locate_table(z)

    def fake(sheet_xml, row):        # pretend the 2nd new row is already occupied
        if row == t.last_row + 2:
            return {t.first_col: "<c/>"}
        return real(sheet_xml, row)

    monkeypatch.setattr(writer, "_row_cells", fake)
    with pytest.raises(RuntimeError):
        append_rows(book, [_row("X", 1.0), _row("Y", 2.0)])
    assert book.read_bytes() == original
    assert not (book.parent / "backups").exists()
