from datetime import date

from app.receipt_parser import clean_line, find_date, match_lines, parse

ICA = """\
ICA Supermarket Karlskrona
Org.nr 556000-0000
Tel. 0455-12345
Datum 2026-11-08  14:32   Kvitto 1234
Mjölk 1,5%                 13,90
Bananer
0,742kg*24,90kr/kg         18,48
Coca-Cola 1,5L  2st*19,90  39,80
Pant                        4,00
Rabatt Coca-Cola          -10,00
Gurka                      12,95
Totalt                     79,13
Moms 12%                    8,48
Bankkort                   79,13
"""

LIDL = """\
LIDL
Lidl Sverige KB
Kungsgatan 1
Mjölk 1,5%             13,90 A
Bananer                18,48 A
  0,742 kg x 24,90 SEK/kg
Coca-Cola              39,80 A
  2 x 19,90
Pant                    4,00 B
Summa                  76,18
08.11.26 18:05
"""

WILLYS_OCR_NOISE = """\
WILLYS
2026-11-07
Kaffe Intenso         5O,9O
Tomat miniplommon     29.95
Erbjudande 2 för 50   -9,85
ATT BETALA            71,00
"""

KNOWN = {
    "Mjölk 1,5%": {"item": "Leite", "unidade": "Ltr.", "categoria": "Supermercado", "quantidade": 1.5},
    "Banan": {"item": "Bananas", "unidade": "Kg", "categoria": "Supermercado", "quantidade": 1.2},
    "Coca-Cola 1,5L": {"item": "Coca-Cola", "unidade": "Ltr.", "categoria": "Supermercado", "quantidade": 1.5},
    "Pant": {"item": "Pant", "unidade": "Un.", "categoria": "Supermercado", "quantidade": 1},
    "Kaffe Intenso": {"item": "Café em pó", "unidade": "Kg", "categoria": "Supermercado", "quantidade": 0.5},
    "Gurka": {"item": "Pepino", "unidade": "Un.", "categoria": "Supermercado", "quantidade": 3},
}


def by_name(lines):
    return {l["ocr"]: l for l in lines}


def test_clean_line_fixes_ocr_digits():
    assert clean_line("Kaffe   5O,9O") == "Kaffe 50,90"
    assert clean_line("Tomat 29.95") == "Tomat 29,95"
    assert clean_line("Gurka 12 , 95") == "Gurka 12,95"
    assert clean_line("Coca-Cola 2st*1 9,90 39,80") == "Coca-Cola 2st*19,90 39,80"   # split digits
    assert clean_line("Kaffe Intenso") == "Kaffe Intenso"   # letters outside numbers untouched


def test_find_date_formats():
    assert find_date("Datum 2026-11-08 14:32") == date(2026, 11, 8)
    assert find_date("08.11.26 18:05") == date(2026, 11, 8)
    assert find_date("08/11/2026") == date(2026, 11, 8)
    assert find_date("Mjölk 13,90") is None


def test_ica_receipt():
    r = parse(ICA, comerciantes=["ICA Maxi", "ICA supermarket", "Lidl"])
    assert r["comerciante"] == "ICA supermarket"
    assert r["data"] == date(2026, 11, 8)
    assert r["total"] == 79.13
    lines = by_name(r["lines"])
    assert list(lines) == ["Mjölk 1,5%", "Bananer", "Coca-Cola 1,5L", "Pant", "Gurka"]
    assert lines["Bananer"]["kg"] == 0.742 and lines["Bananer"]["sek"] == 18.48
    assert lines["Coca-Cola 1,5L"]["count"] == 2
    assert lines["Coca-Cola 1,5L"]["sek"] == 29.80          # 39,80 - 10,00 discount
    assert "desconto" in lines["Coca-Cola 1,5L"]["flags"]
    assert "pant" in lines["Pant"]["flags"]
    assert round(sum(l["sek"] for l in r["lines"]), 2) == r["total"]
    assert r["unparsed"] == []


def test_lidl_detail_lines_attach_to_previous_item():
    r = parse(LIDL, comerciantes=["Lidl"])
    assert r["comerciante"] == "Lidl"
    assert r["data"] == date(2026, 11, 8)
    assert r["total"] == 76.18
    lines = by_name(r["lines"])
    assert list(lines) == ["Mjölk 1,5%", "Bananer", "Coca-Cola", "Pant"]
    assert lines["Bananer"]["kg"] == 0.742
    assert lines["Coca-Cola"]["count"] == 2 and lines["Coca-Cola"]["sek"] == 39.80
    assert round(sum(l["sek"] for l in r["lines"]), 2) == r["total"]


def test_ocr_noise_and_discount_keyword():
    r = parse(WILLYS_OCR_NOISE, comerciantes=["Willys"])
    assert r["comerciante"] == "Willys"
    assert r["data"] == date(2026, 11, 7)
    assert r["total"] == 71.00
    lines = by_name(r["lines"])
    assert lines["Kaffe Intenso"]["sek"] == 50.90
    assert lines["Tomat miniplommon"]["sek"] == round(29.95 - 9.85, 2)
    assert round(sum(l["sek"] for l in r["lines"]), 2) == r["total"]


def test_match_lines_uses_history():
    lines = match_lines(parse(ICA)["lines"], KNOWN)
    m = {l["ocr"]: l for l in lines}
    milk = m["Mjölk 1,5%"]
    assert (milk["match"], milk["item"], milk["unidade"], milk["quantidade"]) == ("exact", "Leite", "Ltr.", 1.5)
    coke = m["Coca-Cola 1,5L"]
    assert coke["quantidade"] == 3.0                      # 2 × 1.5 Ltr.
    banana = m["Bananer"]                                 # fuzzy: Bananer ~ Banan
    assert banana["match"] == "fuzzy" and banana["item"] == "Bananas"
    assert banana["unidade"] == "Kg" and banana["quantidade"] == 0.742   # weighed: receipt weight wins
    assert banana["item_sueco"] == "Banan"                # history spelling is reused
    gurka = m["Gurka"]
    assert gurka["unidade"] == "Un." and gurka["quantidade"] == 1         # per-unit: count, not history qty
    assert m["Pant"]["include"] is True


def test_match_lines_unknown_item():
    lines = match_lines([{"ocr": "Okänd vara", "sek": 9.9, "count": 1, "kg": None, "flags": []}], KNOWN)
    l = lines[0]
    assert l["match"] == "none" and l["item"] == "Okänd vara"
    assert l["categoria"] == "Supermercado" and l["unidade"] == "Un." and l["quantidade"] == 1
