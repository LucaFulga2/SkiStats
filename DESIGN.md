# SkiStats design

## Overview

I wanted to know how future Top 30 skiers in the world ranked at my age. I spent well over eight hours brainstorming, prompting, debugging, and editing code.

`import_rankings.py` stores FIS lists in SQLite, one `ranks` row per racer per list. The comparison page pairs an age-by-age benchmark from `ghost_history()` in `app.py` with a three-season forecast from `forecast.py`. The `/rankings` route sends both to `templates/rankings.html`.

## Key design decisions

- I chose world ranks over FIS points because FIS point systems change over time. For example, in 2026/27 the penalty system changed, and FIS added eight points to the penalty calculation. Changes like that make points unreliable for comparing trajectories across seasons. [FIS penalty table](https://www.fis-ski.com/DB/alpine-skiing/fis-points-lists.html?firstpage=true&listid=472&seasoncode=2027&sectorcode=AL)
- I abandoned NCAA and World Cup comparison goals for world ranking comparisons. Even using AI, it’s challenging to find reliable data that records whether an athlete made it to an NCAA college team or the World Cup (the highest level of ski racing). I can verify ranking milestones from the FIS lists alone, though they don’t tell me which team or circuit a skier joined.
- I wanted one fixed ghost per discipline, ranking field, and milestone, starting at season age 17. In alpine skiing, you generally end your first full FIS season at age 17. Each racer contributes one median per age. Using the full archive means everyone sees the same benchmark when they rewind a career, even if some racers reached the milestone later.

## Challenges faced

I noticed Marco Odermatt’s GS rankings stopped in 2019 and flagged the missing 2020–2026 seasons. I asked Codex to compare the imported editions with the FIS catalogue. Once we found the missing lists, I made sure we imported the full FIS points lists to account for the missing data, broadening the scope of analysis for all athletes. We verified that Odermatt had GS rankings for each of those seasons.

## Looking back

I’d check archive coverage first. With more time, I’d allow for sorting by country to see where the breakpoints are in athletes’ development in different countries.

For example, a Canadian's path to a top 100 world ranking might look vastly different then a Norwegian's as Canadians often have less opportunities to improve their ranking a season.

## AI disclosure

I asked OpenAI Codex how to build on my `MIN(gs)` query grouped by FIS code. It showed me how to use the qualifying codes in an outer query. I opted for a nested query approach as I find it far more intuitive to understand. For the forecast, I  decided to show both the 50 closest matches (to the athlete's trajectory) and all eligible ones, providing two different potential forecasts for each level of goal (5, 15, 30, 100, 250, 500, 100).

Codex wrote substantial portions of the importer, Flask interface, ghost and forecast calculations, and tests. It also entirely wrote the text in the guide. It helped load the data into the db.

I frequently had to reread the code to understand it and often correct it. There isn’t much data available online about FIS alpine skiing, and Codex had trouble targeting the right points of analysis and methods of comparison. Sometimes it returned hallucinated data or incomplete datasets.