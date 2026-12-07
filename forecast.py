"""Estimate how often comparable racers reached a milestone over the next three seasons"""
# OpenAI Codex helped write the historical peer matching and milestone estimates

from datetime import date
from math import log
from statistics import median

# Constant values for the forecast algo
FIRST_COMPARISON_AGE = 17
GHOST_THRESHOLDS = (5, 15, 30, 100, 250, 500, 1000)
RANK_COLUMNS = {"SL": "sl", "GS": "gs"}

HORIZON = 3
MIN_PEERS = 20
MAX_PEERS = 50
MAX_RANK_RATIO = 2


def published_ranks(db, code, column, as_of, through_season=None):
    """Read one racer's published ranks from oldest to newest"""
    # The inner query gets this racer's rank on each list
    # The column comes from RANK_COLUMNS and the remaining values are SQL parameters
    rows = db.execute(
        f"""SELECT id, season, effective_date,
                   (SELECT {column} FROM ranks WHERE edition = editions.id AND code = :code)
            FROM editions
            WHERE effective_date <= :as_of
              AND (:through_season IS NULL OR season <= :through_season)
            ORDER BY effective_date, id""",
        {"code": code, "as_of": as_of, "through_season": through_season},
    )
    published = []
    for edition, season, day, rank in rows:
        if rank is not None:
            published.append((edition, season, day, rank))
    return published


def covered_seasons(db, as_of, through_season=None):
    """Find complete seasons and the latest season on the published list calendar"""
    # Older archives may have racer ranks without the catalogue needed to verify coverage
    catalogue = db.execute("SELECT name FROM sqlite_master WHERE name = 'catalogue'").fetchone()
    if not catalogue:
        return set(), None

    # catalogue lists what FIS published and editions lists what the importer saved
    # One missing list is enough to make a season incomplete
    lists = db.execute(
        """SELECT season, id IN (SELECT id FROM editions) AS imported
           FROM catalogue
           WHERE effective_date <= :as_of
             AND (:through_season IS NULL OR season <= :through_season)""",
        {"as_of": as_of, "through_season": through_season},
    )
    published = set()
    incomplete = set()
    for season, imported in lists:
        published.add(season)
        if not imported:
            incomplete.add(season)
    return published - incomplete, max(published, default=None)


def season_medians(db, column, gender, birth_year, season, through_day):
    """Find one median per racer of the chosen birth year and field in a season"""
    # The two inner queries pick eligible racers and eligible lists
    observations = db.execute(
        f"""SELECT code, {column}
            FROM ranks
            WHERE {column} IS NOT NULL
              AND code IN (SELECT code FROM athletes WHERE gender = ? AND birth_year = ?)
              AND edition IN (
                  SELECT id FROM editions WHERE season = ? AND effective_date <= ?
              )""",
        (gender, birth_year, season, through_day),
    )
    ranks_by_racer = {}
    for code, rank in observations:
        if code not in ranks_by_racer:
            ranks_by_racer[code] = []
        ranks_by_racer[code].append(rank)

    medians = {}
    for code, ranks in ranks_by_racer.items():
        medians[code] = median(ranks)
    return medians


def match_order(peer):
    """Sort closest first and use the FIS code to break ties"""
    return sum(peer["differences"]), peer["code"]


def find_peers(db, covered, column, gender, age, season, matching_medians, as_of, cutoff):
    """Find earlier racers who matched at every age in the selected window"""
    peers = []
    for peer_season in covered:
        first_season = peer_season - len(matching_medians) + 1
        last_season = peer_season + HORIZON

        # All matching and follow-up seasons must be covered and precede the target season
        if last_season >= season:
            continue
        missing_seasons = set(range(first_season, last_season + 1)) - covered
        if missing_seasons:
            continue

        birth_year = peer_season - age
        years_apart = season - peer_season
        candidates = {}
        for target_year, target_rank in matching_medians:
            year = target_year - years_apart
            through_day = as_of
            if cutoff and year == peer_season:
                # Compare the same part of the season, such as December 1 in both years
                through_day = f"{cutoff.year - years_apart:04d}-{cutoff:%m-%d}"

            ranks = season_medians(db, column, gender, birth_year, year, through_day)
            for code, rank in ranks.items():
                if target_rank / MAX_RANK_RATIO <= rank <= target_rank * MAX_RANK_RATIO:
                    if code not in candidates:
                        candidates[code] = {
                            "code": code, "season": peer_season, "medians": [], "differences": []
                        }
                    peer = candidates[code]
                    peer["medians"].append(rank)
                    # Log ratios treat half and twice the target rank as equally distant
                    # Add up these yearly differences when we sort the eligible racers
                    peer["differences"].append(abs(log(rank / target_rank)))

        # A racer missing even one matching season does not qualify
        for peer in candidates.values():
            if len(peer["medians"]) == len(matching_medians):
                peers.append(peer)

    peers.sort(key=match_order)
    return peers


def future_ranks(db, peers, column, as_of):
    """Read each matched racer's best rank in the next three seasons, in match order"""
    best_ranks = []
    for peer in peers:
        # The inner query selects the follow-up lists and MIN finds the best world rank
        first_year = peer["season"] + 1
        last_year = peer["season"] + HORIZON
        row = db.execute(
            f"""SELECT MIN({column}) FROM ranks
                WHERE code = ?
                  AND edition IN (
                      SELECT id FROM editions
                      WHERE season BETWEEN ? AND ? AND effective_date <= ?
                  )""",
            (peer["code"], first_year, last_year, as_of),
        ).fetchone()
        # A racer with no follow-up rank gets None and still counts in the sample size
        best_ranks.append(row[0])
    return best_ranks


def milestone_frequency(ranks, level):
    """Count how many peers reached this rank or better and convert the count to a percentage"""
    hits = 0
    for rank in ranks:
        if rank is not None and rank <= level:
            hits += 1
    percent = round(100 * hits / len(ranks), 1)
    return hits, percent


def milestone_forecast(db, racer, discipline, season=None, window=None):
    """Estimate milestones at the selected season or the latest ranked season"""
    code, name, _ = racer
    column = RANK_COLUMNS[discipline]
    result = {"name": name, "status": "insufficient", "milestones": [], "matched": 0, "eligible": 0}

    # 1) Collect ranks only through the selected season so that later results stay hidden
    as_of = date.today().isoformat()
    history = {}
    last_day = {}
    best = None
    for _, year, day, rank in published_ranks(db, code, column, as_of, season):
        if year not in history:
            history[year] = []
        history[year].append(rank)
        last_day[year] = day
        if best is None or rank < best:
            best = rank

    if season is not None and season not in history:
        result["season"] = season
        result["message"] = f"No imported rank for this racer in the season ending {season}."
        return result
    if not history:
        result["message"] = "This racer needs an imported rank in the selected discipline."
        return result

    # Use the season median for matching and the best single rank for milestones already reached
    selected_season = season
    if season is None:
        season = max(history)
    result["season"] = season
    result["current_rank"] = median(history[season])
    for level in GHOST_THRESHOLDS:
        result["milestones"].append({"level": level, "reached": best <= level})

    # 2) Verify that the racer and archive contain enough information for a forecast
    profile = db.execute("SELECT birth_year, gender FROM athletes WHERE code = ?", (code,)).fetchone()
    if not profile or profile[0] is None:
        result["message"] = "A birth year is needed to match racers by season age."
        return result
    birth_year, gender = profile
    age = season - birth_year
    result["age"] = age
    if age < FIRST_COMPARISON_AGE:
        result["message"] = "Estimates start at season age 17."
        return result
    if best <= min(GHOST_THRESHOLDS):
        result["status"] = "achieved"
        result["message"] = "This racer has reached every listed milestone."
        return result

    covered, latest_season = covered_seasons(db, as_of, selected_season)
    if season not in covered:
        result["message"] = "Verified edition coverage is needed for the selected season."
        return result

    # The automatic window uses one season at 17 and two thereafter
    if window is None:
        window = 1 if age == FIRST_COMPARISON_AGE else 2
    result["matching_seasons"] = window
    if window < 1 or window > age - FIRST_COMPARISON_AGE + 1:
        result["message"] = f"A {window}-season window is unavailable at age {age}. Matching starts at age 17."
        return result

    matching_medians = []
    for year in range(season - window + 1, season + 1):
        if year not in covered or year not in history:
            if window == 2:
                result["message"] = "Two consecutive seasons of ranks with verified coverage are needed."
            else:
                result["message"] = f"The {window}-season window needs a rank and verified coverage for season {year}."
            return result
        matching_medians.append((year, median(history[year])))
    result["matching_medians"] = matching_medians

    # A season in progress only includes lists published by the racer's latest ranked list
    cutoff = None
    result["cutoff_label"] = "full season"
    if season == latest_season:
        cutoff = date.fromisoformat(last_day[season])
        result["cutoff_label"] = f"through {cutoff:%B} {cutoff.day}"

    # 3) Keep every eligible historical racer and the closest 50 from the same group
    peers = find_peers(db, covered, column, gender, age, season, matching_medians, as_of, cutoff)
    closest = peers[:MAX_PEERS]
    result["matched"] = len(closest)
    result["eligible"] = len(peers)
    if len(peers) < MIN_PEERS:
        result["message"] = f"Found {len(peers)} comparable racers. At least {MIN_PEERS} are needed."
        return result

    # The guide shows the last racer's medians to illustrate how close the matches were
    furthest_medians = closest[-1]["medians"]
    result["furthest_current"] = furthest_medians[-1]
    result["furthest_previous"] = furthest_medians[-2] if window > 1 else None

    # 4) Look up follow-up ranks once and count milestones for both groups
    all_ranks = future_ranks(db, peers, column, as_of)
    closest_ranks = all_ranks[:len(closest)]
    for milestone in result["milestones"]:
        level = milestone["level"]
        milestone["hits"], milestone["percent"] = milestone_frequency(closest_ranks, level)
        milestone["all_hits"], milestone["all_percent"] = milestone_frequency(all_ranks, level)
    result["through_season"] = season + HORIZON
    result["status"] = "ready"
    return result
