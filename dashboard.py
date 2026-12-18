import os
import json
import base64
import hashlib
import hmac
import io
import re
import time
import math
import itertools
import statistics
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests
import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from rapidfuzz import process, fuzz

load_dotenv()

APP_TITLE = "Tomurtle's NHL Puck Parlays"
# Logo: logo.png sits next to this file in the repo. If it is ever missing the app still runs.
LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")
try:
    with open(LOGO_PATH, "rb") as _f:
        LOGO_B64 = base64.b64encode(_f.read()).decode()
    st.set_page_config(page_title=APP_TITLE, page_icon=LOGO_PATH, layout="wide")
except Exception:
    LOGO_B64 = ""
    st.set_page_config(page_title=APP_TITLE, page_icon="🐢", layout="wide")

BASE_URL = "https://cash.api.prophetx.co/partner"
ODDS_BASE = "https://api.the-odds-api.com/v4"
NHL_WEB = "https://api-web.nhle.com/v1"
NHL_STATS = "https://api.nhle.com/stats/rest/en"
APP_VERSION = "v1.1.2"
MST = ZoneInfo("America/Denver")
EASTERN = ZoneInfo("America/New_York")

# ------------------------------- What we cover -------------------------------
# label: (end of the ProphetX market name, The Odds API market key, NHL box-score field, short word for the pick text)
STATS = {
    "Shots on goal": ("Total Shots On Goal", "player_shots_on_goal", "sog", "shots"),
    "Saves": ("Total Saves", "player_total_saves", "saves", "saves"),
    "Points": ("Total Points", "player_points", "points", "points"),
    "Assists": ("Total Assists", "player_assists", "assists", "assists"),
    "Goals": ("To Score A Goal", "player_goals", "goals", "goals"),
    "Blocked shots": ("Total Blocked Shots", "player_blocked_shots", "blocks", "blocked shots"),
    "Power-play points": ("Power Play Points", "player_power_play_points", "ppp", "power-play points"),
}
MARKET_ORDER = list(STATS)
STAT_BY_ODDS = {v[1]: k for k, v in STATS.items()}
# Sportsbooks' "anytime goal scorer" is the same bet as Over 0.5 goals, quoted as a single Yes price.
YES_ONLY_ODDS = {"player_goal_scorer_anytime": "Goals"}
# The shots ladder ("1+", "2+", "3+ shots"...), which sportsbooks list as Over-only prices at each rung.
# Novig prices both sides of every rung, so each one gets its own fair chance.
ALT_ODDS = {"player_shots_on_goal_alternate": "Shots on goal"}
ODDS_MARKETS = [v[1] for v in STATS.values()] + list(YES_ONLY_ODDS) + list(ALT_ODDS)
# Parlay leg styles: the range of fair win chance a leg must fall in.
PARLAY_STYLES = {"Safest legs": (75.0, 93.0), "Balanced": (60.0, 80.0), "Bigger payout": (45.0, 65.0)}
RECORD_STYLE = "Safest legs"     # the style used for the 6- and 8-leg slates in the paper record
# The sportsbooks shown as places to bet (The Odds API key: name on screen). Other books are still read,
# but only to work out the fair chance. To show another book's picks, add it here, e.g. "draftkings": "DraftKings".
BRO_BOOKS = {"fanduel": "FanDuel"}
BOOK_LABEL = next(iter(BRO_BOOKS.values())) if len(BRO_BOOKS) == 1 else "Sportsbooks"
PX = "ProphetX"
# Where the fair chance comes from. Novig is a low-margin exchange; in a test on 111 games (28 Nov - 12 Dec 2026)
# its two-sided price was a more accurate fair chance than the middle of the sportsbooks, and sportsbook prices
# that beat it won more often than it said. So Novig is used whenever it shows both sides; the sportsbooks'
# middle value is the fallback. The Odds API counts every 10 named books as one region, so this list costs the
# same as before.
SHARP_BOOK = "novig"
SHARP_MAX_HOLD = 1.10      # ignore the exchange when its two sides add to more than 110% (a thin, stale quote)
ODDS_BOOKS = ["fanduel", "draftkings", "betmgm", "williamhill_us", "fanatics", "bovada", "betonlineag", "betrivers", "espnbet", "novig"]

# ----------------------------- Pricing constants -----------------------------
# ProphetX straight-trade fees, schedule v1.1 (9 Dec 2026): charged on every fill, win or lose,
# at rate x price x (1 - price) per $1 contract. Check prophetx.co/t-c/trading-fees if this changes.
TAKER_FEE = 0.025         # taking a price that is already on the board
MAKER_FEE = 0.010         # your own limit order getting filled
KELLY_FRACTION = 0.25     # quarter Kelly
MAX_UNITS = 1.5           # 1 unit = 1% of bankroll
PRICE_PROB_RANGE = (0.08, 0.92)   # ignore prices outside about -1150 / +1150: they are not real lines
BOOK_HOLD_RANGE = (1.0, 1.20)     # a sportsbook's two sides should add to 100-120%; anything else is a broken quote
TOO_GOOD_EV = 12.0        # an edge this big is more often missing news (scratch, line change) than a gift
SAME_GAME_CAP = 3         # most players from one game in a parlay, when same-game legs are allowed
LOGGED_PARLAYS = (2, 3, 6, 8)   # parlay sizes kept in the paper record
TOO_GOOD_CAP = 50.0       # confidence ceiling for those picks
TIER_HIGH, TIER_SOLID = 60.0, 53.0
STALE_DAYS = 6            # flag a player whose last game was longer ago than this
MAX_CONTEXT_PLAYERS = 90  # game logs are pulled for at most this many players per refresh

# ----------------------------- Safety constants -----------------------------
LIMIT_MARGIN = 2.0            # default: post limit orders at a price this many points better than fair
LIMIT_MARGIN_RANGE = (0.5, 6.0)
MARK_HOURS = 24                # a ✅ / "placed" mark is remembered by the browser for this long
MARK_COOKIE = "tm_nhl_marks"
LIMIT_CANCEL_MIN = 15         # open limit orders are cancelled this many minutes before puck drop (while Admin has the app open)
ORDER_PREFIX = "nhl-"
LIMIT_PREFIX = "nhll-"        # external_id prefix that marks an order as one of this app's limit orders
SLATE_CACHE_SECONDS = 120     # two people opening at once share one pull
MAX_QUOTE_AGE_MIN = 10        # live orders are blocked when the board is older than this
PIN_MAX_FAILS = 5
PIN_LOCKOUT_SECONDS = 600
ORDER_HISTORY_DAYS = 60       # default start of the My Results tab (days back) until you pick a date
VOID_AFTER_DAYS = 5           # pending plays with no final box score after this long are marked Void
HORIZON_HOURS = 30            # sportsbook lines are pulled for games starting within this many hours

DEFAULTS = {
    "only_24h": True,
    "min_edge": 2.0,          # ProphetX picks: expected profit per $100 bet, after fees
    "min_edge_book": 0.0,     # sportsbook picks: at least a fair price
    "parlay_edge": -6.0,      # parlay legs may be priced this far under fair: a sportsbook's shots ladder runs about 5% under
    "same_game": True,        # parlays may take up to SAME_GAME_CAP players from one game
    "min_liq": 25,            # dollars available on ProphetX at the price shown
    "min_books": 3,           # sportsbooks whose prices agree on the fair chance
    "stats": list(STATS),
    "books": list(BRO_BOOKS.values()),
    "unique_parlays": True,
    "show_all": False,
}

for k, v in DEFAULTS.items():
    if k not in st.session_state:
        st.session_state[k] = list(v) if isinstance(v, list) else v

def reset_filter_defaults():
    for k, v in DEFAULTS.items():
        st.session_state[k] = list(v) if isinstance(v, list) else v

def get_secret(key):
    try:
        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.getenv(key)

# ------------------------------- Odds helpers -------------------------------
def american_to_decimal(price):
    p = float(price)
    if p >= 100:
        return (p / 100.0) + 1.0
    return (100.0 / abs(p)) + 1.0

def decimal_to_american(dec):
    if dec >= 2.0:
        return f"+{int(round((dec - 1.0) * 100))}"
    return f"{int(round(-100.0 / (dec - 1.0)))}"

def implied_prob(price):
    return 1.0 / american_to_decimal(price)

def parse_tipoff(scheduled_str):
    if not scheduled_str:
        return None
    try:
        dt = datetime.fromisoformat(str(scheduled_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(MST)
    except Exception:
        return None

def format_tipoff(dt_mst, now_mst=None):
    if not dt_mst:
        return "TBD"
    now_mst = now_mst or datetime.now(MST)
    day_prefix = "Today" if dt_mst.date() == now_mst.date() else dt_mst.strftime("%a")
    return f"{day_prefix} {dt_mst.strftime('%-I:%M %p %Z')}"

# ------------------------------- Price maths -------------------------------
def decimal_to_american_int(dec):
    return int(round((dec - 1.0) * 100)) if dec >= 2.0 else int(round(-100.0 / (dec - 1.0)))

def net_decimal(price, kind, fee=TAKER_FEE):
    """What $1 staked returns on a win, after fees. A sportsbook price is taken as shown.
    On ProphetX a $1 contract at price p costs p plus fee x p x (1 - p), paid win or lose."""
    if kind != "px":
        return american_to_decimal(price)
    p = implied_prob(price)
    return 1.0 / (p + fee * p * (1.0 - p))

def breakeven_prob(price, kind, fee=TAKER_FEE):
    return 1.0 / net_decimal(price, kind, fee)

def ev_pct(prob, price, kind):
    """Expected profit per $100 staked, after fees."""
    return (prob * net_decimal(price, kind) - 1.0) * 100.0

def kelly_units(prob, price, kind):
    b = net_decimal(price, kind) - 1.0
    f = (prob * b - (1.0 - prob)) / b if b > 0 else 0.0
    if f <= 0:
        return 0.0
    return min(MAX_UNITS, round(KELLY_FRACTION * f * 100.0 * 4.0) / 4.0)

def win_units(price, kind):
    return round(net_decimal(price, kind) - 1.0, 3)

def fair_over_prob(line_books, exclude=None):
    """The fair chance the Over wins at one line. Each source's two prices have the margin taken out.
    If the Novig exchange shows both sides, its number is used; otherwise the middle value across the
    sportsbooks. `exclude` leaves one book out, so a book is never judged against its own price.
    Returns (chance, sources with both sides priced, "Novig" or "books")."""
    probs, sharp = [], None
    for book, pr in line_books.items():
        if book == exclude or "Over" not in pr or "Under" not in pr:
            continue
        io, iu = implied_prob(pr["Over"]), implied_prob(pr["Under"])
        if book == SHARP_BOOK:
            if 1.0 <= io + iu <= SHARP_MAX_HOLD:
                sharp = io / (io + iu)
            continue
        if BOOK_HOLD_RANGE[0] <= io + iu <= BOOK_HOLD_RANGE[1]:
            probs.append(io / (io + iu))
    if sharp is not None:
        return sharp, len(probs) + 1, "Novig"
    if not probs:
        return None, 0, ""
    return statistics.median(probs), len(probs), "books"

def limit_price_for(fair_side, margin_pts):
    """American price to post so that, once the maker fee is paid, the bet still has
    `margin_pts` points of win chance to spare over break-even."""
    target = max(0.03, min(0.97, fair_side - margin_pts / 100.0))
    p = target / (1.0 + MAKER_FEE * (1.0 - target))
    return decimal_to_american_int(1.0 / p)

# ------------------------------ Names and teams ------------------------------
TEAMS = {
    "Anaheim Ducks": "ANA", "Boston Bruins": "BOS", "Buffalo Sabres": "BUF", "Calgary Flames": "CGY",
    "Carolina Hurricanes": "CAR", "Chicago Blackhawks": "CHI", "Colorado Avalanche": "COL",
    "Columbus Blue Jackets": "CBJ", "Dallas Stars": "DAL", "Detroit Red Wings": "DET", "Edmonton Oilers": "EDM",
    "Florida Panthers": "FLA", "Los Angeles Kings": "LAK", "Minnesota Wild": "MIN", "Montreal Canadiens": "MTL",
    "Nashville Predators": "NSH", "New Jersey Devils": "NJD", "New York Islanders": "NYI", "New York Rangers": "NYR",
    "Ottawa Senators": "OTT", "Philadelphia Flyers": "PHI", "Pittsburgh Penguins": "PIT", "San Jose Sharks": "SJS",
    "Seattle Kraken": "SEA", "St Louis Blues": "STL", "Tampa Bay Lightning": "TBL", "Toronto Maple Leafs": "TOR",
    "Utah Mammoth": "UTA", "Utah Hockey Club": "UTA", "Vancouver Canucks": "VAN", "Vegas Golden Knights": "VGK",
    "Washington Capitals": "WSH", "Winnipeg Jets": "WPG",
}

def _ascii(s):
    s = str(s)
    for a, b in (("ø", "o"), ("Ø", "O"), ("æ", "ae"), ("Æ", "AE"), ("ß", "ss"), ("đ", "d"), ("ł", "l"), ("Ł", "L")):
        s = s.replace(a, b)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")

def norm_team(name):
    return re.sub(r"\s+", " ", re.sub(r"[.\-']", " ", _ascii(name).lower())).strip()

_TEAM_INDEX = {norm_team(k): v for k, v in TEAMS.items()}

def team_abbrev(name):
    """Three-letter NHL code for a team name from any of the feeds, or None when unsure."""
    key = norm_team(name)
    if not key:
        return None
    if key in _TEAM_INDEX:
        return _TEAM_INDEX[key]
    if key.upper() in set(TEAMS.values()):
        return key.upper()
    hit = process.extractOne(key, list(_TEAM_INDEX.keys()), scorer=fuzz.ratio)
    return _TEAM_INDEX[hit[0]] if hit and hit[1] >= 90 else None

def norm_person(name):
    """A player's name boiled down so the three feeds agree: no accents, dots or apostrophes,
    no Jr./Sr., no middle initial ("Maxim V. Shabanov" and "Maxim Shabanov" match)."""
    s = _ascii(name).lower()
    s = re.sub(r"[.'`’]", "", s)
    s = re.sub(r"[\-,]", " ", s)
    toks = [t for t in s.split() if t not in ("jr", "sr", "ii", "iii", "iv")]
    if len(toks) > 2:
        toks = [toks[0]] + [t for t in toks[1:-1] if len(t) > 1] + [toks[-1]]
    return " ".join(toks)

def match_person(key, candidates):
    """Exact, then a strict fuzzy match that also accepts a swapped first/last name.
    A wrong match prices the wrong player, so when in doubt this returns None."""
    if key in candidates:
        return key
    hits = process.extract(key, list(candidates), scorer=fuzz.token_sort_ratio, limit=2)
    if not hits:
        return None
    best, score = hits[0][0], hits[0][1]
    runner_up = hits[1][1] if len(hits) > 1 else 0
    if score < 88 or (score - runner_up) < 5:
        return None
    if best.split()[-1] != key.split()[-1] and sorted(best.split()) != sorted(key.split()):
        return None   # different surname: never guess
    return best

def game_key(start, away_abbr, home_abbr):
    """One label per game that all three feeds can build: Eastern date + teams."""
    return f"{start.astimezone(EASTERN).strftime('%Y%m%d')}-{away_abbr}@{home_abbr}"

def _txt(v):
    """The NHL feed wraps some names as {"default": "..."}."""
    if isinstance(v, dict):
        return str(v.get("default") or "")
    return "" if v is None else str(v)

def _toi_min(v):
    try:
        m, s = str(v).split(":")
        return int(m) + int(s) / 60.0
    except (ValueError, AttributeError):
        return None


# ------------------------------ ProphetX client ------------------------------
@st.cache_data(ttl=900, show_spinner=False)
def px_token():
    # Tokens last 20 minutes and ProphetX caps sessions per access key, so one
    # login is shared by every viewer instead of logging in on every click.
    access, secret = get_secret("PROPHETX_ACCESS_KEY"), get_secret("PROPHETX_SECRET_KEY")
    missing = [n for n, v in (("PROPHETX_ACCESS_KEY", access), ("PROPHETX_SECRET_KEY", secret)) if not str(v or "").strip()]
    if missing:
        raise RuntimeError("Missing from this app's Streamlit secrets: " + ", ".join(missing))
    r = requests.post(
        f"{BASE_URL}/auth/login",
        json={"access_key": str(access).strip(), "secret_key": str(secret).strip()},
        timeout=15,
    )
    if r.status_code != 200:
        # Say what ProphetX said (never the keys), so a rejected login can be told apart from a typo.
        raise RuntimeError(f"ProphetX sign-in was refused ({r.status_code}): {(r.text or '')[:90]}")
    return r.json()["data"]["access_token"]

def px_request(method, path, retries=2, **kwargs):
    r = None
    for attempt in range(retries + 1):
        r = requests.request(
            method, f"{BASE_URL}{path}",
            headers={"Authorization": f"Bearer {px_token()}"}, timeout=15, **kwargs,
        )
        if r.status_code == 401 and attempt < retries:
            px_token.clear()
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(1.5 * (attempt + 1))
            continue
        break
    return r

# ------------------------------ ProphetX props ------------------------------
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def px_find_nhl_id():
    """ProphetX's league number for the NHL. Set NHL_TOURNAMENT_ID in secrets to skip the lookup."""
    override = get_secret("NHL_TOURNAMENT_ID")
    if override:
        return str(override).strip()
    skip = ("future", "draft", "award", "all-star", "all star", "4 nations", "prospect")
    for params in ({"has_active_events": "true"}, None):
        r = px_request("GET", "/mm/get_tournaments", params=params)
        if r is None or r.status_code != 200:
            continue
        data = (r.json() or {}).get("data") or {}
        items = data.get("tournaments") if isinstance(data, dict) else data
        named = []
        for t in items or []:
            if isinstance(t, dict):
                name = str(t.get("name") or t.get("display_name") or t.get("tournament_name") or "").strip().lower()
                tid = t.get("id") or t.get("tournament_id")
                if tid is not None and name:
                    named.append((name, str(tid)))
        for name, tid in named:
            if name in ("nhl", "national hockey league"):
                return tid
        loose = [tid for name, tid in named if re.search(r"\bnhl\b", name) and not any(w in name for w in skip)]
        if len(loose) == 1:
            return loose[0]
    raise RuntimeError("Couldn't find the NHL in ProphetX's league list. Add NHL_TOURNAMENT_ID to the app's secrets.")

def _px_side(levels):
    """Best price on one side of a ProphetX line, or None when nobody is offering."""
    if not levels:
        return None
    s = levels[0] or {}
    if s.get("price") is None:
        return None
    try:
        price = int(s["price"])
    except (TypeError, ValueError):
        return None
    return {
        "name": str(s.get("display_name") or s.get("name") or ""),
        "price": price,
        "strike_id": str(s.get("strike_id") or s.get("line_id") or ""),
        "liq": round(float(s.get("value") or 0), 2),   # dollars on THIS side only (what you can actually take)
    }

def _split_event_name(name):
    for sep in (" at ", " @ ", " vs. ", " vs ", " v "):
        if sep in name:
            a, h = [x.strip() for x in name.split(sep, 1)]
            return a, h
    return None, None

def fetch_px_props(notes):
    """Every player-prop line ProphetX is showing for upcoming NHL games.
    Returns (games, props): games = [{eid, gkey, away, home, tip_utc}], props keyed by (gkey, stat) -> {player key: {...}}."""
    tid = px_find_nhl_id()
    r = px_request("GET", "/mm/get_sport_events", params={"tournament_id": tid})
    if r is not None and r.status_code == 404:
        return [], {}      # ProphetX answers "not found" when nothing is open
    r.raise_for_status()
    all_events = (r.json().get("data") or {}).get("sport_events") or []
    now_mst = datetime.now(MST)
    games, by_eid = [], {}
    for e in all_events:
        tip = parse_tipoff(e.get("scheduled"))
        if tip is None or tip < now_mst or e.get("event_id") is None:
            continue
        name = e.get("display_name") or e.get("name") or ""
        away_n, home_n = _split_event_name(name)
        away, home = (team_abbrev(away_n), team_abbrev(home_n)) if away_n else (None, None)
        if not away or not home or away == home:
            if away_n:   # futures and specials have no "A at B" name: skip those quietly
                notes.append(f"ProphetX game skipped (couldn't read the teams): {name}")
            continue
        g = {"eid": str(e["event_id"]), "gkey": game_key(tip, away, home), "away": away, "home": home,
             "tip_utc": tip.astimezone(timezone.utc).isoformat()}
        games.append(g)
        by_eid[g["eid"]] = g

    eids = [g["eid"] for g in games]
    markets_by_event, failed = {}, 0
    for i in range(0, len(eids), 10):
        m = px_request("GET", "/v4/mm/get_multiple_markets", params={"event_ids": ",".join(eids[i:i + 10]), "get_all_market": "true"})
        data = None
        if m is not None and m.status_code == 200:
            try:
                data = m.json().get("data", {})
            except ValueError:
                data = None
        if isinstance(data, dict):
            markets_by_event.update({str(k): v for k, v in data.items()})
        else:
            failed += 1
        if i + 10 < len(eids):
            time.sleep(1.1)
    if failed:
        notes.append(f"{failed} ProphetX market batch(es) failed to load; some games are missing. Refresh to retry.")

    props, unlabeled = {}, 0
    for eid, ev_markets in markets_by_event.items():
        g = by_eid.get(eid)
        if not g:
            continue
        if isinstance(ev_markets, dict):
            ev_markets = ev_markets.get("markets", [])
        for mk in ev_markets or []:
            m_name = str(mk.get("name") or "").strip()
            stat = next((s for s, v in STATS.items() if m_name.endswith(" " + v[0])), None)
            if not stat:
                continue
            player = m_name[: -len(STATS[stat][0])].strip()
            lines = {}
            for s in mk.get("market_strikes") or []:
                sels = s.get("selections") or []
                if len(sels) != 2:
                    continue
                try:
                    line = float(s["strike"])
                except (TypeError, ValueError, KeyError):
                    line = None
                sides, yes_no = {}, False
                for raw in sels:
                    side = _px_side(raw)
                    if side is None:
                        continue
                    low = side["name"].lower().strip()
                    if "over" in low and "under" not in low:
                        sides["Over"] = side
                    elif "under" in low:
                        sides["Under"] = side
                    elif low == "yes" or low.startswith("yes ") or low.endswith(" yes"):
                        sides["Over"], yes_no = side, True      # "to score a goal: Yes" is Over 0.5
                    elif low == "no" or low.startswith("no ") or low.endswith(" no"):
                        sides["Under"], yes_no = side, True
                    else:
                        unlabeled += 1
                if yes_no or (line is None and stat == "Goals"):
                    line = 0.5
                if line is None:
                    continue
                if sides:
                    lines[line] = sides
            if lines:
                props.setdefault((g["gkey"], stat), {})[norm_person(player)] = {"player": player, "eid": eid, "lines": lines}
    if unlabeled:
        notes.append(f"{unlabeled} ProphetX price(s) skipped because the side wasn't labelled Over/Under or Yes/No.")
    return games, props

# ------------------------------ Sportsbook lines ------------------------------
def fetch_book_props(notes):
    """Player-prop prices from US sportsbooks through The Odds API (one credit per stat per game per pull).
    Returns (book_games, props, credits_left). props: (gkey, player key, stat) -> {player, lines: {line: {book: {Over, Under, link}}}}."""
    key = get_secret("ODDS_API_KEY")
    if not key:
        notes.append("No ODDS_API_KEY in the app's secrets, so there are no sportsbook lines and no picks.")
        return {}, {}, (None, 0)
    now = datetime.now(timezone.utc)
    r = requests.get(f"{ODDS_BASE}/sports/icehockey_nhl/events", params={"apiKey": key, "dateFormat": "iso"}, timeout=15)
    if r.status_code != 200:
        notes.append(f"The Odds API game list returned {r.status_code}; no sportsbook lines this time.")
        return {}, {}, (r.headers.get("x-requests-remaining"), 0)
    book_games, props, left, failed, used = {}, {}, r.headers.get("x-requests-remaining"), 0, 0
    for e in r.json() or []:
        start = parse_tipoff(e.get("commence_time"))
        if start is None or start <= now.astimezone(MST) or start > now.astimezone(MST) + timedelta(hours=HORIZON_HOURS):
            continue
        away, home = team_abbrev(e.get("away_team")), team_abbrev(e.get("home_team"))
        if not away or not home:
            notes.append(f"Sportsbook game skipped (couldn't read the teams): {e.get('away_team')} at {e.get('home_team')}")
            continue
        gkey = game_key(start, away, home)
        book_games[gkey] = {"gkey": gkey, "away": away, "home": home, "tip_utc": start.astimezone(timezone.utc).isoformat()}
        try:
            ro = requests.get(
                f"{ODDS_BASE}/sports/icehockey_nhl/events/{e['id']}/odds",
                params={"apiKey": key, "bookmakers": ",".join(ODDS_BOOKS), "markets": ",".join(ODDS_MARKETS),
                        "oddsFormat": "american", "includeLinks": "true"}, timeout=20)
        except Exception:
            failed += 1
            continue
        left = ro.headers.get("x-requests-remaining", left)
        try:
            used += int(float(ro.headers.get("x-requests-last") or 0))
        except (TypeError, ValueError):
            pass
        if ro.status_code != 200:
            failed += 1
            continue
        for bm in (ro.json() or {}).get("bookmakers") or []:
            bkey = bm.get("key")
            for m in bm.get("markets") or []:
                yes_only = m.get("key") in YES_ONLY_ODDS
                stat = YES_ONLY_ODDS.get(m.get("key")) or ALT_ODDS.get(m.get("key")) or STAT_BY_ODDS.get(m.get("key"))
                if not stat:
                    continue
                for o in m.get("outcomes") or []:
                    side, player, point, price = o.get("name"), o.get("description"), o.get("point"), o.get("price")
                    if yes_only:
                        if side == "Yes":
                            side, point = "Over", 0.5
                        elif player == "Yes" or not player:      # some feeds put the player in "name"
                            side, player, point = "Over", o.get("name"), 0.5
                    if side not in ("Over", "Under") or not player or point is None or price is None:
                        continue
                    try:
                        line, price = float(point), int(round(float(price)))
                    except (TypeError, ValueError):
                        continue
                    if price == 0 or -100 < price < 100:
                        continue
                    d = props.setdefault((gkey, norm_person(player), stat), {"player": str(player), "lines": {}})
                    slot = d["lines"].setdefault(line, {}).setdefault(bkey, {})
                    if side in slot and american_to_decimal(slot[side]) >= american_to_decimal(price):
                        continue      # the same bet listed twice at one book (goals and anytime scorer): keep the better price
                    slot[side] = price
                    link = o.get("link") or m.get("link") or bm.get("link")
                    if link:
                        slot[side + "_link"] = link
    if failed:
        try:
            out_of_credits = float(left) < len(ODDS_MARKETS)
        except (TypeError, ValueError):
            out_of_credits = False
        if out_of_credits:
            notes.append(f"The Odds API key is out of credits ({left} left), so there are no sportsbook lines and no picks. "
                         "Put a key with credits in the app's ODDS_API_KEY secret. Refreshing won't help.")
        else:
            notes.append(f"Sportsbook lines failed to load for {failed} game(s). Refresh to retry.")
    return book_games, props, (left, used)

# -------------------------------- NHL stats --------------------------------
def nhl_get(url, params=None):
    r = requests.get(url, params=params, timeout=12, headers={"User-Agent": "nhl-props-dashboard"})
    r.raise_for_status()
    return r.json()

def _season_id(now=None):
    now = now or datetime.now(EASTERN)
    y = now.year if now.month >= 9 else now.year - 1
    return f"{y}{y + 1}"

@st.cache_data(ttl=6 * 3600, show_spinner=False)
def nhl_roster(team):
    """Everyone who has played for a team this season: {player key: {id, name, pos, team}}."""
    data = nhl_get(f"{NHL_WEB}/club-stats/{team}/now")
    out = {}
    for group, is_goalie in (("skaters", False), ("goalies", True)):
        for p in data.get(group) or []:
            name = f"{_txt(p.get('firstName'))} {_txt(p.get('lastName'))}".strip()
            if p.get("playerId") is None or not name:
                continue
            out[norm_person(name)] = {"id": int(p["playerId"]), "name": name, "team": team,
                                      "pos": "G" if is_goalie else str(p.get("positionCode") or "")}
    return out

@st.cache_data(ttl=6 * 3600, show_spinner=False)
def nhl_team_table():
    """Per-game shots and goals for and against, for every team, plus the league averages."""
    data = nhl_get(f"{NHL_STATS}/team/summary", params={"cayenneExp": f"seasonId={_season_id()} and gameTypeId=2"})
    teams = {}
    for t in data.get("data") or []:
        ab = team_abbrev(t.get("teamFullName"))
        if ab and t.get("shotsAgainstPerGame") is not None:
            teams[ab] = {"sa": float(t["shotsAgainstPerGame"]), "sf": float(t["shotsForPerGame"]),
                         "ga": float(t["goalsAgainstPerGame"]), "gf": float(t["goalsForPerGame"])}
    if len(teams) < 20:
        raise RuntimeError("team table incomplete")
    avg = {k: sum(t[k] for t in teams.values()) / len(teams) for k in ("sa", "sf", "ga", "gf")}
    return teams, avg

@st.cache_data(ttl=1800, show_spinner=False)
def nhl_day_games(day_iso):
    """Games on one date: [{id, state, away, home}]."""
    data = nhl_get(f"{NHL_WEB}/score/{day_iso}")
    return [{"id": g.get("id"), "state": str(g.get("gameState") or ""),
             "away": (g.get("awayTeam") or {}).get("abbrev"), "home": (g.get("homeTeam") or {}).get("abbrev")}
            for g in data.get("games") or []]

@st.cache_resource
def _log_cache():
    return {}

def nhl_game_log(pid):
    """A player's games this season, newest first. Kept for three hours."""
    cache, now = _log_cache(), time.time()
    hit = cache.get(pid)
    if hit and now - hit[0] < 3 * 3600:
        return hit[1]
    try:
        log = nhl_get(f"{NHL_WEB}/player/{pid}/game-log/now").get("gameLog") or []
    except Exception:
        return hit[1] if hit else None
    log = sorted(log, key=lambda g: str(g.get("gameDate") or ""), reverse=True)
    cache[pid] = (now, log)
    return log

def _log_value(g, stat):
    if stat == "Saves":
        sa, ga = g.get("shotsAgainst"), g.get("goalsAgainst")
        if sa is None or ga is None or (_toi_min(g.get("toi")) or 0) < 20:
            return None    # relief appearances would drag the average down
        return float(sa) - float(ga)
    field = {"Shots on goal": "shots", "Points": "points", "Assists": "assists", "Goals": "goals",
             "Power-play points": "powerPlayPoints"}.get(stat)      # the game log has no blocked shots
    v = g.get(field) if field else None
    return None if v is None else float(v)

def _rank_text(teams, key, team, most=True):
    order = sorted(teams, key=lambda t: teams[t][key], reverse=most)
    n = order.index(team) + 1
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

def _clip(x, cap):
    return max(-cap, min(cap, x))

# ---- The projection model ----
# Fitted on every NHL regular-season box score from 2023-24 and 2024-25 (about 105,000 player-games) and
# checked on 2025-26 and 2026-27, which it never saw: its predicted chances matched what happened to within
# a point or two at every common line. research/ in the repo has the data pull; the numbers below are the fit.
# For skaters: expected count = his per-minute rate x projected ice time x the adjustments below.
#   home / b2b / opp_b2b: the % change for playing at home, on the second night of a back-to-back, or
#   against a team that played last night. log_opp: how strongly the opponent's rate carries over
#   (0.91 = an opponent allowing 10% more shots than average gives him about 9% more).
#   hot: last five games vs his own norm. Real but tiny for shots; no effect at all for points, assists or goals.
MODEL = {
    "Shots on goal": {"const": -0.0561, "home": 0.0374, "log_opp": 0.9064, "b2b": -0.0262, "opp_b2b": 0.0198, "hot": 0.0219,
                      "alpha": 0.06, "pos": {"D": 0.06624, "F": 0.10976}, "field": "shots", "opp": "sa"},
    "Points": {"const": -0.0706, "home": 0.0913, "log_opp": 0.7484, "b2b": -0.0650, "opp_b2b": 0.0415, "hot": 0.0,
               "alpha": 0.0, "pos": {"D": 0.01957, "F": 0.03594}, "field": "points", "opp": "ga"},
    "Assists": {"const": -0.0714, "home": 0.0934, "log_opp": 0.7864, "b2b": -0.0629, "opp_b2b": 0.0444, "hot": 0.0,
                "alpha": 0.04, "pos": {"D": 0.01517, "F": 0.02077}, "field": "assists", "opp": "ga"},
    "Goals": {"const": -0.0693, "home": 0.0879, "log_opp": 0.6846, "b2b": -0.0685, "opp_b2b": 0.0365, "hot": 0.0,
              "alpha": 0.02, "pos": {"D": 0.0044, "F": 0.01517}, "field": "goals", "opp": "ga"},
}
# Saves: league shots a game x his save rate x (his team's shots allowed)^0.81 x (the opponent's shots taken)^1.0.
SAVES_MODEL = {"home": -0.0297, "b2b": 0.0300, "opp_b2b": -0.0257, "own_sa": 0.8075, "opp_sf": 1.0054, "alpha": 0.02}
MODEL_MIN_GAMES = 10       # games this season before the model will price a skater
MODEL_SHRINK_MIN = 150.0   # minutes of "average player at his position" mixed into his rate
TOI_HALFLIFE = 4.0         # projected ice time leans on the last few games
# How far the win chance moves from the fair chance toward the model's. Set from the price test: against real
# closing-hour prices the model added a little for shots and assists and nothing for points or saves.
# Goals have not been tested against prices yet, so the model is shown in the notes but given no weight.
MODEL_WEIGHT = {"Shots on goal": 0.20, "Assists": 0.20, "Points": 0.0, "Saves": 0.0, "Goals": 0.0}
MODEL_CAP = 5.0            # ...and never by more than this many points

def _p_over(mu, line, alpha):
    """Chance a count with average `mu` lands above `line` (negative binomial; plain Poisson when alpha is 0)."""
    k_max = int(math.floor(line))
    if mu <= 0:
        return 0.0
    cdf = 0.0
    if alpha <= 1e-9:
        term = math.exp(-mu)
        for k in range(k_max + 1):
            cdf += term
            term *= mu / (k + 1)
    else:
        n = 1.0 / alpha
        q = mu / (n + mu)
        term = (n / (n + mu)) ** n
        for k in range(k_max + 1):
            cdf += term
            term *= (n + k) / (k + 1) * q
    return max(0.0, min(1.0, 1.0 - cdf))

def model_over_prob(stat, line, info, log, team_tbl, at_home, team_b2b, opp_b2b, opp):
    """The model's own chance that the Over wins, or None when it has too little to go on.
    Blocked shots and power-play points have no model: the NHL's game log doesn't carry them."""
    if not log or not team_tbl or opp not in team_tbl[0] or info["team"] not in team_tbl[0]:
        return None
    teams, avg = team_tbl
    games = list(reversed(log))      # oldest first
    if stat == "Saves":
        starts = [g for g in games if g.get("shotsAgainst") is not None and g.get("goalsAgainst") is not None and (_toi_min(g.get("toi")) or 0) >= 20]
        if len(starts) < 3:
            return None
        sa = sum(float(g["shotsAgainst"]) for g in starts)
        sv = sa - sum(float(g["goalsAgainst"]) for g in starts)
        sv_rate = (sv + 0.905 * 300.0) / (sa + 300.0)
        m = SAVES_MODEL
        mu = (avg["sf"] * sv_rate * (teams[info["team"]]["sa"] / avg["sa"]) ** m["own_sa"] * (teams[opp]["sf"] / avg["sf"]) ** m["opp_sf"]
              * math.exp(m["home"] * at_home + m["b2b"] * team_b2b + m["opp_b2b"] * opp_b2b))
        return _p_over(mu, line, m["alpha"])
    m = MODEL.get(stat)
    if not m:
        return None
    rows = [(float(g.get(m["field"]) or 0), _toi_min(g.get("toi"))) for g in games]
    rows = [(v, t) for v, t in rows if t]
    if len(rows) < MODEL_MIN_GAMES:
        return None
    pos_rate = m["pos"]["D" if info.get("pos") == "D" else "F"]
    rate = (sum(v for v, _ in rows) + MODEL_SHRINK_MIN * pos_rate) / (sum(t for _, t in rows) + MODEL_SHRINK_MIN)
    decay, w_sum, toi_proj = 0.5 ** (1.0 / TOI_HALFLIFE), 0.0, 0.0
    for i, (_, t) in enumerate(reversed(rows)):      # newest game gets the most weight
        w = decay ** i
        toi_proj += w * t
        w_sum += w
    toi_proj /= w_sum
    last5 = rows[-5:]
    exp5 = rate * sum(t for _, t in last5)
    hot = (sum(v for v, _ in last5) - exp5) / math.sqrt(exp5 + 0.25)
    opp_ratio = teams[opp][m["opp"]] / avg[m["opp"]]
    mu = rate * toi_proj * math.exp(m["const"] + m["home"] * at_home + m["log_opp"] * math.log(opp_ratio)
                                    + m["b2b"] * team_b2b + m["opp_b2b"] * opp_b2b + m["hot"] * hot)
    return _p_over(mu, line, m["alpha"])

def game_context(c, info, log, team_tbl, b2b):
    """Tonight's situation for one prop. Returns (the model's chance the OVER wins, or None;
    plain-English notes; warning flags). The notes explain; only the model's number moves the ranking."""
    stat, line = c["Market"], c["Line"]
    notes, flags = [], []
    if not info:
        return None, ["No NHL stats matched for this player"], ["nostats"]
    team = info["team"]
    opp = c["Home"] if team == c["Away"] else c["Away"]
    at_home = team == c["Home"]
    is_goalie = stat == "Saves"

    if log:
        vals = [v for v in (_log_value(g, stat) for g in log) if v is not None]
        last = vals[:10]
        if len(last) >= 5:
            overs = sum(1 for v in last if v > line)
            notes.append(f"Last {len(last)}: over {line:g} in {overs}, avg {sum(last) / len(last):.1f}")
        if not is_goalie:
            toi = [t for t in (_toi_min(g.get("toi")) for g in log) if t]
            if len(toi) >= 10:
                diff = sum(toi[:5]) / 5.0 - sum(toi[:25]) / len(toi[:25])
                if abs(diff) >= 0.75:
                    notes.append(f"Ice time {'up' if diff > 0 else 'down'} {abs(diff):.1f} min lately")
        try:
            days_idle = (datetime.now(EASTERN).date() - datetime.strptime(str(log[0].get("gameDate"))[:10], "%Y-%m-%d").date()).days
            if days_idle > STALE_DAYS:
                flags.append("lineup")
                notes.append(f"⚠️ Hasn't played in {days_idle} days: check he's in")
        except (ValueError, TypeError, IndexError):
            pass
    elif log is not None:
        notes.append("No games yet this season")

    if team_tbl and opp in team_tbl[0] and team in team_tbl[0]:
        teams = team_tbl[0]
        if stat == "Shots on goal":
            notes.append(f"{opp} allow {teams[opp]['sa']:.1f} shots a game ({_rank_text(teams, 'sa', opp)} most)")
        elif is_goalie or stat == "Blocked shots":
            notes.append(f"{opp} take {teams[opp]['sf']:.1f} shots a game ({_rank_text(teams, 'sf', opp)} most)")
        else:
            notes.append(f"{opp} allow {teams[opp]['ga']:.2f} goals a game ({_rank_text(teams, 'ga', opp)} most)")
    notes.append("Home" if at_home else "Road")
    if team in b2b:
        if is_goalie:
            flags.append("lineup")
            notes.append("⚠️ Back-to-back: confirm he starts")
        else:
            notes.append("Played last night")
    if opp in b2b:
        notes.append(f"{opp} played last night")
    try:
        model = model_over_prob(stat, line, info, log, team_tbl, 1.0 if at_home else 0.0, 1.0 if team in b2b else 0.0, 1.0 if opp in b2b else 0.0, opp)
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        model = None
    return model, notes, flags

# ------------------------------ Slate snapshot ------------------------------
@st.cache_data(ttl=SLATE_CACHE_SECONDS, show_spinner=False)
def fetch_slate():
    """One unfiltered pull of ProphetX props, sportsbook lines and NHL stats. Sliders never
    re-hit the feeds; they only re-filter this snapshot. Returns (games, candidates, meta)."""
    notes = []
    px_games, px_props = fetch_px_props(notes)
    book_games, book_props, (credits_left, credits_used) = fetch_book_props(notes)

    games = {g["gkey"]: dict(g) for g in book_games.values()}
    for g in px_games:
        games.setdefault(g["gkey"], {"gkey": g["gkey"], "away": g["away"], "home": g["home"], "tip_utc": g["tip_utc"]})
        games[g["gkey"]]["eid"] = g["eid"]
        games[g["gkey"]]["tip_utc"] = g["tip_utc"]     # ProphetX's start time is the one orders are checked against

    # Line up each ProphetX player with the same player at the sportsbooks.
    book_names = {}
    for (gkey, pkey, stat) in book_props:
        book_names.setdefault((gkey, stat), set()).add(pkey)
    px_for = {}
    px_unmatched = 0
    for (gkey, stat), players in px_props.items():
        pool = book_names.get((gkey, stat), set())
        for pkey, entry in players.items():
            hit = match_person(pkey, pool) if pool else None
            if hit:
                px_for[(gkey, hit, stat)] = entry
            else:
                px_unmatched += 1

    cands = []
    for (gkey, pkey, stat), bp in book_props.items():
        g = games.get(gkey)
        if not g:
            continue
        pxe = px_for.get((gkey, pkey, stat))
        for line, lb in bp["lines"].items():
            fair_all, n_all, src_all = fair_over_prob(lb)
            offers = []
            if pxe and fair_all is not None and line in pxe["lines"]:
                for side, sel in pxe["lines"][line].items():
                    offers.append(("px", PX, "px", side, sel["price"], sel["liq"], sel["strike_id"], "", fair_all, n_all, pxe["eid"], src_all))
            for bkey, title in BRO_BOOKS.items():
                if bkey not in lb:
                    continue
                fair_x, n_x, src_x = fair_over_prob(lb, exclude=bkey)
                if fair_x is None:
                    continue
                for side in ("Over", "Under"):
                    if side in lb[bkey]:
                        offers.append(("book", title, bkey, side, lb[bkey][side], None, "", lb[bkey].get(side + "_link", ""), fair_x, n_x, "", src_x))
            for kind, venue, vkey, side, price, liq, strike_id, link, fair_over, n_books, eid, fair_src in offers:
                p_imp = implied_prob(price)
                if not (PRICE_PROB_RANGE[0] <= p_imp <= PRICE_PROB_RANGE[1]):
                    continue
                fair_side = fair_over if side == "Over" else 1.0 - fair_over
                cands.append({
                    "Kind": kind, "Venue": venue, "VenueKey": vkey, "Market": stat, "Player": bp["player"], "PlayerKey": pkey,
                    "GameKey": gkey, "Away": g["away"], "Home": g["home"], "TipUTC": g["tip_utc"], "EventID": eid,
                    "Side": side, "Line": float(line), "Price": int(price), "StrikeID": strike_id, "Link": link,
                    "Liquidity ($)": liq, "Books": n_books, "FairSrc": fair_src, "FairOver": fair_over, "Fair": fair_side,
                    "BreakEven": breakeven_prob(price, kind), "EV": ev_pct(fair_side, price, kind),
                })

    # Game-situation notes, for the players that could make the board.
    best_ev = {}
    for c in cands:
        k = (c["GameKey"], c["PlayerKey"])
        best_ev[k] = max(best_ev.get(k, -1e9), c["EV"])
    want = sorted((k for k, v in best_ev.items() if v >= 0.0), key=lambda k: -best_ev[k])[:MAX_CONTEXT_PLAYERS]
    want_set = set(want)
    team_tbl, rosters, b2b_by_game, infos, logs = None, {}, {}, {}, {}
    context_ok = True
    if want:
        try:
            team_tbl = nhl_team_table()
        except Exception:
            context_ok = False
        for gkey in {k[0] for k in want}:
            g = games[gkey]
            try:
                day = datetime.strptime(gkey[:8], "%Y%m%d").date() - timedelta(days=1)
                b2b_by_game[gkey] = {t for dg in nhl_day_games(day.isoformat()) for t in (dg["away"], dg["home"]) if t}
            except Exception:
                b2b_by_game[gkey] = set()
                context_ok = False
            merged = {}
            for team in (g["away"], g["home"]):
                try:
                    merged.update(nhl_roster(team))
                except Exception:
                    context_ok = False
            rosters[gkey] = merged
        for gkey, pkey in want:
            hit = match_person(pkey, rosters[gkey].keys()) if rosters.get(gkey) else None
            if hit:
                infos[(gkey, pkey)] = rosters[gkey][hit]
        ids = sorted({i["id"] for i in infos.values()})
        with ThreadPoolExecutor(max_workers=8) as pool:
            logs = dict(zip(ids, pool.map(nhl_game_log, ids)))
        if any(v is None for v in logs.values()):
            context_ok = False
    if not context_ok:
        notes.append("Some NHL stats didn't load, so a few picks are missing their game notes. Refresh to retry.")

    for c in cands:
        key = (c["GameKey"], c["PlayerKey"])
        info = infos.get(key)
        if key in want_set:
            model_over, c_notes, flags = game_context(c, info, logs.get(info["id"]) if info else None, team_tbl,
                                                      b2b_by_game.get(c["GameKey"], set()))
        else:
            model_over, c_notes, flags = None, [], []
        c["PlayerID"] = info["id"] if info else ""
        c["Team"] = info["team"] if info else ""
        if model_over is None:
            c["Model"], c["Nudge"] = None, 0.0
        else:
            c["Model"] = model_over if c["Side"] == "Over" else 1.0 - model_over
            # Move part of the way from the sportsbooks' fair chance toward the model's, within a cap.
            c["Nudge"] = round(_clip(MODEL_WEIGHT.get(c["Market"], 0.0) * (c["Model"] - c["Fair"]) * 100.0, MODEL_CAP), 2) + 0.0
            c_notes = [f"Model {c['Model'] * 100:.0f}% vs fair {c['Fair'] * 100:.0f}%"] + c_notes
        if c["FairSrc"] == "books":
            c_notes = c_notes + ["No Novig price: fair chance is the sportsbooks' middle"]
        c["NoteList"], c["Flags"] = c_notes, flags

    meta = {
        "fetched_utc": datetime.now(timezone.utc).isoformat(),
        "notes": notes,
        "credits_left": credits_left, "credits_used": credits_used,
        "px_games": len(px_games), "book_games": len(book_games),
        "px_props": sum(len(v) for v in px_props.values()), "px_unmatched": px_unmatched,
        "book_props": len(book_props),
    }
    return list(games.values()), cands, meta

def score_candidate(c, stake=0.0):
    """Confidence 0-100: the estimated chance the pick wins (the sportsbooks' fair chance moved part of
    the way toward the projection model's), marked down a little when the evidence behind it is thin."""
    win = max(0.01, min(0.99, c["Fair"] + c["Nudge"] / 100.0))
    score = win * 100.0
    if c["FairSrc"] != "Novig":
        score -= 3.0                      # no exchange price: the sportsbooks' middle was the less accurate guide in testing
    if c["FairSrc"] != "Novig" and c["Books"] < 3:
        score -= 4.0                      # no exchange price and only one or two sportsbooks behind the fair chance
    if "nostats" in c["Flags"]:
        score -= 2.0
    if c["Kind"] == "px" and (c["Liquidity ($)"] or 0) < 25:
        score -= 2.0                      # barely any money at this price
    signals = list(c["NoteList"])
    if c["EV"] >= TOO_GOOD_EV:
        score = min(score, TOO_GOOD_CAP)
        signals.insert(0, "⚠️ Edge looks too good: check news")
    score = round(max(0.0, score), 1)
    tier = "🟢 High" if score >= TIER_HIGH else "🟡 Solid" if score >= TIER_SOLID else "⚪ Lean"
    return score, tier, round(win * 100.0, 1), " · ".join(signals) if signals else "—"

def build_board(cands, f, now_mst):
    """Pure filter/score step. `f` is a dict shaped like DEFAULTS. Returns
    (board: one row per pick, pool: every sportsbook's version of each pick for parlays, games on the board)."""
    rows, game_keys = [], set()
    cutoff = now_mst + timedelta(hours=24)
    book_titles = set(f["books"])
    for c in cands:
        tip = parse_tipoff(c["TipUTC"])
        if tip is None or tip <= now_mst:
            continue  # already started since the snapshot was taken
        if f["only_24h"] and tip > cutoff:
            continue
        game_keys.add(c["GameKey"])
        if c["Market"] not in f["stats"]:
            continue
        if c["FairSrc"] != "Novig" and c["Books"] < f["min_books"]:
            continue      # with no exchange price, the fair chance needs several sportsbooks behind it
        if c["Kind"] == "px":
            if c["EV"] < f["min_edge"] or not f.get("show_px", True) or (c["Liquidity ($)"] or 0) < f["min_liq"]:
                continue
        elif c["Venue"] not in book_titles or c["EV"] < min(f["min_edge_book"], f["parlay_edge"]):
            continue
        score, tier, win_pct, signal = score_candidate(c)
        word = STATS[c["Market"]][3]
        rows.append({
            "Confidence": score, "Tier": tier, "Tipoff": format_tipoff(tip, now_mst),
            "Market": c["Market"], "Game": f"{c['Away']} @ {c['Home']}", "Player": c["Player"], "Team": c["Team"],
            "Recommended Play": f"{c['Player']} {c['Side']} {c['Line']:g} {word} ({c['Price']:+d})",
            "Venue": c["Venue"], "Kind": c["Kind"], "Price": c["Price"], "StrikeID": c["StrikeID"], "Link": c["Link"],
            "Signal": signal, "Fair %": round(c["Fair"] * 100.0, 2), "Est. Win %": win_pct,
            "Est. EV %": round(c["EV"], 1), "Units": kelly_units(c["Fair"], c["Price"], c["Kind"]),
            "Liquidity ($)": c["Liquidity ($)"], "Books": c["Books"], "BreakEven": round(c["BreakEven"] * 100.0, 2),
            "Nudge": c["Nudge"], "FairSrc": c["FairSrc"], "Model %": None if c["Model"] is None else round(c["Model"] * 100.0, 2), "EventID": c["EventID"], "GameKey": c["GameKey"], "TipUTC": c["TipUTC"],
            "Away": c["Away"], "Home": c["Home"], "Side": c["Side"], "Line": c["Line"],
            "PlayerKey": c["PlayerKey"], "PlayerID": c["PlayerID"], "Flagged": bool(c["Flags"]) or c["EV"] >= TOO_GOOD_EV,
        })
    cols = ["Confidence", "Tier", "Tipoff", "Market", "Game", "Player", "Team", "Recommended Play", "Venue", "Kind", "Price",
            "StrikeID", "Link", "Signal", "Fair %", "Est. Win %", "Est. EV %", "Units", "Liquidity ($)", "Books", "BreakEven",
            "Nudge", "FairSrc", "Model %", "EventID", "GameKey", "TipUTC", "Away", "Home", "Side", "Line", "PlayerKey", "PlayerID", "Flagged"]
    df = pd.DataFrame(rows, columns=cols)
    if df.empty:
        return df, df.copy(), len(game_keys)
    pool = df[(df["Kind"] == "book") & (df["Est. EV %"] >= f["parlay_edge"])].copy()
    df = df[(df["Kind"] == "px") | (df["Est. EV %"] >= f["min_edge_book"])]      # parlay-only legs stay off the singles board
    if df.empty:
        return df, pool.reset_index(drop=True), len(game_keys)
    # The same pick at several sportsbooks: show the one paying best.
    df = df.sort_values("Est. EV %", ascending=False).drop_duplicates(["Kind", "GameKey", "PlayerKey", "Market", "Line", "Side"])
    if not f.get("show_all", False):
        df = keep_best_per_player(df)
    df = df.sort_values(by=["Confidence", "Est. EV %"], ascending=False).reset_index(drop=True)
    return df, pool.reset_index(drop=True), len(game_keys)

def keep_best_per_player(df):
    """A player's shots, points and assists picks all ride on the same night going well, so they are
    one opinion counted three times. Keep his strongest pick on ProphetX and his strongest at the sportsbooks."""
    return df.sort_values(["Confidence", "Est. EV %"], ascending=False).drop_duplicates(["Kind", "GameKey", "PlayerKey"])

# --------------------------------- Parlays ---------------------------------
def _parlay_row(venue, combo):
    n = len(combo)
    hit = math.prod(l["Fair %"] / 100.0 for l in combo)
    mult = round(math.prod(american_to_decimal(l["Price"]) for l in combo), 2)
    score = round(100.0 * math.prod(l["Confidence"] / 100.0 for l in combo), 1)
    hi, so = 100.0 * 0.60 ** n, 100.0 * 0.53 ** n      # every leg High / every leg Solid, on average
    return {
        "key": f"P{n}|{venue}|" + "|".join(sorted(f"{l['GameKey']}:{l['PlayerKey']}:{l['Market']}:{l['Side']}" for l in combo)),
        "venue": venue, "comp_conf": score, "hit_pct": round(hit * 100.0, 1),
        "ev_pct": round((hit * mult - 1.0) * 100.0, 1),
        "tier": "🟢 High" if score >= hi else "🟡 Solid" if score >= so else "⚪ Lean",
        "mult": mult, "odds": decimal_to_american_int(mult), "legs": tuple(combo),
        "same_game": len({l["GameKey"] for l in combo}) < n,
    }

def _parlay_pool(pool, band=None, sog_only=False):
    """The legs a parlay may use: no ⚠️ picks, optionally shots on goal only and within a win-chance range."""
    if pool is None or pool.empty:
        return pool
    d = pool[~pool["Flagged"]]
    if sog_only:
        d = d[d["Market"] == "Shots on goal"]
    if band:
        d = d[(d["Fair %"] >= band[0]) & (d["Fair %"] <= band[1])]
    return d

def _parlay_legs(grp):
    """One leg per player at one book: his most likely side, best first."""
    return grp.sort_values(["Fair %", "Est. EV %"], ascending=False).drop_duplicates(["GameKey", "PlayerKey"]).to_dict("records")

def build_parlays(pool, num_legs, unique_only=True, same_game=False, band=None, sog_only=False, max_pool=14, top_n=25):
    """Sportsbook parlays: every leg at the same book (that is how a parlay is placed), one leg per player,
    ranked by the chance the whole parlay wins. Legs come from different games unless `same_game` is on,
    which allows up to SAME_GAME_CAP players from one game. Up to three legs, every combination is tried.
    Longer parlays are built by taking the most likely legs in order, which gives the most likely parlay."""
    pool = _parlay_pool(pool, band, sog_only)
    if pool is None or pool.empty:
        return []
    cap = SAME_GAME_CAP if same_game else 1
    out = []
    for venue, grp in pool.groupby("Venue"):
        legs = _parlay_legs(grp)
        if num_legs <= 3:
            for combo in itertools.combinations(legs[:max_pool], num_legs):
                games = [l["GameKey"] for l in combo]
                if max(games.count(g) for g in games) <= cap:
                    out.append(_parlay_row(venue, combo))
            continue
        # Longer parlays: most likely legs first. Later slates skip the best remaining leg(s), so they differ.
        remaining, tries = list(legs), 0
        while len(remaining) >= num_legs and tries < top_n:
            tries += 1
            combo, per_game = [], {}
            for l in remaining:
                if per_game.get(l["GameKey"], 0) < cap:
                    combo.append(l)
                    per_game[l["GameKey"]] = per_game.get(l["GameKey"], 0) + 1
                    if len(combo) == num_legs:
                        break
            if len(combo) < num_legs:
                break
            out.append(_parlay_row(venue, combo))
            used = {(l["GameKey"], l["PlayerKey"]) for l in combo}
            if unique_only:
                remaining = [l for l in remaining if (l["GameKey"], l["PlayerKey"]) not in used]
            else:
                drop = combo[-1]      # swap the weakest leg for the next one down
                remaining = [l for l in remaining if not (l["GameKey"] == drop["GameKey"] and l["PlayerKey"] == drop["PlayerKey"])]
    out.sort(key=lambda p: (p["hit_pct"], p["ev_pct"]), reverse=True)      # most likely to win first
    if unique_only and num_legs <= 3:
        unique, used = [], {}
        for p in out:
            seen = used.setdefault(p["venue"], set())
            players = {(l["GameKey"], l["PlayerKey"]) for l in p["legs"]}
            if seen.isdisjoint(players):
                unique.append(p)
                seen.update(players)
        return unique[:top_n]
    return out[:top_n]

def fit_width(values, header, extra_chars=0, min_px=46, max_px=460):
    """Pixel width that fits a column's longest value and its header (what a spreadsheet's
    auto-fit does). Emoji count double. `extra_chars` allows for units the table adds, like "pts"."""
    def chars(x):
        t = str(x)
        return len(t) + sum(1 for ch in t if ord(ch) > 0x2000)
    longest = max([chars(header) + 2] + [chars(v) + extra_chars for v in values])
    return int(min(max_px, max(min_px, longest * 6.1 + 16)))

def table_height(n_rows, max_px=640):
    return int(min(max_px, 40 + 35 * max(n_rows, 1)))

def sync_ticks(keys, ticked):
    """Copy the ✅ column of a picks table into this viewer's checked-off list."""
    locked = st.session_state["locked_keys"]
    new_locked = (locked - set(keys)) | {k for k, v in zip(keys, ticked) if bool(v)}
    if new_locked != locked:
        st.session_state["locked_keys"] = new_locked
        st.rerun()   # so the "Checked off" count in the header updates straight away

def max_parlay_legs(pool, same_game=False, band=None, sog_only=False):
    """The most legs one parlay can have tonight at a single book: one per game, or up to
    SAME_GAME_CAP players per game when same-game legs are allowed."""
    clean = _parlay_pool(pool, band, sog_only)
    if clean is None or clean.empty:
        return 0
    if not same_game:
        return int(clean.groupby("Venue")["GameKey"].nunique().max())
    per_game = clean.drop_duplicates(["Venue", "GameKey", "PlayerKey"]).groupby(["Venue", "GameKey"]).size().clip(upper=SAME_GAME_CAP)
    return int(per_game.groupby("Venue").sum().max())

def render_parlay_tab(pool, unique_only, same_game=False, tab_prefix="par"):
    with st.container(key=f"sub_{tab_prefix}"):
        c_style, c_sog = st.columns([0.7, 0.3], vertical_alignment="center")
        with c_style:
            style = st.radio("Leg style", list(PARLAY_STYLES), horizontal=True, key="parlay_style",
                             help="Safest legs: each leg wins 75% or more of the time, so the parlay hits most often and pays least. "
                                  "Balanced: 60-80% legs. Bigger payout: 45-65% legs, which rarely all win.")
        with c_sog:
            sog_only = st.toggle("Shots on goal only", value=True, key="parlay_sog_only")
        band = PARLAY_STYLES[style]
        most = max_parlay_legs(pool, same_game, band, sog_only)
        if most < 2:
            st.info(f"Not enough {BOOK_LABEL} legs for a \"{style}\" parlay right now. Try another leg style, lower the "
                    "\"parlay legs\" edge in the sidebar, or tap Refresh closer to game time.")
            return
        if most == 2:
            num_legs = 2
            st.markdown("**Legs: 2** (only two games have picks at the same book right now)")
        else:
            st.session_state["parlay_legs"] = min(max(int(st.session_state.get("parlay_legs", 2)), 2), most)
            num_legs = st.slider("Number of legs", 2, most, key="parlay_legs",
                                 help=f"Up to {most} tonight: every leg is at the same sportsbook, one leg per player"
                                      + (f", at most {SAME_GAME_CAP} players from one game." if same_game else ", one leg per game."))
        parlays = build_parlays(pool, num_legs, unique_only=unique_only, same_game=same_game, band=band, sog_only=sog_only)
        st.caption(
            f"{num_legs}-leg parlays for {BOOK_LABEL if len(BRO_BOOKS) == 1 else 'the sportsbooks'}, ranked by the chance they win. One leg per player, "
            f"each priced no worse than {st.session_state.get('parlay_edge', DEFAULTS['parlay_edge']):g}% against fair. Skips ⚠️ picks. "
            "**Pays** is the legs' prices multiplied together. Tick ✅ once you've placed one. The legs of any parlay are listed under the table."
        )
        if any(p["same_game"] for p in parlays):
            st.caption("🔁 marks a parlay with two or more players from the same game. The book prices those its own way, "
                       "so **Pays** is only an estimate for them: go by the number on the bet slip.")
        if num_legs >= 4 and parlays:
            best = parlays[0]["hit_pct"]
            st.caption(f"⚠️ A {num_legs}-leg parlay needs every leg to win. The best one here hits about {best:.1f}% of the time, "
                       f"roughly 1 night in {max(1, round(100.0 / max(best, 0.1)))}.")
        books = sorted({p["venue"] for p in parlays})
        pick_book = st.radio("Sportsbook", ["All"] + books, horizontal=True, key=f"{tab_prefix}_book", label_visibility="collapsed") if len(books) > 1 else "All"
    if pick_book != "All":
        parlays = [p for p in parlays if p["venue"] == pick_book]
    if not parlays:
        st.info(f"No {num_legs}-leg parlays right now. Try fewer legs.")
        return
    keys, rows = [p["key"] for p in parlays], []
    adopt_saved_marks(keys)
    locked = st.session_state["locked_keys"]
    wide = num_legs <= 3       # short parlays fit across the row; longer ones are listed underneath instead
    for n, p in enumerate(parlays, 1):
        row = {
            "✅": p["key"] in locked, "#": n, "Book": p["venue"] + (" 🔁" if p["same_game"] else ""), "Hit chance %": p["hit_pct"], "Est. edge %": p["ev_pct"],
            "Odds": int(p["odds"]), "Pays (x)": p["mult"], "Score": p["comp_conf"], "Tier": p["tier"],
        }
        tips = [parse_tipoff(l["TipUTC"]) for l in p["legs"]]
        row["First start"] = min(t for t in tips if t).replace(tzinfo=None) if any(tips) else None
        if wide:
            for i, l in enumerate(p["legs"], 1):
                row[f"Leg {i}"] = f"[{l['Market']}] {l['Recommended Play']} — {l['Game']}"
        rows.append(row)
    view = pd.DataFrame(rows)
    cfg = {
        "✅": st.column_config.CheckboxColumn("✅", help="Tick when you've placed it", width=46),
        "#": st.column_config.NumberColumn("#", format="%d", width=40, help="Parlay number: pick it in the box below the table to see its legs"),
        "Book": st.column_config.TextColumn("Book", width=fit_width(view["Book"], "Book")),
        "Est. edge %": st.column_config.NumberColumn("Est. edge", format="%+.1f%%", width=fit_width(view["Est. edge %"], "Est. edge", 2), help="Expected profit per $100 staked"),
        "Hit chance %": st.column_config.NumberColumn("Hit chance", format="%.1f%%", width=fit_width(view["Hit chance %"], "Hit chance", 1)),
        "Odds": st.column_config.NumberColumn("Odds", format="%+d", width=fit_width(view["Odds"], "Odds", 1)),
        "Pays (x)": st.column_config.NumberColumn("Pays", format="%.2fx", width=fit_width(view["Pays (x)"], "Pays", 1)),
        "Score": st.column_config.NumberColumn("Score", format="%.1f", width=fit_width(view["Score"], "Score"), help="The legs' confidence scores multiplied together"),
        "Tier": st.column_config.TextColumn("Tier", width=fit_width(view["Tier"], "Tier")),
        "First start": st.column_config.DatetimeColumn("First start", format="ddd h:mm a", width=fit_width(["Wed 12:00 pm"], "First start")),
    }
    if wide:
        cfg.update({f"Leg {i}": st.column_config.TextColumn(f"Leg {i}", width=fit_width(view[f"Leg {i}"], f"Leg {i}")) for i in range(1, num_legs + 1)})
    edited = st.data_editor(
        view, key=f"tbl_{tab_prefix}_{num_legs}_{style}_{sog_only}_{st.session_state.get('tbl_nonce', 0)}", hide_index=True, use_container_width=True,
        height=table_height(len(view)), column_config=cfg, disabled=[c for c in view.columns if c != "✅"],
    )
    sync_ticks(keys, edited["✅"])
    # The legs of one parlay, stacked one per row, so a long parlay reads top to bottom with no sideways scrolling.
    labels = [f"#{n}: hits about {p['hit_pct']:.1f}%, pays {p['mult']:.2f}x" + (" 🔁" if p["same_game"] else "") for n, p in enumerate(parlays, 1)]
    pick = st.selectbox("Show the legs of parlay", range(len(parlays)), format_func=lambda i: labels[i],
                        key=f"legs_of_{tab_prefix}_{num_legs}_{style}_{sog_only}")
    chosen = parlays[min(int(pick or 0), len(parlays) - 1)]
    leg_rows = []
    for i, l in enumerate(chosen["legs"], 1):
        t = parse_tipoff(l["TipUTC"])
        leg_rows.append({"Leg": i, "Pick": f"[{l['Market']}] {l['Recommended Play']}", "Game": l["Game"],
                         "Starts": t.replace(tzinfo=None) if t else None, "Fair chance %": l["Fair %"], "Edge %": l["Est. EV %"]})
    legs_view = pd.DataFrame(leg_rows)
    st.dataframe(
        legs_view, hide_index=True, use_container_width=True, height=table_height(len(legs_view)),
        column_config={
            "Leg": st.column_config.NumberColumn("Leg", format="%d", width=46),
            "Pick": st.column_config.TextColumn("Pick", width=fit_width(legs_view["Pick"], "Pick")),
            "Game": st.column_config.TextColumn("Game", width=fit_width(legs_view["Game"], "Game")),
            "Starts": st.column_config.DatetimeColumn("Starts", format="ddd h:mm a", width=fit_width(["Wed 12:00 pm"], "Starts")),
            "Fair chance %": st.column_config.NumberColumn("Fair chance", format="%.1f%%", help="The chance this leg wins"),
            "Edge %": st.column_config.NumberColumn("Edge", format="%+.1f%%", help="How this leg's price compares with fair"),
        },
    )

# ------------------------------ Order execution ------------------------------
def pick_key(r):
    return f"S|{r['Kind']}|{r['GameKey']}|{r['PlayerKey']}|{r['Market']}|{r['Side']}"

def make_external_id(row, prefix=ORDER_PREFIX, allow_repeat=False):
    """Same play + same day = same ID on every device and after every restart, so
    ProphetX itself rejects an accidental second order."""
    day = datetime.now(MST).strftime("%Y%m%d")
    digest = hashlib.sha1(f"{day}|{row['GameKey']}|{row['PlayerKey']}|{row['Market']}|{row['Side']}".encode()).hexdigest()[:16]
    suffix = f"-r{int(time.time())}" if allow_repeat else ""
    return f"{prefix}{day}-{digest}{suffix}"

def px_current_price(event_id, strike_id):
    """Fresh top-of-book price for one strike_id, or None if it is gone."""
    r = px_request("GET", "/v4/mm/get_multiple_markets", params={"event_ids": str(event_id), "get_all_market": "true"})
    if r is None or r.status_code != 200:
        return None
    data = r.json().get("data", {})
    ev = data.get(str(event_id), []) if isinstance(data, dict) else []
    if isinstance(ev, dict):
        ev = ev.get("markets", [])
    for m in ev or []:
        for s in m.get("market_strikes", []) or []:
            for side in s.get("selections", []) or []:
                if side and str(side[0].get("strike_id") or side[0].get("line_id") or "") == str(strike_id):
                    return side[0].get("price")
    return None

def _order_checks(row, snapshot_utc, dry_run, lead_min=0):
    if row.get("Kind") != "px":
        return "Sportsbook picks are placed by hand at the book. Only ProphetX picks can be ordered from here."
    if not row.get("StrikeID") or not row.get("EventID"):
        return "Missing strike_id from ProphetX market payload."
    tip = parse_tipoff(row["TipUTC"])
    if tip is None or tip <= datetime.now(MST) + timedelta(minutes=lead_min):
        return "This game has already started. Refresh the slate." if not lead_min else \
            f"Too close to puck drop to post a limit order (it would be cancelled within {lead_min} minutes)."
    age_min = (datetime.now(timezone.utc) - datetime.fromisoformat(snapshot_utc)).total_seconds() / 60.0
    if not dry_run and age_min > MAX_QUOTE_AGE_MIN:
        return f"Board is {age_min:.0f} min old. Refresh the slate before placing live orders."
    return ""

def px_place_order(row, stake, snapshot_utc, dry_run=True, allow_repeat=False):
    problem = _order_checks(row, snapshot_utc, dry_run)
    if problem:
        return False, problem
    strike_id, price = row["StrikeID"], int(row["Price"])
    external_id = make_external_id(row, ORDER_PREFIX, allow_repeat)
    if dry_run:
        return True, f"🧪 DRY RUN OK: ${stake:.2f} @ {price:+d} (ID: {external_id})"
    try:
        live_price = px_current_price(row["EventID"], strike_id)
    except Exception as ex:
        return False, f"Could not re-check the price: {ex}"
    if live_price is None:
        return False, "That line is no longer offered. Refresh the slate."
    if american_to_decimal(live_price) < american_to_decimal(price) - 1e-9:
        return False, f"Price moved against you ({price:+d} → {int(live_price):+d}). Refresh the slate."
    payload = {
        "external_id": external_id, "strike_id": strike_id, "price": price,
        "quantity": round(float(stake), 2),
        # Without this the order is a resting limit order that sits on the book
        # (possibly past puck drop) if nobody is offering your price any more.
        "order_strategy": "fillOrKill",
    }
    try:
        r = px_request("POST", "/v4/mm/submit_order", retries=1, json=payload)
    except Exception as ex:
        return False, f"Request failed ({ex}). Check Open Orders in ProphetX before retrying; the duplicate guard will block a second copy."
    body = r.text or ""
    if r.status_code in (200, 201):
        order_id = ""
        try:
            order_id = str(((r.json().get("data") or {}).get("order") or {}).get("id") or "")
        except ValueError:
            pass
        return True, (
            f"✅ Order sent: ${stake:.2f} @ {price:+d} (fill-or-kill, order {order_id or 'id n/a'}). "
            "Any unmatched part cancels itself in a few seconds. Confirm the fill in ProphetX."
        )
    if "order_external_id_existed" in body:
        return False, "Already ordered today (duplicate blocked). Turn on 'Allow repeat order' to place it again on purpose."
    return False, f"ProphetX rejected ({r.status_code}): {body[:160]}"

def limit_margin():
    """How many points better than fair Admin wants limit orders posted at (falls back to LIMIT_MARGIN)."""
    try:
        v = float(st.session_state.get("trade_limit_margin", LIMIT_MARGIN))
    except (TypeError, ValueError):
        return LIMIT_MARGIN
    return round(v, 1) if LIMIT_MARGIN_RANGE[0] - 1e-9 <= v <= LIMIT_MARGIN_RANGE[1] + 1e-9 else LIMIT_MARGIN

def px_place_limit(row, stake, snapshot_utc, dry_run=True, allow_repeat=False):
    """Post a resting order at a price better than fair instead of taking the price on offer. It only fills
    if someone takes the other side, and stays open until it is filled or cancelled."""
    problem = _order_checks(row, snapshot_utc, dry_run, lead_min=LIMIT_CANCEL_MIN)
    if problem:
        return False, problem
    limit_price = limit_price_for(float(row["Fair %"]) / 100.0, limit_margin())
    if american_to_decimal(int(row["Price"])) >= american_to_decimal(limit_price) - 1e-9:
        # The market already pays the asked price or better: just take it.
        ok, msg = px_place_order(row, stake, snapshot_utc, dry_run=dry_run, allow_repeat=allow_repeat)
        return ok, f"The price on offer is already {limit_price:+d} or better, so this was sent as a normal order. {msg}"
    external_id = make_external_id(row, LIMIT_PREFIX, allow_repeat)
    if dry_run:
        return True, f"🧪 DRY RUN OK: would post ${stake:.2f} at {limit_price:+d}, resting until filled or cancelled (ID: {external_id})"
    payload = {
        "external_id": external_id, "strike_id": row["StrikeID"], "price": limit_price,
        "quantity": round(float(stake), 2),
        "order_strategy": "ALO",   # post-only: it can rest on the book but never takes a worse-than-asked fill
    }
    try:
        r = px_request("POST", "/v4/mm/submit_order", retries=1, json=payload)
    except Exception as ex:
        return False, f"Request failed ({ex}). Check Open Orders in ProphetX before retrying; the duplicate guard will block a second copy."
    body = r.text or ""
    if r.status_code in (200, 201):
        px_open_limit_orders.clear()
        return True, (f"📌 Posted: ${stake:.2f} at {limit_price:+d}. It fills only if someone takes the other side. "
                      f"It is cancelled {LIMIT_CANCEL_MIN} min before puck drop if this app is open with Admin unlocked; otherwise the cloud job or you cancel it.")
    if "order_external_id_existed" in body:
        return False, "A limit order for this pick was already posted today (duplicate blocked)."
    return False, f"ProphetX rejected the limit order ({r.status_code}): {body[:160]}"

@st.cache_data(ttl=60, show_spinner=False)
def px_get_balance():
    try:
        r = px_request("GET", "/v4/mm/get_balance")
        if r.status_code == 200:
            data = r.json().get("data", {})
            for k in ("balance", "available_balance", "cash_balance"):
                if data.get(k) is not None:
                    return data[k]
    except Exception:
        pass
    return None

@st.cache_data(ttl=45, show_spinner=False)
def px_open_limit_orders():
    """This app's limit orders that are still resting on ProphetX. Returns (orders, problem)."""
    now = int(time.time())
    try:
        r = px_request("GET", "/v4/mm/get_order_history", params={"from": now - 3 * 86400, "to": now, "limit": 1000})
    except Exception as ex:
        return [], f"Couldn't check open limit orders ({type(ex).__name__})."
    if r is None or r.status_code != 200:
        return [], f"Couldn't check open limit orders (ProphetX returned {getattr(r, 'status_code', 'no response')})."
    out = []
    for o in ((r.json() or {}).get("data") or {}).get("orders") or []:
        if not str(o.get("external_id") or "").startswith(LIMIT_PREFIX):
            continue
        if str(o.get("status") or "").lower() not in ("open", "inactive"):
            continue
        if str(o.get("matching_status") or "").lower() == "fully_matched":
            continue
        out.append(o)
    return out, ""

def px_cancel_order(order):
    try:
        r = px_request("POST", "/v4/mm/cancel_order", retries=1,
                       json={"order_id": order.get("order_id") or order.get("id"), "external_id": order.get("external_id")})
        return r is not None and r.status_code in (200, 201), (r.text or "")[:120] if r is not None else "no response"
    except Exception as ex:
        return False, str(ex)[:120]

def sweep_limit_orders(games, now_mst, cancel_all=False):
    """Cancel this app's open limit orders whose game is about to start (or all of them).
    Returns (number cancelled, list of problems, orders still open)."""
    orders, problem = px_open_limit_orders()
    tip_by_eid = {g["eid"]: parse_tipoff(g["tip_utc"]) for g in games if g.get("eid")}
    cancelled, problems, still_open = 0, ([problem] if problem else []), []
    for o in orders:
        tip = tip_by_eid.get(str(o.get("sport_event_id") or ""))
        due = cancel_all or tip is None or tip <= now_mst + timedelta(minutes=LIMIT_CANCEL_MIN)
        if not due:
            still_open.append(o)
            continue
        ok, why = px_cancel_order(o)
        if ok:
            cancelled += 1
        else:
            problems.append(f"Could not cancel order {o.get('order_id') or o.get('id')}: {why}")
            still_open.append(o)
    if cancelled:
        px_open_limit_orders.clear()
    return cancelled, problems, still_open

@st.cache_resource
def _pin_guard():
    return {"fails": 0, "locked_until": 0.0}

def check_admin_pin(pin_in):
    """Constant-time compare plus an app-wide lockout so the PIN can't be guessed
    by opening new browser tabs."""
    guard = _pin_guard()
    if time.time() < guard["locked_until"]:
        return False, f"Too many wrong PINs. Try again in {int((guard['locked_until'] - time.time()) / 60) + 1} min."
    admin_pin = get_secret("ADMIN_PIN")
    if admin_pin and hmac.compare_digest(str(pin_in).encode(), str(admin_pin).encode()):
        guard["fails"] = 0
        return True, ""
    guard["fails"] += 1
    if guard["fails"] >= PIN_MAX_FAILS:
        guard["locked_until"] = time.time() + PIN_LOCKOUT_SECONDS
        guard["fails"] = 0
    return False, "Invalid PIN"

def _make_normaliser(cols, numeric):
    def _norm(df):
        for c in cols:
            if c not in df.columns:
                df[c] = pd.NA
        for c in cols:
            if c in numeric:
                df[c] = pd.to_numeric(df[c], errors="coerce")
            else:
                df[c] = df[c].astype("string").fillna("")
        df["Units"] = df["Units"].fillna(0.0)
        return df[cols].reset_index(drop=True)
    return _norm

def _gh_api_headers(filename="history.csv"):
    token = get_secret("GITHUB_TOKEN")
    if not token:
        return None, None
    user = get_secret("GITHUB_USER")
    repo = get_secret("GITHUB_REPO") or "nhlprops"
    url = f"https://api.github.com/repos/{user}/{repo}/contents/{filename}"
    return url, {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}

def github_save_problem():
    """Plain-English reason the record files can't be saved to GitHub, or "" when the setup looks right.
    Names the secret that is missing or wrong; never shows a value."""
    missing = [k for k in ("GITHUB_TOKEN", "GITHUB_USER") if not str(get_secret(k) or "").strip()]
    if missing:
        return ("The record can't be saved, so Strategy Results stays empty: " + " and ".join(missing)
                + " missing from the app's secrets (Streamlit > Settings > Secrets).")
    user, repo = str(get_secret("GITHUB_USER")).strip(), str(get_secret("GITHUB_REPO") or "nhlprops").strip()
    try:
        r = requests.get(f"https://api.github.com/repos/{user}/{repo}", timeout=12,
                         headers={"Authorization": f"Bearer {str(get_secret('GITHUB_TOKEN')).strip()}", "Accept": "application/vnd.github+json"})
    except Exception:
        return "GitHub couldn't be reached to save the record. It will retry on the next refresh."
    if r.status_code == 401:
        return "The record can't be saved: GitHub rejected GITHUB_TOKEN (wrong or expired). Make a new token and put it in the app's secrets."
    if r.status_code in (403, 404):
        return (f"The record can't be saved: GITHUB_TOKEN can't see the repo {user}/{repo}. Either the token wasn't given access to "
                "this repo, or GITHUB_USER / GITHUB_REPO in the app's secrets is misspelled.")
    if r.status_code == 200 and not ((r.json() or {}).get("permissions") or {}).get("push", False):
        return (f"The record can't be saved: GITHUB_TOKEN can read {user}/{repo} but not write to it. "
                "Give the token 'Contents: Read and write' on this repo.")
    return ""

def load_csv_github(filename, normalise):
    """Returns (df, sha, writable). `writable` is False whenever the GitHub copy
    could not be read, so a stale local copy can never be pushed over it."""
    url, headers = _gh_api_headers(filename)
    if url:
        try:
            r = requests.get(url, headers=headers, timeout=12)
            if r.status_code == 200:
                data = r.json()
                content = data.get("content") or ""
                if not content and data.get("git_url"):
                    # Files over 1 MB come back empty from the Contents API.
                    blob = requests.get(data["git_url"], headers=headers, timeout=20)
                    blob.raise_for_status()
                    content = blob.json().get("content") or ""
                raw = base64.b64decode(content).decode("utf-8")
                df = pd.read_csv(io.StringIO(raw), dtype={"PlayerID": str, "PlayerKey": str}) if raw.strip() else pd.DataFrame()
                return normalise(df), data.get("sha"), True
            if r.status_code == 404:
                return normalise(pd.DataFrame()), None, True
        except Exception:
            pass
    if os.path.exists(filename):
        try:
            return normalise(pd.read_csv(filename, dtype={"PlayerID": str, "PlayerKey": str})), None, False
        except Exception:
            pass
    return normalise(pd.DataFrame()), None, False

def save_csv_github(df, sha=None, filename="history.csv"):
    """Returns the HTTP status (0 on network error). 409/422 = someone else saved first."""
    url, headers = _gh_api_headers(filename)
    if not url:
        return 0
    payload = {
        "message": f"Web auto-sync {filename} ({datetime.now(MST).strftime('%Y-%m-%d %H:%M')})",
        "content": base64.b64encode(df.to_csv(index=False).encode("utf-8")).decode("utf-8"),
    }
    if sha:
        payload["sha"] = sha
    try:
        return requests.put(url, headers=headers, json=payload, timeout=15).status_code
    except Exception:
        return 0

def sync_csv(filename, normalise, update_fn, preloaded=None):
    """Read -> update -> write, retried from a fresh read when another viewer
    saved in between, so two people using the app at once can't drop rows.
    `update_fn(df)` must return (df, changed). Returns (df, problem_message)."""
    df = None
    for attempt in range(4):
        df, sha, writable = preloaded if preloaded is not None else load_csv_github(filename, normalise)
        preloaded = None
        df, changed = update_fn(df)
        if not changed:
            return df, ""
        if not writable:
            return df, f"Could not reach {filename} on GitHub, so nothing was saved this time."
        code = save_csv_github(df, sha, filename)
        if code in (200, 201):
            return df, ""
        if code in (409, 422):
            time.sleep(0.6 * (attempt + 1))
            continue
        return df, f"Saving {filename} failed (GitHub status {code}). It will retry on the next refresh."
    return df, f"Saving {filename} kept colliding with another viewer. It will retry on the next refresh."

def _parse_legs(text):
    try:
        legs = json.loads(text) if text else []
        return legs if isinstance(legs, list) else []
    except (ValueError, TypeError):
        return []

def _to_utc(v):
    """ProphetX timestamps arrive as Unix seconds / milliseconds / nanoseconds or ISO text."""
    if v in (None, "", 0):
        return None
    try:
        x = float(v)
        while x > 1e11:
            x /= 1000.0
        return datetime.fromtimestamp(x, tz=timezone.utc)
    except (TypeError, ValueError):
        t = parse_tipoff(v)
        return t.astimezone(timezone.utc) if t else None

@st.cache_data(ttl=600, show_spinner=False)
def px_fetch_orders(days_back=ORDER_HISTORY_DAYS):
    """Every order on the account for the last `days_back` days, read a week at a
    time (the API limits how wide one request can be). Returns (orders, problem)."""
    now, orders, problem = int(time.time()), {}, ""
    for start in range(0, days_back, 7):
        to_ts = now - start * 86400
        cursor = None
        for _ in range(25):
            params = {"from": to_ts - 7 * 86400, "to": to_ts, "limit": 1000}
            if cursor:
                params["next_cursor"] = cursor
            r = px_request("GET", "/v4/mm/get_order_history", params=params)
            if r is None or r.status_code != 200:
                problem = f"ProphetX order history returned {getattr(r, 'status_code', 'no response')}: {(getattr(r, 'text', '') or '')[:120]}"
                break
            data = (r.json() or {}).get("data") or {}
            for o in data.get("orders") or []:
                orders[str(o.get("order_id") or o.get("id") or len(orders))] = o
            cursor = data.get("next_cursor")
            if not cursor:
                break
        if problem:
            break
        time.sleep(0.25)
    return list(orders.values()), problem

# --------------------------------- History ---------------------------------
HIST_COLS = [
    "Date", "Tipoff", "Venue", "Kind", "Market", "Game", "Away", "Home", "Player", "PlayerID", "PlayerKey",
    "Recommended Play", "Side", "Line", "Price", "Fair", "FairSrc", "Model", "WinPct", "BreakEven", "Nudge", "Books",
    "Confidence", "Tier", "Edge", "Result", "Units", "Actual",
    "GameKey", "TipUTC", "Signal", "CloseFair", "CLV", "Role",
]
HIST_TEXT = ("Date", "Tipoff", "Venue", "Kind", "Market", "Game", "Away", "Home", "Player", "PlayerID", "PlayerKey",
             "Recommended Play", "Side", "Tier", "Result", "GameKey", "TipUTC", "Signal", "Role", "FairSrc")
GRADED = ["Win", "Loss", "Push"]

def _normalise_history(df):
    for c in HIST_COLS:
        if c not in df.columns:
            df[c] = pd.NA
    for c in HIST_TEXT:
        df[c] = df[c].astype("string").fillna("")
    df["PlayerID"] = df["PlayerID"].str.replace(r"\.0$", "", regex=True)
    for c in HIST_COLS:
        if c not in HIST_TEXT:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df["Units"] = df["Units"].fillna(0.0)
    return df[HIST_COLS + [c for c in df.columns if c not in HIST_COLS]]

PARLAY_COLS = ["Date", "Kind", "Venue", "ParlayID", "Label", "Legs", "Mult", "Score", "Tier", "HitPct", "TipUTC", "Result", "Units"]

_normalise_parlays = _make_normaliser(PARLAY_COLS, {"Mult", "Score", "HitPct", "Units"})

# ---- Grading from the NHL's own box scores ----
def _nhl_game_id(gkey):
    """NHL game number and whether it is final, for one of our game labels (date-AWAY@HOME)."""
    day = datetime.strptime(gkey[:8], "%Y%m%d").date()
    away, home = gkey[9:].split("@")
    for g in nhl_day_games(day.isoformat()):
        if g["away"] == away and g["home"] == home:
            return g["id"], g["state"] in ("OFF", "FINAL")
    return None, False

def fetch_box_scores(gkeys):
    """Final player stats for finished games: {game label: {player id: {sog, points, assists, saves, toi, name}}}."""
    out = {}
    for gkey in sorted(set(gkeys)):
        try:
            gid, final = _nhl_game_id(gkey)
            if not gid or not final:
                if gid and not final:
                    nhl_day_games.clear()     # so the next sync sees the game finish
                continue
            box = nhl_get(f"{NHL_WEB}/gamecenter/{gid}/boxscore")
        except Exception:
            continue
        if str(box.get("gameState") or "") not in ("OFF", "FINAL"):
            continue
        players = {}
        for side in ("awayTeam", "homeTeam"):
            grp = (box.get("playerByGameStats") or {}).get(side) or {}
            for kind in ("forwards", "defense", "goalies"):
                for p in grp.get(kind) or []:
                    if p.get("playerId") is None:
                        continue
                    players[str(int(p["playerId"]))] = {
                        "sog": p.get("sog"), "points": p.get("points"), "assists": p.get("assists"),
                        "saves": p.get("saves"), "goals": p.get("goals"), "blocks": p.get("blockedShots"),
                        "toi": _toi_min(p.get("toi")) or 0.0, "name": _txt(p.get("name")),
                    }
        if players:
            out[gkey] = players
    return out

def _ppp_from_log(pid, day):
    """Power-play points aren't in the box score, so read them from the player's game log for that date.
    Returns the number, or None if the log hasn't caught up yet (it is re-read on the next sync)."""
    try:
        pid = int(str(pid).replace(".0", ""))
    except (TypeError, ValueError):
        return None
    for attempt in range(2):
        for g in nhl_game_log(pid) or []:
            if str(g.get("gameDate") or "")[:10].replace("-", "") == day and g.get("powerPlayPoints") is not None:
                return float(g["powerPlayPoints"])
        _log_cache().pop(pid, None)      # the saved copy was from before the game: fetch a fresh one
    return None

def grade_prop(stat, side, line, pid, name, box, day=""):
    """('Win' / 'Loss' / 'Push' / 'Void', the player's number) once the game is final, else (None, None).
    A player with no ice time is Void: ProphetX returns the money and sportsbooks cancel the bet."""
    if box is None:
        return None, None
    p = box.get(str(pid).replace(".0", "")) if pid not in (None, "") else None
    if p is None and name:
        # No id was saved: fall back to "F. Lastname" as the box score prints it.
        toks = norm_person(name).split()
        want = f"{toks[0][0]} {toks[-1]}" if toks else ""
        hits = [v for v in box.values() if norm_person(v["name"]) == want]
        p = hits[0] if len(hits) == 1 else None
    if p is None or p["toi"] <= 0:
        return "Void", None
    if stat == "Power-play points":
        val = _ppp_from_log(pid, day)
        if val is None:
            return None, None      # not available yet: try again on the next sync
    else:
        val = p.get(STATS[stat][2])
        if val is None:
            return "Void", None
    val = float(val)
    diff = (val - line) if side == "Over" else (line - val)
    return ("Win" if diff > 1e-9 else "Loss" if diff < -1e-9 else "Push"), val

def _pending_game_keys(hist, parl, now_mst):
    keys = set()
    floor = (now_mst - timedelta(days=VOID_AFTER_DAYS + 1)).strftime("%Y%m%d")
    for gkey, tip in zip(hist.loc[hist["Result"] == "Pending", "GameKey"], hist.loc[hist["Result"] == "Pending", "TipUTC"]):
        t = parse_tipoff(tip)
        if gkey and t is not None and t <= now_mst and gkey[:8] >= floor:
            keys.add(gkey)
    for legs in parl.loc[parl["Result"] == "Pending", "Legs"]:
        for l in _parse_legs(legs):
            t = parse_tipoff(l.get("tip"))
            if l.get("gkey") and t is not None and t <= now_mst and l["gkey"][:8] >= floor:
                keys.add(l["gkey"])
    return keys

def _hist_key(kind, gkey, pkey, market):
    return f"{kind}|{gkey}|{pkey}|{market}"

def _apply_history_updates(hist, cands, official_df, all_df, boxes, now_mst):
    changed = False
    # Latest sportsbook consensus for every prop still on the board, to track the closing line.
    fair_now = {}
    for c in cands:
        fair_now[(c["Venue"], c["GameKey"], c["PlayerKey"], c["Market"], c["Line"], c["Side"])] = c["Fair"]

    for idx in hist.index[hist["Result"] == "Pending"]:
        row = hist.loc[idx]
        tip = parse_tipoff(row["TipUTC"]) if row["TipUTC"] else None
        # 1. Not started yet: remember the latest fair chance. The last one saved before
        #    puck drop stands in for the closing line.
        if tip and tip > now_mst:
            f_now = fair_now.get((row["Venue"], row["GameKey"], row["PlayerKey"], row["Market"], float(row["Line"]), row["Side"]))
            if f_now is not None and pd.notna(row["BreakEven"]):
                close = round(f_now * 100.0, 2)
                clv = round(close - float(row["BreakEven"]), 2)
                if not (pd.notna(row["CloseFair"]) and abs(float(row["CloseFair"]) - close) < 0.005):
                    hist.at[idx, "CloseFair"], hist.at[idx, "CLV"] = close, clv
                    changed = True
            continue
        # 2. Started: grade from the box score once the game is final.
        if pd.isna(row["Line"]) or pd.isna(row["Price"]):
            continue
        result, actual = grade_prop(row["Market"], row["Side"], float(row["Line"]), row["PlayerID"], row["Player"], boxes.get(row["GameKey"]), row["GameKey"][:8])
        if result:
            hist.at[idx, "Result"] = result
            hist.at[idx, "Actual"] = actual
            hist.at[idx, "Units"] = win_units(row["Price"], row["Kind"]) if result == "Win" else (-1.0 if result == "Loss" else 0.0)
            changed = True
            continue
        # 3. Never found a final (postponed / cancelled).
        if tip is not None and now_mst - tip > timedelta(days=VOID_AFTER_DAYS):
            hist.at[idx, "Result"], hist.at[idx, "Units"] = "Void", 0.0
            changed = True

    # 4. Log new plays: one row per player + stat + place (ProphetX or sportsbooks), ever. A player's
    #    strongest pick is Official; his other picks are logged as Shadow so they can be compared
    #    later without counting the same night twice.
    if official_df is not None and not official_df.empty:
        seen = set(_hist_key(k, g, p, m) for k, g, p, m in zip(hist["Kind"], hist["GameKey"], hist["PlayerKey"], hist["Market"]))
        counted = hist[hist["Role"] != "Shadow"]
        has_official = set(counted["Kind"] + "|" + counted["GameKey"] + "|" + counted["PlayerKey"])
        today_str = now_mst.strftime("%Y-%m-%d")
        new_rows = []
        batches = [(official_df, True)]
        if all_df is not None and not all_df.empty:
            batches.append((all_df, False))
        for frame, is_best in batches:
            for _, r in frame.iterrows():
                key = _hist_key(r["Kind"], r["GameKey"], r["PlayerKey"], r["Market"])
                if key in seen:
                    continue
                slot = f"{r['Kind']}|{r['GameKey']}|{r['PlayerKey']}"
                role = "Official" if is_best and slot not in has_official else "Shadow"
                new_rows.append({
                    "Date": today_str, "Tipoff": r["Tipoff"], "Venue": r["Venue"], "Kind": r["Kind"], "Market": r["Market"],
                    "Game": r["Game"], "Away": r["Away"], "Home": r["Home"], "Player": r["Player"],
                    "PlayerID": str(r["PlayerID"]), "PlayerKey": r["PlayerKey"],
                    "Recommended Play": r["Recommended Play"], "Side": r["Side"], "Line": r["Line"], "Price": int(r["Price"]),
                    "Fair": r["Fair %"], "FairSrc": r["FairSrc"], "Model": r["Model %"], "WinPct": r["Est. Win %"], "BreakEven": r["BreakEven"], "Nudge": r["Nudge"], "Books": r["Books"],
                    "Confidence": r["Confidence"], "Tier": r["Tier"], "Edge": r["Est. EV %"],
                    "Result": "Pending", "Units": 0.0, "Actual": pd.NA,
                    "GameKey": r["GameKey"], "TipUTC": r["TipUTC"], "Signal": r["Signal"],
                    "CloseFair": r["Fair %"], "CLV": round(float(r["Fair %"]) - float(r["BreakEven"]), 2), "Role": role,
                })
                seen.add(key)
                if role == "Official":
                    has_official.add(slot)
        if new_rows:
            hist = _normalise_history(pd.concat([hist, pd.DataFrame(new_rows)], ignore_index=True))
            changed = True
    return hist, changed

# ---- Parlays are stored as a list of "legs" and graded leg by leg ----
def leg_from_row(r):
    return {
        "gkey": r["GameKey"], "pid": str(r["PlayerID"]), "player": r["Player"], "market": r["Market"], "side": r["Side"],
        "line": float(r["Line"]), "price": int(r["Price"]), "tip": r["TipUTC"], "play": r["Recommended Play"], "game": r["Game"],
    }

def grade_leg(leg, boxes, now_mst):
    """'Win' / 'Loss' / 'Push' / 'Void', or None while the game is still to come."""
    tip = parse_tipoff(leg.get("tip"))
    if tip is None or tip > now_mst:
        return None
    result, _ = grade_prop(leg["market"], leg["side"], float(leg["line"]), leg.get("pid"), leg.get("player"), boxes.get(leg["gkey"]), leg["gkey"][:8])
    if result:
        return result
    return "Void" if now_mst - tip > timedelta(days=VOID_AFTER_DAYS) else None

def settle_legs(legs, boxes, now_mst):
    """One losing leg loses the bet. A pushed or cancelled leg drops out and the
    rest still pays. Returns (result, profit per unit staked) or (None, 0) if undecided."""
    results = [grade_leg(l, boxes, now_mst) for l in legs]
    if not results:
        return None, 0.0
    if "Loss" in results:
        return "Loss", -1.0
    if None in results:
        return None, 0.0
    won = [l for l, r in zip(legs, results) if r == "Win"]
    if not won:
        return "Push", 0.0
    return "Win", round(math.prod(american_to_decimal(l["price"]) for l in won) - 1.0, 3)

def _update_parlays(df, pool, boxes, now_mst):
    """Grade pending parlays, then log today's new ones. Each player goes into at most one
    logged 2-leg and one logged 3-leg parlay per sportsbook, so no result is counted twice."""
    changed = False
    for idx in df.index[df["Result"] == "Pending"]:
        result, per_unit = settle_legs(_parse_legs(df.at[idx, "Legs"]), boxes, now_mst)
        if result:
            df.at[idx, "Result"], df.at[idx, "Units"] = result, per_unit
            changed = True
    new_rows = []
    for n in LOGGED_PARLAYS:
        kind = f"{n}-Leg"
        used = {}
        for venue, legs in zip(df.loc[df["Kind"] == kind, "Venue"], df.loc[df["Kind"] == kind, "Legs"]):
            used.setdefault(venue, set()).update((l.get("gkey"), l.get("pid")) for l in _parse_legs(legs))
        long_slate = n >= 4
        for p in build_parlays(pool, n, unique_only=True, same_game=(long_slate and DEFAULTS["same_game"]),
                               band=PARLAY_STYLES[RECORD_STYLE] if long_slate else None, sog_only=long_slate)[: (1 if long_slate else 25)]:
            legs = [leg_from_row(l) for l in p["legs"]]
            ids = {(l["gkey"], l["pid"]) for l in legs}
            seen = used.setdefault(p["venue"], set())
            if seen & ids:
                continue
            seen |= ids
            new_rows.append({
                "Date": now_mst.strftime("%Y-%m-%d"), "Kind": kind, "Venue": p["venue"],
                "ParlayID": hashlib.sha1(p["key"].encode()).hexdigest()[:12],
                "Label": " + ".join(l["play"] for l in legs),
                "Legs": json.dumps(legs), "Mult": p["mult"], "Score": p["comp_conf"], "Tier": p["tier"],
                "HitPct": p["hit_pct"], "TipUTC": max(l["tip"] for l in legs), "Result": "Pending", "Units": 0.0,
            })
    if new_rows:
        df = _normalise_parlays(pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True))
        changed = True
    return df, changed

def sync_everything(cands):
    """Grades and saves the two record files: history.csv (strategy singles)
    and parlays.csv (strategy parlays)."""
    now_mst = datetime.now(MST)
    # Only plays that qualify under the DEFAULT filters are logged, so the track
    # record never depends on where a viewer happened to leave the sliders.
    base = {**DEFAULTS, "show_px": True}
    official_df, pool, _ = build_board(cands, base, now_mst)
    all_df, _, _ = build_board(cands, {**base, "show_all": True}, now_mst)

    pre_hist = load_csv_github("history.csv", _normalise_history)
    pre_parl = load_csv_github("parlays.csv", _normalise_parlays)
    boxes = fetch_box_scores(_pending_game_keys(pre_hist[0], pre_parl[0], now_mst))

    hist, m1 = sync_csv("history.csv", _normalise_history,
                        lambda d: _apply_history_updates(d, cands, official_df, all_df, boxes, now_mst), pre_hist)
    parl, m2 = sync_csv("parlays.csv", _normalise_parlays,
                        lambda d: _update_parlays(d, pool, boxes, now_mst), pre_parl)
    # Check the GitHub setup every time, not only when there is something to save, so a broken
    # setup is flagged the morning after as well. The reason names which secret to fix.
    problem = github_save_problem() or " ".join(m for m in (m1, m2) if m)
    return hist, parl, problem

def orders_to_frame(orders, hist, games):
    """Turn ProphetX orders into the table the performance page draws from.
    Money is in dollars: Stake = amount matched, Units = profit or loss after fees."""
    game_by_eid = {g["eid"]: f"{g['away']} @ {g['home']}" for g in games if g.get("eid")}
    nhl_eids = set(game_by_eid)
    rows = []
    for o in orders:
        try:
            filled = float(o.get("filled_quantity") or 0)
            if filled <= 0:
                continue  # never matched, so no money was at risk
            price = float(o.get("price") or 0)
            fee = abs(float(o.get("fee") or 0))
            profit = float(o.get("profit") or 0)
            outcome = str(o.get("winning_status") or "").lower()
            if outcome in ("profit", "manually_won"):
                if profit <= 0 and price:
                    profit = filled * (american_to_decimal(price) - 1.0)
                result, pnl = "Win", profit - fee
            elif outcome in ("loss", "manually_lost"):
                result, pnl = "Loss", -filled - fee
            elif outcome in ("push", "draw", "no_result"):
                result, pnl = "Push", 0.0
            else:
                result, pnl = "Pending", 0.0
            eid = str(o.get("sport_event_id") or "")
            ext = str(o.get("external_id") or "")
            ours = ext.startswith(ORDER_PREFIX) or ext.startswith(LIMIT_PREFIX)
            strike = o.get("strike")
            placed = _to_utc(o.get("created_at"))
            settled = _to_utc(o.get("settled_at")) or placed
            line_txt = f" · line {float(strike):g}" if strike not in (None, "") else ""
            rows.append({
                "Date": placed.astimezone(MST).strftime("%Y-%m-%d") if placed else "",
                "TipUTC": settled.isoformat() if settled else "",
                "Kind": "Order", "Type": ("Limit order" if ext.startswith(LIMIT_PREFIX) else "Took the price") if ours else "Other bets",
                "Tier": None, "CLV": None,
                "Label": f"{game_by_eid.get(eid, 'Event ' + eid)}{line_txt} @ {int(price):+d}",
                "OnDashboard": ours or eid in nhl_eids,
                "Stake": round(filled, 2), "Fee": round(fee, 2), "Result": result, "Units": round(pnl, 2),
            })
        except (TypeError, ValueError):
            continue
    cols = ["Date", "TipUTC", "Kind", "Type", "Tier", "CLV", "Label", "OnDashboard", "Stake", "Fee", "Result", "Units"]
    return pd.DataFrame(rows, columns=cols)


# --------------------------------- Charts ---------------------------------
TIER_ORDER = ["🟢 High", "🟡 Solid", "⚪ Lean"]

def _chart_theme():
    """Colours stepped for the viewer's light or dark theme."""
    dark = False
    try:
        dark = st.context.theme.type == "dark"
    except Exception:
        try:
            dark = st.get_option("theme.base") == "dark"
        except Exception:
            pass
    return {
        "brand": "#ff9a2e" if dark else "#e8730a",       # flame orange
        "good": "#0aac23", "bad": "#eb6263" if dark else "#dc3c3d",
        "line": "#338ced" if dark else "#257de0",
        "muted": "#9c9c9c" if dark else "#666666",
        "markets": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23"] if dark
                   else ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"],
    }

def chart_bankroll(daily, th, money=False):
    what = "dollars" if money else "units"
    """Running total of units over time, starting from zero."""
    start = pd.DataFrame([{"Day": daily["Day"].min() - pd.Timedelta(days=1), "Units": 0.0, "CumUnits": 0.0, "Record": "start"}])
    d = pd.concat([start, daily], ignore_index=True)
    x = alt.X("Day:T", axis=alt.Axis(format="%b %-d", grid=False, title=None, labelFlush=True))
    y = alt.Y("CumUnits:Q", title=f"Net {what}", axis=alt.Axis(format="+.1f", tickCount=5))
    tips = [alt.Tooltip("Day:T", title="Day", format="%a %b %-d"), alt.Tooltip("CumUnits:Q", title=f"Running total ({what})", format="+.2f"),
            alt.Tooltip("Units:Q", title=f"That day ({what})", format="+.2f"), alt.Tooltip("Record:N", title="That day W-L-P")]
    area = alt.Chart(d).mark_area(
        interpolate="monotone",
        line={"color": th["brand"], "strokeWidth": 2.5},
        color=alt.Gradient(gradient="linear", x1=1, x2=1, y1=1, y2=0, stops=[
            alt.GradientStop(color=th["brand"] + "05", offset=0), alt.GradientStop(color=th["brand"] + "66", offset=1)]),
    ).encode(x=x, y=y)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color=th["muted"]).encode(y="y:Q")
    dots = alt.Chart(d).mark_circle(size=70 if len(d) <= 45 else 18, color=th["brand"], opacity=1).encode(x=x, y=y, tooltip=tips)
    last = alt.Chart(d.tail(1)).mark_text(align="left", dx=8, fontWeight="bold", fontSize=13).encode(
        x=x, y=y, text=alt.Text("CumUnits:Q", format="+.2f"))
    hover = alt.Chart(d).mark_rule(strokeWidth=12, opacity=0.001).encode(x=x, tooltip=tips)
    return (zero + area + hover + dots + last).properties(height=320, padding={"right": 46, "left": 5, "top": 8, "bottom": 5})

def chart_bankroll_by_market(g, th, col="Market", order=None, money=False):
    order = order or MARKET_ORDER
    what = "dollars" if money else "units"
    days = pd.date_range(g["Day"].min() - pd.Timedelta(days=1), g["Day"].max(), freq="D")
    piv = g.pivot_table(index="Day", columns=col, values="Units", aggfunc="sum").reindex(days).fillna(0.0).cumsum()
    long = piv.rename_axis("Day").reset_index().melt("Day", var_name="Market", value_name="CumUnits")
    present = [m for m in order if m in piv.columns]
    colors = [th["markets"][order.index(m) % len(th["markets"])] for m in present]   # colour follows the bet type, never its rank
    x = alt.X("Day:T", axis=alt.Axis(format="%b %-d", grid=False, title=None, labelFlush=True))
    y = alt.Y("CumUnits:Q", title=f"Net {what}", axis=alt.Axis(format="+.1f", tickCount=5))
    color = alt.Color("Market:N", scale=alt.Scale(domain=present, range=colors), legend=alt.Legend(orient="top", title=None))
    tips = [alt.Tooltip("Day:T", title="Day", format="%a %b %-d"), "Market:N", alt.Tooltip("CumUnits:Q", title=f"Running total ({what})", format="+.2f")]
    lines = alt.Chart(long).mark_line(strokeWidth=2, interpolate="monotone").encode(x=x, y=y, color=color)
    dots = alt.Chart(long).mark_circle(size=60 if len(days) <= 45 else 14, opacity=1).encode(x=x, y=y, color=color, tooltip=tips)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color=th["muted"]).encode(y="y:Q")
    return (zero + lines + dots).properties(height=320)

def chart_daily(daily, th, money=False):
    what = "Dollars" if money else "Units"
    d = daily.assign(Dir=daily["Units"].map(lambda u: "Up day" if u >= 0 else "Down day"))
    bars = alt.Chart(d).mark_bar(cornerRadiusEnd=4, **({"size": 30} if len(d) < 10 else {})).encode(
        x=alt.X("yearmonthdate(Day):T", axis=alt.Axis(format="%b %-d", grid=False, title=None), scale=alt.Scale(paddingInner=0.25)),
        y=alt.Y("Units:Q", title=f"{what} that day", axis=alt.Axis(format="+.1f", tickCount=5)),
        color=alt.Color("Dir:N", scale=alt.Scale(domain=["Up day", "Down day"], range=[th["good"], th["bad"]]), legend=None),
        tooltip=[alt.Tooltip("Day:T", title="Day", format="%a %b %-d"), alt.Tooltip("Units:Q", title=what, format="+.2f"),
                 alt.Tooltip("Record:N", title="W-L-P"), alt.Tooltip("Dir:N", title="Result")],
    )
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=th["muted"]).encode(y="y:Q")
    return (bars + zero).properties(height=260)

def chart_win_trend(daily, breakeven_pct, th):
    """Win rate over a trailing 7-day window, against the break-even line."""
    days = pd.date_range(daily["Day"].min(), daily["Day"].max(), freq="D")
    d = daily.set_index("Day")[["Wins", "Losses"]].reindex(days).fillna(0).rolling(7, min_periods=1).sum()
    d["Decided"] = d["Wins"] + d["Losses"]
    d = d[d["Decided"] > 0].rename_axis("Day").reset_index()
    d["WinPct"] = (d["Wins"] / d["Decided"] * 100).round(1)
    x = alt.X("Day:T", axis=alt.Axis(format="%b %-d", grid=False, title=None, labelFlush=True))
    ref = breakeven_pct if breakeven_pct is not None else float(d["WinPct"].mean())
    lo, hi = min(d["WinPct"].min(), ref) - 5, max(d["WinPct"].max(), ref) + 5
    y = alt.Y("WinPct:Q", title="Win %", scale=alt.Scale(domain=[max(0, lo), min(100, hi)], zero=False, nice=False), axis=alt.Axis(tickCount=5))
    tips = [alt.Tooltip("Day:T", title="7 days ending", format="%a %b %-d"), alt.Tooltip("WinPct:Q", title="Win %"),
            alt.Tooltip("Wins:Q", title="Wins"), alt.Tooltip("Losses:Q", title="Losses")]
    line = alt.Chart(d).mark_line(strokeWidth=2, color=th["line"], interpolate="monotone").encode(x=x, y=y)
    dots = alt.Chart(d).mark_circle(size=60 if len(d) <= 45 else 14, color=th["line"], opacity=1).encode(x=x, y=y, tooltip=tips)
    if breakeven_pct is None:
        return (line + dots).properties(height=260)
    be = pd.DataFrame({"y": [breakeven_pct]})
    rule = alt.Chart(be).mark_rule(strokeDash=[4, 4], color=th["muted"]).encode(y="y:Q")
    return (rule + line + dots).properties(height=260)

def chart_by_market(by_mkt, th, order=None, money=False):
    order = order or MARKET_ORDER
    d = by_mkt.assign(Dir=by_mkt["Units"].map(lambda u: "Up" if u >= 0 else "Down"),
                      Label=by_mkt["Units"].map(lambda u: (f"{'+' if u >= 0 else '-'}${abs(u):,.2f}" if money else f"{u:+.2f}u")))
    y = alt.Y("Market:N", sort=order, title=None, axis=alt.Axis(labelLimit=120))
    span = max(abs(d["Units"].min()), abs(d["Units"].max()), 0.5) * 1.35   # room for the value labels
    x = alt.X("Units:Q", title="Net dollars" if money else "Net units", scale=alt.Scale(domain=[-span if d["Units"].min() < 0 else 0, span if d["Units"].max() > 0 else 0]),
              axis=alt.Axis(format="+.1f", tickCount=5))
    bars = alt.Chart(d).mark_bar(cornerRadiusEnd=4, height={"band": 0.6}).encode(
        y=y, x=x,
        color=alt.Color("Dir:N", scale=alt.Scale(domain=["Up", "Down"], range=[th["good"], th["bad"]]), legend=None),
        tooltip=["Market:N", "Bets:Q", alt.Tooltip("Win %:Q"), alt.Tooltip("Units:Q", format="+.2f")]
                + ([alt.Tooltip("Avg CLV (pts):Q")] if "Avg CLV (pts)" in d.columns else []),
    )
    pos = alt.Chart(d[d["Units"] >= 0]).mark_text(align="left", dx=5, fontWeight="bold").encode(y=y, x=x, text="Label:N")
    neg = alt.Chart(d[d["Units"] < 0]).mark_text(align="right", dx=-5, fontWeight="bold").encode(y=y, x=x, text="Label:N")
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=th["muted"]).encode(x="x:Q")
    return (bars + zero + pos + neg).properties(height=max(160, 52 * len(d)))

def chart_by_tier(by_tier, breakeven_pct, th):
    d = by_tier.assign(Label=by_tier.apply(lambda r: f"{r['Win %']:.0f}% of {int(r['Bets'])}", axis=1))
    x = alt.X("Tier:N", sort=TIER_ORDER, title=None, axis=alt.Axis(labelAngle=0))
    y = alt.Y("Win %:Q", title="Win %", scale=alt.Scale(domain=[0, 100]), axis=alt.Axis(tickCount=5))
    bars = alt.Chart(d).mark_bar(cornerRadiusEnd=4, width={"band": 0.5}, color=th["line"]).encode(
        x=x, y=y, tooltip=["Tier:N", "Bets:Q", "Wins:Q", alt.Tooltip("Win %:Q"), alt.Tooltip("Units:Q", format="+.2f")])
    text = alt.Chart(d).mark_text(dy=-8, fontWeight="bold").encode(x=x, y=y, text="Label:N")
    if breakeven_pct is None:
        return (bars + text).properties(height=220)
    be = pd.DataFrame({"y": [breakeven_pct]})
    rule = alt.Chart(be).mark_rule(strokeDash=[4, 4], color=th["muted"]).encode(y="y:Q")
    return (bars + rule + text).properties(height=220)

STATUS_MAP = {"Win": "✅ Win", "Loss": "❌ Loss", "Push": "➖ Push", "Pending": "⏳ Pending", "Void": "🚫 No result"}

def render_performance(data, key, now_mst, *, breakeven_pct=None, cat_col=None, cat_order=None, show_tier=False,
                       show_clv=False, log_cols=(), note="", empty_msg="Nothing has been graded yet.", money=False, show_span=True):
    """One performance page: headline numbers, time charts, breakdowns and the log.
    Used for strategy singles, strategy parlays and each person's own bets."""
    pending_cnt = int((data["Result"] == "Pending").sum())
    graded = data[data["Result"].isin(GRADED)].copy()
    if not graded.empty:
        # Chart by the day the game was played (older rows only know the day they were logged).
        tip_day = pd.to_datetime(graded["TipUTC"].replace("", pd.NA), errors="coerce", utc=True).dt.tz_convert(MST).dt.strftime("%Y-%m-%d")
        graded["Date"] = tip_day.fillna(graded["Date"].astype(str).str[:10])
        graded["Day"] = pd.to_datetime(graded["Date"], errors="coerce")
        graded = graded[graded["Day"].notna()]

    if graded.empty:
        st.info(f"{empty_msg} {pending_cnt} pending." if pending_cnt else empty_msg)
    else:
        span = st.radio("Show", ["Last 7 days", "Last 30 days", "All season"], index=2, horizontal=True, key=f"{key}_span", label_visibility="collapsed") if show_span else "All season"
        if span != "All season":
            since = pd.Timestamp(now_mst.date()) - pd.Timedelta(days=6 if span == "Last 7 days" else 29)
            in_span = graded[graded["Day"] >= since]
            if in_span.empty:
                st.info(f"Nothing graded in the {span.lower()}, so this is the whole season.")
            else:
                graded = in_span

        wins = int((graded["Result"] == "Win").sum())
        losses = int((graded["Result"] == "Loss").sum())
        pushes = int((graded["Result"] == "Push").sum())
        net_u = round(graded["Units"].sum(), 2)
        risked = float(graded["Stake"].fillna(1.0).sum()) if "Stake" in graded.columns else float(len(graded))
        roi = round(net_u / risked * 100.0, 1) if risked else 0.0

        cols = st.columns(5 if show_clv else 4)
        cols[0].metric("Record (W-L-P)", f"{wins}-{losses}-{pushes}")
        cols[1].metric("Net Profit" if money else "Net Units", f"{'+' if net_u >= 0 else '-'}${abs(net_u):,.2f}" if money else f"{net_u:+.2f}u")
        cols[2].metric("ROI", f"{roi:+.1f}%")
        if show_clv:
            clv_vals = graded["CLV"].dropna()
            cols[3].metric("Beat the Close", f"{clv_vals.mean():+.2f} pts" if not clv_vals.empty else "—",
                           help="Average points of win chance between the price taken and the sportsbooks' fair chance at the last refresh before the game. Staying above zero over hundreds of plays is the best early sign the picks are real.")
        cols[-1].metric("Pending", pending_cnt)

        decided = wins + losses
        bits = []
        if decided:
            wr = wins / decided
            half_width = 1.96 * math.sqrt(max(wr * (1 - wr), 1e-9) / decided)
            bits.append(f"Win rate {wr * 100:.1f}% ± {half_width * 100:.1f} (95% range, {decided} decided).")
            if breakeven_pct is not None:
                bits.append(f"Break-even is about {breakeven_pct:.1f}%.")
        if note:
            bits.append(note)
        if bits:
            st.caption(" ".join(bits))

        th = _chart_theme()
        # Plain 0/1 number columns, so every count below is ordinary arithmetic (no text columns involved).
        graded["Units"] = pd.to_numeric(graded["Units"], errors="coerce").fillna(0.0).astype(float)
        graded["_one"] = 1
        if "CLV" in graded.columns:
            graded["CLV"] = pd.to_numeric(graded["CLV"], errors="coerce").astype(float)
        for flag, outcome in (("_win", "Win"), ("_loss", "Loss"), ("_push", "Push")):
            graded[flag] = (graded["Result"] == outcome).astype(int)
        daily = graded.groupby("Day", as_index=False).agg(
            Units=("Units", "sum"),
            Wins=("_win", "sum"), Losses=("_loss", "sum"), Pushes=("_push", "sum"),
        ).sort_values("Day")
        daily["CumUnits"] = daily["Units"].cumsum().round(2)
        daily["Units"] = daily["Units"].round(2)
        daily["Record"] = daily["Wins"].astype(str) + "-" + daily["Losses"].astype(str) + "-" + daily["Pushes"].astype(str)

        # Hero: running total over time
        h1, h2 = st.columns([0.7, 0.3])
        with h1:
            st.markdown(f"#### 📈 Running Total ({'Dollars' if money else 'Units'})")
        with h2:
            split = st.toggle("Split by bet type", key=f"{key}_split") if cat_col else False
        if split:
            st.altair_chart(chart_bankroll_by_market(graded, th, cat_col, cat_order, money), use_container_width=True)
        else:
            st.altair_chart(chart_bankroll(daily, th, money), use_container_width=True)

        be_txt = f" · dashed line = break-even ({breakeven_pct:.1f}%)" if breakeven_pct is not None else ""
        ch1, ch2 = st.columns(2)
        with ch1:
            st.markdown("**Day by Day** · green = up day, red = down day")
            st.altair_chart(chart_daily(daily, th, money), use_container_width=True)
        with ch2:
            st.markdown(f"**Win Rate Trend** · rolling 7 days{be_txt}")
            st.altair_chart(chart_win_trend(daily, breakeven_pct, th), use_container_width=True)

        tables = []
        panels = []
        if cat_col:
            by_cat = graded.groupby(cat_col).agg(
                Bets=("_one", "sum"), Wins=("_win", "sum"), Units=("Units", "sum"),
                **({"CLV": ("CLV", "mean")} if show_clv else {}),
            ).reset_index().rename(columns={cat_col: "Market"})
            by_cat["Win %"] = (by_cat["Wins"].astype(float) / by_cat["Bets"].astype(float) * 100).round(1)
            by_cat["Units"] = by_cat["Units"].round(2)
            if show_clv:
                by_cat["Avg CLV (pts)"] = by_cat.pop("CLV").round(2)
            panels.append((f"**Net {'Dollars' if money else 'Units'} by Bet Type**", chart_by_market(by_cat, th, cat_order, money)))
            tables.append(by_cat.rename(columns={"Market": "Bet Type"}))
        if show_tier:
            by_tier = graded.groupby("Tier").agg(
                Bets=("_one", "sum"), Wins=("_win", "sum"), Units=("Units", "sum"),
            ).reset_index()
            if not by_tier.empty:   # no graded bet in this view has a tier yet: skip the chart
                by_tier["Win %"] = (by_tier["Wins"].astype(float) / by_tier["Bets"].astype(float) * 100).round(1)
                by_tier["Units"] = by_tier["Units"].round(2)
                panels.append((f"**Win Rate by Confidence Tier**{be_txt}", chart_by_tier(by_tier, breakeven_pct, th)))
                tables.append(by_tier)
        if panels:
            for col, (title, chart) in zip(st.columns(len(panels)), panels):
                with col:
                    st.markdown(title)
                    st.altair_chart(chart, use_container_width=True)
            with st.expander("Show the numbers behind these charts"):
                for t in tables:
                    st.dataframe(t, use_container_width=True, hide_index=True)

        st.divider()
        st.markdown("### 📅 Day-by-Day Summary")
        daily_tbl = daily.assign(
            Date=daily["Day"].dt.strftime("%Y-%m-%d"), Bets=daily["Wins"] + daily["Losses"] + daily["Pushes"],
        )
        daily_tbl["Win %"] = (daily_tbl["Wins"] / daily_tbl["Bets"] * 100).round(1)
        d_col, c_col = ("Daily $", "Running $") if money else ("Daily Units", "Cum. Units")
        daily_tbl = daily_tbl.rename(columns={"Units": d_col, "CumUnits": c_col})
        st.dataframe(daily_tbl[["Date", "Bets", "Record", "Win %", d_col, c_col]].iloc[::-1], use_container_width=True, hide_index=True,
                     height=min(38 + 35 * len(daily_tbl), 320))

    if not data.empty:
        st.markdown("### 🗂️ Picks Log")
        f1, f2 = st.columns(2)
        all_dates = sorted(data["Date"].astype(str).unique().tolist(), reverse=True)
        with f1:
            sel_date = st.selectbox("Filter by Date", ["All Dates"] + all_dates, key=f"{key}_date")
        with f2:
            sel_res = st.selectbox("Filter by Status", ["All", "Graded Only", "Pending Only"], key=f"{key}_res")
        view_df = data.copy()
        if sel_date != "All Dates":
            view_df = view_df[view_df["Date"].astype(str) == sel_date]
        if sel_res == "Graded Only":
            view_df = view_df[view_df["Result"].isin(GRADED)]
        elif sel_res == "Pending Only":
            view_df = view_df[view_df["Result"] == "Pending"]
        view_df["Result"] = view_df["Result"].map(lambda x: STATUS_MAP.get(x, x))
        shown = [c for c in log_cols if c in view_df.columns]
        if money:
            view_df = view_df.rename(columns={"Units": "Profit $", "Stake": "Stake $", "Fee": "Fee $"})
            shown = [{"Units": "Profit $", "Stake": "Stake $", "Fee": "Fee $"}.get(c, c) for c in shown]
        st.dataframe(
            view_df[shown].iloc[::-1], use_container_width=True, hide_index=True,
            height=min(38 + 35 * max(len(view_df), 1), 460),
            column_config={c: st.column_config.Column(width=fit_width(view_df[c].fillna(""), c)) for c in shown[:-1]},
        )

# ================================ UI Layout ================================
TURTLE_GREEN = "#FF850A"   # the app's accent: the orange of the logo's flame; also set as the theme colour in .streamlit/config.toml
# Far-right "order" marker in the admin Singles table: an orange tile with a white X.
ORDER_ICON = "data:image/svg+xml;base64," + base64.b64encode((
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'><rect x='3' y='3' width='42' height='42' rx='11' fill='" + TURTLE_GREEN + "'/>"
    "<path d='M15 15L33 33M33 15L15 33' stroke='#fff' stroke-width='6.5' stroke-linecap='round'/></svg>").encode()).decode()
# "Post a limit order" marker: an outlined tile, so it reads as a different action from the solid orange X.
LIMIT_ICON = "data:image/svg+xml;base64," + base64.b64encode((
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'><rect x='4' y='4' width='40' height='40' rx='11' fill='#ffffff' stroke='" + TURTLE_GREEN + "' stroke-width='4'/>"
    "<text x='24' y='30' font-family='Arial,Helvetica,sans-serif' font-size='15' font-weight='700' text-anchor='middle' fill='#b35400'>LMT</text></svg>").encode()).decode()
HEADER_REM = 8.8   # height of the pinned title + stats block on wide screens
st.markdown("""
<style>
  .block-container, [data-testid="stMainBlockContainer"] {padding: 0 1.6rem 1.5rem 1.6rem !important; max-width: 100% !important;}
  /* The pinned strips must be solid so the page can scroll under them. They take the page's real
     background: every box between the app and a pinned strip passes the app's colour down. */
  .stApp :has(.st-key-tm_header), .stApp :has([data-testid="stTabs"] [role="tablist"]), .stApp :has([class*="st-key-sub_"]),
  .st-key-tm_header, [data-testid="stTabs"] [role="tablist"], [class*="st-key-sub_"] {background-color: inherit !important;}
  header[data-testid="stHeader"] {background: transparent !important; height: 2.4rem !important;}
  div:has(> .st-key-tm_header) {position: sticky; top: 0; z-index: 1000;}
  .st-key-tm_header {padding: 0.9rem 0 0.3rem 0; gap: 0.45rem !important;}
  .st-key-tm_header > * {flex-shrink: 0 !important;}
  .st-key-tm_header [data-testid="stMarkdownContainer"] {margin-bottom: 0 !important;}
  .tm-title {display:flex; align-items:center; gap:12px; margin:0; padding:0; font-size:1.75rem; font-weight:700; line-height:1.15;}
  .tm-title img {height:4.6rem;}
  .tm-title small {font-size:0.8rem; font-weight:400; opacity:0.55;}
  .tm-stats {display:flex; flex-wrap:wrap; gap:6px 10px; align-items:center; margin:0; font-size:0.9rem;}
  .tm-stats span {padding:3px 10px; border-radius:999px; background:rgba(128,128,128,0.16); white-space:nowrap;}
  .tm-stats span b {font-size:1.02rem;}
  .tm-stats em {font-style:normal; opacity:0.6; font-size:0.82rem;}
  .tm-orderbar {border: 2px solid __GREEN__; border-radius: 10px; padding: 8px 12px; font-size: 0.95rem; line-height: 1.5;}
  .tm-orderbar.tm-idle {border-style: dashed; opacity: 0.75;}
  .tm-x {display:inline-block; background: __GREEN__; color:#fff; font-weight:800; border-radius:6px; padding:0 7px; margin-right:4px;}
  /* orange buttons get dark text so they stay readable */
  button[kind="primary"], button[data-testid="stBaseButton-primary"] {color: #2b1400 !important; font-weight: 700 !important;}
  /* phones and narrow windows: nothing is pinned, the page just scrolls */
  @media (max-width: 899px) { div:has(> .st-key-tm_header) {position: static;} }
  /* wide screens: the header is one fixed-height block, so the tab bar can pin right under it */
  @media (min-width: 900px) {
    div:has(> .st-key-tm_header) {height: __HDR__rem; flex: 0 0 __HDR__rem !important; overflow: hidden;}
    .tm-title, .tm-stats {flex-wrap: nowrap; white-space: nowrap; overflow: hidden;}
    .tm-stats em {overflow: hidden; text-overflow: ellipsis;}
    [data-testid="stTabs"] [role="tablist"] {position: sticky; top: __HDR__rem; z-index: 999;}
    /* each tab's own sub-header (title, buttons, switches) pins under the tab bar; only what is below it scrolls */
    div:has(> [class*="st-key-sub_"]) {position: sticky; top: calc(__HDR__rem + 2.5rem); z-index: 998; padding: 0.5rem 0 0.4rem 0;}
  }
</style>
""".replace("__HDR__", str(HEADER_REM)).replace("__GREEN__", TURTLE_GREEN), unsafe_allow_html=True)
header_box = st.container(key="tm_header")
with header_box:
    # Title on the left, the two everyday buttons on the right (clear of Streamlit's own menu in the corner).
    h_title, h_refresh, h_reset, _h_gap = st.columns([0.56, 0.17, 0.17, 0.10], vertical_alignment="center")
    with h_title:
        st.markdown(
            "<div class='tm-title'>"
            + (f"<img src='data:image/png;base64,{LOGO_B64}' alt=''>" if LOGO_B64 else "🐢 ")
            + "<span>" + APP_TITLE.replace("NHL", f"<span style='color:{TURTLE_GREEN}'>NHL</span>", 1) + f"</span><small>{APP_VERSION}</small></div>",
            unsafe_allow_html=True,
        )
    with h_refresh:
        refresh = st.button("🔄 Refresh Live Slate", type="primary", use_container_width=True,
                            help="Pull fresh ProphetX and sportsbook prices and re-grade finished games")
    with h_reset:
        reset_checks = st.button("↩️ Reset Checked Bets", use_container_width=True, help=f"Clear every ✅ mark. Otherwise this browser remembers them for {MARK_HOURS} hours.")

def _mark_hash(k):
    return hashlib.sha1(str(k).encode()).hexdigest()[:8]

def load_saved_marks():
    """Marks this browser saved earlier, as {short hash of the pick: time it was ticked}. Old ones are dropped."""
    try:
        raw = str(st.context.cookies.get(MARK_COOKIE, "") or "")
    except Exception:
        raw = ""
    now, out = time.time(), {}
    for part in raw.split("-"):
        h, _, t = part.partition(".")
        try:
            ts = int(t, 16)
        except ValueError:
            continue
        if len(h) == 8 and now - MARK_HOURS * 3600 <= ts <= now + 300:
            out[h] = ts
    return out

def adopt_saved_marks(keys):
    """Re-tick any pick on this board that this browser had marked before the page was reloaded."""
    saved = st.session_state.get("saved_marks") or {}
    if not saved:
        return
    for k in keys:
        h = _mark_hash(k)
        if h in saved:
            st.session_state["locked_keys"].add(k)
            st.session_state["mark_times"][h] = saved.pop(h)

def forget_all_marks():
    st.session_state["locked_keys"] = set()
    st.session_state["mark_times"] = {}
    st.session_state["saved_marks"] = {}

def save_marks():
    """Write the current marks to this browser (a small cookie of hashes and times, nothing else)."""
    now = time.time()
    cutoff = now - MARK_HOURS * 3600
    times = st.session_state["mark_times"]
    locked = st.session_state["locked_keys"]
    expired = {k for k in locked if times.get(_mark_hash(k), now) < cutoff}
    if expired:
        st.session_state["locked_keys"] = locked = locked - expired
    times = {_mark_hash(k): int(times.get(_mark_hash(k), now)) for k in locked}
    st.session_state["mark_times"] = times
    saved = {h: ts for h, ts in (st.session_state.get("saved_marks") or {}).items() if ts >= cutoff}
    st.session_state["saved_marks"] = saved
    merged = sorted({**saved, **times}.items(), key=lambda kv: -kv[1])[:200]   # stays well inside a cookie's size limit
    payload = "-".join(f"{h}.{int(ts):x}" for h, ts in merged)
    if payload != st.session_state.get("marks_written"):
        st.session_state["marks_written"] = payload
        st.html(
            f"<script>try{{document.cookie='{MARK_COOKIE}={payload}; max-age={MARK_HOURS * 3600}; path=/; SameSite=Lax';}}catch(e){{}}</script>",
            unsafe_allow_javascript=True,
        )

if "locked_keys" not in st.session_state:
    st.session_state["locked_keys"] = set()
    st.session_state["mark_times"] = {}
    st.session_state["saved_marks"] = load_saved_marks()
    st.session_state["marks_written"] = "-".join(f"{h}.{int(ts):x}" for h, ts in sorted(st.session_state["saved_marks"].items(), key=lambda kv: -kv[1])[:200])

def clear_check_widgets():
    """Give the pick tables a fresh identity so every tick in them is forgotten."""
    st.session_state["tbl_nonce"] = st.session_state.get("tbl_nonce", 0) + 1

def _theme_type():
    try:
        return st.context.theme.type   # "light" / "dark", or None before the browser has reported it
    except Exception:
        return None

def _flag_theme_switch():
    st.session_state["theme_switch"] = True

# Keep the Dark mode switch showing whatever the page is really using right now.
if _theme_type() in ("light", "dark") and not st.session_state.get("theme_switch"):
    st.session_state["dark_mode"] = _theme_type() == "dark"

with st.sidebar:
    st.header("Filters")
    want_dark = st.toggle("🌙 Dark mode", key="dark_mode", on_change=_flag_theme_switch,
                          help="Switches this browser between light and dark. The page reloads, so Admin locks again. Your ✅ marks are kept.")
    if st.session_state.pop("theme_switch", False):
        # Streamlit keeps each browser's light/dark choice in its local storage; set it and reload.
        st.html(
            "<script>try{localStorage.setItem('stActiveTheme-'+window.location.pathname+'-v2',JSON.stringify('"
            + ("Dark" if want_dark else "Light") + "'));window.location.reload();}catch(e){}</script>",
            unsafe_allow_javascript=True,
        )
    only_24h = st.toggle("Only games starting within 24h", key="only_24h")
    stats_on = st.multiselect("Stats", list(STATS), key="stats")
    if len(BRO_BOOKS) > 1:
        books_on = st.multiselect("Sportsbooks", list(BRO_BOOKS.values()), key="books", help="Which sportsbooks to show prices from. ProphetX is always included.")
    else:
        books_on = list(BRO_BOOKS.values())
    min_edge = st.slider("Min edge: ProphetX (%)", 0.0, 10.0, step=0.5, key="min_edge",
                         help="Expected profit per $100 bet after fees: how much better the price is than the fair chance.")
    min_edge_book = st.slider(f"Min edge: {BOOK_LABEL} (%)", -2.0, 10.0, step=0.5, key="min_edge_book",
                              help="0 = the price is at least fair. Higher = only prices with a cushion, and fewer picks.")
    parlay_edge = st.slider("Min edge: parlay legs (%)", -10.0, 5.0, step=0.5, key="parlay_edge",
                            help="Parlay legs can be priced a little under fair so that a long parlay can be built every night. "
                                 "Closer to 0 = better-priced legs but fewer of them.")
    min_books = st.slider("Min sportsbooks when Novig has no price", 1, 6, step=1, key="min_books",
                          help="Normally the fair chance comes from Novig. When Novig isn't pricing a prop, this many sportsbooks must price both sides before the app will use their middle value.")
    min_liq = st.slider("Min ProphetX money available ($)", 0, 500, step=5, key="min_liq")
    unique_parlays = st.toggle("Each player in one parlay only", key="unique_parlays")
    same_game = st.toggle("Parlays: allow players from the same game", key="same_game",
                          help=f"On: up to {SAME_GAME_CAP} players from one game, which is what makes 6-8 legs possible on short nights. "
                               "The book prices same-game legs its own way, so the payout shown is an estimate.")
    show_all = st.toggle("Show every pick", key="show_all",
                         help="Off: each player's strongest pick only (one on ProphetX, one at the sportsbooks). On: also shows his other stats.")
    st.button("↺ Reset Filters to Default", on_click=reset_filter_defaults, use_container_width=True)
    st.caption(f"Dashboard {APP_VERSION}")
    st.divider()
    if "admin_unlocked" not in st.session_state:
        st.session_state["admin_unlocked"] = False
    with st.expander("🔒 Admin", expanded=st.session_state["admin_unlocked"]):
        if not st.session_state["admin_unlocked"]:
            pin_in = st.text_input("PIN", type="password", key="pin_box")
            if st.button("Unlock", use_container_width=True):
                ok, why = check_admin_pin(pin_in)
                if ok:
                    st.session_state["admin_unlocked"] = True
                    st.rerun()
                else:
                    st.error(why)
        else:
            st.success("Trading Unlocked (Your Session Only)")
            bal = px_get_balance()
            if bal is not None:
                st.metric("ProphetX Balance", f"${float(bal):,.2f}")
            st.session_state["trade_dry_run"] = st.toggle("🧪 Dry Run (Safe Test)", value=st.session_state.get("trade_dry_run", True))
            st.session_state["trade_stake"] = st.number_input("Stake ($)", min_value=1.0, max_value=500.0, value=float(st.session_state.get("trade_stake", 10.0)), step=1.0)
            st.session_state["trade_limit_margin"] = round(st.number_input(
                "Limit order cushion (points)", min_value=LIMIT_MARGIN_RANGE[0], max_value=LIMIT_MARGIN_RANGE[1], value=float(limit_margin()), step=0.5, format="%.1f",
                help="A limit order is posted at a price this many points of win chance better than fair, after the fee. Bigger cushion = better price, fewer fills."), 1)
            st.session_state["trade_allow_repeat"] = st.toggle("Allow repeat order on the same play", value=st.session_state.get("trade_allow_repeat", False))
            if st.button("Lock Admin", use_container_width=True):
                st.session_state["admin_unlocked"] = False
                st.rerun()

# The board lives in THIS viewer's session, so it stays frozen for them even when
# someone else hits Refresh. Only the Refresh button replaces it.
if refresh or "slate" not in st.session_state:
    if refresh:
        fetch_slate.clear()
        # Checked-off / placed picks are kept across a refresh (only "Reset Checked Bets" clears them).
        clear_check_widgets()
    try:
        with st.spinner("Pulling ProphetX props, sportsbook lines and NHL stats..."):
            st.session_state["slate"] = fetch_slate()
        st.session_state.pop("slate_error", None)
        st.session_state["needs_sync"] = True
    except Exception as ex:
        st.session_state["slate_error"] = f"{type(ex).__name__}: {str(ex)[:140]}"

if reset_checks:
    forget_all_marks()
    clear_check_widgets()

if "slate" not in st.session_state:
    st.error("Couldn't load the slate right now. Tap **Refresh Live Slate** to try again.")
    st.caption(st.session_state.get("slate_error", ""))
    st.stop()
if st.session_state.get("slate_error"):
    st.warning("Refresh failed, so you're still looking at the previous board. " + st.session_state["slate_error"])

games, cands, slate_meta = st.session_state["slate"]

def run_sync():
    (st.session_state["history_df"], st.session_state["parlays_df"],
     st.session_state["history_status"]) = sync_everything(cands)

if st.session_state.pop("needs_sync", False) or "history_df" not in st.session_state:
    run_sync()

now_mst = datetime.now(MST)
filters = {
    "only_24h": only_24h, "min_edge": min_edge, "min_edge_book": min_edge_book, "parlay_edge": parlay_edge,
    "min_liq": min_liq, "min_books": min_books,
    "stats": stats_on, "books": books_on, "show_all": show_all, "show_px": True,
}
df, pool, total_games = build_board(cands, filters, now_mst)
fetched_mst = datetime.fromisoformat(slate_meta["fetched_utc"]).astimezone(MST)
updated = fetched_mst.strftime("%-I:%M %p %Z")
board_age_min = (now_mst - fetched_mst).total_seconds() / 60.0

most_legs = max_parlay_legs(pool, same_game, PARLAY_STYLES[st.session_state.get("parlay_style", "Safest legs")], st.session_state.get("parlay_sog_only", True))
placed_count = len(st.session_state["locked_keys"]) + len(st.session_state.get("saved_marks") or {})

n_px = int((df["Kind"] == "px").sum()) if not df.empty else 0
n_book = int((df["Kind"] == "book").sum()) if not df.empty else 0
high_count = int((df["Confidence"] >= TIER_HIGH).sum()) if not df.empty else 0
with header_box:
    st.markdown(
        "<div class='tm-stats'>"
        f"<span>Upcoming games <b>{total_games}</b></span>"
        f"<span>ProphetX picks <b>{n_px}</b></span>"
        f"<span>{BOOK_LABEL} picks <b>{n_book}</b></span>"
        f"<span>🟢 High confidence <b>{high_count}</b></span>"
        f"<span>✅ Checked off <b>{placed_count}</b></span>"
        f"<em>Updated {updated} · refreshes only when you tap Refresh · tick ✅ on a pick once you've placed it</em>"
        "</div>",
        unsafe_allow_html=True,
    )
if board_age_min > 30:
    st.warning(f"These prices are {board_age_min:.0f} minutes old. Prop prices move fast near game time: tap **Refresh Live Slate** before betting.")

with st.sidebar:
    with st.expander(f"ℹ️ Data notes ({len(slate_meta['notes'])})"):
        for n in slate_meta["notes"]:
            st.write("• " + n)
        st.write(f"**ProphetX:** {slate_meta['px_games']} games, {slate_meta['px_props']} player props "
                 f"({slate_meta['px_unmatched']} with no sportsbook line to compare against).")
        st.write(f"**Sportsbooks:** {slate_meta['book_games']} games, {slate_meta['book_props']} player props.")
        if slate_meta.get("credits_used"):
            st.write(f"**Credits the last refresh used:** {slate_meta['credits_used']}.")
        if slate_meta.get("credits_left") not in (None, ""):
            st.write(f"**The Odds API credits left this month:** {slate_meta['credits_left']}. Each refresh should use {len(ODDS_MARKETS)} per game.")

tab_singles, tab_parlays, tab_perf, tab_me, tab_how = st.tabs([
    f"📋 Singles ({len(df)})",
    "🎯 Parlays" + (f" (up to {most_legs} legs)" if most_legs >= 2 else ""),
    "📈 Strategy Results",
    "👤 My Results",
    "❓ How It Works",
])

with tab_singles:
    admin_on = st.session_state.get("admin_unlocked", False)
    stake = float(st.session_state.get("trade_stake", 10.0))
    dry = st.session_state.get("trade_dry_run", True)
    sub_singles = st.container(key="sub_singles")
    with sub_singles:
        if st.session_state.get("where_view") not in (None, "Everything", "ProphetX", BOOK_LABEL):
            st.session_state["where_view"] = "Everything"
        where = st.radio("Where", ["Everything", "ProphetX", BOOK_LABEL], horizontal=True, key="where_view", label_visibility="collapsed")
        st.caption(
            "Ranked by **confidence**: the estimated chance the pick wins. Click any column name to sort. "
            + ("" if admin_on else "Tick ✅ once you've placed a bet. ")
            + "**Edge** is the expected profit per $100 after fees. **Size** is a suggested bet in units (1 unit = 1% of your bankroll)."
        )
    sdf = df if where == "Everything" else df[df["Kind"] == ("px" if where == "ProphetX" else "book")]
    sdf = sdf.reset_index(drop=True)
    if sdf.empty:
        st.info("No picks match your current filters. Lines usually appear a few hours before the games. Try lowering the edge, "
                "money or sportsbook thresholds in the sidebar, or tap Refresh closer to game time.")
    else:
        keys = [pick_key(r) for _, r in sdf.iterrows()]
        adopt_saved_marks(keys)
        locked = st.session_state["locked_keys"]
        view = pd.DataFrame({"✅": [k in locked for k in keys]})
        view["Conf"] = sdf["Confidence"].values
        view["Tier"] = sdf["Tier"].values
        view["Pick"] = ("[" + sdf["Market"] + "] " + sdf["Recommended Play"]).values   # sorting this column groups by stat
        view["Where"] = sdf["Venue"].values
        if sdf["Link"].astype(str).str.len().gt(0).any():
            view["Open"] = sdf["Link"].where(sdf["Link"].astype(str).str.len() > 0, None).values
        view["Starts"] = pd.to_datetime(sdf["TipUTC"], utc=True).dt.tz_convert(MST).dt.tz_localize(None).values
        view["Edge %"] = sdf["Est. EV %"].values
        view["Fair chance %"] = sdf["Fair %"].values
        view["Size (units)"] = sdf["Units"].values
        view["Available $"] = sdf["Liquidity ($)"].values
        view["Notes"] = sdf["Signal"].values
        view["Game"] = sdf["Game"].values
        view["Books"] = sdf["Books"].values
        # Every column is sized to its contents; Notes has no set width, so it takes up any spare room.
        cfg = {
            "✅": st.column_config.CheckboxColumn("✅", help="Placed", width=46),
            "Conf": st.column_config.NumberColumn("Conf", format="%.1f", width=fit_width(view["Conf"], "Conf"), help="Confidence, 0-100: the estimated chance this pick wins"),
            "Tier": st.column_config.TextColumn("Tier", width=fit_width(view["Tier"], "Tier")),
            "Pick": st.column_config.TextColumn("Pick", width=fit_width(view["Pick"], "Pick"), help="[Stat] player, side, line (price)"),
            "Where": st.column_config.TextColumn("Where", width=fit_width(view["Where"], "Where"), help="Where this price is on offer"),
            "Game": st.column_config.TextColumn("Game", width=fit_width(view["Game"], "Game")),
            "Starts": st.column_config.DatetimeColumn("Starts", format="ddd h:mm a", width=fit_width(["Wed 12:00 pm"], "Starts")),
            "Edge %": st.column_config.NumberColumn("Edge", format="%+.1f%%", width=fit_width(view["Edge %"], "Edge", 2), help="Expected profit per $100 bet, after fees"),
            "Fair chance %": st.column_config.NumberColumn("Fair chance", format="%.1f%%", width=fit_width(view["Fair chance %"], "Fair chance", 1), help="The chance this wins according to the Novig exchange's prices (or the sportsbooks' middle value when Novig has none), margin removed"),
            "Size (units)": st.column_config.NumberColumn("Size", format="%.2gu", width=fit_width(view["Size (units)"], "Size", 1), help="Suggested bet in units. 0 = too thin an edge to size: skip or bet the minimum."),
            "Available $": st.column_config.NumberColumn("Available", format="$%d", width=fit_width(["$1,000"], "Available", 1), help="ProphetX only: dollars on offer at this price"),
            "Books": st.column_config.NumberColumn("Books", format="%d", width=fit_width(view["Books"], "Books"), help="Sources with both sides priced behind the fair chance"),
            "Open": st.column_config.LinkColumn("Open", display_text="Open ↗", width=70, help="Opens the sportsbook"),
            "Notes": st.column_config.TextColumn("Notes", width=fit_width(view["Notes"], "Notes", max_px=320 if admin_on else 620), help="Tonight's situation for this player"),
        }
        if not admin_on:
            # Friends and family: a plain checklist. Ticking ✅ is the only thing the table does.
            edited = st.data_editor(
                view, key=f"tbl_singles_{where}_{st.session_state.get('tbl_nonce', 0)}", hide_index=True, use_container_width=True,
                height=table_height(len(view)), column_config=cfg, disabled=[c for c in view.columns if c != "✅"],
            )
            sync_ticks(keys, edited["✅"])
        else:
            # Admin: clicking a ProphetX pick's orange ✕ (far-right column) sends that order at once, no
            # confirmation. Clicking any other cell only selects the pick so it can be marked.
            order_col = f"Order ${int(stake)}"
            limit_col = "Limit order"
            mode_word = "tests" if dry else "SENDS"
            is_px = (sdf["Kind"] == "px").values
            view[limit_col] = [LIMIT_ICON if x else None for x in is_px]
            cfg[limit_col] = st.column_config.ImageColumn(limit_col, width=88, help=f"ProphetX only. One click {mode_word} a ${int(stake)} limit order at a price {limit_margin():g} points better than fair. It waits until someone takes it or it is cancelled.")
            view[order_col] = [ORDER_ICON if x else None for x in is_px]
            cfg[order_col] = st.column_config.ImageColumn(order_col, width=78, help=f"ProphetX only. One click {mode_word} a ${int(stake)} order on this pick at the price shown. No confirmation.")
            board_id = hashlib.sha1("|".join(keys).encode()).hexdigest()[:8]   # new board = fresh table, no stale selection
            # The cushion is part of the table's identity, so changing it can never replay an old click.
            table_key = f"tbl_singles_admin_{where}_{st.session_state.get('tbl_nonce', 0)}_{board_id}_{int(round(limit_margin() * 10))}"
            event = st.dataframe(
                view, key=table_key, hide_index=True, use_container_width=True,
                height=table_height(len(view)), column_config=cfg, on_select="rerun", selection_mode="single-cell",
            )
            cells = (event.get("selection") or {}).get("cells") or []
            click = (table_key, int(cells[0][0]), str(cells[0][1])) if cells else None
            # A click stays "selected" in the table across reruns, so remember the last one acted on:
            # each click places at most one order, however many times the page reruns afterwards.
            is_action = bool(click) and (click[2].startswith("Order $") or click[2] == limit_col)
            if is_action and st.session_state.get("last_order_click") != click:
                st.session_state["last_order_click"] = click
                r, k = sdf.iloc[click[1]], keys[click[1]]
                place = px_place_limit if click[2] == limit_col else px_place_order
                if k in st.session_state["locked_keys"]:
                    st.session_state["bet_msgs"] = [(False, f"{r['Recommended Play']}: already marked as placed, so no order was sent. Un-mark it first if you really want another.")]
                else:
                    ok, msg = place(r, stake, slate_meta["fetched_utc"], dry_run=dry,
                                    allow_repeat=st.session_state.get("trade_allow_repeat", False))
                    st.session_state["bet_msgs"] = [(ok, f"{r['Recommended Play']}: {msg}")]
                    if ok:
                        st.session_state["locked_keys"].add(k)
                st.rerun()

            with sub_singles:
                st.markdown(
                    "<div class='tm-orderbar'><span class='tm-x'>✕</span> "
                    + (f"🧪 <b>Dry Run is on.</b> Clicking an orange ✕ or an outlined LMT tile only tests a ${stake:,.0f} ProphetX order. No money moves."
                       if dry else
                       f"⚠️ <b>Live.</b> One click, no confirmation. Orange <b>✕</b> = take the ProphetX price shown now, for a real <b>${stake:,.0f}</b>. "
                       f"Outlined LMT tile = post a ${stake:,.0f} limit order {limit_margin():g} points better than fair that waits for someone to take it.")
                    + " Sportsbook picks have no buttons: they are placed by hand.</div>", unsafe_allow_html=True)

                # ---- This app's limit orders still waiting on ProphetX ----
                if not dry:
                    n_cancel, sweep_problems, open_limits = sweep_limit_orders(games, now_mst)
                    if n_cancel:
                        st.info(f"Cancelled {n_cancel} unfilled limit order(s) whose game starts within {LIMIT_CANCEL_MIN} minutes.")
                    for p in sweep_problems:
                        st.warning(p)
                    if open_limits:
                        name_by_eid = {g["eid"]: f"{g['away']} @ {g['home']}" for g in games if g.get("eid")}
                        with st.expander(f"📌 Open limit orders ({len(open_limits)})"):
                            for o in open_limits:
                                st.write(f"• {name_by_eid.get(str(o.get('sport_event_id') or ''), 'Event ' + str(o.get('sport_event_id')))} · "
                                         f"line {o.get('strike')} · {int(float(o.get('price') or 0)):+d} · ${float(o.get('quantity') or 0):,.2f}")
                            st.caption(f"These are cancelled automatically {LIMIT_CANCEL_MIN} minutes before puck drop while this app is open with Admin unlocked. The cloud job covers the rest once it is set up.")
                            if st.button("Cancel all open limit orders now", key="cancel_limits"):
                                n_c, probs, _left = sweep_limit_orders(games, now_mst, cancel_all=True)
                                st.session_state["bet_msgs"] = [(True, f"Cancelled {n_c} limit order(s).")] + [(False, p) for p in probs]
                                st.rerun()
                for ok_msg, text in st.session_state.pop("bet_msgs", []):
                    (st.success if ok_msg else st.error)(text)

                if click and not is_action:
                    r, k = sdf.iloc[click[1]], keys[click[1]]
                    is_placed = k in st.session_state["locked_keys"]
                    m1, m2 = st.columns([0.74, 0.26], vertical_alignment="center")
                    with m1:
                        avail = f" · ${r['Liquidity ($)']:,.0f} available" if r["Kind"] == "px" else ""
                        st.markdown(f"**Selected:** [{r['Market']}] **{r['Recommended Play']}** at {r['Venue']} — {r['Game']} · {r['Tipoff']} · "
                                    f"fair chance {r['Fair %']:.1f}%, break-even {r['BreakEven']:.1f}%{avail}")
                    with m2:
                        if st.button("↩️ Un-mark as placed" if is_placed else "✅ Mark as placed (no order)", use_container_width=True, key="mark_placed_btn"):
                            (st.session_state["locked_keys"].discard if is_placed else st.session_state["locked_keys"].add)(k)
                            st.rerun()

                # ---- Batch: the same stake on every ProphetX pick shown ----
                if st.toggle(f"📦 Batch: ${int(stake)} on every ProphetX pick shown", key="batch_open"):
                    batch_how = st.radio("How", ["Take the price shown now", f"Post limit orders {limit_margin():g} points better than fair"], horizontal=True, key="batch_how", label_visibility="collapsed")
                    batch_limit = batch_how.startswith("Post")
                    skip_flagged = st.toggle("Skip ⚠️ picks", value=True, key="batch_skip_flagged")
                    px_rows = [(k, r) for k, (_, r) in zip(keys, sdf.iterrows()) if r["Kind"] == "px" and k not in st.session_state["locked_keys"]]
                    todo = [(k, r) for k, r in px_rows
                            if not (skip_flagged and r["Flagged"]) and (batch_limit or float(r["Liquidity ($)"] or 0) >= stake)]
                    thin = 0 if batch_limit else sum(1 for k, r in px_rows if float(r["Liquidity ($)"] or 0) < stake)
                    total = stake * len(todo)
                    st.markdown(
                        f"**{len(todo)} picks × ${stake:,.0f} = ${total:,.0f}** "
                        + ("(dry run: nothing is sent)" if dry else
                           ("in limit orders. Only the ones somebody takes will become bets." if batch_limit else "in real orders, sent one after another."))
                        + " It uses the ProphetX picks in the table right now, so set the sliders first. Picks already ✅ are skipped"
                        + (f", and so are {thin} with less than ${stake:,.0f} available." if thin else ".")
                    )
                    bal = px_get_balance() if not dry else None
                    short = (not dry) and bal is not None and float(bal) < total
                    if short:
                        st.error(f"Your ProphetX balance (${float(bal):,.2f}) doesn't cover ${total:,.0f}. Lower the stake or tighten the filters.")
                    armed = st.checkbox(f"Yes, {'test' if dry else 'send'} all {len(todo)} orders", key=f"batch_arm_{board_id}_{int(stake)}_{dry}")
                    if st.button(f"{'🧪 Test' if dry else '✕ Place'} {len(todo)} orders", type="primary",
                                 disabled=not (armed and todo) or short, key="batch_go"):
                        results, bar = [], st.progress(0.0, text="Working through the picks...")
                        for i, (k, r) in enumerate(todo, 1):
                            ok, msg = (px_place_limit if batch_limit else px_place_order)(
                                r, stake, slate_meta["fetched_utc"], dry_run=dry,
                                allow_repeat=st.session_state.get("trade_allow_repeat", False))
                            results.append((ok, f"{r['Recommended Play']}: {msg}"))
                            if ok:
                                st.session_state["locked_keys"].add(k)
                            bar.progress(i / len(todo), text=f"{i} of {len(todo)}")
                            if not dry:
                                time.sleep(0.4)   # be gentle with ProphetX's API
                        good = sum(1 for ok, _ in results if ok)
                        st.session_state["bet_msgs"] = (
                            [(True, f"Batch finished: {good} of {len(results)} orders {'tested OK' if dry else 'sent'}.")]
                            + [(ok, text) for ok, text in results if not ok]
                        )
                        st.session_state.pop(f"batch_arm_{board_id}_{int(stake)}_{dry}", None)   # un-tick the safety box
                        st.rerun()

        export_cols = [c for c in sdf.columns if c not in ("StrikeID", "EventID", "TipUTC", "PlayerKey", "PlayerID", "Kind", "Link", "GameKey", "Flagged")]
        st.download_button(
            label="⬇️ Download Ranked Slate (CSV)",
            data=sdf[export_cols].to_csv(index=False).encode("utf-8"),
            file_name=f"nhl_props_{datetime.now(MST).strftime('%Y-%m-%d_%H%M')}.csv",
            mime="text/csv",
        )

with tab_parlays:
    render_parlay_tab(pool, unique_parlays, same_game)

with tab_perf:
    with st.container(border=False, key="scroll_perf"):
        with st.container(key="sub_perf"):
            col_p1, col_p2 = st.columns([0.78, 0.22])
            with col_p1:
                st.subheader("📈 How the Strategy Is Doing")
            with col_p2:
                if st.button("🔄 Grade & Sync Now", use_container_width=True):
                    with st.spinner("Checking NHL box scores & syncing to GitHub..."):
                        run_sync()
                    st.rerun()
            if st.session_state.get("history_status"):
                st.warning(st.session_state["history_status"])
            st.caption("Every pick the dashboard recommends at its default settings, whether or not anyone bet it. This is the paper record.")
            strat_view = st.radio("Which picks", ["ProphetX singles", f"{BOOK_LABEL} singles"] + [f"{n}-Leg Parlays" for n in LOGGED_PARLAYS], horizontal=True, key="strat_view", label_visibility="collapsed")
        if strat_view.endswith("singles"):
            kind = "px" if strat_view.startswith("ProphetX") else "book"
            show_shadow = st.toggle(
                "Include shadow picks", key="strat_shadow",
                help="Shadow picks are a player's other stats on a night he already has an official pick. They are tracked but left out by default so each player-night counts once.")
            hist_view = st.session_state["history_df"]
            hist_view = hist_view[hist_view["Kind"] == kind]
            if not show_shadow:
                hist_view = hist_view[hist_view["Role"] != "Shadow"]
            done = hist_view[hist_view["Result"].isin(["Win", "Loss"])]
            render_performance(
                hist_view, f"strat_{kind}", now_mst,
                breakeven_pct=float(done["BreakEven"].mean()) if not done.empty and done["BreakEven"].notna().any() else None,
                cat_col="Market", cat_order=MARKET_ORDER, show_tier=True, show_clv=True,
                note=("Units are after ProphetX's fee, paid win or lose." if kind == "px" else "Units are at the sportsbook price shown when the pick was logged.")
                     + " Break-even is the average for these picks' prices.",
                log_cols=["Date", "Tipoff", "Market", "Venue", "Game", "Recommended Play", "Confidence", "Tier", "Edge", "CLV", "Actual", "Role", "Result", "Units"],
                empty_msg="No singles graded yet. Results fill in after the games finish.",
            )
        else:
            kind = strat_view.split()[0]
            pdf = st.session_state.get("parlays_df", _normalise_parlays(pd.DataFrame()))
            pdf = pdf[pdf["Kind"] == kind].copy()
            done = pdf[pdf["Result"].isin(["Win", "Loss"])]
            render_performance(
                pdf, f"strat_{kind}", now_mst,
                breakeven_pct=(100.0 / done["Mult"].mean()) if not done.empty and done["Mult"].mean() > 0 else None,
                show_tier=True, cat_col="Venue", cat_order=list(BRO_BOOKS.values()),
                note="Each player is used in only one logged parlay per sportsbook, paid at the legs' prices multiplied together. "
                     "For 6 and 8 legs only the night's most likely shots-on-goal slate (Safest legs) is logged, and same-game legs are paid as if they were separate games.",
                log_cols=["Date", "Venue", "Label", "Mult", "Score", "Tier", "HitPct", "Result", "Units"],
                empty_msg=f"No {kind.lower()} parlays graded yet. They are logged from today's board and graded once every leg has finished.",
            )

with tab_me:
    with st.container(border=False, key="scroll_me"):
        if not st.session_state.get("admin_unlocked"):
            st.subheader("👤 My Real Results")
            st.info("This tab shows the account owner's real ProphetX results in dollars. Unlock **Admin** in the sidebar to see it.")
        else:
            today = now_mst.date()
            if "me_since" not in st.session_state:
                try:
                    st.session_state["me_since"] = datetime.strptime(st.query_params.get("since", ""), "%Y-%m-%d").date()
                except ValueError:
                    st.session_state["me_since"] = today - timedelta(days=ORDER_HISTORY_DAYS)
                st.session_state["me_since"] = min(max(st.session_state["me_since"], today - timedelta(days=365)), today)
            with st.container(key="sub_me"):
                st.subheader("👤 My Real Results")
                c_since, c_view, c_btn = st.columns([0.22, 0.56, 0.22], vertical_alignment="bottom")
                with c_since:
                    since = st.date_input("Count my results from", key="me_since", min_value=today - timedelta(days=365), max_value=today, format="MM/DD/YYYY")
                with c_view:
                    my_view = st.radio("Which bets", ["Orders from this dashboard", "Everything on my account"], horizontal=True, key="me_view", label_visibility="collapsed")
                with c_btn:
                    if st.button("🔄 Reload from ProphetX", use_container_width=True):
                        px_fetch_orders.clear()
            if st.query_params.get("since") != since.isoformat():
                st.query_params["since"] = since.isoformat()   # remembered in the page link
            weeks_back = max(1, -(-((today - since).days + 1) // 7))
            try:
                my_orders, my_problem = px_fetch_orders(weeks_back * 7)
            except Exception as ex:
                my_orders, my_problem = [], f"Couldn't read your ProphetX orders ({type(ex).__name__}: {str(ex)[:120]})"
            if my_problem:
                st.warning(my_problem)
            mine = orders_to_frame(my_orders, st.session_state["history_df"], games)
            mine = mine[mine["Date"] >= since.isoformat()]
            if my_view.startswith("Orders"):
                mine = mine[mine["OnDashboard"]]
            st.caption(
                f"Pulled straight from your ProphetX account: every matched order placed on or after {since.strftime('%b %-d, %Y')}, "
                "with real stakes, results and fees. Sportsbook bets are not here: those accounts can't be read."
            )
            if mine.empty:
                st.info("No matched orders found for this view yet." if not my_problem else "Nothing to show until the order history loads.")
            else:
                render_performance(
                    mine, "me", now_mst, cat_col="Type", cat_order=["Took the price", "Limit order", "Other bets"], money=True,
                    note="Profit is after ProphetX fees. ROI is profit divided by dollars staked. The split by bet type shows whether limit orders do better or worse than taking the price.",
                    log_cols=["Date", "Type", "Label", "Stake", "Fee", "Result", "Units"],
                    empty_msg="None of these orders have settled yet.",
                )

with tab_how:
    st.subheader("❓ How the picks are made")
    _book = BOOK_LABEL if len(BRO_BOOKS) == 1 else "the sportsbooks"
    st.markdown(f"""
**Quick start.** **Singles** lists single bets, most likely winner first. **Parlays** builds {_book} parlays: pick a leg style,
slide to the number of legs, and the top row is the most likely slate. Tap **Refresh Live Slate** close to game time, because
prices move. Tick ✅ on anything you place. Everything here is a suggestion: check the price on the bet slip before you bet.

**1. Fair chance.** For every player prop the app takes the two prices on the Novig exchange, removes the small margin, and
calls that the **fair chance** the bet wins. Novig is used because, on 111 games tested against real results, it was a more
accurate guide than the sportsbooks. When Novig isn't pricing a prop, the middle value across several sportsbooks is used and
the pick is marked down a little.

**2. Edge.** Edge is the expected profit per $100 bet: how much better the price is than the fair chance, after fees. ProphetX's fee
({TAKER_FEE * 100:g}% × price × (1 − price) per contract, paid on every fill) is already taken out. The sidebar has three minimums:

| Slider | Starts at | Meaning |
|---|---|---|
| Min edge: ProphetX | {DEFAULTS["min_edge"]:g}% | Only prices with a cushion |
| Min edge: {BOOK_LABEL} | {DEFAULTS["min_edge_book"]:g}% | The price is at least fair |
| Min edge: parlay legs | {DEFAULTS["parlay_edge"]:g}% | Legs may be a little under fair, or there would rarely be enough of them |

**3. Confidence (0-100).** This is the estimated chance the pick wins, and it is what the board is ranked by. It starts from the
fair chance and, for shots and assists, moves {MODEL_WEIGHT["Shots on goal"] * 100:.0f}% of the way toward the app's own projection, by at most
{MODEL_CAP:g} points. For points, saves and goals the projection is shown in the notes but not used: against real prices it added nothing.

The projection was fitted on every NHL box score from 2023-24 and 2024-25 and checked on the two seasons after, which it had
never seen. Its predicted chances matched what happened to within a few points. What it found:

| What | Effect on shots | Effect on points, assists, goals |
|---|---|---|
| His own rate and ice time | By far the biggest driver | By far the biggest driver |
| Opponent | Allows 10% more shots than average: about +9% | Allows 10% more goals than average: about +7% |
| Home ice | +4% | +9% |
| Second night of a back-to-back | −3% | −6% |
| Opponent played last night | +2% | +4% |
| Hot last five games | +2% for a clearly hot stretch | None. Scoring streaks did not carry over |

Goalie saves are the hardest stat to call. Blocked shots and power-play points use the fair chance alone, because the NHL's game
log doesn't carry them. The notes on each pick show the model's number beside the fair chance. A pick loses a few points when
Novig isn't pricing it, or when the player's stats couldn't be matched.

**4. Tiers.** 🟢 High = {TIER_HIGH:g} or more, 🟡 Solid = {TIER_SOLID:g} or more, ⚪ Lean = below that. A high-confidence pick is a
likely winner, usually at a short price; a Lean pick can still have the bigger edge.

**5. Warnings.** ⚠️ *Edge looks too good* means the edge is {TOO_GOOD_EV:g}% or more, which is more often a scratch, a line
change or a stale price than a gift. Check the news first. These picks are capped at {TOO_GOOD_CAP:g} confidence. Any ⚠️ pick is left
out of parlays and batch orders.

**6. Parlays** are for {_book} and built around shots on goal: one leg per player, ranked by the chance the whole parlay wins.

- **The shots ladder.** The app reads every rung ({_book} shows them as "1+ shots", "2+ shots"; here they read Over 0.5, Over 1.5)
  and gets a fair chance for each from Novig, which was accurate across the ladder in testing.
- **Leg styles.** *Safest legs* win {PARLAY_STYLES["Safest legs"][0]:g}% of the time or more each. *Balanced* legs win {PARLAY_STYLES["Balanced"][0]:g}-{PARLAY_STYLES["Balanced"][1]:g}%. *Bigger payout* legs win
  {PARLAY_STYLES["Bigger payout"][0]:g}-{PARLAY_STYLES["Bigger payout"][1]:g}%: they pay more and rarely all win.
- **What to expect.** In the test, the six most likely shots Overs each night averaged 84% a leg. The 6-leg parlay hit on 7 of 15
  nights and the 8-leg on 3 of 14.
- **The catch is price.** A sportsbook's ladder runs about 5% under fair on every leg, and that multiplies: a 6-leg parlay is a bet
  about 25% under fair. It wins often and pays little, roughly even money.
- **Same-game legs.** With the sidebar switch on, a parlay may use up to {SAME_GAME_CAP} players from one game, which is what makes 6 to 8
  legs possible on short nights. Those parlays are marked 🔁. The book prices same-game legs its own way, so **Pays** is an estimate
  for them: go by the bet slip.

**7. If a player doesn't play,** ProphetX voids the contract and returns the money, and sportsbooks cancel the bet. A player who
is demoted or leaves hurt still counts.

**8. What the price test found (111 games, 28 Nov to 12 Dec 2026, prices one hour before the game).**
Across all sportsbooks, prices that beat Novig's fair chance by 2% to 12% won 57% of the time at about even money, over 284 bets.
Most were Unders on shots. FanDuel on its own had few of them: under one a night at a 2% edge, about three a night at a fair price.
Bets that only beat the *sportsbooks'* middle value lost money, which is why the app uses Novig first. Betting every Over blindly
lost about 7%; every Under about 4%. Two weeks is a small sample, so treat this as encouraging, not proven.

**9. The record.** Strategy Results logs every single at the default settings, plus 2-leg and 3-leg parlays and each night's top
Safest 6-leg and 8-leg shots slate, and grades them from the NHL box score. **Beat the Close** compares the price taken with the
fair chance just before the game. Staying above zero there is the earliest sign the picks are real.

**10. Orders.** Only the account owner can place ProphetX orders, behind the Admin PIN. Sportsbook bets are always placed by hand.
""")

with st.sidebar:
    save_marks()   # last thing each run: this browser remembers its ✅ marks for MARK_HOURS
