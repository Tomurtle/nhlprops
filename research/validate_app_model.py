import sys, os, glob, warnings, logging
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
import numpy as np, pandas as pd
src = open("/home/claude/nhlprops/dashboard.py").read().split("# ================================ UI Layout")[0]
ns = {"__file__": "/home/claude/nhlprops/dashboard.py", "__name__": "dash"}; exec(compile(src, "d", "exec"), ns)
mop = ns["model_over_prob"]
D = pd.concat([pd.read_csv(f) for f in sorted(glob.glob("/home/claude/nhlprops/research/data/*.csv.gz"))], ignore_index=True)
D["season"] = D["game_id"] // 1000000
S = pd.read_pickle("skaters.pkl"); S = S[S.season == 2026]
D6 = D[(D.season == 2026) & (D.toi > 0)].sort_values(["player_id", "date", "game_id"])
logs = {pid: g for pid, g in D6.groupby("player_id")}
def toi(s): return f"{int(s)//60}:{int(s)%60:02d}"
rows = []
for r in S.itertuples():
    g = logs[r.player_id]; prev = g[g["date"] < r.date.strftime("%Y-%m-%d")]
    log = [{"shots": a, "points": b, "assists": c, "goals": d, "toi": toi(t)} for a, b, c, d, t in zip(prev.sog, prev.points, prev.assists, prev.goals, prev.toi)][::-1]
    teams = {"ME": {"sa": 1, "sf": 1, "ga": 1, "gf": 1}, "OPP": {"sa": r.o_sa_r, "sf": r.o_sf_r, "ga": r.o_ga_r, "gf": r.o_gf_r}}
    tbl = (teams, {"sa": 1, "sf": 1, "ga": 1, "gf": 1})
    info = {"team": "ME", "pos": r.pos}
    for stat, col, line in (("Shots on goal", "sog", 1.5), ("Shots on goal", "sog", 2.5), ("Points", "points", 0.5), ("Assists", "assists", 0.5), ("Goals", "goals", 0.5)):
        p = mop(stat, line, info, log, tbl, float(r.home), float(r.b2b), float(r.opp_b2b), "OPP")
        if p is not None:
            rows.append((stat, line, p, int(getattr(r, col) > line)))
R = pd.DataFrame(rows, columns=["stat", "line", "p", "y"])
print("2026-27 to date, the app's own model code, no last-season data (as it will run live):", len(R))
for (stat, line), d in R.groupby(["stat", "line"]):
    d = d.assign(b=pd.cut(d.p, [0, .15, .3, .45, .6, .75, 1]))
    c = d.groupby("b", observed=True).agg(n=("y", "size"), pred=("p", "mean"), act=("y", "mean")); c = c[c.n >= 100]
    pp = np.clip(d.p, 1e-6, 1 - 1e-6); ll = float(-(d.y * np.log(pp) + (1 - d.y) * np.log(1 - pp)).mean())
    base = d.y.mean(); ll0 = float(-(d.y * np.log(base) + (1 - d.y) * np.log(1 - base)).mean())
    print(f"{stat} {line}: n {len(d)}  logloss {ll:.4f} (coin-weighted guess {ll0:.4f}) | " + "  ".join(f"{x.pred:.2f}->{x.act:.2f} ({int(x.n)})" for x in c.itertuples()))
# saves
G = pd.read_pickle("goalies.pkl"); G = G[G.season == 2026]
Dg = D[(D.season == 2026) & (D.pos == "G")].sort_values(["player_id", "date"]); glogs = {pid: g for pid, g in Dg.groupby("player_id")}
rs = []
for r in G.itertuples():
    prev = glogs[r.player_id]; prev = prev[prev["date"] < r.date.strftime("%Y-%m-%d")]
    log = [{"shotsAgainst": a, "goalsAgainst": a - b, "toi": toi(t)} for a, b, t in zip(prev.shots_against, prev.saves, prev.toi)][::-1]
    teams = {"ME": {"sa": r.opp_sog_r, "sf": 1, "ga": 1, "gf": 1}, "OPP": {"sa": 1, "sf": r.o_sf_r, "ga": 1, "gf": 1}}
    tbl = (teams, {"sa": 1, "sf": r.lg_sog, "ga": 1, "gf": 1}); teams["OPP"]["sf"] = r.o_sf_r * r.lg_sog; teams["ME"]["sf"] = r.lg_sog
    for line in (22.5, 25.5, 28.5):
        p = mop("Saves", line, {"team": "ME", "pos": "G"}, log, tbl, float(r.home), float(r.b2b), float(r.opp_b2b), "OPP")
        if p is not None: rs.append((line, p, int(r.saves > line)))
Rg = pd.DataFrame(rs, columns=["line", "p", "y"])
print("Saves:", {float(l): (len(d), round(d.p.mean(), 3), round(d.y.mean(), 3)) for l, d in Rg.groupby("line")}, "(n, predicted over, actual over)")
