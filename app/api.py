"""FastAPI backend: price search + adding rows to the Gastos sheet."""
from __future__ import annotations

import json
import os
from datetime import date, datetime

import pandas as pd
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from app.reader import SEARCH_SOURCE, SheetStore, lowest, search
from app import pending, workbook
from app.receipt_parser import match_lines, parse

EXCEL_PATH = os.getenv("EXCEL_PATH", "/data/input/GastosSuécia.xlsx")
store = SheetStore(EXCEL_PATH)
app = FastAPI(title="Gastos API")


def _records(df: pd.DataFrame) -> list[dict]:
    df = df.copy()
    for col in df.columns:
        if df[col].map(lambda v: isinstance(v, (date, datetime))).any():
            df[col] = df[col].map(lambda v: v.isoformat() if isinstance(v, (date, datetime)) else None)
    return json.loads(df.to_json(orient="records", force_ascii=False))


def _snap():
    try:
        return store.snapshot()
    except FileNotFoundError:
        raise HTTPException(503, f"Ficheiro {os.path.basename(EXCEL_PATH)} não encontrado. Carregue-o na página Ficheiro.")


# ------------------------------------------------------------------ search
@app.get("/api/health")
def health():
    s = _snap()
    return {
        "status": "ok",
        "rows": len(s.prices),
        "gastos_rows": len(s.gastos),
        "source": SEARCH_SOURCE,
        "file": EXCEL_PATH,
        "file_modified": datetime.fromtimestamp(s.mtime).isoformat(timespec="seconds"),
        "pending_file": pending.pending_path(EXCEL_PATH).name,
        "pending_rows": len(_pending()),
    }


@app.get("/api/products")
def products():
    """Distinct item names (for autocomplete)."""
    return sorted(_snap().prices["item"].unique().tolist(), key=str.casefold)


@app.get("/api/lowest")
def get_lowest(product: str = Query(..., min_length=1)):
    """Cheapest purchase per matching item + unit, plus full history."""
    df = _snap().prices
    best = lowest(df, product)
    return {
        "query": product,
        "best": _records(best.head(1)),
        "lowest_per_item": _records(best),
        "history": _records(search(df, product)),
    }


# ------------------------------------------------------------------ Gastos
def _distinct(series: pd.Series) -> list[str]:
    vals = {v for v in series if v and v != "-"}
    return sorted(vals, key=str.casefold)


def _pending() -> pd.DataFrame:
    try:
        return pending.read(EXCEL_PATH)
    except Exception as e:  # unreadable pending file should not break the pages
        raise HTTPException(500, f"Não foi possível ler {pending.pending_path(EXCEL_PATH).name}: {e}")


@app.get("/api/gastos/meta")
def gastos_meta():
    """Everything the creation form needs: dropdown values, defaults, item memory.

    Pending rows (not yet copied into the original) count too: they give the
    next # talão and teach new Item Sueco names.
    """
    g = _snap().gastos
    p = _pending()
    if len(p):
        g = pd.concat([g, p[[c for c in g.columns if c in p.columns]]], ignore_index=True)
    last = g.iloc[-1] if len(g) else None
    # Most recent row per Swedish item name -> autofill Item / Unidade / Categoria
    known = {}
    for _, r in g[g["Item Sueco"] != ""].iterrows():
        known[r["Item Sueco"]] = {
            "item": r["Item"], "unidade": r["Unidade"], "categoria": r["Categoria"],
            "quantidade": None if pd.isna(r["Quantidade"]) else float(r["Quantidade"]),
        }
    return {
        "categorias": _snap().categorias or _distinct(g["Categoria"]),
        "comerciantes": _distinct(g["Comerciante"]),
        "unidades": _distinct(g["Unidade"]),
        "itens": _distinct(g["Item"]),
        "itens_sueco": known,
        "defaults": None if last is None else {
            "data": last["Data"].isoformat() if pd.notna(last["Data"]) else None,
            "comerciante": last["Comerciante"],
            "talao": None if pd.isna(last["# talão"]) else int(last["# talão"]),
            "categoria": last["Categoria"],
            "fx": None if pd.isna(last["FX"]) else float(last["FX"]),
        },
    }


@app.get("/api/gastos/recent")
def gastos_recent(limit: int = Query(10, ge=1, le=200)):
    g = _snap().gastos
    return _records(g.tail(limit).iloc[::-1])


class NovoGasto(BaseModel):
    data: date
    comerciante: str = Field(min_length=1)
    talao: int | None = None
    categoria: str = Field(min_length=1)
    item_sueco: str = ""
    item: str = Field(min_length=1)
    quantidade: float = Field(gt=0)
    unidade: str = Field(min_length=1)
    sek: float
    fx: float = Field(gt=0)

    @field_validator("comerciante", "categoria", "item_sueco", "item", "unidade")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()


def _round(x: float) -> float:
    return round(x, 10)


def _to_row(g: NovoGasto, categorias: list[str]) -> tuple[dict, dict]:
    """(values, computed): values go to the pending file, computed is shown to the user."""
    if categorias and g.categoria not in categorias:
        raise ValueError(f"Categoria inválida '{g.categoria}'. Opções: {', '.join(categorias)}")
    mes = g.data.replace(day=1)
    eur = g.sek * g.fx
    computed = {  # cached results for the table's formula columns
        "Mês": (mes - date(1899, 12, 30)).days,
        "SEK Unit": _round(g.sek / g.quantidade),
        "EUR": _round(eur),
        "EUR Unit": _round(eur / g.quantidade),
    }
    values = {
        "Data": g.data, "Comerciante": g.comerciante, "# talão": g.talao,
        "Categoria": g.categoria, "Item Sueco": g.item_sueco, "Item": g.item,
        "Quantidade": g.quantidade, "Unidade": g.unidade, "SEK": g.sek, "FX": g.fx,
    }
    return values, computed


def _write(rows: list[tuple[dict, dict]]) -> list[int]:
    """Append to the pending workbook (the original is never modified)."""
    try:
        return pending.append(EXCEL_PATH, [values for values, _ in rows])
    except ValueError as e:
        raise HTTPException(409, str(e))
    except PermissionError:
        name = pending.pending_path(EXCEL_PATH).name
        raise HTTPException(423, f"{name} está bloqueado (aberto no Excel?). Feche-o e tente novamente.")


@app.post("/api/gastos", status_code=201)
def add_gasto(g: NovoGasto):
    try:
        values, computed = _to_row(g, _snap().categorias)
    except ValueError as e:
        raise HTTPException(422, str(e))
    row = _write([(values, computed)])[0]
    return {
        "row": row,
        "file": pending.pending_path(EXCEL_PATH).name,
        "mes": g.data.replace(day=1).isoformat(),
        "sek_unit": computed["SEK Unit"],
        "eur": computed["EUR"],
        "eur_unit": computed["EUR Unit"],
    }


class LoteGastos(BaseModel):
    linhas: list[NovoGasto] = Field(min_length=1, max_length=100)


@app.post("/api/gastos/batch", status_code=201)
def add_gastos_batch(lote: LoteGastos):
    """Write several rows (e.g. a whole receipt) at once: one backup, all or nothing."""
    cats = _snap().categorias
    rows = []
    for i, g in enumerate(lote.linhas, 1):
        try:
            rows.append(_to_row(g, cats))
        except ValueError as e:
            raise HTTPException(422, f"Linha {i}: {e}")
    written = _write(rows)
    return {
        "rows": written,
        "file": pending.pending_path(EXCEL_PATH).name,
        "count": len(written),
        "sek_total": round(sum(g.sek for g in lote.linhas), 2),
    }


# ------------------------------------------------------------------ pending file
@app.get("/api/pendentes")
def pendentes(limit: int = Query(200, ge=1, le=1000)):
    """Rows in the pending workbook, newest first."""
    p = _pending()
    return {
        "file": pending.pending_path(EXCEL_PATH).name,
        "count": len(p),
        "rows": _records(p.tail(limit).iloc[::-1]) if len(p) else [],
    }


@app.get("/api/pendentes/download")
def pendentes_download():
    path = pending.pending_path(EXCEL_PATH)
    if not path.exists():
        raise HTTPException(404, "Não há linhas novas.")
    return FileResponse(path, filename=path.name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/pendentes/arquivar")
def pendentes_arquivar():
    """Call after the rows were copied into the OneDrive workbook: moves the file to backups/."""
    try:
        name = pending.archive(EXCEL_PATH)
    except PermissionError:
        raise HTTPException(423, "O ficheiro está bloqueado (aberto no Excel?). Feche-o e tente novamente.")
    return {"archived": name}


# ------------------------------------------------------------------ original workbook
@app.get("/api/workbook")
def workbook_info():
    """Current workbook (works even when it is missing, so the upload page can load)."""
    out = workbook.info(EXCEL_PATH)
    if out["exists"]:
        try:
            out["rows"] = len(store.snapshot().gastos)
        except Exception as e:
            out["error"] = str(e)
    try:
        out["pending_rows"] = len(pending.read(EXCEL_PATH))
    except Exception:
        out["pending_rows"] = None
    out["pending_file"] = pending.pending_path(EXCEL_PATH).name
    return out


@app.post("/api/workbook")
async def workbook_upload(file: UploadFile = File(...)):
    """Replace the workbook with an uploaded copy (validated first; the old one goes to backups/)."""
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(422, "Escolha um ficheiro Excel (.xlsx).")
    data = await file.read(workbook.MAX_SIZE + 1)
    try:
        return await run_in_threadpool(workbook.replace, EXCEL_PATH, data)
    except workbook.InvalidWorkbook as e:
        raise HTTPException(422, str(e))
    except PermissionError:
        raise HTTPException(423, "Não foi possível substituir o ficheiro (bloqueado ou sem permissões).")


# ------------------------------------------------------------------ receipt photo
MAX_UPLOAD = 20 * 1024 * 1024


@app.post("/api/receipt/scan")
async def scan_receipt(file: UploadFile = File(...)):
    """OCR a receipt photo and return an editable draft of its lines (nothing is written)."""
    from app.ocr import OcrError, ocr_image  # heavy imports only when used

    data = await file.read()
    if not data:
        raise HTTPException(422, "Ficheiro vazio.")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Imagem demasiado grande (máx. 20 MB).")
    try:
        text, conf = await run_in_threadpool(ocr_image, data, file.filename or "")
    except OcrError as e:
        raise HTTPException(422, str(e))

    meta = gastos_meta()
    draft = parse(text, comerciantes=meta["comerciantes"])
    lines = match_lines(draft["lines"], meta["itens_sueco"])
    sum_lines = round(sum(l["sek"] for l in lines if l["include"]), 2)
    return {
        "comerciante": draft["comerciante"],
        "data": draft["data"].isoformat() if draft["data"] else None,
        "total": draft["total"],
        "sum_lines": sum_lines,
        "ocr_confidence": conf,
        "raw_text": text,
        "unparsed": draft["unparsed"],
        "lines": lines,
    }
