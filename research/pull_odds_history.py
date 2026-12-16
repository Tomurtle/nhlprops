#!/usr/bin/env python3
"""Pull historical NHL player-prop prices from The Odds API, one snapshot per game, and save
them into research/odds/ (one file per game day). Run by the "Research: pull odds history" workflow.

It reads its instructions from research/odds_job.json and stops as soon as the credit budget in
that file is spent, so it can never use more than you approved. Days already saved are skipped,
so a stopped job picks up where it left off. The key comes from the ODDS_API_KEY repository
secret and is never printed."""
import csv
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "odds")
BASE = "https://api.the-odds-api.com/v4/historical/sports/icehockey_nhl"
JOB = json.load(open(os.path.join(HERE, "odds_job.json")))
KEY = (os.getenv("ODDS_API_KEY") or "").strip()
COLS = ["game_day", "commence", "home", "away", "snapshot", "book", "market", "player", "side", "line", "price"]
spent = 0
left = None


def call(path, params):
    """One request. Returns (data or None, credits this call cost)."""
    global left
    url = f"{BASE}{path}?" + urllib.parse.urlencode({**params, "apiKey": KEY})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "nhl-props-research"}), timeout=30) as r:
                left = r.headers.get("x-requests-remaining", left)
                return json.loads(r.read()), int(float(r.headers.get("x-requests-last") or 0))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                print(f"The Odds API refused the key or the plan (status {e.code}). Nothing more was pulled.")
                sys.exit(1)
            if e.code == 422:
                return None, 0          # no snapshot for that moment
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None, 0


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    global spent
    if not KEY:
        print("Not set up yet: add the ODDS_API_KEY repository secret. Nothing was pulled.")
        return 0
    os.makedirs(OUT, exist_ok=True)
    budget, max_games = int(JOB["credit_budget"]), int(JOB.get("max_games") or 10 ** 9)
    markets, regions = ",".join(JOB["markets"]), ",".join(JOB["regions"])
    per_game = 10 * len(JOB["markets"]) * len(JOB["regions"])
    lead = timedelta(minutes=int(JOB.get("minutes_before_start", 60)))
    day, end = date.fromisoformat(JOB["first_day"]), date.fromisoformat(JOB["last_day"])
    games_done = 0
    while day <= end and games_done < max_games:
        path = os.path.join(OUT, f"odds_{day.isoformat()}.csv.gz")
        if os.path.exists(path):
            day += timedelta(days=1)
            continue
        if spent + 1 + per_game > budget:
            break
        # Games are listed as of 4 PM UTC (late morning in North America) on the day.
        listing, cost = call("/events", {"date": f"{day.isoformat()}T16:00:00Z", "dateFormat": "iso"})
        spent += cost
        events = []
        for e in (listing or {}).get("data") or []:
            try:
                start = datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00"))
            except Exception:
                continue
            if (start - timedelta(hours=5)).date() == day:       # the game's date in Eastern time
                events.append((start, e))
        rows, complete = [], True
        for start, e in sorted(events, key=lambda x: x[0]):
            if games_done >= max_games or spent + per_game > budget:
                complete = False
                break
            snap, cost = call(f"/events/{e['id']}/odds", {"date": iso(start - lead), "regions": regions, "markets": markets, "oddsFormat": "american", "dateFormat": "iso"})
            spent += cost
            games_done += 1
            data = (snap or {}).get("data") or {}
            for bm in data.get("bookmakers") or []:
                for m in bm.get("markets") or []:
                    for o in m.get("outcomes") or []:
                        rows.append([day.isoformat(), e.get("commence_time"), e.get("home_team"), e.get("away_team"), (snap or {}).get("timestamp"),
                                     bm.get("key"), m.get("key"), o.get("description"), o.get("name"), o.get("point"), o.get("price")])
        if not complete:
            # A half-pulled day is kept under another name (so the prices paid for aren't lost) and redone in full next time.
            path = os.path.join(OUT, f"partial_{day.isoformat()}.csv.gz")
        if rows or complete:
            with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(COLS)
                w.writerows(rows)
            print(f"{day}: {len(events)} games, {len(rows)} prices{'' if complete else ' (part of the day)'} | credits used so far {spent} | left on the account {left}")
            sys.stdout.flush()
        if not complete:
            break
        day += timedelta(days=1)
    print(f"Stopped at {day}. Games pulled this run: {games_done}. Credits used this run: {spent} (budget {budget}). Left on the account: {left}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
