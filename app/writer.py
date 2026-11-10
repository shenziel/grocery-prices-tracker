"""Append rows to the T_Gastos table by editing the .xlsx XML directly.

append_rows() writes a whole batch (e.g. one receipt) in a single rewrite.

Why not openpyxl.save()? This workbook contains a Power Pivot data model,
pivot tables, rich data and customXml parts that openpyxl drops or damages on
save. Here we only touch:
  * the Gastos sheet XML  -> the new <row>s (styles copied from the row above,
    table formulas copied from the table's calculated columns),
  * the table XML         -> ref/autoFilter extended to the last new row,
  * data validation / conditional formatting ranges that end at the table's
    last row             -> extended by one row,
  * workbook.xml          -> fullCalcOnLoad so Excel recalculates on open,
  * pivot caches sourced from T_Gastos -> refreshOnLoad so pivots pick up rows.
Every other part of the zip is copied byte-for-byte.
"""
from __future__ import annotations

import copy
import os
import posixpath
import re
import shutil
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string, get_column_letter

TABLE_NAME = os.getenv("TABLE_NAME", "T_Gastos")
MAX_BACKUPS = int(os.getenv("MAX_BACKUPS", "30"))
_EXCEL_EPOCH = date(1899, 12, 30)
_write_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf'\s{re.escape(name)}="([^"]*)"', tag)
    return m.group(1) if m else None


def _set_attr(tag: str, name: str, value: str) -> str:
    if _attr(tag, name) is not None:
        return re.sub(rf'(\s{re.escape(name)}=")[^"]*(")', rf"\g<1>{value}\g<2>", tag, count=1)
    return re.sub(r"(/?>)$", f' {name}="{value}"\\1', tag, count=1)


def _split_ref(ref: str) -> tuple[str, int, str, int]:
    m = re.fullmatch(r"\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)", ref)
    if not m:
        raise ValueError(f"Unsupported range {ref}")
    return m.group(1), int(m.group(2)), m.group(3), int(m.group(4))


def _resolve(base: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _rels_path(part: str) -> str:
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """rId -> (type, resolved target)."""
    try:
        xml = z.read(_rels_path(part)).decode("utf-8")
    except KeyError:
        return {}
    out = {}
    for tag in re.findall(r"<Relationship\b[^>]*>", xml):
        out[_attr(tag, "Id")] = (_attr(tag, "Type") or "", _resolve(part, _attr(tag, "Target") or ""))
    return out


def excel_serial(d: date) -> int:
    return (d - _EXCEL_EPOCH).days


@dataclass
class TableInfo:
    sheet_part: str
    table_part: str
    first_col: str
    header_row: int
    last_col: str
    last_row: int
    columns: list[dict]  # name, formula (calculatedColumnFormula or None)


def _locate_table(z: zipfile.ZipFile) -> TableInfo:
    wb_rels = _rels(z, "xl/workbook.xml")
    for rid, (rtype, sheet_part) in wb_rels.items():
        if not rtype.endswith("/worksheet"):
            continue
        for _, (ttype, table_part) in _rels(z, sheet_part).items():
            if not ttype.endswith("/table"):
                continue
            txml = z.read(table_part).decode("utf-8")
            head = re.search(r"<table\b[^>]*>", txml).group(0)
            if _attr(head, "name") != TABLE_NAME and _attr(head, "displayName") != TABLE_NAME:
                continue
            c1, r1, c2, r2 = _split_ref(_attr(head, "ref"))
            cols = []
            for m in re.finditer(r"<tableColumn\b([^>]*?)(/>|>(.*?)</tableColumn>)", txml, re.S):
                name = _attr("<x " + m.group(1) + ">", "name")
                fm = re.search(r"<calculatedColumnFormula[^>]*>(.*?)</calculatedColumnFormula>", m.group(3) or "", re.S)
                cols.append({"name": _unescape(name), "formula": _unescape(fm.group(1)) if fm else None})
            return TableInfo(sheet_part, table_part, c1, r1, c2, r2, cols)
    raise ValueError(f"Table {TABLE_NAME} not found in workbook")


def _unescape(s: str) -> str:
    return (s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
             .replace("&apos;", "'").replace("&amp;", "&"))


# ---------------------------------------------------------------- core
def _row_cells(sheet_xml: str, row: int) -> dict[str, str]:
    """col letter -> full <c .../> or <c ...>...</c> XML for one row."""
    m = re.search(rf'<row\b[^>]*\sr="{row}"[^>]*?(?:/>|>(.*?)</row>)', sheet_xml, re.S)
    if not m or not m.group(1):
        return {}
    cells = {}
    for c in re.finditer(r"<c\b[^>]*?(?:/>|>.*?</c>)", m.group(1), re.S):
        ref = _attr(c.group(0), "r")
        cells[re.match(r"[A-Z]+", ref).group(0)] = c.group(0)
    return cells


def _build_cell(ref: str, style: str | None, value, formula: str | None) -> str:
    s = f' s="{style}"' if style else ""
    if formula is not None:
        f = f"<f>{escape(formula)}</f>"
        if value is None or value == "":
            return f'<c r="{ref}"{s}>{f}</c>'
        if isinstance(value, str):
            return f'<c r="{ref}"{s} t="str">{f}<v>{escape(value)}</v></c>'
        return f'<c r="{ref}"{s}>{f}<v>{_num(value)}</v></c>'
    if value is None or value == "":
        return f'<c r="{ref}"{s}/>'
    if isinstance(value, str):
        return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
    return f'<c r="{ref}"{s}><v>{_num(value)}</v></c>'


def _num(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return repr(v)
    return str(v)


def _extend_ranges(xml: str, first_data_row: int, old_last: int, new_last: int, cols: range) -> str:
    """Extend sqref ranges like E4:E863 (ending at the table's last row) by one row."""
    def fix(m):
        parts = []
        for ref in m.group(2).split():
            mm = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", ref)
            if (mm and int(mm.group(4)) == old_last and int(mm.group(2)) >= first_data_row - 1
                    and column_index_from_string(mm.group(1)) in cols):
                ref = f"{mm.group(1)}{mm.group(2)}:{mm.group(3)}{new_last}"
            parts.append(ref)
        return f'{m.group(1)}"{" ".join(parts)}"'
    return re.sub(r'(\ssqref=)"([^"]*)"', fix, xml)


def append_row(path: str | Path, values: dict[str, object], computed: dict[str, object]) -> int:
    """Append one row to the table. See append_rows."""
    return append_rows(path, [(values, computed)])[0]


def append_rows(path: str | Path, rows: list[tuple[dict[str, object], dict[str, object]]]) -> list[int]:
    """Append several rows to the table in one atomic rewrite (all or nothing).

    Each item of rows is (values, computed):
    values   : column name -> value for input columns (str / number / date)
    computed : column name -> cached result for formula columns (so readers
               that use cached values, and Excel before recalculation, see it)
    Returns the sheet row numbers written. One backup is made per call.
    """
    if not rows:
        return []
    path = Path(path)
    with _write_lock:
        with zipfile.ZipFile(path) as z:
            t = _locate_table(z)
            sheet_xml = z.read(t.sheet_part).decode("utf-8")
            table_xml = z.read(t.table_part).decode("utf-8")
            wb_xml = z.read("xl/workbook.xml").decode("utf-8")
            pivot_cache_parts = {
                p: z.read(p).decode("utf-8")
                for _, (rt, p) in _rels(z, "xl/workbook.xml").items()
                if rt.endswith("/pivotCacheDefinition")
            }
            infos = z.infolist()

            c1 = column_index_from_string(t.first_col)
            c2 = column_index_from_string(t.last_col)
            prev = _row_cells(sheet_xml, t.last_row)  # style template for every new row
            written = []

            for i, (values, computed) in enumerate(rows):
                new_row = t.last_row + 1 + i
                existing = _row_cells(sheet_xml, new_row)
                clash = [c for c in existing if c1 <= column_index_from_string(c) <= c2]
                if clash:
                    raise RuntimeError(f"Row {new_row} already has data in {clash}; refusing to overwrite")

                # ---- build the new cells
                cells = []
                for j, col in enumerate(t.columns):
                    letter = get_column_letter(c1 + j)
                    ref = f"{letter}{new_row}"
                    style = _attr(prev[letter], "s") if letter in prev else None
                    name = col["name"]
                    if col["formula"]:
                        origin = f"{letter}{t.header_row + 1}"
                        formula = Translator("=" + col["formula"], origin=origin).translate_formula(ref)[1:]
                        cells.append(_build_cell(ref, style, computed.get(name), formula))
                    else:
                        v = values.get(name)
                        if isinstance(v, datetime):
                            v = v.date()
                        if isinstance(v, date):
                            v = excel_serial(v)
                        cells.append(_build_cell(ref, style, v, None))
                new_cells = "".join(cells)

                # ---- insert the row in order
                if existing:
                    # Row exists with cells outside the table (e.g. a pivot to the right): prepend ours
                    sheet_xml = re.sub(
                        rf'(<row\b[^>]*\sr="{new_row}"[^>]*>)', lambda m: m.group(1) + new_cells, sheet_xml, count=1)
                else:
                    row_tag = re.search(rf'<row\b[^>]*\sr="{t.last_row}"[^>]*>', sheet_xml)
                    attrs = ""
                    if row_tag:
                        for a in ("spans", "x14ac:dyDescent"):
                            if (val := _attr(row_tag.group(0), a)) is not None:
                                attrs += f' {a}="{val}"'
                    new_row_xml = f'<row r="{new_row}"{attrs}>{new_cells}</row>'
                    later = None
                    for m in re.finditer(r'<row\b[^>]*\sr="(\d+)"', sheet_xml):
                        if int(m.group(1)) > new_row:
                            later = m
                            break
                    if later:
                        sheet_xml = sheet_xml[: later.start()] + new_row_xml + sheet_xml[later.start():]
                    else:
                        sheet_xml = sheet_xml.replace("</sheetData>", new_row_xml + "</sheetData>", 1)
                written.append(new_row)

            final_row = written[-1]

            # ---- dimension
            dm = re.search(r'<dimension ref="([^"]+)"/>', sheet_xml)
            if dm and ":" in dm.group(1):
                a, r1, b, r2 = _split_ref(dm.group(1))
                if r2 < final_row:
                    sheet_xml = sheet_xml.replace(dm.group(0), f'<dimension ref="{a}{r1}:{b}{final_row}"/>', 1)

            # ---- validations / conditional formatting attached to the table rows
            sheet_xml = _extend_ranges(sheet_xml, t.header_row + 1, t.last_row, final_row, range(c1, c2 + 1))

            # ---- table ref + autofilter
            old_ref = f"{t.first_col}{t.header_row}:{t.last_col}{t.last_row}"
            new_ref = f"{t.first_col}{t.header_row}:{t.last_col}{final_row}"
            table_xml = re.sub(rf'(<table\b[^>]*\sref="){old_ref}"', rf'\g<1>{new_ref}"', table_xml, count=1)
            table_xml = re.sub(rf'(<autoFilter\b[^>]*\sref="){old_ref}"', rf'\g<1>{new_ref}"', table_xml, count=1)

            # ---- recalc + pivot refresh on open
            calc = re.search(r"<calcPr\b[^>]*/>", wb_xml)
            if calc:
                wb_xml = wb_xml.replace(calc.group(0), _set_attr(calc.group(0), "fullCalcOnLoad", "1"), 1)
            changed = {t.sheet_part: sheet_xml, t.table_part: table_xml, "xl/workbook.xml": wb_xml}
            for part, xml in pivot_cache_parts.items():
                if re.search(rf'<worksheetSource\b[^>]*\sname="{re.escape(TABLE_NAME)}"', xml):
                    head = re.search(r"<pivotCacheDefinition\b[^>]*>", xml).group(0)
                    changed[part] = xml.replace(head, _set_attr(head, "refreshOnLoad", "1"), 1)

            # ---- write a new zip next to the original, then swap atomically
            _backup(path)
            fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".xlsx.tmp")
            os.close(fd)
            try:
                with zipfile.ZipFile(tmp, "w") as out:
                    for info in infos:
                        data = changed[info.filename].encode("utf-8") if info.filename in changed else z.read(info)
                        out.writestr(copy.copy(info), data, compress_type=info.compress_type)
                shutil.copymode(path, tmp)
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
    return written


def _backup(path: Path) -> None:
    bdir = path.parent / "backups"
    bdir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    shutil.copy2(path, bdir / f"{path.stem}-{stamp}{path.suffix}")
    old = sorted(bdir.glob(f"{path.stem}-*{path.suffix}"))
    for f in old[:-MAX_BACKUPS]:
        f.unlink(missing_ok=True)
