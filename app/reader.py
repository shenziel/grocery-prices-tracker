"""Read the 'Comparativo Supermercado' sheet and query lowest prices."""
from __future__ import annotations

import os
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import openpyxl
import pandas as pd

SHEET_NAME = os.getenv("SHEET_NAME", "Comparativo Supermercado")
COLUMNS = ["Item", "Comerciante", "Data", "# talão", "Quantidade", "Unidade", "SEK / Un."]
# Friendlier names used in CSV/JSON output
RENAME = {
    "Item": "item",
    "Comerciante": "comerciante",
    "Data": "data",
    "# talão": "talao",
    "Quantidade": "quantidade",
    "Unidade": "unidade",
    "SEK / Un.": "preco_sek_un",
}


def normalize(text: str) -> str:
    """Lowercase and strip accents so 'acucar' matches 'Açucar'."""
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def _find_header(ws) -> tuple[int, int]:
    """Locate the row/column where the 7 wanted headers appear contiguously.

    The sheet has two tables side by side; only the right-hand one has the
    'Data' and 'SEK / Un.' columns, so we search for the full sequence instead
    of hard-coding column U.
    """
    for row in ws.iter_rows(min_row=1, max_row=50):
        values = [c.value.strip() if isinstance(c.value, str) else c.value for c in row]
        for i in range(len(values) - len(COLUMNS) + 1):
            if values[i : i + len(COLUMNS)] == COLUMNS:
                return row[i].row, row[i].column
    raise ValueError(f"Could not find headers {COLUMNS} in sheet '{ws.title}'")


def load_sheet(path: str | Path) -> pd.DataFrame:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        ws = wb[SHEET_NAME]
        header_row, first_col = _find_header(ws)
        records = []
        for row in ws.iter_rows(
            min_row=header_row + 1,
            min_col=first_col,
            max_col=first_col + len(COLUMNS) - 1,
            values_only=True,
        ):
            if row[0] is None or str(row[0]).strip() == "":
                continue
            records.append(row)
    finally:
        wb.close()

    df = pd.DataFrame(records, columns=COLUMNS).rename(columns=RENAME)
    df["item"] = df["item"].astype(str).str.strip()
    df["comerciante"] = df["comerciante"].astype(str).str.strip()
    df["unidade"] = df["unidade"].fillna("").astype(str).str.strip()
    df["data"] = pd.to_datetime(df["data"], errors="coerce").dt.date
    df["quantidade"] = pd.to_numeric(df["quantidade"], errors="coerce")
    df["preco_sek_un"] = pd.to_numeric(df["preco_sek_un"], errors="coerce").round(2)
    df["talao"] = pd.to_numeric(df["talao"], errors="coerce").astype("Int64")
    return df


def _unit_key(unit: str) -> str:
    return normalize(unit).rstrip(".")


def _unit_priority(unit: str) -> int:
    """Kg / Ltr. (comparable per weight/volume) rank before Un. and others."""
    return 0 if _unit_key(unit) in {"kg", "ltr"} else 1


def search(df: pd.DataFrame, product: str) -> pd.DataFrame:
    """Rows whose item contains the query (case/accent-insensitive).

    Within each item, Kg/Ltr. rows are listed before Un. rows.
    """
    q = normalize(product)
    if not q:
        return df.iloc[0:0]
    mask = df["item"].map(normalize).str.contains(q, regex=False)
    matches = df[mask].assign(_prio=lambda d: d["unidade"].map(_unit_priority))
    return matches.sort_values(["item", "_prio", "unidade", "preco_sek_un", "data"]).drop(columns="_prio")


def lowest(df: pd.DataFrame, product: str) -> pd.DataFrame:
    """Cheapest valid purchase per (item, unit) matching the query.

    Prices <= 0 or missing are ignored (e.g. free items / unfilled rows).
    Grouping by unit avoids comparing SEK/Kg against SEK/Un.
    Kg/Ltr. results are ranked before Un. ones, so the first row (the "best")
    is a Kg/Ltr. price whenever one exists; Un. prices are still returned.
    """
    matches = search(df, product)
    matches = matches[matches["preco_sek_un"] > 0]
    if matches.empty:
        return matches
    idx = matches.groupby(["item", "unidade"])["preco_sek_un"].idxmin()
    best = matches.loc[idx].assign(_prio=lambda d: d["unidade"].map(_unit_priority))
    return best.sort_values(["_prio", "preco_sek_un"]).drop(columns="_prio")


# ------------------------------------------------------------------ Gastos
GASTOS_SHEET = os.getenv("GASTOS_SHEET", "Gastos")
GASTOS_TABLE = os.getenv("TABLE_NAME", "T_Gastos")
SUPERMARKET_CATEGORY = os.getenv("SUPERMARKET_CATEGORY", "Supermercado")
SEARCH_SOURCE = os.getenv("SEARCH_SOURCE", "gastos").lower()


def _table_df(wb, sheet: str, table: str) -> pd.DataFrame:
    ws = wb[sheet]
    ref = ws.tables[table].ref
    rows = [[c.value for c in r] for r in ws[ref]]
    header = [str(h).strip() for h in rows[0]]
    return pd.DataFrame(rows[1:], columns=header)


def load_gastos(path: str | Path) -> tuple[pd.DataFrame, list[str]]:
    """T_Gastos as a DataFrame (cached values) + the category list."""
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        gastos = _table_df(wb, GASTOS_SHEET, GASTOS_TABLE)
        cats: list[str] = []
        for ws in wb.worksheets:
            for name, ref in ws.tables.items():
                if name == "T_Categorias":
                    cats = [str(r[0].value).strip() for r in ws[ref][1:] if r[0].value]
    finally:
        wb.close()
    gastos = gastos.dropna(how="all")
    for col in ("Data", "Mês"):
        gastos[col] = pd.to_datetime(gastos[col], errors="coerce").dt.date
    for col in ("Quantidade", "SEK", "SEK Unit", "FX", "EUR", "EUR Unit"):
        gastos[col] = pd.to_numeric(gastos[col], errors="coerce")
    for col in ("Comerciante", "Categoria", "Item Sueco", "Item", "Unidade"):
        gastos[col] = gastos[col].fillna("").astype(str).str.strip()
    gastos["# talão"] = pd.to_numeric(gastos["# talão"], errors="coerce").astype("Int64")
    return gastos.reset_index(drop=True), cats


def supermarket_view(gastos: pd.DataFrame) -> pd.DataFrame:
    """Gastos rows of the supermarket category, in the search's column format."""
    s = gastos[gastos["Categoria"] == SUPERMARKET_CATEGORY]
    df = pd.DataFrame({
        "item": s["Item"], "comerciante": s["Comerciante"], "data": s["Data"],
        "talao": s["# talão"], "quantidade": s["Quantidade"], "unidade": s["Unidade"],
        "preco_sek_un": s["SEK Unit"].round(2),
    })
    return df[df["item"] != ""].reset_index(drop=True)


@dataclass
class Snapshot:
    mtime: float
    gastos: pd.DataFrame
    categorias: list[str]
    prices: pd.DataFrame  # the table the price search runs on


class SheetStore:
    """Reloads the workbook automatically whenever the file changes on disk."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._snap: Snapshot | None = None
        self._lock = threading.Lock()

    def snapshot(self) -> Snapshot:
        mtime = self.path.stat().st_mtime
        with self._lock:
            if self._snap is None or mtime != self._snap.mtime:
                gastos, cats = load_gastos(self.path)
                prices = load_sheet(self.path) if SEARCH_SOURCE == "comparativo" else supermarket_view(gastos)
                self._snap = Snapshot(mtime, gastos, cats, prices)
            return self._snap

    def get(self) -> pd.DataFrame:
        return self.snapshot().prices

    @property
    def last_modified(self) -> float:
        return self._snap.mtime if self._snap else -1.0


def load_prices(path: str | Path) -> pd.DataFrame:
    """Price table for one-off use (extractor)."""
    if SEARCH_SOURCE == "comparativo":
        return load_sheet(path)
    return supermarket_view(load_gastos(path)[0])
