"""Download FIS alpine lists and store their published world ranks in SQLite"""
# OpenAI Codex helped write the FIS download, CSV parsing, and database import code

import argparse
import csv
import io
import re
import sqlite3
import subprocess
from datetime import date, datetime
from pathlib import Path
from time import sleep

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "instance" / "rankings.db"
FIS = "https://www.fis-ski.com/DB"
ARCHIVE = f"{FIS}/alpine-skiing/fis-points-lists.html"
DETAIL = f"{FIS}/general/fis-points-details.html"
EXPORT = f"{FIS}/fis_athletes/ajax/fispointslistfunctions/export_fispointslist.html"

# The importer and the Flask app use this same four-table layout
SCHEMA = """
-- Each dated list that FIS offers, including lists we have yet to download
CREATE TABLE IF NOT EXISTS catalogue (
    id INTEGER PRIMARY KEY,
    season INTEGER NOT NULL,
    effective_date TEXT NOT NULL
);
-- A row here means the entire edition was saved
-- The forecast compares its ID with the catalogue
CREATE TABLE IF NOT EXISTS editions (
    id INTEGER PRIMARY KEY,
    season INTEGER NOT NULL,
    effective_date TEXT NOT NULL,
    athlete_count INTEGER NOT NULL
);
-- One profile per FIS code, shared across all the lists on which a racer appears
CREATE TABLE IF NOT EXISTS athletes (
    code INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    gender TEXT NOT NULL,
    birth_year INTEGER
);
-- One result per racer and edition
-- NULL means the list has no rank in that discipline
-- WITHOUT ROWID tells SQLite to store each result under its (code, edition) key
CREATE TABLE IF NOT EXISTS ranks (
    code INTEGER NOT NULL,
    edition INTEGER NOT NULL,
    sl INTEGER,
    gs INTEGER,
    PRIMARY KEY (code, edition)
) WITHOUT ROWID;
"""


def download(url):
    """Read an archive page or CSV and let curl retry temporary server failures"""
    # Each request gets 30 seconds
    # Temporary errors get up to four retries a minute apart
    command = [
        "curl", "--fail", "--location", "--silent", "--show-error",
        "--max-time", "30", "--retry", "4", "--retry-delay", "60",
        "--retry-max-time", "330", url,
    ]
    # utf-8-sig reads both ordinary UTF-8 and the optional marker at the start of a CSV
    response = subprocess.run(command, capture_output=True, encoding="utf-8-sig", errors="replace")
    if response.returncode != 0:
        raise RuntimeError(response.stderr.strip() or f"curl exited with status {response.returncode}")
    return response.stdout


def editions(archive):
    """Read the season, list ID and effective date from each dated alpine export"""
    # Each HTML row describes one list after the page header
    # A set keeps repeated download links from counting twice
    listed = set()
    rows = archive.split('<div class="table-row reset-padding">')[1:]
    for row in rows:
        # FIS puts the season and list ID in the CSV button and the start date in a separate cell
        export = re.search(r"fct_export_fispointslist_csv\('AL','(\d+)','(\d+)'\)", row)
        valid_from = re.search(r'justify-left hidden-sm-down">(\d{2}-\d{2}-\d{4})</div>', row)
        if not export or not valid_from:
            continue
        # Each numbered group in the export pattern captures a number from the button
        season, list_id = export.groups()
        day = datetime.strptime(valid_from.group(1), "%d-%m-%Y").date()
        # Every edition has three fields, always in this order
        listed.add((int(season), int(list_id), day.isoformat()))

    # Sorting these rows orders them by season, then by list ID
    return sorted(listed)


def positive(value):
    """Read a positive integer or return None for missing ranks and birth years so SQLite stores NULL"""
    text = (value or "").strip()
    if not text.isdecimal():
        return None
    number = int(text)
    if number > 0:
        return number
    return None


def parse_rankings(payload, list_id):
    """Turn one CSV into rows for the athletes and ranks tables"""
    reader = csv.DictReader(io.StringIO(payload))
    required = ["Listid", "Fiscode", "Firstname", "Lastname", "Gender", "Birthyear", "SLpos", "GSpos"]
    columns = reader.fieldnames or []
    for column in required:
        if column not in columns:
            raise ValueError("unexpected CSV columns")

    # Both dictionaries are keyed by FIS code so a repeated row counts only once
    athletes = {}
    ranks = {}
    for row in reader:
        if row["Listid"] != str(list_id):
            raise ValueError("wrong list ID in CSV")

        # SLpos and GSpos are the published world positions for this list
        code = positive(row["Fiscode"])
        sl = positive(row["SLpos"])
        gs = positive(row["GSpos"])
        if code is None or (sl is None and gs is None):
            continue

        positions = (code, list_id, sl, gs)
        if code in ranks and ranks[code] != positions:
            raise ValueError(f"conflicting ranks for FIS code {code}")
        ranks[code] = positions

        name = f"{row['Firstname'].strip()} {row['Lastname'].strip()}".strip()
        athletes[code] = (code, name, row["Gender"], positive(row["Birthyear"]))

    if not ranks:
        raise ValueError("CSV contains no published SL or GS ranks")
    return athletes.values(), ranks.values()


def save_catalogue(db, listed):
    """Remember all dated editions, including ones outside the requested seasons"""
    # ISO dates sort correctly as text
    # If FIS corrects an entry, update the saved details
    with db:
        db.executemany(
            """
            INSERT INTO catalogue (season, id, effective_date) VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                season = excluded.season,
                effective_date = excluded.effective_date
            """,
            listed,
        )


def save_edition(db, edition, athletes, ranks):
    """Save a complete list in one transaction so an error rolls back all its writes"""
    season, list_id, day = edition
    with db:
        # Reserve this list ID
        # If another importer already saved it, its ranks are complete
        inserted = db.execute(
            """
            INSERT INTO editions (id, season, effective_date, athlete_count) VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (list_id, season, day, len(ranks)),
        )
        if inserted.rowcount == 0:
            return

        # On a repeated FIS code, "excluded" refers to the profile from the incoming CSV
        # COALESCE uses its birth year if present, or the previously saved year otherwise
        db.executemany(
            """
            INSERT INTO athletes (code, name, gender, birth_year) VALUES (?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                name = excluded.name,
                gender = excluded.gender,
                birth_year = COALESCE(excluded.birth_year, athletes.birth_year)
            """,
            athletes,
        )
        db.executemany(
            "INSERT INTO ranks (code, edition, sl, gs) VALUES (?, ?, ?, ?)",
            ranks,
        )


def import_missing(db, selected):
    """Fetch each missing CSV once and report failures so the same command can resume later"""
    pending = []
    for edition in selected:
        # The list ID is the second of the three catalogue fields
        list_id = edition[1]
        saved = db.execute("SELECT id FROM editions WHERE id = ?", (list_id,)).fetchone()
        if saved is None:
            pending.append(edition)
    print(f"{len(selected)} editions listed, {len(pending)} to import", flush=True)

    failures = 0
    for edition in pending:
        season, list_id, day = edition
        # Pause between requests to the public archive
        # A 429 means FIS is rate limiting us
        sleep(5)
        url = f"{EXPORT}?export_csv=true&sectorcode=AL&seasoncode={season}&listid={list_id}"
        try:
            csv_text = download(url)
            athletes, ranks = parse_rankings(csv_text, list_id)
        except (RuntimeError, ValueError) as error:
            failures += 1
            print(f"{season} list {list_id}: {error}", flush=True)
            if isinstance(error, RuntimeError) and "429" in str(error):
                print("FIS rate limit reached. Run the same command later to resume.", flush=True)
                break
            continue
        save_edition(db, edition, athletes, ranks)
        print(f"{season} list {list_id}: {len(ranks):,} ranked athletes", flush=True)
    return failures


def main():
    """Apply the command-line filters, update the catalogue, and import the missing lists"""
    today = date.today()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=int, default=1998, help="first season-ending year")
    parser.add_argument("--last", type=int, default=today.year + 1, help="last season-ending year")
    parser.add_argument("--edition", type=int, nargs="+", help="import only these FIS list IDs")
    args = parser.parse_args()

    archive_html = download(ARCHIVE)
    listed = editions(archive_html)
    selected = []
    today_iso = today.isoformat()
    for edition in listed:
        season, list_id, day = edition
        # YYYY-MM-DD dates sort in calendar order
        if not args.first <= season <= args.last or day > today_iso:
            continue
        if args.edition is not None and list_id not in args.edition:
            continue
        selected.append(edition)
    if not selected:
        parser.error("No published editions matched the requested seasons.")

    DATABASE.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DATABASE, timeout=30)
    # Close the database even if an import fails partway through
    try:
        db.executescript(SCHEMA)
        save_catalogue(db, listed)
        failures = import_missing(db, selected)
    finally:
        db.close()

    if failures:
        return 1
    return 0


# Flask imports the database path and FIS source URL
# Only the command-line program downloads lists
if __name__ == "__main__":
    raise SystemExit(main())
