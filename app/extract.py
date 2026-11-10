"""CLI: export the 'Comparativo Supermercado' data to CSV / Markdown.

Examples:
    python -m app.extract                         # full table -> output/comparativo.csv + .md
    python -m app.extract --product leite         # lowest price for 'leite'
    python -m app.extract --product leite --all   # every purchase of 'leite'
    python -m app.extract --format csv
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

import pandas as pd

from app.reader import load_prices, lowest, normalize, search

DEFAULT_EXCEL = os.getenv("EXCEL_PATH", "/data/input/GastosSuécia.xlsx")
DEFAULT_OUT = os.getenv("OUTPUT_DIR", "/data/output")


def to_markdown(df: pd.DataFrame, title: str) -> str:
    lines = [f"# {title}", "", f"{len(df)} row(s)", ""]
    if df.empty:
        return "\n".join(lines + ["_No results._", ""])
    cols = list(df.columns)
    lines.append("| " + " | ".join(cols) + " |")
    lines.append("|" + "|".join("---" for _ in cols) + "|")
    for _, row in df.iterrows():
        cells = ["" if pd.isna(v) else str(v).replace("|", "\\|") for v in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize(text)).strip("-") or "query"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--excel", default=DEFAULT_EXCEL, help="Path to the .xlsx file")
    p.add_argument("--out", default=DEFAULT_OUT, help="Output directory")
    p.add_argument("--product", help="Product to search (accent/case-insensitive, partial match)")
    p.add_argument("--all", action="store_true", help="With --product: list every purchase, not only the lowest")
    p.add_argument("--format", choices=["csv", "md", "both"], default="both")
    args = p.parse_args()

    df = load_prices(args.excel)
    if args.product:
        result = search(df, args.product) if args.all else lowest(df, args.product)
        kind = "todas" if args.all else "mais-barato"
        name = f"{slug(args.product)}-{kind}"
        title = f"{'Todas as compras' if args.all else 'Preço mais baixo'}: {args.product}"
    else:
        result, name, title = df, "precos-supermercado", "Preços Supermercado"

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    if args.format in ("csv", "both"):
        f = out / f"{name}.csv"
        result.to_csv(f, index=False, encoding="utf-8-sig")  # BOM so Excel shows accents correctly
        written.append(f)
    if args.format in ("md", "both"):
        f = out / f"{name}.md"
        f.write_text(to_markdown(result, title), encoding="utf-8")
        written.append(f)

    print(to_markdown(result.head(20), title) if args.product else f"{len(result)} rows exported.")
    for f in written:
        print(f"Wrote {f}")


if __name__ == "__main__":
    main()
