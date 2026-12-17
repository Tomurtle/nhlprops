"""Read-only health check: runs the app's own slate + board code on the live feeds and writes
a count of what survives each filter to research/diag/latest.md. Places no orders, prints no keys."""
import os, sys, warnings, logging, collections
from datetime import datetime
warnings.filterwarnings("ignore"); logging.disable(logging.CRITICAL)
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(here, "dashboard.py")).read().split("# ================================ UI Layout")[0]
ns = {"__file__": os.path.join(here, "dashboard.py"), "__name__": "dash"}
exec(compile(src, "dashboard.py", "exec"), ns)
g = type("NS", (), ns)
out = []
def P(*a): out.append(" ".join(str(x) for x in a))
try:
    games, cands, meta = g.fetch_slate()
except Exception as e:
    P("fetch_slate failed:", type(e).__name__, str(e)[:300]); games, cands, meta = [], [], {}
now = datetime.now(g.MST)
P("# Board check", now.strftime("%a %d %b %H:%M MT"), "app", g.APP_VERSION)
for k in ("px_games", "book_games", "px_props", "px_unmatched", "book_props", "credits_used", "credits_left"):
    P(f"- {k}: {meta.get(k)}")
for n in meta.get("notes", []): P("- note:", n)
P("- candidates:", len(cands))
P("\n## Candidates by venue / fair source")
for k, v in sorted(collections.Counter((c["Kind"], c["Venue"], c["FairSrc"]) for c in cands).items()): P("-", k, v)
P("\n## Candidates by market (venue kind)")
for k, v in sorted(collections.Counter((c["Kind"], c["Market"]) for c in cands).items()): P("-", k, v)
for kind in ("book", "px"):
    cs = [c for c in cands if c["Kind"] == kind]
    P(f"\n## {kind}: edge spread ({len(cs)} offers)")
    for th in (5, 3, 2, 1, 0, -1, -2, -3, -4, -6, -10):
        P(f"- edge >= {th}%: {sum(c['EV'] >= th for c in cs)}  (Novig-backed {sum(c['EV'] >= th and c['FairSrc'] == 'Novig' for c in cs)})")
    if kind == "px":
        P("- with liquidity >= 25:", sum((c["Liquidity ($)"] or 0) >= 25 for c in cs))
    P("\nTop 15 by edge:")
    for c in sorted(cs, key=lambda c: -c["EV"])[:15]:
        P(f"- {c['Market']} | {c['Side']} {c['Line']:g} | price {c['Price']:+d} | fair {c['Fair']*100:.1f}% | edge {c['EV']:+.1f}% | src {c['FairSrc']} | books {c['Books']} | liq {c['Liquidity ($)']} | flags {len(c.get('Flags') or [])}")
P("\n## Board at different settings")
for name, f in [("defaults", {}), ("show all", {"show_all": True}), ("book edge -2", {"min_edge_book": -2.0}),
                ("px edge 0", {"min_edge": 0.0}), ("px edge 0, liq 0", {"min_edge": 0.0, "min_liq": 0}), ("24h off", {"only_24h": False})]:
    try:
        df, pool, ng = g.build_board(cands, {**g.DEFAULTS, "show_px": True, **f}, now)
        P(f"- {name}: singles {len(df)} (FanDuel {int((df['Kind']=='book').sum()) if len(df) else 0}, ProphetX {int((df['Kind']=='px').sum()) if len(df) else 0}), parlay legs {len(pool)}, games {ng}")
    except Exception as e:
        P(f"- {name}: FAILED {type(e).__name__} {str(e)[:200]}")
P("\n## Game start times seen")
for gm in sorted(games, key=lambda x: str(x.get("tip_utc")))[:20]: P("-", gm.get("away"), "@", gm.get("home"), gm.get("tip_utc"), "px" if gm.get("eid") else "")
os.makedirs(os.path.join(here, "research", "diag"), exist_ok=True)
open(os.path.join(here, "research", "diag", "latest.md"), "w").write("\n".join(out) + "\n")
print("\n".join(out))
