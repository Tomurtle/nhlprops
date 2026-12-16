#!/usr/bin/env python3
"""Pull every NHL regular-season box score for the seasons listed and save one row per
player per game. Free data from the NHL's own public feed; no key needed. Run by the
"Research: pull NHL history" workflow, which commits the files this writes into research/data/."""
import csv
import gzip
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://api-web.nhle.com/v1/gamecenter/{}/boxscore"
SEASONS = [int(s) for s in (os.getenv("SEASONS") or "2023,2024,2025,2026").split(",")]
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
COLS = ["game_id", "date", "team", "opp", "home", "player_id", "name", "pos", "toi", "sog", "goals", "assists", "points",
        "pp_goals", "blocks", "hits", "saves", "shots_against", "starter", "team_sog", "opp_sog", "team_goals", "opp_goals"]


def get(gid):
    url = BASE.format(gid)
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nhl-props-research"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except Exception as ex:
            code = getattr(ex, "code", 0)
            if code == 404:
                return None
            time.sleep(1.5 * (attempt + 1))
    return None


def toi_sec(v):
    try:
        m, s = str(v).split(":")
        return int(m) * 60 + int(s)
    except Exception:
        return 0


def rows_for(gid):
    box = get(gid)
    if not box or str(box.get("gameState")) not in ("OFF", "FINAL"):
        return []
    out = []
    at, ht = box.get("awayTeam") or {}, box.get("homeTeam") or {}
    stats = box.get("playerByGameStats") or {}
    for side, me, other, is_home in (("awayTeam", at, ht, 0), ("homeTeam", ht, at, 1)):
        grp = stats.get(side) or {}
        for kind in ("forwards", "defense", "goalies"):
            for p in grp.get(kind) or []:
                name = p.get("name")
                name = name.get("default") if isinstance(name, dict) else name
                out.append([
                    gid, box.get("gameDate"), me.get("abbrev"), other.get("abbrev"), is_home, p.get("playerId"), name,
                    "G" if kind == "goalies" else ("D" if kind == "defense" else "F"), toi_sec(p.get("toi")),
                    p.get("sog"), p.get("goals"), p.get("assists"), p.get("points"), p.get("powerPlayGoals"),
                    p.get("blockedShots"), p.get("hits"), p.get("saves"), p.get("shotsAgainst"),
                    (1 if p.get("starter") else 0) if kind == "goalies" else "",
                    me.get("sog"), other.get("sog"), me.get("score"), other.get("score"),
                ])
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for season in SEASONS:
        ids = [season * 1000000 + 20000 + n for n in range(1, 1313)]
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(rows_for, ids))
        rows = [r for game in results for r in game]
        games = sum(1 for g in results if g)
        path = os.path.join(OUT_DIR, f"player_games_{season}.csv.gz")
        with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLS)
            w.writerows(rows)
        print(f"season {season}: {games} finished games, {len(rows)} player rows, {time.time() - t0:.0f}s -> {path}")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
