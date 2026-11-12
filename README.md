# Gastos — preços e novos gastos

Four pages, served at http://localhost:8144:

- **Procurar preços** (`/`) — cheapest merchant/price for a product.
- **Novo gasto** (`/novo`) — add one line at a time (saved to `NovosGastos.xlsx`, see below).
- **Talão (foto)** (`/talao`) — photograph a receipt; all its lines are read (local OCR), reviewed and saved at once.
- **Ficheiro** (`/ficheiro`) — see the current workbook and upload a new version from the browser.

## The data file
The app **reads** **`./data/GastosSuécia.xlsx`** (a copy of the OneDrive workbook) and **never modifies it**.

New rows are saved to a separate file, **`./data/NovosGastos.xlsx`**:
- Same column names, same order as the `T_Gastos` table.
- Only the input columns are filled. The formula columns (**Mês, SEK Unit, EUR, EUR Unit**) are left empty.
- Dates are real Excel dates and numbers are numbers.

Workflow:
1. Add rows in `/novo` or `/talao`. The bar at the top shows how many rows are waiting, with a **Descarregar** link.
2. Copy the rows into the `T_Gastos` table of the OneDrive workbook. To let the table's calculated columns fill
   the formula columns, paste only the input columns, or paste the whole block and then re-fill
   the calculated columns. Pasting blanks over a calculated column can turn those cells into constants.
3. Click **Já copiei — arquivar**. `NovosGastos.xlsx` is moved to `./data/backups/` and the list starts empty,
   so nothing is copied twice.
4. Upload the updated OneDrive workbook on the **Ficheiro** page (`/ficheiro`), or copy it to `./data/GastosSuécia.xlsx`.
   An upload is checked first: it must be an .xlsx containing `T_Gastos` that the app can read.
   The previous version is kept in `./data/backups/`. The app reloads the new file automatically.

Until step 4, the pending rows still count for the next **# talão** and for the *Item Sueco* autofill.

Configure in `.env`:
```
EXCEL_DIR=./data
EXCEL_FILE=GastosSuécia.xlsx
UI_PORT=8144
SEARCH_SOURCE=gastos      # or "comparativo"
```

## Run
```bash
docker compose up -d --build
```

## Novo gasto (creation page)
Fields: Data, Mês, Comerciante, # talão, Categoria, Item Sueco, Item, Quantidade,
Unidade, SEK, SEK Unit, FX, EUR, EUR Unit.

- **Mês, SEK Unit, EUR, EUR Unit are formulas** in the table. They are shown read-only as a live preview
  and are not written, so the OneDrive table calculates them.
- Picking a known *Item Sueco* fills Item, Unidade and Categoria from its last use.
- After saving, Data / Comerciante / # talão / Categoria / FX are kept, so you can
  enter the next item of the same receipt quickly.
- **Don't keep `NovosGastos.xlsx` open in Excel while adding rows.** Excel locks it on Windows,
  and it would overwrite new rows if saved.

(`app/writer.py`, which edits the original workbook's XML in place, is kept, but the app no longer uses it.)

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
5. **Gravar N linhas** appends all rows to `NovosGastos.xlsx` in one save.

Tips: flat receipt, good light, filling the frame. If OCR confidence is under 60 % retake the photo.
The raw OCR text and unrecognised lines are under *Foto e texto lido*.
Set `SAVE_RECEIPTS=1` in `.env` to keep each photo + OCR text in `./data/receipts/` (to tune the parser).

### Using it from the phone (WSL2)
The page must be reachable from the phone on your home Wi-Fi. Either:
- **Mirrored networking:** add to `%UserProfile%\.wslconfig` on Windows, then `wsl --shutdown`:
  ```
  [wsl2]
  networkingMode=mirrored
  ```
- **or a port proxy** (PowerShell as admin; WSL IP from `hostname -I` inside WSL, it can change after reboot):
  ```
  netsh interface portproxy add v4tov4 listenport=8144 listenaddress=0.0.0.0 connectport=8144 connectaddress=<WSL-IP>
  New-NetFirewallRule -DisplayName "Gastos 8144" -Direction Inbound -LocalPort 8144 -Protocol TCP -Action Allow -Profile Private
  ```
Then open `http://<PC-LAN-IP>:8144/talao` on the phone. The camera button uses the phone's native
camera through a file input, so plain HTTP is fine. **There is no login: keep it on your home network.**

## Publish to Docker Hub
```bash
docker login -u pedroluis95                 # once
scripts/docker-push.sh                      # tag = short git commit, plus :latest
scripts/docker-push.sh v1.0.0               # explicit tag, plus :latest
scripts/docker-push.sh v1.0.0 --no-latest   # don't move :latest
scripts/docker-push.sh --dry-run            # build and tag locally, push nothing
PLATFORM=linux/amd64,linux/arm64 scripts/docker-push.sh v1.0.0   # multi-arch (e.g. Raspberry Pi)
```
It builds and pushes two images:
- `pedroluis95/grocery-prices-backend` (FastAPI + Tesseract)
- `pedroluis95/grocery-prices-frontend` (nginx + pages, from `frontend/Dockerfile`)

With uncommitted changes the tag gets a `-dirty` suffix. `DOCKER_USER` overrides the account.

The images contain only code. The workbook, `.env` and `data/` are excluded and must be mounted when running.
New Docker Hub repositories are **public** by default; make them private on hub.docker.com if you prefer.
The frontend's nginx proxies `/api/` to a service named `backend` on port 8000, so run both containers on the same network
(for example with docker compose).

## Run from Docker Hub (any machine, no source code)
Only `docker-compose.hub.yml` is needed, plus an optional `.env`:
```bash
mkdir -p data                                   # create it yourself so it's owned by your user
cp /path/to/GastosSuécia.xlsx data/             # or upload it later on the Ficheiro page
docker compose -f docker-compose.hub.yml up -d  # http://localhost:8144
```
- **Update:** `docker compose -f docker-compose.hub.yml pull && docker compose -f docker-compose.hub.yml up -d`
- **Pin a version:** set `TAG=24d144c` (or `v1.0.0`) in `.env`. The default is `latest`.
- **Other settings in `.env`:** `UI_PORT`, `EXCEL_DIR`, `EXCEL_FILE`, `SEARCH_SOURCE`, `SAVE_RECEIPTS`, `TZ`, and `UID`/`GID`
  (when your `id -u` isn't 1000).
- It runs as a separate compose project (`gastos-hub`), so in this repo it never replaces the dev containers.
  Both use port 8144 by default, though, so change `UI_PORT` to run them side by side.

## Tests
```bash
docker compose build backend
docker run --rm -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" \
  -v "$PWD/data/GastosSuécia.xlsx:/data/input/GastosSuécia.xlsx:ro" -w /srv grocery-prices-backend \
  sh -c "pip install -q pytest && python -m pytest -q -p no:cacheprovider tests"
```
The writer tests work on a temporary copy of the workbook; the real file is never modified.

## Price search
- Source (`SEARCH_SOURCE`):
  - `gastos` (default): all rows of `T_Gastos` (every Categoria), using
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
`POST /api/gastos/batch` (`{"linhas": [...]}`, 1–100 rows),
`GET /api/pendentes`, `GET /api/pendentes/download`, `POST /api/pendentes/arquivar`,
`GET /api/workbook`, `POST /api/workbook` (multipart `file`; validated, previous version backed up),
`POST /api/receipt/scan` (multipart `file`; returns a draft, writes nothing).
