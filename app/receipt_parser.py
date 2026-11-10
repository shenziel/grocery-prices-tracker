"""Turn OCR text of a Swedish supermarket receipt into editable lines.

Pure functions, no I/O, so they are easy to unit-test with sample texts.

parse(text)              -> header (merchant, date, total) + raw lines
match_lines(lines, known) -> lines filled with Item / Categoria / Unidade /
                             Quantidade from the history of Item Sueco names
"""
from __future__ import annotations

import difflib
import re
from datetime import date

from app.reader import SUPERMARKET_CATEGORY, normalize

# ----------------------------------------------------------------- patterns
MERCHANTS = [  # (keyword in normalized text, display name if not already known)
    ("ica maxi", "ICA Maxi"), ("ica", "ICA supermarket"), ("lidl", "Lidl"), ("willys", "Willys"),
    ("coop", "Coop"), ("hemkop", "Hemköp"), ("city gross", "City Gross"), ("netto", "Netto"),
    ("matcenter", "Karlskrona MatCenter"), ("systembolaget", "Systembolaget"),
]
TOTAL_WORDS = ("totalt", "att betala", "summa", "total ", "total:", "betala")
DISCOUNT_WORDS = ("rabatt", "erbjudande", "kampanj", "prisnedsattning", "avdrag", "spara ", "medlemspris",
                  "extrapris", " for ")
SKIP_WORDS = ("moms", "kort", "kontant", "vaxel", "org.nr", "org nr", "orgnr", "tel ", "tel.", "telefon",
              "kvitto", "kassa", "kassor", "bankkort", "visa", "mastercard", "betalat", "erhallen", "avrundning",
              "saljare", "www", "oppet", "valkommen", "tack for", "netto ", "brutto", "exkl", "inkl", "ref:",
              "terminal", "butik", "kop ", "debit", "ink. moms", "momspliktig", "spara kvittot")

PRICE_RE = re.compile(r"(-?)(\d{1,5}),(\d{2})(-?)\s*(?:[A-Z*#]{1,2}|kr|sek)?\s*$", re.I)
WEIGHT_RE = re.compile(r"(\d+,\d{1,3})\s*kg\s*[x*×«>+]\s*(\d+,\d{2})\s*(?:kr|sek)?\s*/\s*kg", re.I)
MULTI_RE = re.compile(r"(?<![\d,])(\d{1,3})\s*(?:st\.?|stk)?\s*[x*×«>+]\s*(\d+,\d{2})(?!\s*(?:kr|sek)?\s*/\s*kg)", re.I)
DATE_RES = [
    (re.compile(r"\b(20\d{2})[-./](\d{1,2})[-./](\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-./](\d{1,2})[-./](20\d{2})\b"), "dmy"),
    (re.compile(r"\b(\d{2})-(\d{2})-(\d{2})\b"), "ymd2"),       # ICA: 26-11-08
    (re.compile(r"\b(\d{2})[./](\d{2})[./](\d{2})\b"), "dmy2"),  # Lidl: 08.11.26
]


# ----------------------------------------------------------------- helpers
_NUMISH = re.compile(r"^-?[\dOoIlS|]+[.,][\dOoIlS|]{2,3}-?$")
_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5"})


def clean_line(line: str) -> str:
    """Normalize spacing and fix OCR letter/digit confusions inside numbers only."""
    line = line.replace("\t", " ").strip()
    line = re.sub(r"(\d)\s*([.,])\s*(\d{2})\b", r"\1\2\3", line)   # "13 , 90" -> "13,90"
    line = re.sub(r"([x*×«>+])\s*(\d)\s+(\d{1,3},\d{2})", r"\1\2\3", line)  # "2st*1 9,90" -> "2st*19,90"
    toks = []
    for t in line.split():
        if _NUMISH.match(t) and any(c.isdigit() for c in t):
            t = t.translate(_FIX)
        toks.append(t)
    line = " ".join(toks)
    line = re.sub(r"(\d)\.(\d{2})(?!\d)", r"\1,\2", line)        # 13.90 -> 13,90 (prices)
    line = re.sub(r"(\d)\.(\d{3})\s*kg", r"\1,\2kg", line, flags=re.I)  # 0.742kg -> 0,742kg
    return line


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _has(norm: str, words: tuple[str, ...]) -> bool:
    """Keyword at a word start; a trailing space in the keyword means 'whole word'."""
    padded = f" {norm} "
    for w in words:
        core = re.escape(w.strip())
        end = r"(?![a-z0-9])" if w.endswith(" ") else ""
        if re.search(rf"(?<![a-z0-9]){core}{end}", padded):
            return True
    return False


def find_date(text: str) -> date | None:
    for rx, kind in DATE_RES:
        for m in rx.finditer(text):
            a, b, c = (int(x) for x in m.groups())
            try:
                if kind == "ymd":
                    d = date(a, b, c)
                elif kind == "dmy":
                    d = date(c, b, a)
                elif kind == "ymd2":
                    d = date(2000 + a, b, c)
                else:
                    d = date(2000 + c, b, a)
            except ValueError:
                continue
            if 2015 <= d.year <= 2100:
                return d
    return None


def find_merchant(text: str, comerciantes: list[str] | None = None) -> str | None:
    head = normalize("\n".join(text.splitlines()[:12]))
    full = normalize(text)
    for where in (head, full):
        for kw, display in MERCHANTS:
            if re.search(rf"\b{re.escape(kw)}\b", where):
                for c in comerciantes or []:   # prefer the spelling already used in the workbook
                    if normalize(c) == normalize(display):
                        return c
                for c in comerciantes or []:
                    if normalize(c).startswith(kw):
                        return c
                return display
    return None


def _new_line(name: str, sek: float, count: float = 1, kg: float | None = None) -> dict:
    return {"ocr": name.strip(" .:-*"), "sek": round(sek, 2), "count": count, "kg": kg, "flags": []}


def _discount_target(lines: list[dict], text: str) -> dict | None:
    """Item a discount belongs to: the one it names, else the last non-pant line."""
    words = [w for w in re.findall(r"[a-z0-9]{3,}", normalize(text))
             if not _has(w, DISCOUNT_WORDS) and w not in {"for", "kr", "sek"}]
    best, best_score = None, 0.0
    for ln in lines:
        key = normalize(ln["ocr"])
        score = sum(1 for w in words if w in key) / len(words) if words else 0
        if score > best_score:
            best, best_score = ln, score
    if best is not None and best_score >= 0.5:
        return best
    for ln in reversed(lines):
        if "pant" not in ln["flags"]:
            return ln
    return lines[-1] if lines else None


# ----------------------------------------------------------------- parse
def parse(text: str, comerciantes: list[str] | None = None) -> dict:
    lines: list[dict] = []
    unparsed: list[str] = []
    total = None
    pending_name: str | None = None
    started = False

    def flush_pending():
        nonlocal pending_name
        if pending_name and started:
            unparsed.append(pending_name)
        pending_name = None

    for raw in text.splitlines():
        line = clean_line(raw)
        if not line:
            continue
        norm = normalize(line)

        if find_date(raw) and not PRICE_RE.search(line):
            continue
        price_m = PRICE_RE.search(line)

        # ---- total: stop parsing items afterwards (card / VAT info follows)
        if _has(norm, TOTAL_WORDS) and price_m and started:
            total = _num(f"{price_m.group(2)},{price_m.group(3)}")
            break
        if _has(norm, SKIP_WORDS):
            continue

        # ---- weighed item: "0,742kg x 24,90kr/kg  18,48"
        wm = WEIGHT_RE.search(line)
        if wm:
            kg, unit = _num(wm.group(1)), _num(wm.group(2))
            name = line[: wm.start()].strip()
            rest = line[wm.end():]
            pm = PRICE_RE.search(rest)
            sek = _num(f"{pm.group(2)},{pm.group(3)}") if pm else round(kg * unit, 2)
            prev = lines[-1] if lines else None
            if name or pending_name:
                lines.append(_new_line(name or pending_name, sek, kg=kg))
                pending_name = None
            elif prev and prev["kg"] is None and abs(prev["sek"] - kg * unit) <= 0.1:
                prev["kg"] = kg                       # Lidl: detail line under the item
            else:
                lines.append(_new_line("?", sek, kg=kg))
            started = True
            continue

        # ---- multi-unit: "Coca-Cola 2st*19,90  39,80" or detail "2 x 19,90"
        mm = MULTI_RE.search(line)
        if mm and not _has(norm, DISCOUNT_WORDS):
            n, unit = int(mm.group(1)), _num(mm.group(2))
            name = line[: mm.start()].strip()
            rest = line[mm.end():]
            pm = PRICE_RE.search(rest)
            sek = _num(f"{pm.group(2)},{pm.group(3)}") if pm else round(n * unit, 2)
            prev = lines[-1] if lines else None
            if n > 0 and (name or pending_name):
                lines.append(_new_line(name or pending_name, sek, count=n))
                pending_name = None
                started = True
                continue
            if n > 0 and prev and prev["count"] == 1 and abs(prev["sek"] - n * unit) <= 0.1:
                prev["count"] = n
                continue

        if not price_m:
            # A name whose price is on the next line (weighed / multi detail), or noise.
            flush_pending()
            if re.search(r"[A-Za-zÅÄÖåäö]{2,}", line):
                pending_name = line
            continue

        neg = price_m.group(1) == "-" or price_m.group(4) == "-"
        sek = _num(f"{price_m.group(2)},{price_m.group(3)}")
        name = line[: price_m.start()].strip()
        if sek > 5000:
            unparsed.append(line)
            continue

        # ---- discount: subtract from the previous item
        if neg or _has(norm, DISCOUNT_WORDS):
            prev = _discount_target(lines, name)
            if prev:
                prev["sek"] = round(prev["sek"] - sek, 2)
                prev["flags"].append("desconto")
                prev.setdefault("descontos", []).append({"texto": name, "sek": -sek})
            else:
                unparsed.append(line)
            continue

        if not re.search(r"[A-Za-zÅÄÖåäö]{2,}", name):
            if pending_name:      # price alone on its own line, name on the line above
                name, pending_name = pending_name, None
            else:
                unparsed.append(line)
                continue
        flush_pending()
        item = _new_line(name, sek)
        if "pant" in normalize(name).split():
            item["flags"].append("pant")
        lines.append(item)
        started = True

    flush_pending()
    return {
        "comerciante": find_merchant(text, comerciantes),
        "data": find_date(text),
        "total": total,
        "lines": lines,
        "unparsed": unparsed,
    }


# ----------------------------------------------------------------- matching
def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize(s))


def _is_per_unit(unidade: str) -> bool:
    return normalize(unidade).rstrip(".") in {"un", "m"}


def match_lines(lines: list[dict], known: dict[str, dict]) -> list[dict]:
    """Fill each parsed line with Item / Categoria / Unidade / Quantidade from history.

    known: Item Sueco -> {item, unidade, categoria, quantidade} (from /api/gastos/meta)
    """
    index: dict[str, str] = {}
    for name in known:
        index.setdefault(_key(name), name)
    keys = list(index)

    out = []
    for ln in lines:
        k = _key(ln["ocr"])
        match, score, name = "none", 0.0, None
        if k in index:
            match, score, name = "exact", 1.0, index[k]
        elif k:
            close = difflib.get_close_matches(k, keys, n=1, cutoff=0.8)
            if close:
                name = index[close[0]]
                match, score = "fuzzy", round(difflib.SequenceMatcher(None, k, close[0]).ratio(), 2)

        count = ln["count"]
        if name:
            h = known[name]
            unidade = h.get("unidade") or "Un."
            categoria = h.get("categoria") or SUPERMARKET_CATEGORY
            item = h.get("item") or name
            if ln["kg"] is not None:
                unidade, quantidade = "Kg", ln["kg"]
            elif _is_per_unit(unidade) or not h.get("quantidade"):
                quantidade = count
            else:
                quantidade = h["quantidade"] * count  # e.g. 2 × Leite 1.5 Ltr. -> 3
        else:
            item, categoria = ln["ocr"], SUPERMARKET_CATEGORY
            unidade = "Kg" if ln["kg"] is not None else "Un."
            quantidade = ln["kg"] if ln["kg"] is not None else count

        out.append({
            "item_sueco": name or ln["ocr"],
            "ocr": ln["ocr"],
            "item": item,
            "categoria": categoria,
            "quantidade": round(float(quantidade), 3),
            "unidade": unidade,
            "sek": ln["sek"],
            "count": count,
            "kg": ln["kg"],
            "match": match,
            "score": score,
            "flags": ln["flags"],
            "descontos": ln.get("descontos", []),
            "include": ln["sek"] > 0 or "pant" in ln["flags"],
        })
    return out
