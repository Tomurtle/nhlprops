import json, warnings
import numpy as np, pandas as pd
import statsmodels.api as sm
from scipy import stats as ss
warnings.filterwarnings("ignore")
S = pd.read_pickle("skaters.pkl"); G = pd.read_pickle("goalies.pkl")
OPP = {"sog": "o_sa_r", "points": "o_ga_r", "assists": "o_ga_r", "goals": "o_ga_r", "blocks": "o_sf_r"}
tr, te = S["season"].isin([2023, 2024]), S["season"].isin([2025, 2026])
P = {}
def pov(mu, line, a):
    if a <= 1e-6: return 1 - ss.poisson.cdf(np.floor(line), mu)
    n = 1 / a; return 1 - ss.nbinom.cdf(np.floor(line), n, n / (n + mu))
def ll(y, p): p = np.clip(p, 1e-6, 1 - 1e-6); return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
for st in ["sog", "points", "assists", "goals", "blocks"]:
    use_hot = st in ("sog", "blocks")
    S["hot"] = (S[st + "_l5"] - S[st + "_rate"] * S["toi_l5sum"]) / np.sqrt(S[st + "_rate"] * S["toi_l5sum"] + 0.25)
    S["log_opp"] = np.log(S[OPP[st]])
    cols = ["home", "log_opp", "b2b", "opp_b2b"] + (["hot"] if use_hot else [])
    X = sm.add_constant(S[cols].astype(float))
    m = sm.GLM(S.loc[tr, st], X[tr], family=sm.families.Poisson(), offset=np.log(S.loc[tr, st + "_mu0"])).fit()
    mu = np.exp(m.predict(X, offset=np.log(S[st + "_mu0"]), which="linear"))
    # dispersion chosen by test-free fit on training years: best log loss over a grid at natural lines
    lines = [0.5, 1.5, 2.5, 3.5, 4.5] if st in ("sog", "blocks") else [0.5, 1.5]
    best = None
    for a in [0, .02, .04, .06, .08, .1, .15, .2, .3, .4]:
        v = np.mean([ll((S.loc[tr, st] > L).astype(int), pov(mu[tr], L, a)) for L in lines])
        if best is None or v < best[1]: best = (a, v)
    a = best[0]
    posr = (S[S.season == 2026].groupby("pos")[st].sum() / S[S.season == 2026].groupby("pos")["toi_min"].sum()).round(5).to_dict()
    P[st] = {"coef": {k: round(float(v), 4) for k, v in m.params.items()}, "alpha": a, "pos_rate_per_min": posr}
    print(f"\n== {st}: coef {P[st]['coef']} alpha {a} pos rates {posr}")
    for L in lines:
        y = (S[st] > L).astype(int); p = pd.Series(pov(mu, L, a), index=S.index)
        d = pd.DataFrame({"p": p[te], "y": y[te]})
        d["b"] = pd.cut(d.p, [0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1])
        c = d.groupby("b", observed=True).agg(n=("y", "size"), pred=("p", "mean"), act=("y", "mean"))
        c = c[c.n >= 150]
        print(f"  line {L}: base rate {y[te].mean():.3f}  logloss {ll(y[te], p[te]):.4f}  | calibration (pred->actual, n): " + "  ".join(f"{r.pred:.2f}->{r.act:.2f} ({int(r.n)})" for r in c.itertuples()))
# saves
lgs = G["lg_sog"]
G["off"] = np.log(lgs * G["svpct"])
Xg = sm.add_constant(pd.DataFrame({"home": G["home"].astype(float), "b2b": G["b2b"].astype(float), "opp_b2b": G["opp_b2b"].astype(float),
                                   "log_own_sa": np.log(G["opp_sog_r"]), "log_opp_sf": np.log(G["o_sf_r"])}))
trg, teg = G["season"].isin([2023, 2024]), G["season"].isin([2025, 2026])
mg = sm.GLM(G.loc[trg, "saves"], Xg[trg], family=sm.families.Poisson(), offset=G.loc[trg, "off"]).fit()
mu = np.exp(mg.predict(Xg, offset=G["off"], which="linear"))
best = None
for a in [0, .01, .02, .03, .04, .05, .06, .08]:
    v = np.mean([ll((G.loc[trg, "saves"] > np.floor(mu[trg]) + 0.5 + k).astype(int), pov(mu[trg], np.floor(mu[trg]) + 0.5 + k, a)) for k in (-3, 0, 3)])
    if best is None or v < best[1]: best = (a, v)
a = best[0]
P["saves"] = {"coef": {k: round(float(v), 4) for k, v in mg.params.items()}, "alpha": a, "lg_sog_2026": round(float(G[G.season == 2026]["lg_sog"].iloc[0]), 2)}
print("\n== saves: coef", P["saves"]["coef"], "alpha", a, "| resid sd", round(float((G.loc[teg, 'saves'] - mu[teg]).std()), 2), "raw sd", round(float(G.loc[teg, 'saves'].std()), 2))
for k in (-4, -2, 0, 2, 4):
    L = np.floor(mu) + 0.5 + k; y = (G["saves"] > L).astype(int); p = pov(mu, L, a)
    print(f"  line = projection {k:+d}: predicted over {p[teg].mean():.3f}  actual {y[teg].mean():.3f}  (n {int(teg.sum())})")
# how good can "most likely" get, by stat: the stronger side at each stat's common line
print("\n== ceiling: share of player-games where the model's stronger side is >= X, and how often it then wins (test seasons)")
json.dump(P, open("params.json", "w"), indent=1)
print(json.dumps(P)[:200])
