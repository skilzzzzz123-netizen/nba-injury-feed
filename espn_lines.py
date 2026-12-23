"""Snapshot the NBA game lines on ESPN's scoreboard (DraftKings) before the games tip. Grading data only.

Added Dec 23 2026 by the user's decision, for the NBA Edge price measures: since Dec 15 2026 Sportsbook Review's page
(sbr_snap.py) lists a game only after it has tipped, so lines before tip have to come from somewhere else. Nothing
here is ever a model input. sbr_snap.py keeps running beside this: its page still shows the opener and the final line
once a game has started.

Run by .github/workflows/fetch.yml and window.yml on every pass; it does nothing if the last snapshot is under
MIN_GAP old. By hand:  python3 espn_lines.py [--force]

Each snapshot makes one request per date, for today and tomorrow (America/New_York dates):
    https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD&limit=50
and, only for a game that has not tipped and shows no line there, one more to
    https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/<id>/competitions/<id>/odds
It keeps:
    lines/snapshots.csv   one row per game per snapshot (COLS below)
    lines/checks.csv      one row per date per snapshot: fetched_utc, fetched_et, date, status, games, pre, with_line,
                          failed. status = "ok", "no games", or "failed ..." when the scoreboard could not be read.
    lines/last_snap.txt   UTC time of the last snapshot that read at least one date
    lines/raw/            an answer that could not be read, for a fixed reader (at most RAW_KEEP files)

The column `result` keeps three things apart that a blank line cannot:
    line          a home spread was read, and home and away agree
    no line       ESPN answered and has no spread for the game yet
    failed        a request failed or could not be read, so nothing is known about the line at this time
    inconsistent  home and away spreads are not opposite numbers: values left blank, answer kept in lines/raw/
Rows for a game that has started carry state "in" or "post". A reader that wants prices before tip keeps state "pre"
rows fetched before tip_utc. A finished game is written once. Spreads are the home team's (-4.5 = home favoured).
Team names are ESPN's abbreviations, as everywhere in the model. Only the standard library is used.
"""
import csv, json, os, re, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "lines")
BOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d}&limit=50"
ODDS = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{g}/competitions/{g}/odds"
ET = ZoneInfo("America/New_York")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
MIN_GAP = timedelta(minutes=20)
TIMEOUT, PAUSE, RAW_KEEP = 30, 0.35, 20
VALUES = ["home_spread_open", "home_spread_cur", "home_spread_odds_open", "home_spread_odds_cur", "away_spread_odds_open",
          "away_spread_odds_cur", "total_open", "total_cur", "over_odds_cur", "under_odds_cur", "home_ml_open", "home_ml_cur",
          "away_ml_open", "away_ml_cur"]
COLS = ["fetched_utc", "fetched_et", "date", "game_id", "game", "tip_utc", "state", "result", "book", "via"] + VALUES
CHECK_COLS = ["fetched_utc", "fetched_et", "date", "status", "games", "pre", "with_line", "failed"]


def get(url):
    """(JSON, None) or (None, why it failed)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read()), None
    except urllib.error.HTTPError as e:
        return None, f"http {e.code}"
    except Exception as e:                                     # network error, timeout, not JSON
        return None, type(e).__name__


def num(x):
    """A line or price as a number; None when there is none. 'o218.5' -> 218.5, 'PK' / 'EVEN' as a line -> 0."""
    if isinstance(x, dict):
        x = x.get("american", x.get("alternateDisplayValue"))
    if x is None or isinstance(x, bool):
        return None
    s = re.sub(r"^[ouOU](?=\d)", "", str(x).strip().replace("\u2212", "-").replace("\u2013", "-"))
    if s.upper() in ("PK", "PICK", "PICKEM", "PICK'EM", "EVEN", "EV"):
        return 0.0
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v else None


def price(x):
    v = num(x)
    return 100.0 if v == 0 else v                              # EVEN as a price is +100


def dig(o, *path):
    for k in path:
        o = o.get(k) if isinstance(o, dict) else None
    return o


def _pick(items):
    """DraftKings' entry, else the first book that is not an in-game ("live") one."""
    ok = [o for o in items or [] if isinstance(o, dict) and "live" not in str(dig(o, "provider", "name")).lower()]
    dk = [o for o in ok if str(dig(o, "provider", "name")).lower().replace(" ", "") == "draftkings"]
    return (dk or ok or [None])[0]


def _first(*xs):
    return next((x for x in xs if x is not None), None)


def _finish(home, away, v, book):
    """Home and away spreads must be opposite numbers, now and at the open. -> (result, values, book)"""
    bad = any(h is not None and a is not None and abs(h + a) > 0.01 for h, a in zip(home, away))
    if bad:                                                    # values stay blank
        return "inconsistent", {}, book
    v["home_spread_open"], v["home_spread_cur"] = (h if h is not None else (None if a is None else 0.0 - a)
                                                   for h, a in zip(home, away))
    return ("line" if v["home_spread_cur"] is not None else "no line"), v, book


def from_board(comp):
    """The scoreboard's odds entry of one competition. Its "close" values are the current ones until the tip."""
    o = _pick(comp.get("odds"))
    if o is None:
        return "no line", {}, ""
    p, t, m = o.get("pointSpread"), o.get("total"), o.get("moneyline")
    L = lambda b, side, when, k: dig(b, side, when, k)
    v = dict(home_spread_odds_open=price(L(p, "home", "open", "odds")), home_spread_odds_cur=price(L(p, "home", "close", "odds")),
             away_spread_odds_open=price(L(p, "away", "open", "odds")), away_spread_odds_cur=price(L(p, "away", "close", "odds")),
             total_open=_first(num(L(t, "over", "open", "line")), num(L(t, "under", "open", "line"))),
             total_cur=_first(num(L(t, "over", "close", "line")), num(L(t, "under", "close", "line")), num(o.get("overUnder"))),
             over_odds_cur=price(L(t, "over", "close", "odds")), under_odds_cur=price(L(t, "under", "close", "odds")),
             home_ml_open=price(L(m, "home", "open", "odds")), home_ml_cur=price(L(m, "home", "close", "odds")),
             away_ml_open=price(L(m, "away", "open", "odds")), away_ml_cur=price(L(m, "away", "close", "odds")))
    home = [num(L(p, "home", w, "line")) for w in ("open", "close")]
    away = [num(L(p, "away", w, "line")) for w in ("open", "close")]
    if home[1] is None and away[1] is None:
        home[1] = num(o.get("spread"))                         # the entry's own home spread
    return _finish(home, away, v, str(dig(o, "provider", "name") or ""))


def from_core(j):
    """The odds page of one game (the same book, another address)."""
    o = _pick((j or {}).get("items"))
    if o is None:
        return "no line", {}, ""
    h, a = o.get("homeTeamOdds"), o.get("awayTeamOdds")
    v = dict(home_spread_odds_open=price(dig(h, "open", "spread")), home_spread_odds_cur=price(dig(h, "current", "spread")),
             away_spread_odds_open=price(dig(a, "open", "spread")), away_spread_odds_cur=price(dig(a, "current", "spread")),
             total_open=num(dig(o, "open", "total")), total_cur=_first(num(dig(o, "current", "total")), num(o.get("overUnder"))),
             over_odds_cur=price(dig(o, "current", "over")), under_odds_cur=price(dig(o, "current", "under")),
             home_ml_open=price(dig(h, "open", "moneyLine")), home_ml_cur=price(dig(h, "current", "moneyLine")),
             away_ml_open=price(dig(a, "open", "moneyLine")), away_ml_cur=price(dig(a, "current", "moneyLine")))
    home = [num(dig(h, w, "pointSpread")) for w in ("open", "current")]
    away = [num(dig(a, w, "pointSpread")) for w in ("open", "current")]
    if home[1] is None and away[1] is None:
        home[1] = num(o.get("spread"))
    return _finish(home, away, v, str(dig(o, "provider", "name") or ""))


def keep_raw(name, obj):
    d = os.path.join(OUT, "raw")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        json.dump(obj, f)
    for old in sorted(os.listdir(d))[:-RAW_KEEP]:
        os.remove(os.path.join(d, old))


def append(path, header, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerows(rows)


def finished():
    """Games already written with state "post" and a line: not written again."""
    p = os.path.join(OUT, "snapshots.csv")
    if not os.path.exists(p):
        return set()
    with open(p, newline="", encoding="utf-8") as f:
        return {r["game_id"] for r in csv.DictReader(f) if r["state"] == "post" and r["result"] == "line"}


def one_game(comp, gid, state, fetch=get):
    """(result, values, book, via) of one game: the scoreboard first, then the game's own page if it has not tipped."""
    result, v, book = from_board(comp)
    if result != "no line" or state != "pre":
        return result, v, book, "scoreboard"
    time.sleep(PAUSE)
    j, err = fetch(ODDS.format(g=gid))
    if err:
        return "failed", {}, "", err
    return (*from_core(j), "game page")


def one_date(day, stamp, now, done, fetch=get):
    """(game rows, check row) of one date."""
    ds = day.isoformat()
    j, err = fetch(BOARD.format(d=day.strftime("%Y%m%d")))
    if err is None and not (isinstance(j, dict) and isinstance(j.get("events"), list)):
        err = "no event list"
        keep_raw(f"{now:%Y%m%dT%H%M}_board_{ds}.json", j)
    if err:
        return [], stamp + [ds, "failed " + err, "", "", "", ""]
    rows, n = [], dict(games=0, pre=0, line=0, failed=0)
    for e in j["events"]:
        comp = (e.get("competitions") or [{}])[0]
        gid = str(e.get("id", ""))
        side = {c.get("homeAway"): dig(c, "team", "abbreviation") for c in comp.get("competitors") or []}
        state = dig(e, "status", "type", "state") or dig(comp, "status", "type", "state") or ""
        n["games"] += 1; n["pre"] += state == "pre"
        if gid in done:
            continue
        try:
            result, v, book, via = one_game(comp, gid, state, fetch)
        except Exception as x:                                 # one odd entry must not lose the other games
            result, v, book, via = "failed", {}, "", type(x).__name__
            keep_raw(f"{now:%Y%m%dT%H%M}_{gid}.json", comp)
        if result == "inconsistent":
            keep_raw(f"{now:%Y%m%dT%H%M}_{gid}.json", comp.get("odds"))
        n["line"] += state == "pre" and result == "line"; n["failed"] += result in ("failed", "inconsistent")
        rows.append(stamp + [ds, gid, f"{side.get('away')}@{side.get('home')}", e.get("date", ""), state, result, book, via]
                    + [("" if v.get(c) is None else f"{v[c]:g}") for c in VALUES])
    status = "ok" if n["games"] else "no games"
    return rows, stamp + [ds, status, n["games"], n["pre"], n["line"], n["failed"]]


def main():
    os.makedirs(OUT, exist_ok=True)
    now = datetime.now(timezone.utc)
    last = os.path.join(OUT, "last_snap.txt")
    if "--force" not in sys.argv and os.path.exists(last):
        try:
            prev = datetime.fromisoformat(open(last).read().strip())
            if now - prev < MIN_GAP:
                print("last line snapshot", prev.isoformat(), "is under", MIN_GAP, "old: nothing to do")
                return 0
        except ValueError:
            pass
    et = now.astimezone(ET)
    stamp = [now.strftime("%Y-%m-%dT%H:%M:%SZ"), et.strftime("%Y-%m-%d %H:%M")]
    done, read = finished(), False
    for day in (et.date(), et.date() + timedelta(days=1)):
        rows, check = one_date(day, stamp, now, done)
        if rows:
            append(os.path.join(OUT, "snapshots.csv"), COLS, rows)
        append(os.path.join(OUT, "checks.csv"), CHECK_COLS, [check])
        read = read or not check[3].startswith("failed")
        print("lines", *check[2:])
        time.sleep(PAUSE)
    if read:                                                   # a failed read is tried again on the next pass
        with open(last, "w") as f:
            f.write(now.isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
