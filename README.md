# Gastos — preços e novos gastos

Three pages, served at http://localhost:8080:

- **Procurar preços** (`/`) — cheapest merchant/price for a product.
- **Novo gasto** (`/novo`) — add one line at a time to the `T_Gastos` table in sheet **Gastos**.
- **Talão (foto)** (`/talao`) — photograph a receipt; all its lines are read (local OCR), reviewed and saved at once.

## The data file
The app works on **`./GastosSuécia.xlsx`** in the project folder (copied from OneDrive on 2026-11-09).
All reads and writes go to this file — the OneDrive original is no longer used.
Configure in `.env`:
```
EXCEL_DIR=.
EXCEL_FILE=GastosSuécia.xlsx
UI_PORT=8080
SEARCH_SOURCE=gastos      # or "comparativo"
```

## Run
```bash
docker compose up -d --build
```

## Novo gasto (creation page)
Fields: Data, Mês, Comerciante, # talão, Categoria, Item Sueco, Item, Quantidade,
Unidade, SEK, SEK Unit, FX, EUR, EUR Unit.

- **Mês, SEK Unit, EUR, EUR Unit are formulas** in the table, so they are shown
  read-only (live preview) and written as the table's own formulas:
  `EOMONTH(Data,-1)+1`, `SEK/Quantidade`, `J*L`, `EUR/Quantidade`.
- Each cell copies the style (date / SEK / EUR number formats) of the row above.
- The Categoria data validation, table range and autofilter are extended to the new row.
- Picking a known *Item Sueco* fills Item, Unidade and Categoria from its last use.
- After saving, Data / Comerciante / # talão / Categoria / FX are kept, so you can
  enter the next item of the same receipt quickly.
- A backup is written to `./backups/` before every change (last 30 kept).

**How the file is written.** The workbook has a Power Pivot data model, pivot
tables and rich data that `openpyxl` would destroy on save, so `app/writer.py`
edits only the needed XML parts inside the .xlsx (sheet row, table range,
validation range) and copies every other part byte-for-byte. It also sets
*recalculate on open* and *refresh on open* for the pivot built on `T_Gastos`,
so Excel updates formulas and that pivot the next time you open the file.
The Power Pivot data model is not refreshed automatically: use *Data → Refresh All*.

**Don't have the file open in Excel while adding rows** — Excel would overwrite
the changes when you save.

## Talão por foto (receipt photo → many rows)
1. Open `/talao`, tap **Tirar foto** (phone camera) or pick / drag an image (PC; HEIC works too).
2. The photo is OCR'd locally with **Tesseract** (Swedish + English, nothing leaves your machine)
   and parsed into lines: name, SEK, `0,742kg x 24,90kr/kg` weights, `2st x 19,90` counts,
   discounts (*Rabatt*, *Erbjudande*, negative amounts → subtracted from the item they name,
   else the previous item), *Pant* (own line), and *Totalt / Att betala / Summa*.
3. Each line is matched to your history of **Item Sueco** names (exact, then fuzzy ≥ 0.8 to
   absorb OCR typos) to fill Item, Categoria, Unidade and Quantidade:
   weighed → receipt kg; `Un.` → count; otherwise the last pack size × count (e.g. 2 × 1,5 Ltr.).
   Unknown items are marked **item novo**, fuzzy matches show what was read.
4. Review the table (edit, untick, add, delete). The bar compares the line sum with the
   receipt total — a mismatch usually means a misread digit.
5. **Gravar N linhas** writes all rows in **one** rewrite of the workbook: one backup, all or nothing.

Tips: flat receipt, good light, filling the frame. If OCR confidence is under 60 % retake the photo.
The raw OCR text and unrecognised lines are under *Foto e texto lido*.
Set `SAVE_RECEIPTS=1` in `.env` to keep each photo + OCR text in `./receipts/` (to tune the parser).

### Using it from the phone (WSL2)
The page must be reachable from the phone on your home Wi-Fi. Either:
- **Mirrored networking:** add to `%UserProfile%\.wslconfig` on Windows, then `wsl --shutdown`:
  ```
  [wsl2]
  networkingMode=mirrored
  ```
- **or a port proxy** (PowerShell as admin; WSL IP from `hostname -I` inside WSL, it can change after reboot):
  ```
  netsh interface portproxy add v4tov4 listenport=8080 listenaddress=0.0.0.0 connectport=8080 connectaddress=<WSL-IP>
  New-NetFirewallRule -DisplayName "Gastos 8080" -Direction Inbound -LocalPort 8080 -Protocol TCP -Action Allow -Profile Private
  ```
Then open `http://<PC-LAN-IP>:8080/talao` on the phone. The camera button uses the phone's native
camera through a file input, so plain HTTP is fine. **There is no login: keep it on your home network.**

## Tests
```bash
docker compose build backend
docker run --rm -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" \
  -v "$PWD/GastosSuécia.xlsx:/data/input/GastosSuécia.xlsx:ro" -w /srv grocery-prices-backend \
  sh -c "pip install -q pytest && python -m pytest -q -p no:cacheprovider tests"
```
The writer tests work on a temporary copy of the workbook; the real file is never modified.

## Price search
- Source (`SEARCH_SOURCE`):
  - `gastos` (default): rows of `T_Gastos` with Categoria = *Supermercado*, using
    *SEK Unit* as price. New lines from the creation page appear immediately.
  - `comparativo`: the static U:AA block of *Comparativo Supermercado*
    (only updated when you paste into it manually).
- Case- and accent-insensitive partial match (`acucar` → `Açucar`).
- Lowest price is per item + unit; `Kg`/`Ltr.` prices are prioritized over `Un.`
  (listed first; the headline price is Kg/Ltr. when one exists). `Un.` rows still show.
- Prices ≤ 0 are ignored for "lowest" but shown in history.

## Export to CSV / Markdown
Files land in `./output/`. After code changes rebuild with `docker compose --profile tools build`.
```bash
docker compose run --rm extractor                         # full price table
docker compose run --rm extractor --product leite         # cheapest per item/unit
docker compose run --rm extractor --product leite --all   # every purchase
docker compose run --rm extractor --format csv            # csv | md | both
```

## API
`GET /api/lowest?product=…`, `GET /api/products`, `GET /api/health`,
`GET /api/gastos/meta`, `GET /api/gastos/recent?limit=10`, `POST /api/gastos`,
`POST /api/gastos/batch` (`{"linhas": [...]}`, 1–100 rows, atomic),
`POST /api/receipt/scan` (multipart `file`; returns a draft, writes nothing).
