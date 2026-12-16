import glob, sys, warnings, logging, math, re, unicodedata
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
import numpy as np, pandas as pd
pd.set_option("display.width", 230); pd.set_option("display.max_columns", 40)
src = open("/home/claude/nhlprops/dashboard.py").read().split("# ================================ UI Layout")[0]
ns = {"__file__": "/home/claude/nhlprops/dashboard.py", "__name__": "dash"}; exec(compile(src, "d", "exec"), ns)
team_abbrev, norm_person, mop, net_decimal, implied = ns["team_abbrev"], ns["norm_person"], ns["model_over_prob"], ns["net_decimal"], ns["implied_prob"]
O = pd.concat([pd.read_csv(f) for f in sorted(glob.glob("/home/claude/nhlprops/research/odds/*.csv.gz"))], ignore_index=True)
O = O[O.side.isin(["Over", "Under"]) & O.line.notna() & O.price.notna()].copy()
O["home_ab"] = O.home.map(team_abbrev); O["away_ab"] = O.away.map(team_abbrev)
O["stat"] = O.market.map({"player_shots_on_goal": "sog", "player_points": "points", "player_assists": "assists", "player_total_saves": "saves"})
O["pkey"] = O.player.map(norm_person)
D = pd.concat([pd.read_csv(f) for f in sorted(glob.glob("/home/claude/nhlprops/research/data/player_games_2026.csv.gz"))], ignore_index=True)
D = D[D.toi > 0].copy()
D["home_ab"] = np.where(D.home == 1, D.team, D.opp); D["away_ab"] = np.where(D.home == 1, D.opp, D.team)
def box_key(n):
    t = norm_person(n).split(); return (t[0][0], t[-1]) if len(t) >= 2 else ("", "")
D["init"], D["last"] = zip(*D.name.map(box_key))
def odds_key(n):
    t = n.split(); return (t[0][0], t[-1]) if len(t) >= 2 else ("", "")
O["init"], O["last"] = zip(*O.pkey.map(odds_key))
Dk = D.drop_duplicates(["date", "home_ab", "away_ab", "init", "last"], keep=False)
M = O.merge(Dk[["date", "home_ab", "away_ab", "init", "last", "player_id", "team", "opp", "home", "pos", "sog", "points", "assists", "saves", "game_id"]].rename(columns={"date": "game_day", "home": "is_home"}),
            on=["game_day", "home_ab", "away_ab", "init", "last"], how="inner")
print(f"prices: {len(O):,}; matched to a player who played: {len(M):,} ({len(M)/len(O):.0%}); games: {M.game_id.nunique()}")
M["actual"] = np.select([M.stat == "sog", M.stat == "points", M.stat == "assists", M.stat == "saves"], [M.sog, M.points, M.assists, M.saves], np.nan)
M = M[M.actual.notna()]
EXCH = {"prophetx", "novig", "betopenly", "kalshi", "polymarket", "polymarket_us", "limitless"}
# one row per (prop, book) with both prices
W = M.pivot_table(index=["game_id", "game_day", "player_id", "player", "stat", "line", "book", "actual", "team", "opp", "is_home", "pos"], columns="side", values="price", aggfunc="first").reset_index()
W["io"] = W.Over.map(lambda p: implied(p) if pd.notna(p) else np.nan); W["iu"] = W.Under.map(lambda p: implied(p) if pd.notna(p) else np.nan)
W["hold"] = W.io + W.iu
W["devig"] = np.where((W.hold >= 1.0) & (W.hold <= 1.20), W.io / W.hold, np.nan)
W["y"] = (W.actual > W.line).astype(int); W["push"] = W.actual == W.line
print("\nTypical margin (both sides added, minus 100%) by book, shots on goal main lines:")
print((W[(W.stat == "sog") & W.hold.notna() & (W.io.between(.3, .7))].groupby("book").hold.median().sub(1).mul(100).round(1)).to_string())
key = ["game_id", "player_id", "stat", "line"]
books = W[~W.book.isin(EXCH) & W.devig.notna()]
cons = books.groupby(key).agg(fair=("devig", "median"), n=("devig", "size")).reset_index()
P = cons.merge(W[key + ["actual", "y", "push", "player", "team", "opp", "is_home", "pos", "game_day"]].drop_duplicates(key), on=key)
P = P[~P.push]
def ll(y, p): p = np.clip(p, 1e-6, 1 - 1e-6); return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
print(f"\n=== 1. Is the books' fair chance accurate? props with 3+ books: {int((P.n>=3).sum()):,} ===")
P3 = P[P.n >= 3].copy()
for st, d in P3.groupby("stat"):
    d = d.assign(b=pd.cut(d.fair, [0, .2, .3, .4, .5, .6, .7, .8, 1]))
    c = d.groupby("b", observed=True).agg(n=("y", "size"), pred=("fair", "mean"), act=("y", "mean")); c = c[c.n >= 60]
    print(f"{st}: n {len(d)}, overs fair avg {d.fair.mean():.3f} actual {d.y.mean():.3f} | " + "  ".join(f"{r.pred:.2f}->{r.act:.2f} ({int(r.n)})" for r in c.itertuples()))

# ---- model for each prop (as the app would have computed it that morning) ----
T = D.groupby(["game_id", "date", "team", "opp"], as_index=False).agg(sf=("team_sog", "first"), sa=("opp_sog", "first"), gf=("team_goals", "first"), ga=("opp_goals", "first"))
Dall = D.sort_values(["player_id", "date"])
logs = {pid: g for pid, g in Dall.groupby("player_id")}
team_games = {t: g.sort_values("date") for t, g in T.groupby("team")}
tbl_cache = {}
def table_asof(day):
    if day not in tbl_cache:
        prev = T[T.date < day]; teams = prev.groupby("team").agg(sa=("sa", "mean"), sf=("sf", "mean"), ga=("ga", "mean"), gf=("gf", "mean")).to_dict("index")
        avg = {k: float(np.mean([v[k] for v in teams.values()])) for k in ("sa", "sf", "ga", "gf")}
        played_prev = set(T[T.date == (pd.Timestamp(day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")].team)
        tbl_cache[day] = ((teams, avg), played_prev)
    return tbl_cache[day]
def toi(s): return f"{int(s)//60}:{int(s)%60:02d}"
STATN = {"sog": "Shots on goal", "points": "Points", "assists": "Assists", "saves": "Saves"}
def model_p(r):
    tbl, b2b = table_asof(r.game_day)
    g = logs.get(r.player_id);  prev = g[g.date < r.game_day]
    if r.stat == "saves":
        log = [{"shotsAgainst": a, "goalsAgainst": a - b, "toi": toi(t)} for a, b, t in zip(prev.shots_against, prev.saves, prev.toi)][::-1]
    else:
        log = [{"shots": a, "points": b, "assists": c, "goals": d, "toi": toi(t)} for a, b, c, d, t in zip(prev.sog, prev.points, prev.assists, prev.goals, prev.toi)][::-1]
    try:
        return mop(STATN[r.stat], r.line, {"team": r.team, "pos": r.pos}, log, tbl, float(r.is_home), float(r.team in b2b), float(r.opp in b2b), r.opp)
    except Exception:
        return None
P3["model"] = [model_p(r) for r in P3.itertuples()]
PM = P3[P3.model.notna()].copy(); PM["model"] = PM.model.astype(float)
print(f"\n=== 2. Model vs the books (props where the model had a number: {len(PM):,}) ===")
res = {}
for st, d in list(PM.groupby("stat")) + [("ALL", PM)]:
    best = min(((w, ll(d.y, d.fair + w * (d.model - d.fair))) for w in np.arange(0, 1.01, .05)), key=lambda x: x[1])
    res[st] = best[0]
    # uncertainty on the best weight: bootstrap by game
    gids = d.game_id.unique(); rng = np.random.default_rng(1); ws = []
    for _ in range(200):
        s = d.set_index("game_id").loc[rng.choice(gids, len(gids))]
        ws.append(min(((w, ll(s.y, s.fair + w * (s.model - s.fair))) for w in np.arange(0, 1.01, .1)), key=lambda x: x[1])[0])
    print(f"{st}: n {len(d)} | log loss books {ll(d.y, d.fair):.4f}  model {ll(d.y, d.model):.4f}  30% blend {ll(d.y, d.fair + .3*(d.model-d.fair)):.4f}  best blend weight {best[0]:.2f} ({best[1]:.4f}); middle 80% of resamples: {np.percentile(ws,10):.1f}-{np.percentile(ws,90):.1f} | corr(model, books) {np.corrcoef(d.model, d.fair)[0,1]:.2f}")
# when model and books disagree, who is right?
PM["gap"] = PM.model - PM.fair
for st, d in list(PM.groupby("stat")) + [("ALL", PM)]:
    out = []
    for lo, hi in ((-1, -.08), (-.08, -.04), (-.04, .04), (.04, .08), (.08, 1)):
        s = d[(d.gap > lo) & (d.gap <= hi)]
        if len(s) >= 40: out.append(f"gap {lo:+.2f}..{hi:+.2f}: n {len(s)} books {s.fair.mean():.3f} model {s.model.mean():.3f} actual {s.y.mean():.3f}")
    print(f"  {st}: " + " | ".join(out))

# ---- 3. the strategy: a price that beats the other books' fair chance ----
print("\n=== 3. Did 'beats the consensus' picks win? (each book judged against the other sportsbooks; 3+ others) ===")
sb = W[~W.book.isin(EXCH) & W.devig.notna()][key + ["book", "devig"]]
rows = []
for r in W.merge(P3[key + ["model"]], on=key, how="inner").itertuples():
    others = sb[(sb.game_id == r.game_id) & (sb.player_id == r.player_id) & (sb.stat == r.stat) & (sb.line == r.line) & (sb.book != r.book)].devig
    if len(others) < 3 or r.actual == r.line: continue
    fo = float(others.median())
    for side, price in (("Over", r.Over), ("Under", r.Under)):
        if pd.isna(price): continue
        p = implied(price)
        if not (0.08 <= p <= 0.92): continue
        kind = "px" if r.book == "prophetx" else "book"
        fee = 0.03 * p * (1 - p) if r.book == "novig" else 0.0
        dec = net_decimal(price, kind) if r.book != "novig" else 1.0 / (p + fee)
        fair = fo if side == "Over" else 1 - fo
        win = int((r.actual > r.line) == (side == "Over"))
        mp = None if r.model is None or pd.isna(r.model) else (r.model if side == "Over" else 1 - r.model)
        rows.append((r.book, r.stat, side, r.line, price, fair, mp, (fair * dec - 1) * 100, win, win * dec - 1, r.game_id, r.player_id))
B = pd.DataFrame(rows, columns=["book", "stat", "side", "line", "price", "fair", "model", "ev", "win", "pnl", "game_id", "player_id"])
B.to_pickle("/home/claude/study/bets.pkl")
def summ(d):
    n = len(d)
    if n == 0: return "n 0"
    roi = d.pnl.mean() * 100; se = d.pnl.std() / math.sqrt(n) * 100 if n > 1 else float("nan")
    return f"n {n:5d}  win {d.win.mean()*100:5.1f}%  expected {d.fair.mean()*100:5.1f}%  ROI {roi:+6.1f}% (±{se:.1f})"
MINE = ["fanduel", "draftkings", "betmgm", "williamhill_us"]
for name, d in (("ProphetX", B[B.book == "prophetx"]), ("Novig", B[B.book == "novig"]), ("His four sportsbooks", B[B.book.isin(MINE)])):
    print(f"-- {name}")
    for lo, hi in ((-100, -2), (-2, 0), (0, 2), (2, 5), (5, 12), (12, 1000)):
        print(f"   edge {lo:>4}..{hi:<4}%: {summ(d[(d.ev >= lo) & (d.ev < hi)])}")
    v = d[(d.ev >= 2) & (d.ev < 12)]
    print("   edge 2-12% by stat: " + " | ".join(f"{st}: {summ(x)}" for st, x in v.groupby("stat")))
    print("   edge 2-12% by side: " + " | ".join(f"{sd}: {summ(x)}" for sd, x in v.groupby("side")))
    if d.model.notna().any():
        vm = v[v.model.notna()]
        print("   edge 2-12%, model agrees (model >= fair): " + summ(vm[vm.model >= vm.fair]) + "  || model disagrees: " + summ(vm[vm.model < vm.fair]))
print("\nper sportsbook, edge 2-12%:")
for bk, d in B[(B.ev >= 2) & (B.ev < 12) & ~B.book.isin(["prophetx", "novig", "betopenly"])].groupby("book"):
    print(f"   {bk:16s} {summ(d)}")
# ---- 4. most likely picks: by confidence bucket, the best available price among ProphetX + his four books ----
print("\n=== 4. 'Most likely' picks: top price among ProphetX and his four books, by the books' fair chance of that side ===")
C = B[B.book.isin(MINE + ["prophetx"])].sort_values("pnl").copy()
C["dec"] = np.where(C.win == 1, C.pnl + 1, np.nan)
C["evr"] = C.ev
best = C.sort_values("ev", ascending=False).drop_duplicates(["game_id", "player_id", "stat", "line", "side"])
for lo, hi in ((.5, .55), (.55, .6), (.6, .65), (.65, .7), (.7, .8), (.8, .93)):
    s = best[(best.fair >= lo) & (best.fair < hi)]
    print(f"   fair chance {lo:.2f}-{hi:.2f}: {summ(s)}  | with edge>=0: {summ(s[s.ev >= 0])}")
