import warnings, logging, math, glob
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
import numpy as np, pandas as pd
src = open("odds_study.py").read().split("# ---- model for each prop")[0].split("print(f\"\\n=== 1.")[0].replace('sorted(glob.glob("/home/claude/nhlprops/research/odds/*.csv.gz"))', '[f for f in sorted(glob.glob("/home/claude/nhlprops/research/odds/*.csv.gz")) if "2026-12-13" not in f]')
exec(src)
N = W[(W.book == "novig") & (W.stat == "sog") & W.hold.between(1.0, 1.10)].copy()
N["fair"] = N.io / N.hold; N = N[N.actual != N.line]
print("RESULT Novig shots lines, all rungs of the ladder:", len(N), "| by line:", N.groupby("line").size().to_dict())
N["b"] = pd.cut(N.fair, [0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1])
c = N.groupby("b", observed=True).agg(n=("y", "size"), fair=("fair", "mean"), actual=("y", "mean"))
print("RESULT calibration (Novig fair -> actual, n): " + "  ".join(f"{r.fair:.2f}->{r.actual:.2f} ({int(r.n)})" for r in c.itertuples()))
days = sorted(N.game_day.unique())
for lo, hi, n in ((.62, .92, 6), (.62, .92, 8), (.70, .92, 6), (.70, .92, 8)):
    res = []
    for d in days:
        s = N[(N.game_day == d) & N.fair.between(lo, hi)].sort_values("fair", ascending=False).drop_duplicates("player_id")
        s = s.groupby("game_id").head(3)
        if len(s) < n: res.append(None); continue
        t = s.head(n); res.append((bool(t.y.all()), float(t.fair.prod()), int(t.y.sum()), float(t.fair.mean())))
    ok = [r for r in res if r]
    print(f"RESULT top {n} Overs by fair chance (each {lo:.0%}-{hi:.0%}): possible {len(ok)}/{len(days)} nights | avg leg {np.mean([r[3] for r in ok])*100:.0f}% | est. hit chance {np.mean([r[1] for r in ok])*100:.0f}% | legs won {np.mean([r[2] for r in ok]):.1f} of {n} | parlays hit {sum(r[0] for r in ok)}/{len(ok)}")
