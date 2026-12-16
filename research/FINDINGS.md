# Accuracy study, 15 Dec 2026

Data: every NHL regular-season box score for 2023-24, 2024-25, 2025-26 and 2026-27 to 14 Dec
(4,471 games, about 179,000 player-games), pulled free from the NHL's public feed by
`pull_nhl_history.py`. The model was fitted on the first two seasons and checked on the last two.

What moves a player's numbers (effect on his expected count):

| Factor | Shots on goal | Points | Assists | Goals | Blocked shots |
|---|---|---|---|---|---|
| Opponent 10% above average (shots allowed / goals allowed / shots taken) | +9% | +7% | +8% | +7% | +9% |
| Home ice | +4% | +9% | +9% | +9% | -3% |
| Second night of a back-to-back | -3% | -6% | -6% | -7% | none |
| Opponent played last night | +2% | +4% | +4% | +4% | none |
| Hot last five games (per standard unit) | +2% | none | none | none | +2% |

- A player's own per-minute rate and projected ice time give almost all of the predictive power.
  The factors above add a little on top.
- Scoring streaks (points, assists, goals) did not carry over at all. Shot streaks carry over slightly.
- Saves are the hardest stat: knowing both teams' shot rates explains little of the night-to-night swing.
- Calibration on unseen seasons was within a point or two at every common line (see the study output).
- Shots-on-goal results for two players in the same game are almost unrelated (correlation 0.01).
  Points for teammates move together (0.12), and so do one player's shots and points (0.12).

Not tested: whether the model beats the sportsbooks' prices. That needs historical odds, which cost
The Odds API credits. Until then the app moves only 30% of the way from the books' fair chance toward
the model, capped at 5 points, and saves both numbers with every pick so the right weight can be fitted.

# Price test, 15 Dec 2026

Data: sportsbook, Novig and ProphetX prop prices one hour before each game for 111 games, 28 Nov to
12 Dec 2026 (shots, points, assists, saves), from The Odds API's history; 9,036 credits. Lined up with
the real box scores: about 5,100 props priced by three or more sportsbooks.

- **Novig is the better fair chance.** Its two-sided price beat the middle of the sportsbooks on every
  stat (log loss 0.6619 vs 0.6636). Sportsbooks overstate Overs by about a point.
- **Beating the sportsbooks' middle value did not pay.** Picks flagged that way lost: ProphetX -17% (128
  bets, +/-12), Novig -8% (1,061 bets, +/-4), the four target sportsbooks -7% (73 bets, +/-13).
- **Beating Novig's fair chance at a sportsbook did pay in this sample.** Edge 2-12%, one bet per prop at
  the best sportsbook: 284 bets, 57.4% winners at an average price of about even money, +15% (+/-6).
  Positive in both halves of the dates and at every sportsbook; about four in five were Unders, mostly
  shots on goal. The return is larger than the edge claimed, so part of it is luck.
- **ProphetX rarely beat Novig.** Only 21 ProphetX prices did so by 2% or more in 15 game-nights.
- **Blind bets:** every Over lost 7.2%, every Under 3.6%, at the best price among ProphetX and the four books.
- **Likelihood is well measured.** Sides rated 60-65% won 64.5%; 65-70% won 69.3%; 70%+ won 74.2%.
- **The model:** against real prices it added a little for shots and assists (best weight about 0.3, wide
  range) and nothing for points or saves. The app uses 0.2 for shots and assists and 0 elsewhere.

Limits: 15 game-nights; one snapshot an hour before the game; three versions of the fair chance were
compared on the same data; goals, blocked shots and power-play points were not in the pull.

# Shots ladder for parlays, 15 Dec 2026

- Novig prices both sides of every rung of the shots ladder (0.5 to 5.5). Across 4,341 rungs in the price
  test its fair chance matched results closely, including the high end (76% fair -> 79% actual; 84% -> 85%).
- The six most likely shots Overs each night (one per player, at most three per game) averaged 84% a leg.
  The 6-leg parlay hit on 7 of 15 nights (expected 37%); the 8-leg on 3 of 14 (expected 24%).
- A three-game sample of FanDuel's ladder (13 Dec) was priced a median 4.5% under Novig's fair chance per
  leg in the 75%+ range, so a 6-leg parlay is roughly 25% under fair.
