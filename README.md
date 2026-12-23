# nba-injury-feed

Copies of the NBA's public official injury reports (the 15-minute PDFs and a text version of each), fetched on a schedule for a private stats-only model.
Nothing else is stored here.

## Layout

- `.github/workflows/fetch.yml`: runs `fetch.py` every 15 minutes from about 11 AM to 1 AM ET (and by hand from the Actions tab), then commits only if something changed.
- `.github/workflows/window.yml` (Dec 2026): GitHub starts the schedule late and unevenly, so before the two pricing runs one run stays alive and fetches every 3 minutes: a start between 4:00 and 7:00 PM ET loops until 7:00 PM, a start between 8:15 and 10:50 PM ET until 10:50 PM. It shares `fetch.yml`'s concurrency group, so the ordinary runs wait meanwhile. "Run workflow" in the Actions tab is a test run of a few minutes.
- `fetch.py`: tries the latest quarter-hour report links, 3 hours back (each at least 10 minutes old, US Eastern clock; 3 minutes in `window.yml`), and any link in `backfill.txt` not yet saved. Links already saved are skipped. A report is kept only when the NBA's server answers 200 with a PDF.
- `reports/YYYY-MM-DD/Injury-Report_….pdf`: the PDFs, deleted after 3 days.
- `text/YYYY-MM-DD/Injury-Report_….txt`: the text of each report, kept. CSV columns `report_date, report_hour_et, url, page, line_no, text`, one row per line of each page (pypdf), the same layout the model's own report-history file uses.
- `attempts.csv`: every request (utc, url, status, bytes, saved).

## Sportsbook Review snapshots (added Nov 24 2026)
`sbr_snap.py` saves the NBA spreads page for today and tomorrow about once an hour (`sbr/`), so each game's opening
line gets a first-seen time. Grading data only: it tells whether the opener came out before or after the model's
night price. It is never a model input. Raw pages are kept for 2 days; `sbr/snapshots.csv` keeps one row per game
per snapshot.

## Game lines before tip (added Dec 23 2026)
`espn_lines.py` saves the spread, total and moneyline of every game today and tomorrow from ESPN's scoreboard (the
DraftKings line), at most every 20 minutes. It was added because Sportsbook Review's page has listed a game only after
its tip since Dec 15 2026. `lines/snapshots.csv` keeps one row per game per snapshot; its `result` column says whether
there was a line, no line yet, or a failed read, so a failed read is never taken for "not posted". `lines/checks.csv`
keeps one row per date per snapshot. Grading data only; never a model input.

## Player-prop snapshots (added Nov 24 2026)
`props_snap.py` saves scoresandodds.com's prop pages (points, rebounds, assists, threes and the four combos) five
times a day: morning (11 AM-2 PM ET), afternoon (4-6 PM), evening (6:40-8 PM) and, since Dec 8 2026, two late ones
(8:15-9:15 PM and 9:15-10:15 PM) so that the late games have a price shortly before tip. Each row in `props/snapshots.csv`
has the best over and best under across books with prices. Grading data only, for the NBA Edge props test; never a
model input. Raw pages are kept for 2 days.
