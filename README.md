# PaperHole

Search and preview the PDFs in a folder on your Mac. Proof of concept: one
Docker container reads the folder read-only, indexes the text the PDFs already
contain (no OCR) and serves a page at <http://localhost:8080>.

## Start and stop

```sh
docker compose up --build -d   # start
docker compose down            # stop, the index is kept
docker compose down -v         # stop and delete the index
```

The port is published on 127.0.0.1 only. There is no login.

The container restarts with Docker (`restart: unless-stopped`). To have it run
after a restart of the Mac, turn on "Start Docker Desktop when you sign in to
your computer" under Docker Desktop, Settings, General.

In Chrome, the page can be installed as an app: menu, "Cast, save and share",
"Install page as app".

## Folders

| Setting | Default | Use |
| --- | --- | --- |
| `PDF_DIR` | `~/paper-hole-pdfs` | your existing PDFs, only read, must exist |
| `IMPORT_DIR` | `~/paper-hole-import` | imported PDFs, created if missing |

To choose other folders, put them in a `.env` file next to `compose.yaml` and
run `docker compose up -d` again:

```sh
PDF_DIR=/Users/me/Documents/scans
IMPORT_DIR=/Users/me/Documents/paper-hole
```

The app shows both folders as one list. Neither may be inside the other, or an
import can take its own file for a copy.

Files with exactly the same content are listed once, with the oldest date. The
copies stay in the folders.

## Import

The Import button is below the list while the search bar is empty. A PDF is
saved as `<IMPORT_DIR>/<year>/<month>/<name>.pdf`, by its own modification date,
which it keeps. If the name is taken, the new file gets a number. A PDF
whose exact content is already in one of the folders is not saved again. Nothing
is overwritten or deleted.

## Rescan

The folders are scanned at start, after an import and with the Rescan button above the result
list. Only new and changed files are read again.

## Keys

| Key | Action |
| --- | --- |
| Left, Right | previous, next document |
| Up, Down | scroll the pages |
| `/` | go to the search bar |
| Enter | leave the search bar for the results |
| Double-click a result | fill the window with the PDF, Esc goes back |

## Checks

Backend, with the real PDFs mounted read-only (the checks over them print ids
and counts only, and are skipped without them):

```sh
docker build --target test -t paper-hole-test .
docker run --rm -v "$HOME/paper-hole-pdfs:/pdfs:ro" paper-hole-test
```

Frontend and container files:

```sh
cd frontend && npm ci && npm run check && npm test
docker build --check .
docker compose config -q
```
