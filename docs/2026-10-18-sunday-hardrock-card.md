# Week 6 Sunday Hard Rock card, 2026-10-18

Do not type a ticket. Do not submit a bet. This file is a research card for a $15.00 bankroll.

The slate is unplayed. Model EV is not realized EV. A same-game haircut decimal is not a Hard Rock price. A cross-game EV is a model product. It is not a captured parlay edge.

## Verdict

Mode A. The scored Sunday file has 155 promoted legs at EV >= 0.08 across 11 games. The builder uses fixed cent bands. Tier 1 is 6 tickets at $1.50 ($9.00). Tier 2 is 6 tickets at $0.75 ($4.50). Tier 3 is 3 tickets at $0.50 ($1.50). The stake sum is $15.00. The highest game exposure is $2.75. The cap is $4.50.

The handoff also names a 12-to-14 ticket count. Those three bands sum to $15.00 only as 6 + 6 + 3. The card has 15 tickets. `slip_kelly` and `jev_sizing.py` do not size this card. If the slate cannot fill six anchors, the builder stops. It does not build a Mode B card.

`python3 -m ceminiparlays.sunday_card` printed `mode=A qualifying_legs=155 games=11 stake_cents=1500` and the table below. `validate_card` checks the $15.00 sum, the $4.50 game cap, the hard-exclude names, and a same-player `receptions_qX` + `rec_yds_qX` pair.

## Card

The cell values match that command. Book price on a tier-2 row is a research haircut. It is not the displayed SGP price.

| Ticket | Tier | Game and kick ET | Legs and side | Book price | Model prob | Tax-adjusted EV % | Stake | T-90 note |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 1 | 1 | LAC @ KC, 4:25 PM ET | Justin Herbert rush_yds_q4 over 2.5 (-110) | -110 | 0.816709 | 55.9% | $1.50 | none |
| 2 | 1 | ARI @ LAR, 4:05 PM ET | Matthew Stafford pass_yds_q4 over 52.5 (-115) | -115 | 0.811888 | 51.8% | $1.50 | none |
| 3 | 1 | TEN @ IND, 1:00 PM ET | Jonathan Taylor rush_yds_q4 under 19.5 (-115) | -115 | 0.789209 | 47.5% | $1.50 | none |
| 4 | 1 | BUF @ LV, 4:25 PM ET | James Cook III rush_yds_q4 under 19.5 (-115) | -115 | 0.784427 | 46.7% | $1.50 | Validated side is the quarter under |
| 5 | 1 | BAL @ CLE, 1:00 PM ET | Tyler Huntley pass_yds_q4 over 36.5 (-115) | -115 | 0.783922 | 46.6% | $1.50 | Lamar Jackson is on the operator scratch list |
| 6 | 1 | NYJ @ NE, 1:00 PM ET | Romeo Doubs receptions_q4 over 0.5 (+120) | +120 | 0.659020 | 45.0% | $1.50 | none |
| 7 | 2 | ARI @ LAR, 4:05 PM ET | Colby Parkinson receptions_q4 over 0.5 (+230); Kyren Williams rec_yds_q4 over 0.5 (+140) | SGP not captured; haircut decimal 4.894 | 0.429389 | 110.1% | $0.75 | Displayed SGP price is not in the capture |
| 8 | 2 | NYJ @ NE, 1:00 PM ET | DeMario Douglas receptions_q4 over 0.5 (+145); Rhamondre Stevenson rec_yds_q4 over 0.5 (+125) | SGP not captured; haircut decimal 3.709 | 0.515942 | 91.4% | $0.75 | Displayed SGP price is not in the capture |
| 9 | 2 | TEN @ IND, 1:00 PM ET | Gunnar Helm receptions_q4 over 0.5 (-110); Keenan Allen rec_yds_q4 over 5.5 (-115) | SGP not captured; haircut decimal 2.698 | 0.613302 | 65.5% | $0.75 | Displayed SGP price is not in the capture |
| 10 | 2 | BAL @ CLE, 1:00 PM ET | Denzel Boston receptions_q4 over 0.5 (-200); Harold Fannin Jr. rec_yds_q4 over 6.5 (-110) | SGP not captured; haircut decimal 2.331 | 0.708648 | 65.2% | $0.75 | Displayed SGP price is not in the capture |
| 11 | 2 | CAR @ PHI, 1:00 PM ET | Chuba Hubbard receptions_q4 over 0.5 (-105); Darren Waller rec_yds_q4 over 0.5 (-110) | SGP not captured; haircut decimal 2.786 | 0.588400 | 63.9% | $0.75 | Displayed SGP price is not in the capture |
| 12 | 2 | PIT @ TB, 1:00 PM ET | Chris Godwin Jr. rec_yds_q4 over 3.5 (-115); Ted Hurst III receptions_q4 over 0.5 (+180) | SGP not captured; haircut decimal 3.706 | 0.427170 | 58.3% | $0.75 | Displayed SGP price is not in the capture; PIT@TB wind 16.6 mph, gust 23.0. Pass overs stay off |
| 13 | 3 | TEN @ IND / NYJ @ NE / NO @ NYG, 1:00 PM ET / 1:00 PM ET / 1:00 PM ET | Cam Ward rush_yds_q4 over 0.5 (+110); Hunter Henry receptions_q4 over 0.5 (+100); Tyler Shough pass_yds_q4 over 58.5 (-115) | +685 | 0.382043 | 200.0% | $0.50 | Cross-game product. Rho is 0. Haircut does not apply |
| 14 | 3 | CAR @ PHI / HOU @ JAX / LAC @ KC, 1:00 PM ET / 9:30 AM ET / 4:25 PM ET | Dameon Pierce rec_yds_q3 over 0.5 (+170); Trevor Lawrence pass_yds_q4 under 55.5 (-115); Kenneth Walker III rush_yds_q4 under 19.5 (-115) | +844 | 0.271538 | 156.3% | $0.50 | Cross-game product. Rho is 0. Haircut does not apply; HOU@JAX wind 13.4 mph, gust 22.8. Side is under. Pass overs stay off |
| 15 | 3 | CAR @ PHI / LAC @ KC / ARI @ LAR, 1:00 PM ET / 4:25 PM ET / 4:05 PM ET | Tanner McKee pass_yds_q4 over 54.5 (-115); Patrick Mahomes rush_yds_q4 over 0.5 (+115); Puka Nacua receptions_q4 over 1.5 (+110) | +744 | 0.281748 | 137.8% | $0.50 | Cross-game product. Rho is 0. Haircut does not apply; [WIND_REVIEW_NOTE] |

## Exposure

A cross-game ticket adds its $0.50 to each of its three games. The sum of the exposure column is above $15.00 for that reason. The stake column still sums to $15.00.

| Game | Tickets | Exposure |
| --- | --- | ---: |
| ARI @ LAR | 2, 7, 15 | $2.75 |
| TEN @ IND | 3, 9, 13 | $2.75 |
| NYJ @ NE | 6, 8, 13 | $2.75 |
| LAC @ KC | 1, 14, 15 | $2.50 |
| BAL @ CLE | 5, 10 | $2.25 |
| CAR @ PHI | 11, 14, 15 | $1.75 |
| BUF @ LV | 4 | $1.50 |
| PIT @ TB | 12 | $0.75 |
| NO @ NYG | 13 | $0.50 |
| HOU @ JAX | 14 | $0.50 |

## Rules that built the rows

1. Sunday daytime is `commence_time` on 2026-10-18. Thursday SEA @ DEN, Sunday night DAL @ GB, and Monday WAS @ SF stay off the card. Eastern time is UTC minus 4 hours.
2. A leg must be one of the seven promoted markets and must have EV >= 0.08. The markets are `rec_yds_q3`, `rec_yds_q4`, `receptions_q4`, `rush_yds_q4`, `pass_yds_q4`, `interceptions`, and `total_q3`.
3. An anchor needs model probability >= 0.60. The card takes one anchor per game. The sort is EV, then model probability, then player key.
4. A tier-2 ticket is a taxed 2-leg same-game slip. The two legs are different players. Tax-adjusted EV must be >= 0.08. The card takes one slip per game. A player who is already on an anchor or a slip stays off later tickets.
5. A tier-3 ticket is three legs in three games. The product of the three American decimals must sit in [5.5, 10.0]. That window is about +450 to +900. The joint model EV must be >= 0.08. Cross-game rho is 0, so the haircut does not apply. The book price is that product, written as American odds.
6. The same player cannot pair `receptions_qX` with `rec_yds_qX`. No ticket on this card has that pair. No ticket pairs two `first_td` legs. The scored file has no Sunday `first_td` row.
7. Pass-yard overs stay off for `PIT @ TB`, `HOU @ JAX`, and any `CLE` passer. Unders stay. Ticket 14 uses Trevor Lawrence `pass_yds_q4` under 55.5.
8. `[WIND_REVIEW_NOTE]` is only for `pass_yds_q4` or `first_td` in `LAC @ KC` or `CAR @ PHI`. Ticket 15 carries it because Tanner McKee is a `pass_yds_q4` over in `CAR @ PHI`. The rush legs and the receiving legs in those games do not get the tag.

## Book team on the scored row

The book team wins. Leave these codes as scored.

- Keenan Allen is IND. Ticket 9 is TEN @ IND.
- Romeo Doubs, DeMario Douglas, and Hunter Henry are NE.
- Dameon Pierce is PHI. Ticket 14 lists him on CAR @ PHI.
- Kenneth Walker III is KC on the rush under 19.5 row. The opponent is LAC.
- Tyler Huntley is BAL. He is not a CLE passer.

## Names that stay off

The operator hard-exclude list has these 24 names: Jalen Hurts, Saquon Barkley, Will Shipley, Lamar Jackson, Baker Mayfield, Dillon Gabriel, Rashee Rice, Breece Hall, Adonai Mitchell, David Montgomery, Tank Dell, Kyle Monangai, Jeremiyah Love, James Conner, Tre' Harris, Alec Pierce, Ashton Dulin, Theo Johnson, AJ Dillon, Jonathon Brooks, Michael Pittman Jr., Roman Wilson, Ben Skowronek, David Sills.

No file with 73 scratch names was on disk. This card does not invent the other 49 names.

The week-6 injury file has five `report_status` Out rows. They are also hard-excluded: Talanoa Hufanga, Pat Surtain II, Chazz Surratt, Drake Thomas, Zach Charbonnet. All five are DEN or SEA. That game date is 2026-10-15. The Sunday qualifying count stayed 155 after they were added. None of them is on a ticket.

The injury file does not mark the 24 operator names as Out. Several have practice status Did Not Participate and a blank `report_status`. That blank is not an Out. Lamar Jackson is one of those names. Ticket 5 still says he is on the operator list. Huntley remains the scored BAL leg.

The only `report_status` Questionable row is Riley Moss, DEN, CB. He has no card leg.

The operator wait list is skipped, not hard-excluded: Caleb Williams, DK Metcalf, Chris Olave, Alvin Kamara, A.J. Brown, TreVeyon Henderson, Tyler Warren, Quinshon Judkins, DJ Moore, Josh Palmer, Tyler Higbee. None of them is on a ticket. These wait-list legs clear EV >= 0.08 and were still skipped:

- Caleb Williams, CHI, `rush_yds_q4` over 1.5 at -120. Model probability 0.770927. EV 0.413366. His practice status is Full Participation. `report_status` is blank. The operator tag still skips him.
- Chris Olave, NO, `receptions_q4` over 1.5 at -105. EV 0.178153. Also `rec_yds_q4` over 15.5 at -115. EV 0.081182.
- Tyler Warren, IND, `rec_yds_q3` over 8.5 at -115. EV 0.126831. Also `receptions_q4` over 1.5 at +165. EV 0.086378.
- A.J. Brown, NE, `rec_yds_q4` over 5.5 at -115. EV 0.081255. The injury row lists him on NE.

The week-6 roster file has week stuck at 1. This card does not read that status as week-6 health.

## Example anchors that the score file does not support

- Justin Herbert `rush_yds_q4` over 2.5 is ticket 1.
- Matthew Stafford `pass_yds_q4` over 52.5 is ticket 2.
- James Cook III is ticket 4. The scored side is `rush_yds_q4` under 19.5.
- PHI vs CAR `total_q3` over 7.5 at +105 has model probability 0.647626 and EV 0.327633. Six higher anchors fill the tier-1 slots. Romeo Doubs is the sixth anchor.
- Bryce Young has no promoted Sunday leg at EV >= 0.08.
- Bucky Irving has one promoted Sunday leg at EV >= 0.08: `rec_yds_q3` over 0.5 at +190, model probability 0.381411, EV 0.106092. He has no scored rush over at that floor. He is not on the card.
- Jalon Daniels has no promoted Sunday leg at EV >= 0.08.
- Deshaun Watson has a `rush_yds_q4` over 5.5 and an interceptions under 0.5 in the pool. CLE `pass_yds_q4` overs stay blocked. He is not on the card.

No same-game 3-leg with every leg at EV >= 0.08 and tax-adjusted EV >= 0.08 is on this card. Tier 3 stays cross-game. The builder does not open a cross-player same-game 3-leg.

## Weather and the missing scheme packet

Wind and the home team come from `CeminiDFS/artifacts/cache/2026/week_6/weather.parquet`. `game_context_pit.parquet` has blank wind and temperature. This card does not cite that file for miles per hour.

| Game | Roof in the weather file | Wind mph | Gust mph | Prelock fade |
| --- | --- | ---: | ---: | --- |
| PIT @ TB | open | 16.6 | 23.0 | true |
| HOU @ JAX | open | 13.4 | 22.8 | true |
| CAR @ PHI | open | 12.3 | 14.5 | true |
| LAC @ KC | open | 12.6 | 17.7 | true |
| CHI @ ATL | retractable, exposed | 8.8 | 14.8 | false |
| ARI @ LAR | semi_open, SoFi | blank | blank | false |
| BUF @ LV | dome | blank | blank | false |
| BAL @ CLE | open | 2.9 | 8.1 | false |

The handoff text says PIT @ TB is 15 mph with gusts of 25. The file says 16.6 and 23.0. The handoff says CAR @ PHI drops from 10 mph to 5 mph. The file says 12.3 and 14.5. The handoff says LAC @ KC is 10–12 mph. The file says 12.6 and 17.7. The handoff says the CHI roof is closed. The weather file says retractable and exposed, and the prelock flag is false. `game_context_pit.parquet` labels ARI @ LAR as dome. The weather file says SoFi `semi_open`. This card uses the weather file. SoFi is not a wind fade. BUF @ LV is a dome.

No 8:00 AM ET London inactive file was read. HOU @ JAX pass overs stay blocked. The Lawrence leg is an under.

No week-6 `scheme.md` and no week-6 `scratches.md` are in this repo. Older packets exist for week 2, 2026-10-04, and 2026-09-27. This card does not invent a scheme. `data/cache/hardrock_nfl_20261018_expanded.csv` has 35040 rows and zero filled `fair_p` values. `data/cache/matchup_legs.csv` has zero Sunday rows in `pass_yds`, `rush_yds`, `rec_yds`, `anytime_td`, or `first_td`. Full-game props are not on this card because they have no model probability.

The v3 scan already read `CeminiDFS/data/shared_cache/2026_w06` into `matchup_legs.csv`. This card reads that scored file. It does not recapture odds.

## Checks

`ruff check src tests` passed. `python3 -m pytest -q -W error::RuntimeWarning` passed 534 tests in 3.10s. The card command exited 0. Stake cents are 1500. No hard-exclude name is on a ticket. No degenerate quarter pair is on a ticket.

This work is not committed.
