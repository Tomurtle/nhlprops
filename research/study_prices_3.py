import warnings, logging, math
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
import numpy as np, pandas as pd
B = pd.read_pickle("bets.pkl")
exec(open("odds_study.py").read().split("# ---- model for each prop")[0].split("print(f\"\\n=== 1.")[0])
nv = W[(W.book == "novig") & W.devig.notna()][key + ["devig"]].rename(columns={"devig": "novig"})
B = B.merge(nv, on=key, how="inner")
B["fo"] = np.where(B.side == "Over", B.fair, 1 - B.fair)
B["dec"] = (B.ev / 100 + 1) / B.fair
MINE = ["fanduel", "draftkings", "betmgm", "williamhill_us"]
def summ(s):
    n = len(s)
    return "n 0" if n == 0 else f"n {n:5d} win {s.win.mean()*100:5.1f}% ROI {s.pnl.mean()*100:+6.1f}% (±{s.pnl.std()/math.sqrt(n)*100:.1f}) [Over {int((s.side=='Over').sum())}/Under {int((s.side=='Under').sum())}]"
for label, w in (("Fair = sportsbook middle (today)", 0.0), ("Fair = half books, half Novig", 0.5), ("Fair = Novig alone", 1.0)):
    fo = (1 - w) * B.fo + w * B.novig
    f = np.where(B.side == "Over", fo, 1 - fo); ev = (f * B.dec - 1) * 100
    print(label)
    for name, m in (("ProphetX", B.book == "prophetx"), ("His four books", B.book.isin(MINE)), ("All sportsbooks", ~B.book.isin(["prophetx", "novig", "betopenly"]))):
        for lo, hi in ((0, 2), (2, 12)):
            print(f"   {name:16s} edge {lo}-{hi}%: {summ(B[m & (ev >= lo) & (ev < hi)])}")
# with Novig-based fair, likely sides
fo = 0.5 * B.fo + 0.5 * B.novig; B["f2"] = np.where(B.side == "Over", fo, 1 - fo); B["ev2"] = (B.f2 * B.dec - 1) * 100
C = B[B.book.isin(MINE + ["prophetx"])].sort_values("dec", ascending=False).drop_duplicates(["game_id", "player_id", "stat", "line", "side"])
print("Likely sides at the best of ProphetX + four books, by blended fair chance:")
for lo, hi in ((.5, .55), (.55, .6), (.6, .65), (.65, .7), (.7, .93)):
    s = C[(C.f2 >= lo) & (C.f2 < hi)]
    print(f"   {lo:.2f}-{hi:.2f}: n {len(s)} win {s.win.mean()*100:.1f}% (fair said {s.f2.mean()*100:.1f}%) ROI {s.pnl.mean()*100:+.1f}% (±{s.pnl.std()/math.sqrt(len(s))*100:.1f})")
print("ROBUST: Novig-alone fair, sportsbook picks, by half of the dates and by stat/side/book")
days = sorted(P.game_day.unique()); h1 = set(days[: len(days) // 2])
gd = W[["game_id", "game_day"]].drop_duplicates(); B = B.merge(gd, on="game_id")
f = np.where(B.side == "Over", B.novig, 1 - B.novig); B["evn"] = (f * B.dec - 1) * 100; B["fn"] = f
SB = B[~B.book.isin(["prophetx", "novig", "betopenly"]) & (B.evn >= 2) & (B.evn < 12)]
print("   first half :", summ(SB[SB.game_day.isin(h1)])); print("   second half:", summ(SB[~SB.game_day.isin(h1)]))
for c in ("stat", "side", "book"):
    for k, s in SB.groupby(c): print(f"   {c} {k:16s} {summ(s)}  fair said {s.fn.mean()*100:.1f}%")
one = SB.sort_values("evn", ascending=False).drop_duplicates(["game_id", "player_id", "stat", "line", "side"])
print("   one bet per prop (best book):", summ(one), f" per game-night: {len(one)/B.game_day.nunique():.1f}", f"avg price dec {one.dec.mean():.2f}")
print("   Novig margin (two-sided) median:", round(float((W[W.book=='novig'].hold.median()-1)*100),1), "%; share of 3+book props where Novig is two-sided:", round(len(nv)/len(P[P.n>=3]),2))
m4 = SB[SB.book.isin(MINE)]; print("   his four books, edge 1-12%:", summ(B[B.book.isin(MINE) & (B.evn >= 1) & (B.evn < 12)]))
