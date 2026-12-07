# OpenAI Codex helped write the Flask routes, racer lookups, and ghost calculation
import sqlite3
import unicodedata
from contextlib import closing
from datetime import date
from statistics import median, quantiles

from flask import Flask, abort, render_template, request, url_for


from forecast import (
    FIRST_COMPARISON_AGE,
    GHOST_THRESHOLDS,
    RANK_COLUMNS,
    milestone_forecast,
    published_ranks,
)
from import_rankings import DATABASE, DETAIL

app = Flask(__name__)
DISCIPLINES = {"SL": "Slalom", "GS": "Giant slalom"}
GHOST_FIELDS = {"M": "Men", "W": "Women"}

# The keys appear in the URL and the labels appear on the search form
RACER_FIELDS = {
    "athlete": "First racer",
    "peer": "Second racer",
    "third": "Third racer",
}


@app.route("/")
@app.route("/rankings")
def compare():
    """This reads the form, calculates the requested results, and renders the comparison template"""
    queries = racer_queries()
    discipline = request.args.get("discipline", "GS")
    ghost_field = request.args.get("ghost_field", "M") # default to men if left empty
    forecast_enabled = request.args.get("forecast") == "1"
    selected_season = optional_number("season")
    window = optional_number("window")

    # Checks
    if discipline not in DISCIPLINES:
        abort(400, "Choose a valid discipline.")
    if ghost_field not in GHOST_FIELDS:
        abort(400, "Choose a valid ghost ranking field.")

    ghost_threshold = read_ghost_threshold()

    # Save the choices so a link to a racer or the guide can reopen the same comparison
    choices = {
        "discipline": discipline,
        "ghost_field": ghost_field,
        "ghost": ghost_threshold,
        "forecast": "1" if forecast_enabled else None,
        "season": selected_season,
        "window": window,
    }
    choices.update(queries)

    # Look up the racers and collect each racer's ranks by age
    # The with block closes the database when the lookups finish
    with closing(open_archive()) as db:
        fields = search_fields(db, queries, choices)
        racers = []
        histories = []
        for field in fields:
            racer = field["racer"]
            if racer:
                racers.append(racer)
                code = racer[0] # FIS code
                histories.append(rank_history(db, code, discipline)) # rank_history returns a dict of ranks by age

        # The first racer's ranked seasons are the points the user can revisit
        first_racer = fields[0]["racer"] # assigns first racer's info
        season_ages = {}

        if first_racer:
            for age, record in histories[0].items(): # iterates through the first racer's history
                season_ages[int(record["season_end"])] = age

        max_age = season_ages.get(selected_season)
        season_notice = None
        if selected_season is not None and max_age is None:
            if first_racer:
                season_notice = (
                    f"Error: No rank for {first_racer[1]} in this discipline for the season ending "
                    f"{selected_season}. Choose another season."
                )
            else:
                season_notice = f"Error: Choose the first racer to compare through the season ending {selected_season}."

        # A ghost describes a whole group and a forecast belongs to the first racer
        ghost = {}
        ghost_total = 0
        if ghost_threshold and not season_notice: # only calculate ghost if a threshold is selected and there is no season notice
            ghost, ghost_total = ghost_history(db, discipline, ghost_field, ghost_threshold)

        prediction = None
        if forecast_enabled and first_racer and not season_notice:
            prediction = milestone_forecast(db, first_racer, discipline, season=selected_season, window=window)

    # Prepare the rows for the two tables
    rows = []
    if not season_notice:
        rows = comparison_rows(histories, ghost, selected_season, max_age)

    milestone_rows = []
    if prediction:
        for milestone in prediction["milestones"]:
            if prediction["status"] == "ready" or milestone["reached"]:
                milestone_rows.append(milestone)

    # Flask adds each entry in **choices to the URL as a named form value
    return render_template(
        "rankings.html",
        fields=fields,
        season_options=sorted(season_ages.items(), reverse=True),
        selected_season=selected_season,
        selected_window=window,
        season_notice=season_notice,
        racers=racers,
        rows=rows,
        disciplines=DISCIPLINES,
        discipline=discipline,
        ghost=ghost,
        ghost_total=ghost_total,
        ghost_field=ghost_field,
        ghost_fields=GHOST_FIELDS,
        ghost_threshold=ghost_threshold,
        ghost_thresholds=GHOST_THRESHOLDS,
        prediction=prediction,
        milestone_rows=milestone_rows,
        forecast_enabled=forecast_enabled,
        compare_url=url_for("compare", **choices),
        guide_url=url_for("guide", **choices),
    )


@app.route("/guide")
def guide():
    """Explain the results and link back to the same comparison"""
    selected_season = optional_number("season")
    window = optional_number("window")
    choices = {}
    for key in ("athlete", "peer", "third", "discipline", "ghost_field", "ghost", "forecast", "season", "window"):
        if key in request.args:
            choices[key] = request.args[key]

    discipline = choices.get("discipline", "GS")
    prediction = None
    with closing(open_archive()) as db:
        edition_count, first_season, last_season = db.execute(
            "SELECT COUNT(*), MIN(season), MAX(season) FROM editions"
        ).fetchone()

        # A guide opened from a forecast includes a worked example for that racer
        if choices.get("forecast") == "1" and discipline in DISCIPLINES:
            query = choices.get("athlete", "").strip()
            matches = find_racers(db, query)
            racer = select_racer(matches, query)
            if racer:
                prediction = milestone_forecast(db, racer, discipline, season=selected_season, window=window)

    return render_template(
        "guide.html",
        compare_url=url_for("compare", **choices),
        guide_url=url_for("guide", **choices),
        discipline=discipline,
        disciplines=DISCIPLINES,
        prediction=prediction,
        edition_count=edition_count,
        first_season=first_season,
        last_season=last_season,
    )


def racer_queries():
    """Read up to three racer inputs and apply the Add or Remove button, if pressed"""

    # Reads the athletes from the form into a dict, stripping whitespace
    values = [request.args.get("athlete", "").strip()]
    for key in ("peer", "third"):
        if key in request.args:
            values.append(request.args[key].strip())

    # The Add and Remove buttons change the number of racers in the form, but do not change the text already entered
    action = request.args.get("action")
    if action == "add" and len(values) < 3:
        values.append("")
    elif action == "remove_1" and len(values) >= 2:
        values.pop(1)
    elif action == "remove_2" and len(values) == 3:
        values.pop(2)

    # Put the remaining athletes into a dict so the third moves up if the second was removed
    queries = {"athlete": values[0]}
    if len(values) >= 2:
        queries["peer"] = values[1]
    if len(values) == 3:
        queries["third"] = values[2]
    return queries


def optional_number(key):
    """Read a positive form number or use the usual forecast settings for a blank choice"""
    text = request.args.get(key, "").strip()
    if not text:
        return None
    if not text.isascii() or not text.isdecimal() or len(text) > 4 or int(text) < 1:
        abort(400, f"Choose a positive whole number for {key}.")
    return int(text)


def read_ghost_threshold():
    """Return the selected milestone as a number, or None when no ghost was selected"""
    choice = request.args.get("ghost", "")
    if not choice:
        return None

    # Old comparison links should open the replacement ghost
    for level in GHOST_THRESHOLDS:
        if choice == str(level):
            return level

        
    abort(400, "Choose a valid ghost milestone.")


def open_archive():
    """Open the saved rankings database for reading"""
    if not DATABASE.is_file():
        abort(503, "Rankings database missing. Run python import_rankings.py to build it.")
    return sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True)


def search_fields(db, queries, choices):
    """Give each form slot its search text, selected racer, and any choices to display"""
    fields = []
    for key, query in queries.items():
        matches = find_racers(db, query)
        racer = select_racer(matches, query)
        options = []
        if racer is None:
            # Each suggestion changes just this input and keeps the user's other choices
            for code, name, gender in matches:
                picked = choices.copy()
                picked[key] = code
                link = url_for("compare", **picked)
                options.append((code, name, gender, link))
        fields.append({
            "key": key,
            "label": RACER_FIELDS[key],
            "query": query,
            "racer": racer,
            "options": options,
        })
    return fields


def find_racers(db, query):
    """Return (FIS code, name, ranking field) for each matching racer"""
    query = query.strip()
    if not query:
        return []

    # A FIS code identifies one person and this length limit keeps it in SQLite's integer range
    if query.isascii() and query.isdecimal() and len(query) <= 10:
        code = int(query)
        return db.execute(
            "SELECT code, name, gender FROM athletes WHERE code = ?", (code,)
        ).fetchall()

    # Put exact names first so they cannot get pushed out of the first 15 archive results
    search = " ".join(search_words(query))
    if not search:
        return []
    exact = []
    partial = []
    for racer in db.execute("SELECT code, name, gender FROM athletes ORDER BY name, code"):
        score = name_match(racer[1], search)
        if score == 2:
            exact.append(racer)
        elif score == 1:
            partial.append(racer)

    return (exact + partial)[:15]


def search_words(text):
    """Ignore accents, capitalization and extra spaces when comparing names"""
    # FIS spells Ljutić as LJUTIC so ignore accents and caps
    if not text.isascii():
        letters = []
        for letter in unicodedata.normalize("NFD", text): # decomposes accented letters into base letter + accent
            if not unicodedata.combining(letter): # ignore the accent marks
                letters.append(letter)
        text = "".join(letters)
    return text.casefold().split()


def name_match(name, search):
    """Score a name: 2 for exact, 1 for partial, and 0 for no match"""
    words = search_words(name)

    # Try each place the surname could start so Ivan Del Moral also matches Del Moral Ivan
    score = 0
    for boundary in range(len(words)):
        surname = words[boundary:]
        given_names = words[:boundary]
        reordered = " ".join(surname + given_names)
        if reordered == search:
            return 2
        if search in reordered:
            score = 1
    return score


def select_racer(matches, query):
    """Select a unique match or exact name and let the user resolve a tie"""
    if len(matches) == 1:
        return matches[0]
    search = " ".join(search_words(query))
    exact = []
    for racer in matches:
        if name_match(racer[1], search) == 2:
            exact.append(racer)
    if len(exact) == 1:
        return exact[0]
    return None


def rank_history(db, code, discipline):
    """Return the latest available rank for each season age, starting at 17"""
    history = {}
    today = date.today().isoformat()
    profile = db.execute("SELECT birth_year FROM athletes WHERE code = ?", (code,)).fetchone()

    if not profile or profile[0] is None:
        return history
    birth_year = profile[0]

    # Lists come oldest first, so each new rank replaces the earlier rank at that age
    column = RANK_COLUMNS[discipline]

    for edition, season, day, rank in published_ranks(db, code, column, today):
        age = season - birth_year
        if age < FIRST_COMPARISON_AGE:
            continue
        history[age] = {
            "world_rank": rank,
            "list_date": day,
            "season_end": season,
            "source_url": f"{DETAIL}?sectorcode=AL&seasoncode={season}&listid={edition}",
        }
    return history


def ghost_history(db, discipline, gender, threshold):
    """Use the full published archive to count qualifiers and find their median path by age"""
    column = RANK_COLUMNS[discipline]
    today = date.today().isoformat()

    # 1) Read the query from the inside out: published lists, qualifying codes, then athletes
    qualifiers = db.execute( # returns a dict of (code, birth_year) for each racer who has a rank at or above the threshold in the selected discipline and gender
        f"""SELECT code, birth_year
            FROM athletes
            WHERE gender = ?
              AND code IN (
                  SELECT code FROM ranks
                  WHERE {column} <= ?
                    AND edition IN (SELECT id FROM editions WHERE effective_date <= ?)
              )""",
        (gender, threshold, today),
    ).fetchall()

    # 2) Look up each list's season so we can calculate a racer's age on that list
    season_by_edition = {}
    for edition, season in db.execute("SELECT id, season FROM editions WHERE effective_date <= ?", (today,)):
        season_by_edition[edition] = season

    medians_by_age = {}
    for code, birth_year in qualifiers:
        if birth_year is None:
            continue  # This racer qualifies but cannot contribute to an age row

        ranks_by_age = {}
        ranks = db.execute(
            f"SELECT edition, {column} FROM ranks WHERE code = ? AND {column} IS NOT NULL",
            (code,),
        )

        for edition, rank in ranks:
            # iterates through each racer's ranks and calculates their age at the time of that rank
            # Only include ranks from editions that have a season in the database
            if edition not in season_by_edition:
                continue
            age = season_by_edition[edition] - birth_year
            if age < FIRST_COMPARISON_AGE:
                continue
            if age not in ranks_by_age:
                ranks_by_age[age] = []
            ranks_by_age[age].append(rank)

        # This racer contributes just one median per age, even if they raced on many lists
        for age, ranks_at_age in ranks_by_age.items():
            if age not in medians_by_age:
                medians_by_age[age] = []
            medians_by_age[age].append(median(ranks_at_age))

    # 3) Combine all the racers' medians at each age
    # The first and third quartiles give the range for the middle half of the racers
    ghost = {}
    for age, medians in medians_by_age.items():
        middle_half = None
        if len(medians) >= 2:
            lower, _, upper = quantiles(medians, n=4, method="inclusive")
            middle_half = (lower, upper)
        ghost[age] = {"median": median(medians), "count": len(medians), "middle_half": middle_half}
    return ghost, len(qualifiers)


def comparison_rows(histories, ghost, season, max_age):
    """Line up the visible ranks by age, leaving empty cells for other racers"""
    rows = []
    if not histories:
        for age in sorted(ghost):
            rows.append((age, [], ghost[age]))
        return rows

    ages = set()
    for history in histories:
        ages.update(history.keys())

    for age in sorted(ages):
        if season is not None and age > max_age:
            continue
        records = []
        for history in histories:
            record = history.get(age)
            # A younger racer's rank at this age may come after the season we are viewing
            if record and season is not None and int(record["season_end"]) > season:
                record = None
            records.append(record)
        if any(records):
            rows.append((age, records, ghost.get(age)))
    return rows
