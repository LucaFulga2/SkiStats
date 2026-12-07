# SkiStats

**Author** Luca Fulga  
**Demo video** [Watch the SkiStats walkthrough on YouTube](https://youtu.be/7f3x-P1hHqo)

SkiStats helps alpine racers compare their slalom and giant slalom world rankings by age. A *ghost* shows the typical path of racers who reached a chosen rank. The forecast shows how often similar racers reached each milestone in the next three seasons.

## What is ski racing and why does this website matter?

In alpine ski racing, skiers race downhill against the clock. The International Ski and Snowboard Federation (FIS) uses race results to rank men and women separately in each event. Moving from 200th to 100th means a skier has climbed 100 places in the world rankings. [Team Canada’s guide to alpine skiing](https://olympic.ca/2025/12/31/alpine-skiing-101-downhill-to-slalom-and-everything-in-between/)

Imagine being 18 and ranked 200th in women’s giant slalom. How does that compare with skiers who reached the world’s Top 30? In SkiStats’ December 2026 archive, 125 women reached that milestone and had rankings recorded at age 18. Their typical rank at 18 was about 204th. That gives a young racer and their coach a reference point for setting goals. The forecast then shows how often racers with a similar history went on to reach those goals.

## Setup

Open a terminal in the folder containing `app.py`. Use Python 3.9 or newer. These commands install Flask in a virtual environment on macOS, Linux, or cs50.dev. The app uses its default settings and needs no API keys.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The project ZIP includes `instance/rankings.db` with the rankings used for comparisons, ghosts, and forecasts. Go straight to **Run** if you have it. If the database is missing, download the FIS rankings once with `curl` installed and an internet connection.

```sh
python import_rankings.py
```

## Run

```sh
python -m flask --app app run --port 5002
```

Open [SkiStats locally](http://127.0.0.1:5002) or open port **5002** in the **Ports** tab on cs50.dev. You should see **Compare racers**.

## Try a comparison

1. Enter 'Luca Fulga'
2. Choose **Giant slalom**, **Top 30**, and **Men**. Check **Show a three-season forecast** and select **Compare**.
3. Read Luca's rank and the ghost median side by side at each age. The forecast percentages appear below the table.

You can add up to two more racers or open **Advanced settings** to compare through an earlier season. The **Guide** explains the results. By going to <https://www.fis-ski.com/DB/general/biographies.html> you can find a variety of athletes to choose from and test further. [Design decisions and AI use](DESIGN.md)
