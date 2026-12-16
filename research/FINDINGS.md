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
