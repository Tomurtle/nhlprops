import glob, warnings, logging, math
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
import numpy as np, pandas as pd
from scipy.optimize import minimize_scalar
exec(open("odds_study.py").read().split("# ---- model for each prop")[0].split("print(f\"\\n=== 1.")[0])   # rebuild W, P
def lgt(p): p = np.clip(p, 1e-4, 1 - 1e-4); return np.log(p / (1 - p))
def inv(x): return 1 / (1 + np.exp(-x))
def ll(y, p): p = np.clip(p, 1e-6, 1 - 1e-6); return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
P3 = P[P.n >= 3].copy()
nv = W[(W.book == "novig") & W.devig.notna()][key + ["devig"]].rename(columns={"devig": "novig"})
px = W[(W.book == "prophetx") & W.devig.notna()][key + ["devig"]].rename(columns={"devig": "px"})
A = P3.merge(nv, on=key, how="left").merge(px, on=key, how="left")
days = sorted(A.game_day.unique()); first = set(days[: len(days) // 2])
A["half"] = np.where(A.game_day.isin(first), 1, 2)
print("props:", len(A), "with Novig two-sided:", int(A.novig.notna().sum()), "with ProphetX two-sided:", int(A.px.notna().sum()))
print("\n== Which fair chance is most accurate? (log loss, lower is better; same props in each row)")
both = A[A.novig.notna()]
for st, d in list(both.groupby("stat")) + [("ALL", both)]:
    print(f"  {st:8s} n {len(d):5d} | sportsbook middle {ll(d.y, d.fair):.4f} | Novig {ll(d.y, d.novig):.4f} | half-and-half {ll(d.y, (d.fair + d.novig) / 2):.4f} | overs: books say {d.fair.mean():.3f} Novig says {d.novig.mean():.3f} actual {d.y.mean():.3f}")
# one-number correction: shift every Over's fair chance down on the log-odds scale; fit on the first half, test on the second
print("\n== Correcting the Over bias (fit on first half of the dates, tested on the second half)")
shifts = {}
for st, d in list(A.groupby("stat")) + [("ALL", A)]:
    d1, d2 = d[d.half == 1], d[d.half == 2]
    f = lambda s, dd: ll(dd.y, inv(lgt(dd.fair) + s))
    s1 = minimize_scalar(lambda s: f(s, d1), bounds=(-.5, .5), method="bounded").x
    sall = minimize_scalar(lambda s: f(s, d), bounds=(-.5, .5), method="bounded").x
    shifts[st] = sall
    pts = (inv(lgt(0.5) + sall) - 0.5) * 100
    print(f"  {st:8s} first-half shift {s1:+.3f}; second half log loss before {f(0, d2):.4f} after {f(s1, d2):.4f} | all-dates shift {sall:+.3f} (= {pts:+.1f} points on a 50% over) | 2nd half overs: fair {d2.fair.mean():.3f} corrected {inv(lgt(d2.fair) + s1).mean():.3f} actual {d2.y.mean():.3f}")
# slope too? (do long shots need more correction)
import statsmodels.api as sm
for st, d in list(A.groupby("stat")) + [("ALL", A)]:
    m = sm.Logit(d.y, sm.add_constant(lgt(d.fair))).fit(disp=0)
    print(f"  {st:8s} actual log-odds = {m.params.iloc[0]:+.3f} + {m.params.iloc[1]:.3f} x books' log-odds  (se {m.bse.iloc[0]:.3f}, {m.bse.iloc[1]:.3f})")
# ---- re-test the strategy with the corrected fair chance (correction fitted on half 1, bets from half 2) ----
B = pd.read_pickle("bets.pkl").merge(A[key + ["half", "novig"]].drop_duplicates(key), left_on=["game_id", "player_id", "stat", "line"], right_on=key, how="left")
d1 = A[A.half == 1]; s_by = {st: minimize_scalar(lambda s: ll(g.y, inv(lgt(g.fair) + s)), bounds=(-.5, .5), method="bounded").x for st, g in d1.groupby("stat")}
B["fo"] = np.where(B.side == "Over", B.fair, 1 - B.fair)
B["fo_c"] = inv(lgt(B.fo) + B.stat.map(s_by)); B["fair_c"] = np.where(B.side == "Over", B.fo_c, 1 - B.fo_c)
B["dec"] = (B.ev / 100 + 1) / B.fair; B["ev_c"] = (B.fair_c * B.dec - 1) * 100
def summ(d):
    n = len(d)
    if n == 0: return "n 0"
    return f"n {n:5d}  win {d.win.mean()*100:5.1f}%  corrected fair {d.fair_c.mean()*100:5.1f}%  ROI {d.pnl.mean()*100:+6.1f}% (±{d.pnl.std()/math.sqrt(n)*100:.1f})"
MINE = ["fanduel", "draftkings", "betmgm", "williamhill_us"]
print("\n== Strategy re-test on the second half of the dates, using the corrected fair chance")
H2 = B[B.half == 2]
for name, d in (("ProphetX", H2[H2.book == "prophetx"]), ("Novig", H2[H2.book == "novig"]), ("His four sportsbooks", H2[H2.book.isin(MINE)]), ("All sportsbooks", H2[~H2.book.isin(["prophetx", "novig", "betopenly"])])):
    print(f"-- {name}")
    for lo, hi in ((-100, 0), (0, 2), (2, 12)):
        s = d[(d.ev_c >= lo) & (d.ev_c < hi)]
        print(f"   corrected edge {lo:>4}..{hi:<3}%: {summ(s)}" + (f"   [Over {int((s.side=='Over').sum())} / Under {int((s.side=='Under').sum())}]" if len(s) else ""))
# full sample, in-sample correction, for size
B["fo_ca"] = inv(lgt(B.fo) + B.stat.map(shifts)); B["fair_ca"] = np.where(B.side == "Over", B.fo_ca, 1 - B.fo_ca); B["ev_ca"] = (B.fair_ca * B.dec - 1) * 100
print("\n== Same, all dates (correction fitted on the same data, so slightly flattering)")
for name, d in (("ProphetX", B[B.book == "prophetx"]), ("Novig", B[B.book == "novig"]), ("His four sportsbooks", B[B.book.isin(MINE)])):
    for lo, hi in ((0, 2), (2, 12)):
        s = d[(d.ev_ca >= lo) & (d.ev_ca < hi)]
        n = len(s)
        print(f"   {name:22s} edge {lo}..{hi}%: n {n:5d}  win {s.win.mean()*100:5.1f}%  ROI {s.pnl.mean()*100:+6.1f}% (±{s.pnl.std()/math.sqrt(max(n,1))*100:.1f})  [Over {int((s.side=='Over').sum())} / Under {int((s.side=='Under').sum())}]")
# ---- unders / likely side at the best of ProphetX + four books ----
print("\n== Blind test: every Under vs every Over at the best price among ProphetX and his four books (3+ books)")
C = B[B.book.isin(MINE + ["prophetx"])].sort_values("dec", ascending=False).drop_duplicates(["game_id", "player_id", "stat", "line", "side"])
for st, d in list(C.groupby("stat")) + [("ALL", C)]:
    o, u = d[d.side == "Over"], d[d.side == "Under"]
    print(f"  {st:8s} Overs: n {len(o)} win {o.win.mean()*100:.1f}% ROI {o.pnl.mean()*100:+.1f}% (±{o.pnl.std()/math.sqrt(len(o))*100:.1f}) | Unders: n {len(u)} win {u.win.mean()*100:.1f}% ROI {u.pnl.mean()*100:+.1f}% (±{u.pnl.std()/math.sqrt(len(u))*100:.1f})")
print("  where each side's best price came from:", C.groupby(["side", "book"]).size().unstack(fill_value=0).to_dict("index"))
print(json.dumps({k: round(float(v), 3) for k, v in shifts.items()}) if (json := __import__("json")) else "")
