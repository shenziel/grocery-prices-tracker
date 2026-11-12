"""Replace the original workbook with one uploaded from the browser.

The upload is written to a temp file next to the original and fully
validated first (a real .xlsx that contains the T_Gastos table and can be
loaded like the app loads it). Only then is the current file copied to
backups/ and the new one swapped in atomically. The SheetStore notices the
new mtime and reloads on the next request.
"""
from __future__ import annotations

import os
import tempfile
import threading
import zipfile
from datetime import datetime
from pathlib import Path

from app.reader import load_gastos
from app.writer import TABLE_NAME, _backup, _locate_table

MAX_SIZE = int(os.getenv("MAX_WORKBOOK_MB", "20")) * 1024 * 1024
_lock = threading.Lock()


class InvalidWorkbook(ValueError):
    pass


def info(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {"exists": False, "name": path.name}
    st = path.stat()
    return {
        "exists": True,
        "name": path.name,
        "size": st.st_size,
        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
    }


def validate(path: str | Path) -> int:
    """Raise InvalidWorkbook unless path is a workbook the app can use. Returns its T_Gastos row count."""
    try:
        with zipfile.ZipFile(path) as z:
            _locate_table(z)
    except zipfile.BadZipFile:
        raise InvalidWorkbook("O ficheiro não é um .xlsx válido.")
    except (KeyError, ValueError, AttributeError) as e:
        raise InvalidWorkbook(f"Não encontrei a tabela {TABLE_NAME} no ficheiro ({e}).")
    try:
        gastos, _ = load_gastos(path)
    except Exception as e:  # anything the reader cannot handle would break the app
        raise InvalidWorkbook(f"O ficheiro não pôde ser lido: {e}")
    return len(gastos)


def replace(path: str | Path, data: bytes) -> dict:
    """Validate data and make it the new workbook at path. Returns info + row counts."""
    path = Path(path)
    if not data:
        raise InvalidWorkbook("Ficheiro vazio.")
    if len(data) > MAX_SIZE:
        raise InvalidWorkbook(f"Ficheiro demasiado grande (máx. {MAX_SIZE // 1024 // 1024} MB).")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".upload.xlsx")  # openpyxl checks the extension
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            rows = validate(tmp)
            old_rows = None
            if path.exists():
                try:
                    old_rows = len(load_gastos(path)[0])
                except Exception:
                    pass
                _backup(path)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return {**info(path), "rows": rows, "previous_rows": old_rows}
