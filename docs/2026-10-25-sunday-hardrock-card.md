# Week 7 Sunday Hard Rock card, 2026-10-25

Do not type a ticket. Do not submit a bet. This file is a research card for a $25.00 bankroll.

The slate is unplayed. Model EV is not realized EV. A same-game haircut decimal is not a Hard Rock price.

## Verdict

Mode B. The stake sum is $25.00 across 9 tickets. The highest game exposure is $4.00. The game cap is $6.25. The ticket cap is $4.00.

Quarter target counts come from the week-6 player file. That file lags the week-7 cache by one week.

## Card

| Ticket # | Tier | Game & Kick ET | Exact Legs & Side | Book Price | Model Prob | Tax-Adjusted EV % | Stake $ | T-90 Check Note |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 1 | B | GB @ DET, 4:25 PM ET | Jahmyr Gibbs receptions_q4 over 1.5 (+170); Josh Jacobs rec_yds over 9.5 (-115) | SGP not captured; haircut decimal 4.406 | 0.470291 | 107.2% | $2.00 | scheme lean |
| 2 | B | TB @ CAR, 1:00 PM ET | Sean Tucker rush_yds over 7.5 (-115) | -115 | 0.976177 | 82.5% | $4.00 | scheme lean |
| 3 | B | PIT @ NO, 9:30 AM ET | Rico Dowdle rush_yds over 28.5 (-120) | -120 | 0.994917 | 82.4% | $4.00 | Q confirm at inactives; scheme lean |
| 4 | B | SF @ ATL, 1:00 PM ET | Christian McCaffrey rush_yds over 54.5 (-115) | -115 | 0.946460 | 76.9% | $4.00 | scheme lean |
| 5 | B | CLE @ TEN, 1:00 PM ET | Tony Pollard receptions_q4 over 0.5 (+165) | +165 | 0.588326 | 55.9% | $2.00 | none |
| 6 | B | NYG @ HOU, 1:00 PM ET | Tyrone Tracy Jr. receptions_q4 over 0.5 (+130) | +130 | 0.622220 | 43.1% | $2.00 | roof TBD confirm at T-90 |
| 7 | B | DEN @ ARI, 4:05 PM ET | Tyler Allgeier receptions_q4 under 0.5 (-125) | -125 | 0.784139 | 41.1% | $2.64 | roof TBD confirm at T-90 |
| 8 | B | MIA @ NYJ, 1:00 PM ET | Jaylen Wright rush_yds over 15.5 (-115) | -115 | 0.749301 | 40.1% | $2.36 | scheme lean |
| 9 | B | IND @ MIN, 1:00 PM ET | Jonathan Taylor receptions_q4 under 0.5 (-105) | -105 | 0.689890 | 34.7% | $2.00 | none |

## Exposure

| Game | Exposure |
| --- | ---: |
| TB @ CAR | $4.00 |
| PIT @ NO | $4.00 |
| SF @ ATL | $4.00 |
| DEN @ ARI | $2.64 |
| MIA @ NYJ | $2.36 |
| GB @ DET | $2.00 |
| CLE @ TEN | $2.00 |
| NYG @ HOU | $2.00 |
| IND @ MIN | $2.00 |

## Rules that built the rows

1. Sunday daytime is 2026-10-25 from 9:30 AM ET through 4:25 PM ET. Thursday, Sunday night, and Monday stay off.
2. A single needs EV after vig of at least 0.08. Tier 1 is a running-back checkdown over at 0.5.
3. Tier 2 is a validated quarter market or a named scheme over. A scheme row is a lean, not a two-key cell.
4. A same-game slip uses distinct players, or orthogonal stats for one player. The 55% tax must apply. Tax-adjusted EV must be at least 0.08.
5. The same player does not appear on two tickets. `receptions_qX` and `rec_yds_qX` do not share a slip.
6. Out, IR, and doubtful players stay off. Cleveland pass props stay off until a quarterback is confirmed. Baltimore passes use Tyler Huntley.
7. `grade_card.py` settles a saved ledger from play-by-play. It does not open Hard Rock history.
