import glob, json, sys, warnings
import numpy as np, pandas as pd
import statsmodels.api as sm
from scipy import stats as ss
warnings.filterwarnings("ignore")
pd.set_option("display.width", 220); pd.set_option("display.max_columns", 40)
D = pd.concat([pd.read_csv(f) for f in sorted(glob.glob("/home/claude/nhlprops/research/data/*.csv.gz"))], ignore_index=True)
D["season"] = D["game_id"] // 1000000
D["date"] = pd.to_datetime(D["date"])
D["toi_min"] = D["toi"] / 60.0

# ---------- team-level, as of before each game ----------
T = D.groupby(["season", "game_id", "date", "team", "opp", "home"], as_index=False).agg(team_sog=("team_sog", "first"), opp_sog=("opp_sog", "first"),
                                                                                       team_goals=("team_goals", "first"), opp_goals=("opp_goals", "first"),
                                                                                       team_blocks=("blocks", "sum"))
T = T.sort_values(["team", "date", "game_id"])
g = T.groupby(["season", "team"])
T["gp_before"] = g.cumcount()
for c in ("team_sog", "opp_sog", "team_goals", "opp_goals"):
    T[c + "_pg"] = (g[c].cumsum() - T[c]) / T["gp_before"].replace(0, np.nan)
T["prev_date"] = T.groupby("team")["date"].shift(1)
T["b2b"] = ((T["date"] - T["prev_date"]).dt.days == 1).astype(int)
lg = T.groupby("season").agg(lg_sog=("team_sog", "mean"), lg_goals=("team_goals", "mean")).reset_index()
T = T.merge(lg, on="season")
K = 10.0   # games of league-average blended in, so early-season team rates aren't wild
for c, l in (("team_sog", "lg_sog"), ("opp_sog", "lg_sog"), ("team_goals", "lg_goals"), ("opp_goals", "lg_goals")):
    T[c + "_r"] = (T[c + "_pg"].fillna(T[l]) * T["gp_before"] + T[l] * K) / (T["gp_before"] + K) / T[l]
team_feat = T[["game_id", "team", "b2b", "team_sog_r", "opp_sog_r", "team_goals_r", "opp_goals_r"]]
opp_feat = team_feat.rename(columns={"team": "opp", "b2b": "opp_b2b", "team_sog_r": "o_sf_r", "opp_sog_r": "o_sa_r", "team_goals_r": "o_gf_r", "opp_goals_r": "o_ga_r"})

# ---------- skaters ----------
S = D[(D["pos"] != "G") & (D["toi"] > 0)].copy().sort_values(["player_id", "date", "game_id"])
S = S.merge(team_feat, on=["game_id", "team"]).merge(opp_feat, on=["game_id", "opp"]).sort_values(["player_id", "date", "game_id"]).reset_index(drop=True)
STATS = ["sog", "points", "assists", "goals", "blocks"]
gp = S.groupby(["player_id", "season"])
S["n_before"] = gp.cumcount()
S["toi_cum"] = gp["toi_min"].cumsum() - S["toi_min"]
for st in STATS:
    S[st] = S[st].fillna(0)
    S[st + "_cum"] = gp[st].cumsum() - S[st]
# last season's totals (carried at 60% weight)
tot = S.groupby(["player_id", "season"], as_index=False).agg(**{f"{st}_prev": (st, "sum") for st in STATS}, toi_prev=("toi_min", "sum"))
tot["season"] += 1
S = S.merge(tot, on=["player_id", "season"], how="left").fillna({f"{st}_prev": 0 for st in STATS} | {"toi_prev": 0})
S = S.sort_values(["player_id", "date", "game_id"]).reset_index(drop=True)
gpl = S.groupby("player_id")
def ewm_prev(col, hl):
    return gpl[col].transform(lambda x: x.shift(1).ewm(halflife=hl, min_periods=1).mean())
def roll_prev(col, n, fn="mean"):
    return gpl[col].transform(lambda x: getattr(x.shift(1).rolling(n, min_periods=max(3, n // 2)), fn)())
S["toi_ewm"] = ewm_prev("toi_min", 4)
S["toi_l5"] = roll_prev("toi_min", 5); S["toi_l25"] = roll_prev("toi_min", 25)
S["toi_season"] = S["toi_cum"] / S["n_before"].replace(0, np.nan)
S["toi_proj"] = S["toi_ewm"].fillna(S["toi_season"])
S["days_rest"] = (S["date"] - gpl["date"].shift(1)).dt.days
W_PREV, M = 0.6, 150.0     # last season counts 60%; 150 minutes of "average player at his position" mixed in
pos_rate = {st: (S.groupby(["season", "pos"])[st].sum() / S.groupby(["season", "pos"])["toi_min"].sum()).rename(st + "_posrate").reset_index() for st in STATS}
for st in STATS:
    S = S.merge(pos_rate[st], on=["season", "pos"])
    S[st + "_rate"] = (S[st + "_cum"] + W_PREV * S[st + "_prev"] + M * S[st + "_posrate"]) / (S["toi_cum"] + W_PREV * S["toi_prev"] + M)
    S[st + "_mu0"] = S[st + "_rate"] * S["toi_proj"]
S = S.sort_values(["player_id", "date", "game_id"]).reset_index(drop=True)
gpl = S.groupby("player_id")
for st in STATS:
    S[st + "_l5"] = gpl[st].transform(lambda x: x.shift(1).rolling(5, min_periods=5).sum())
    S[st + "_l10"] = gpl[st].transform(lambda x: x.shift(1).rolling(10, min_periods=10).sum())
S["toi_l5sum"] = gpl["toi_min"].transform(lambda x: x.shift(1).rolling(5, min_periods=5).sum())
S["toi_l10sum"] = gpl["toi_min"].transform(lambda x: x.shift(1).rolling(10, min_periods=10).sum())
S = S[(S["n_before"] >= 10) & S["toi_proj"].notna() & S["toi_l5sum"].notna()].copy()
S["toi_trend"] = np.log(S["toi_l5"] / S["toi_l25"].fillna(S["toi_season"]))
OPP = {"sog": "o_sa_r", "points": "o_ga_r", "assists": "o_ga_r", "goals": "o_ga_r", "blocks": "o_sf_r"}
OWN = {"sog": "team_sog_r", "points": "team_goals_r", "assists": "team_goals_r", "goals": "team_goals_r", "blocks": "opp_sog_r"}
out = {}
print(f"skater-games used: {len(S):,}  seasons: {sorted(S.season.unique())}")
for st in STATS:
    S["hot"] = (S[st + "_l5"] - S[st + "_rate"] * S["toi_l5sum"]) / np.sqrt(S[st + "_rate"] * S["toi_l5sum"] + 0.25)   # last-5 output vs his own norm, in standard units
    S["log_opp"] = np.log(S[OPP[st]]); S["log_own"] = np.log(S[OWN[st]])
    X = S[["home", "log_opp", "b2b", "opp_b2b", "toi_trend", "hot"]].astype(float)
    X = sm.add_constant(X)
    tr, te = S["season"].isin([2023, 2024]), S["season"].isin([2025, 2026])
    m = sm.GLM(S.loc[tr, st], X[tr], family=sm.families.Poisson(), offset=np.log(S.loc[tr, st + "_mu0"])).fit()
    S[st + "_mu"] = np.exp(m.predict(X, offset=np.log(S[st + "_mu0"]), which="linear"))
    # over-dispersion on the training years
    r = S.loc[tr]; alpha = max(0.0, float((((r[st] - r[st + "_mu"]) ** 2 - r[st + "_mu"]) / r[st + "_mu"] ** 2).mean()))
    coefs = {k: (round(float(m.params[k]), 4), round(float(m.bse[k]), 4)) for k in m.params.index}
    # typical book-style line: the half-number nearest his projection
    line = np.maximum(0.5, np.floor(S[st + "_mu0"]) + 0.5) if st in ("sog", "blocks") else pd.Series(0.5, index=S.index)
    def p_over(mu, a):
        if a <= 1e-6:
            return 1 - ss.poisson.cdf(np.floor(line), mu)
        n = 1.0 / a
        return 1 - ss.nbinom.cdf(np.floor(line), n, n / (n + mu))
    y = (S[st] > line).astype(int)
    season_avg = ((S[st + "_cum"] + 1e-9) / S["n_before"]).clip(lower=0.02)
    P = {"season average": 1 - ss.poisson.cdf(np.floor(line), season_avg), "rate x ice time": p_over(S[st + "_mu0"], alpha), "full model": p_over(S[st + "_mu"], alpha)}
    ll = {k: float(-(y[te] * np.log(np.clip(v[te], 1e-6, 1)) + (1 - y[te]) * np.log(np.clip(1 - v[te], 1e-6, 1))).mean()) for k, v in P.items()}
    pm = pd.Series(P["full model"], index=S.index)[te]; yt = y[te]
    cal = pd.DataFrame({"p": pm, "y": yt}).assign(bucket=lambda d: pd.cut(d.p, [0, .2, .3, .4, .5, .6, .7, .8, 1])).groupby("bucket", observed=True).agg(n=("y", "size"), predicted=("p", "mean"), actual=("y", "mean")).round(3)
    conf = np.maximum(pm, 1 - pm); win = np.where(pm >= 0.5, yt, 1 - yt)
    nights = S.loc[te, "date"].nunique()
    top = {f">={int(c*100)}%": (int((conf >= c).sum()), round(float((conf >= c).sum()) / nights, 1), round(float(win[conf >= c].mean()), 3), round(float(conf[conf >= c].mean()), 3)) for c in (.6, .65, .7, .75, .8, .85, .9)}
    over_side = {f">={int(c*100)}%": (int((pm >= c).sum()), round(float(yt[pm >= c].mean()), 3) if (pm >= c).sum() else None) for c in (.55, .6, .65, .7, .75)}
    # hot-hand check on the test years: after a hot last-5 vs a cold last-5, how does he do against the model WITHOUT the hot term?
    out[st] = {"coefs": coefs, "alpha": round(alpha, 4), "logloss_test": {k: round(v, 4) for k, v in ll.items()}, "top": top, "over_side": over_side}
    print(f"\n===== {st.upper()} =====  dispersion alpha={alpha:.3f}")
    print("effects (coef, std err):", coefs)
    print("log loss on 2025-26 + 2026-27 (lower is better):", out[st]["logloss_test"])
    print(cal.to_string())
    print("most-confident side: threshold -> (picks, per night, actual hit rate, predicted):", top)
    print("overs only: threshold -> (picks, actual hit rate):", over_side)
    S[st + "_line"] = line; S[st + "_p"] = P["full model"]; S[st + "_y"] = y

# ---------- goalies (starters) ----------
G = D[(D["pos"] == "G") & (D["starter"] == 1) & (D["toi"] >= 1200)].copy()
G = G.merge(team_feat, on=["game_id", "team"]).merge(opp_feat, on=["game_id", "opp"]).merge(lg, on="season").sort_values(["player_id", "date"])
gg = G.groupby(["player_id", "season"])
G["n_before"] = gg.cumcount(); G["sv_cum"] = gg["saves"].cumsum() - G["saves"]; G["sa_cum"] = gg["shots_against"].cumsum() - G["shots_against"]
G["svpct"] = (G["sv_cum"] + 0.905 * 300) / (G["sa_cum"] + 300)
G["full"] = (G["toi"] >= 3300).astype(int)
G["mu0"] = G["lg_sog"] * G["opp_sog_r"] * G["o_sf_r"] * G["svpct"] * 0.97      # team shots allowed x opponent shots taken x his save rate (a few starts end early)
G = G[G["n_before"] >= 3].copy()
Xg = sm.add_constant(pd.DataFrame({"home": G["home"].astype(float), "b2b": G["b2b"].astype(float), "opp_b2b": G["opp_b2b"].astype(float),
                                   "log_own_sa": np.log(G["opp_sog_r"]), "log_opp_sf": np.log(G["o_sf_r"])}))
trg, teg = G["season"].isin([2023, 2024]), G["season"].isin([2025, 2026])
mg = sm.GLM(G.loc[trg, "saves"], Xg[trg], family=sm.families.Poisson(), offset=np.log(G.loc[trg, "mu0"])).fit()
G["mu"] = np.exp(mg.predict(Xg, offset=np.log(G["mu0"]), which="linear"))
r = G.loc[trg]; a_g = max(0.0, float((((r["saves"] - r["mu"]) ** 2 - r["mu"]) / r["mu"] ** 2).mean()))
lineg = np.floor(G["mu"]) + 0.5; n = 1 / a_g if a_g > 1e-6 else None
pg = 1 - (ss.nbinom.cdf(np.floor(lineg), n, n / (n + G["mu"])) if n else ss.poisson.cdf(np.floor(lineg), G["mu"]))
yg = (G["saves"] > lineg).astype(int)
print("\n===== SAVES (starting goalies) =====  n test:", int(teg.sum()), " alpha=", round(a_g, 4))
print("effects:", {k: (round(float(mg.params[k]), 4), round(float(mg.bse[k]), 4)) for k in mg.params.index})
print("saves mean", round(G["saves"].mean(), 2), "sd", round(G["saves"].std(), 2), "| model resid sd", round((G.loc[teg, "saves"] - G.loc[teg, "mu"]).std(), 2),
      "| P(over nearest half-line) mean", round(float(pg[teg].mean()), 3), "actual", round(float(yg[teg].mean()), 3))
for off in (0, 2, 4):
    lo = (G.loc[teg, "saves"] < np.floor(G.loc[teg, "mu"]) + 0.5 - off).mean(); print(f"  under a line {off} below... wait")
    break
out["saves"] = {"coefs": {k: (round(float(mg.params[k]), 4), round(float(mg.bse[k]), 4)) for k in mg.params.index}, "alpha": round(a_g, 4)}

# ---------- do legs move together? ----------
te_s = S[S["season"].isin([2025, 2026])].copy()
te_s["res"] = te_s["sog_y"] - te_s["sog_p"]
top6 = te_s[te_s["toi_proj"] >= 17]
pairs = top6.merge(top6, on=["game_id"], suffixes=("_a", "_b"))
pairs = pairs[pairs["player_id_a"] < pairs["player_id_b"]]
same = pairs[pairs["team_a"] == pairs["team_b"]]; oppo = pairs[pairs["team_a"] != pairs["team_b"]]
print("\n===== Do shots-on-goal results move together? (correlation of over/under surprises, players with 17+ min) =====")
print("teammates, same game:", round(float(np.corrcoef(same["res_a"], same["res_b"])[0, 1]), 3), f"({len(same):,} pairs)")
print("opponents, same game:", round(float(np.corrcoef(oppo["res_a"], oppo["res_b"])[0, 1]), 3), f"({len(oppo):,} pairs)")
te_s["res_pts"] = te_s["points_y"] - te_s["points_p"]
pp = te_s[te_s["toi_proj"] >= 17].merge(te_s[te_s["toi_proj"] >= 17], on="game_id", suffixes=("_a", "_b")); pp = pp[pp["player_id_a"] < pp["player_id_b"]]
print("points, teammates:", round(float(np.corrcoef(pp[pp.team_a == pp.team_b]["res_pts_a"], pp[pp.team_a == pp.team_b]["res_pts_b"])[0, 1]), 3),
      "| points, opponents:", round(float(np.corrcoef(pp[pp.team_a != pp.team_b]["res_pts_a"], pp[pp.team_a != pp.team_b]["res_pts_b"])[0, 1]), 3))
own = te_s[te_s["toi_proj"] >= 17]
print("same player, shots vs points surprise:", round(float(np.corrcoef(own["res"], own["res_pts"])[0, 1]), 3))
json.dump(out, open("/home/claude/study/results.json", "w"), indent=1)
S.to_pickle("/home/claude/study/skaters.pkl"); G.to_pickle("/home/claude/study/goalies.pkl")
