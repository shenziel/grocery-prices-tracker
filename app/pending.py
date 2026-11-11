"""New rows go to a separate workbook instead of the original.

The original GastosSuécia.xlsx is only read. New lines are appended to
NovosGastos.xlsx (same folder): one sheet whose header is exactly the
T_Gastos column list. Only input columns are filled; the table's formula
columns (Mês, SEK Unit, EUR, EUR Unit) are left empty so Excel's calculated
columns fill them once the rows are pasted into the OneDrive workbook.

After copying, archive() moves the file to backups/ so rows are never
copied twice.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import zipfile
from datetime import date, datetime
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.writer import _locate_table

SHEET = "Novos gastos"
_lock = threading.Lock()
_FORMATS = {"Data": "yyyy-mm-dd", "SEK": "#,##0.00", "FX": "0.0000", "Quantidade": "0.###"}


def pending_path(original: str | Path) -> Path:
    original = Path(original)
    return Path(os.getenv("PENDING_PATH", original.parent / "NovosGastos.xlsx"))


def table_columns(original: str | Path) -> list[tuple[str, bool]]:
    """(column name, is formula column) of T_Gastos, in table order."""
    with zipfile.ZipFile(original) as z:
        t = _locate_table(z)
    return [(c["name"], bool(c["formula"])) for c in t.columns]


def _new_book(columns: list[tuple[str, bool]]) -> openpyxl.Workbook:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append([name for name, _ in columns])
    for i, (name, formula) in enumerate(columns, 1):
        cell = ws.cell(1, i)
        cell.font = Font(bold=True, italic=formula)   # italic = formula column, left empty
        ws.column_dimensions[get_column_letter(i)].width = max(10, len(name) + 4)
    ws.freeze_panes = "A2"
    return wb


def append(original: str | Path, rows: list[dict]) -> list[int]:
    """Append rows (column name -> value) to the pending workbook. Returns its row numbers."""
    columns = table_columns(original)
    path = pending_path(original)
    with _lock:
        if path.exists():
            wb = openpyxl.load_workbook(path)
            ws = wb[SHEET] if SHEET in wb.sheetnames else wb.active
            header = [c.value for c in ws[1]]
            expected = [name for name, _ in columns]
            if header[: len(expected)] != expected:
                raise ValueError(f"As colunas de {path.name} já não coincidem com T_Gastos. "
                                 "Arquive o ficheiro (botão 'Já copiei') e tente novamente.")
        else:
            wb = _new_book(columns)
            ws = wb.active

        written = []
        for values in rows:
            r = ws.max_row + 1
            for i, (name, formula) in enumerate(columns, 1):
                if formula:
                    continue
                v = values.get(name)
                if v is None or v == "":
                    continue
                if isinstance(v, datetime):
                    v = v.date()
                cell = ws.cell(r, i, v)
                if name in _FORMATS:
                    cell.number_format = _FORMATS[name]
            written.append(r)
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{ws.max_row}"

        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".xlsx.tmp")
        os.close(fd)
        try:
            wb.save(tmp)
            os.chmod(tmp, 0o644)   # mkstemp creates 0600; keep it readable like a normal file
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return written


def read(original: str | Path) -> pd.DataFrame:
    """Pending rows as a DataFrame with the same column names/types as load_gastos()."""
    path = pending_path(original)
    if not path.exists():
        return pd.DataFrame()
    with _lock:
        wb = openpyxl.load_workbook(path, read_only=True)
        try:
            ws = wb[SHEET] if SHEET in wb.sheetnames else wb.active
            rows = list(ws.iter_rows(values_only=True))
        finally:
            wb.close()
    if len(rows) < 2:
        return pd.DataFrame(columns=[str(h) for h in rows[0]] if rows else [])
    df = pd.DataFrame(rows[1:], columns=[str(h).strip() for h in rows[0]]).dropna(how="all")
    if "Data" in df:
        df["Data"] = pd.to_datetime(df["Data"], errors="coerce").dt.date
    for col in ("Quantidade", "SEK", "FX"):
        if col in df:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("Comerciante", "Categoria", "Item Sueco", "Item", "Unidade"):
        if col in df:
            df[col] = df[col].fillna("").astype(str).str.strip()
    if "# talão" in df:
        df["# talão"] = pd.to_numeric(df["# talão"], errors="coerce").astype("Int64")
    # Display-only values for the formula columns (the file itself keeps them empty)
    if {"SEK", "Quantidade", "FX"} <= set(df.columns):
        df["Mês"] = df["Data"].map(lambda d: d.replace(day=1) if isinstance(d, date) else None)
        df["SEK Unit"] = df["SEK"] / df["Quantidade"]
        df["EUR"] = df["SEK"] * df["FX"]
        df["EUR Unit"] = df["EUR"] / df["Quantidade"]
    return df.reset_index(drop=True)


def archive(original: str | Path) -> str | None:
    """Move the pending file to backups/ (after the rows were copied). Returns the archive name."""
    path = pending_path(original)
    with _lock:
        if not path.exists():
            return None
        bdir = path.parent / "backups"
        bdir.mkdir(exist_ok=True)
        dest = bdir / f"{path.stem}-copiado-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}"
        shutil.move(path, dest)
    return dest.name
