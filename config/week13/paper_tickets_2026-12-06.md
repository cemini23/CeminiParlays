# Week 13 paper test 2026-12-06

Mode is PAPER_TEST. Real stake is $0.00. Paper tracking stake is 1.0u per ticket.
No sportsbook was opened. No American odds were invented.
The Odds API key is not set. The Gaussian copula was not run.
No model route was called. TypeSafe and JEV were not called.

Monday grade command:

```bash
python -m ceminiparlays.week13_paper grade \
  --ledger config/week13/paper_tickets_2026-12-06.csv \
  --pbp /path/to/pbp_with_week_13.parquet \
  --out runs/2026-12-06-wk13-sunday/paper_grade.json
```

The play-by-play file must contain Week 13 final games.
The local cache on 2026-12-05 stops at Week 11. Do not grade with that file.
Cash P&L stays $0. A win has no unit payout until a book price exists.

## Locked parlay tickets

### PT13-1 (scheme, 4 legs, 1.0u, $0)

- L01 Christian McCaffrey rush_yds over 46.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket scheme
- L02 Jared Goff pass_yds over 246.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket scheme
  - T-90: DET@ATL roof is NO_EVIDENCE. Confirm the roof on Sunday. No wind fade is applied. NWS wind stays a review note only.
  - Stack: DET@ATL Jared Goff pass_yds and Jahmyr Gibbs rush_yds_q4. Do not multiply independent leg odds. No book price was captured.
- L03 Jahmyr Gibbs rush_yds_q4 over 20.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
  - T-90: DET@ATL roof is NO_EVIDENCE. Confirm the roof on Sunday. No wind fade is applied.
  - Stack: DET@ATL Jared Goff pass_yds and Jahmyr Gibbs rush_yds_q4. Do not multiply independent leg odds. No book price was captured.
- L04 Trevor Lawrence pass_yds over 218.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket scheme
  - T-90: Open air. Wind 10.0 mph, gust 15.0, POP 80.0%. A 40-yard step-down is the target. This is a review note. The leg stays. It is not a deep main-line over.

### PT13-2 (q4_checkdown, 3 legs, 1.0u, $0)

- L05 Dylan Sampson receptions_q4 over 0.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_checkdown
  - T-90: CIN@CLE wind 14.0 mph, gust 22.0, POP 100.0%. Review note. The receptions_q4 leg stays.
- L06 Devin Singletary receptions_q4 over 0.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_checkdown
- L07 Chuba Hubbard receptions_q4 over 0.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_checkdown
  - T-90: CAR@MIN is a dome. No wind fade.

### PT13-3 (q4_clock_kill, 3 legs, 1.0u, $0)

- L03 Jahmyr Gibbs rush_yds_q4 over 20.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
  - T-90: DET@ATL roof is NO_EVIDENCE. Confirm the roof on Sunday. No wind fade is applied.
- L08 Bucky Irving rush_yds_q4 over 11.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
- L09 Christian McCaffrey rush_yds_q4 over 9.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill

### PT13-4 (total_q3, 3 legs, 1.0u, $0)

- L10 PHI@ARI total_q3 under 8.45 [TARGET_LINE_NO_BOOK_QUOTE] bucket total_q3
  - T-90: PHI@ARI roof is NO_EVIDENCE. Confirm the roof on Sunday. No wind fade is applied.
- L11 CAR@MIN total_q3 under 8.86 [TARGET_LINE_NO_BOOK_QUOTE] bucket total_q3
  - T-90: CAR@MIN is a dome. No wind fade.
- L12 D'Andre Swift rush_yds_q4 over 9.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
  - T-90: JAX@CHI wind 10.0 mph, gust 15.0, POP 80.0%. Review note. The rush_yds_q4 leg stays.

### PT13-5 (q4_clock_kill, 2 legs, 1.0u, $0)

- L13 Aaron Jones Sr. rush_yds_q4 over 8.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
  - T-90: CAR@MIN is a dome. No wind fade.
- L14 Rachaad White rush_yds_q4 over 6.5 [TARGET_LINE_NO_BOOK_QUOTE] bucket q4_clock_kill
  - T-90: WSH@TEN wind 15.0 mph, gust 28.0, POP 95.0%. Review note. The rush_yds_q4 leg stays. No deep passing over is used in WSH@TEN.

## Extra graded legs

These legs are not a one-leg bet card. Monday still scores them.

- L15 Ollie Gordon II receptions_q4 over 0.5. Q4 receptions per game is 0.5. That mean sits on the 0.5 line. Ledger only. WR room: THINNED: Malik Washington (Injured Reserve).
- L16 Quinshon Judkins receptions_q4 over 0.5. CIN@CLE wind 14.0 mph, gust 22.0, POP 100.0%. Review note. The receptions_q4 leg stays. Do not pair with Dylan Sampson. Both are CLE in CIN@CLE.
- L17 Caleb Williams pass_yds over 206.5. Open air. Wind 10.0 mph, gust 15.0, POP 80.0%. A 40-yard step-down is the target. This is a review note. The leg stays. It is not a deep main-line over. Do not pair with Trevor Lawrence. Both pass in JAX@CHI.
- L18 CIN@CLE total_q3 under 9.05. CIN@CLE wind 14.0 mph, gust 22.0, POP 100.0%. Review note. The total_q3 leg stays.

## Pending T-90 queue

These quarterbacks are Questionable. Their pass legs are not on a locked ticket.
pass_yds has a step-down target. pass_yds_q4 and interceptions have no player rate.

- Michael Penix Jr. pass_yds over 190.5
- Michael Penix Jr. pass_yds_q4 over NO_PACKET_PLAYER_RATE
- Michael Penix Jr. interceptions under NO_PACKET_PLAYER_RATE
- Joe Burrow pass_yds over 269.5
- Joe Burrow pass_yds_q4 over NO_PACKET_PLAYER_RATE
- Joe Burrow interceptions under NO_PACKET_PLAYER_RATE
- Brock Purdy pass_yds over 236.5
- Brock Purdy pass_yds_q4 over NO_PACKET_PLAYER_RATE
- Brock Purdy interceptions under NO_PACKET_PLAYER_RATE
- Justin Herbert pass_yds over 159.5
- Justin Herbert pass_yds_q4 over NO_PACKET_PLAYER_RATE
- Justin Herbert interceptions under NO_PACKET_PLAYER_RATE

## Gates applied

- Isiah Pacheco (DET) is Out and Reserve/Injured. He is off the card.
- Dyami Brown (WAS) is Reserve/Injured. He is off the card.
- FanDuel leaves Dyami Brown's injury cell blank. The 5:25 PM club roster wins.
- RJ Harvey, Romeo Doubs, and Jalen McMillan were activated Saturday and stay Questionable.
- RJ Harvey is not on rush_yds_q4 OVER. DEN is BENCH_BLOWOUT_RISK at -16.5.
- James Cook III and Jonah Coleman are not on rush_yds_q4 OVER.
- BLOCKED_RB2_HURRYUP_FADE backs are not on the card.
- GB@NO and CAR@MIN are domes. No wind fade is applied.
- DET@ATL and PHI@ARI roofs are NO_EVIDENCE. No blind wind fade is applied.
- WSH@TEN, CIN@CLE, and JAX@CHI keep a weather review note.
- No first_td pair is on one game. No QB and WR share a ticket.
- Full-game pass and rush means use pbp weeks 1-11 only. Week 12 is absent.
- Q4 rush lines use the Sunday packet Q4 yards per game, minus a 5-yard step.
- receptions_q4 is OVER 0.5, the packet preferred market.
- total_q3 lines are the packet estimates. They are not book totals.

Files: config/week13/paper_tickets_2026-12-06.csv, .json, and .md.
Pending file: config/week13/pending_t90_2026-12-06.csv.
The real-money bankroll file is not updated.
