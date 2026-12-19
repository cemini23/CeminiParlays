import json
from pathlib import Path

from ceminiparlays.cli import main

ROOT = Path(__file__).resolve().parents[1]
LINE_COLUMNS = [
    "slate_id",
    "platform",
    "player_name",
    "player_key",
    "team",
    "opp",
    "stat_type",
    "line",
    "side",
    "line_type",
    "captured_at",
    "injury_status",
    "book_over",
    "book_under",
    "slip_multiplier",
    "book_line",
]
DIST_HEADER = "player_name,player_key,stat_type,median,sd,family\n"


def _line_row(**overrides: str) -> str:
    row = {
        "slate_id": "s",
        "platform": "underdog",
        "player_name": "P",
        "player_key": "",
        "team": "AAA",
        "opp": "BBB",
        "stat_type": "pass_yds",
        "line": "250.5",
        "side": "more",
        "line_type": "standard",
        "captured_at": "",
        "injury_status": "",
        "book_over": "-110",
        "book_under": "-110",
        "slip_multiplier": "",
        "book_line": "",
    }
    row.update(overrides)
    return ",".join(row[column] for column in LINE_COLUMNS) + "\n"


def _write_lines(tmp_path: Path, rows: list[str]) -> Path:
    path = tmp_path / "lines.csv"
    path.write_text(",".join(LINE_COLUMNS) + "\n" + "".join(rows), encoding="utf-8")
    return path


def _write_distributions(tmp_path: Path, body: str = "") -> Path:
    path = tmp_path / "distributions.csv"
    path.write_text(DIST_HEADER + body, encoding="utf-8")
    return path


def test_devig_cli(capsys) -> None:
    assert main(["devig", "--over", "-155", "--under", "120"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["p_over"] > 0.57
    assert payload["spread_pp"] >= 0
    assert payload["unstable_devig"] is False


def test_devig_cli_flags_unstable_market(capsys) -> None:
    assert main(["devig", "--over", "-300", "--under", "200"]) == 0
    out = capsys.readouterr().out
    assert "UNSTABLE_DEVIG" in out


def test_fair_cli(capsys) -> None:
    assert (
        main(
            [
                "fair",
                "--player",
                "Patrick Mahomes",
                "--stat",
                "pass_yds",
                "--line",
                "275.5",
                "--median",
                "268",
                "--sd",
                "55",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "fair_p" in out
    assert "p_over_at_median" in out
    assert "do not submit" in out.lower() or "Research only" in out


def test_run_cli_lists_scratches_and_does_not_vanish_players(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "slate"
    assert (
        main(
            [
                "run",
                "--lines",
                str(ROOT / "examples" / "manual_lines.csv"),
                "--allow-rec-line",
                "--distributions",
                str(ROOT / "examples" / "distributions.csv"),
                "--platform",
                "underdog",
                "--slip-size",
                "2",
                "--n-sims",
                "3000",
                "--displayed-multiplier",
                "3.5",
                "--out-dir",
                str(out_dir),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "lines=5 live=4 dropped=0 scratched=1" in out
    assert "scratched Isiah Pacheco" in out
    report = (out_dir / "report.txt").read_text(encoding="utf-8")
    assert "do not submit" in report.lower()


def test_rank_strict_aborts_on_dropped_leg(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB"),
            _line_row(
                player_name="Dropped Guy",
                team="CCC",
                opp="DDD",
                book_over="",
                book_under="",
            ),
        ],
    )
    dists = _write_distributions(tmp_path)
    out_csv = tmp_path / "edges.csv"
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(out_csv),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "dropped=1" in out
    assert "dropped Dropped Guy: dropped" in out
    assert not out_csv.is_file()


def test_rank_no_strict_continues_after_dropped_leg(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB"),
            _line_row(
                player_name="Dropped Guy",
                team="CCC",
                opp="DDD",
                book_over="",
                book_under="",
            ),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--no-strict",
            "--out",
            str(tmp_path / "edges.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "dropped Dropped Guy" in out


def test_rank_strict_aborts_on_integer_line(tmp_path: Path) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB", line="250.0"),
            _line_row(player_name="B One", team="BBB", opp="AAA"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    assert code == 2


def test_rank_integer_lines_allowed(tmp_path: Path) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB", line="250.0"),
            _line_row(player_name="B One", team="BBB", opp="AAA"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--allow-integer-lines",
            "--out",
            str(tmp_path / "edges.csv"),
        ]
    )
    assert code == 0


def test_rank_unconfirmed_multiplier_banner(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB"),
            _line_row(player_name="B One", team="BBB", opp="AAA"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "UNCONFIRMED TABLE MULTIPLIER" in out
    assert "table unconfirmed" in out


def test_rank_zero_multiplier_exits_two(tmp_path: Path) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB"),
            _line_row(player_name="B One", team="BBB", opp="AAA"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--displayed-multiplier",
            "0",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    assert code == 2


def test_rank_row_multiplier_shows_on_card(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="AAA", opp="BBB", slip_multiplier="2.4"),
            _line_row(player_name="B One", team="BBB", opp="AAA", slip_multiplier="2.4"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "M=2.4 (row)" in out


def test_default_run_sportsbook_without_platform(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "sb"
    code = main(
        [
            "run",
            "--lines",
            str(ROOT / "examples" / "sportsbook_lines.csv"),
            "--allow-rec-line",
            "--distributions",
            str(ROOT / "examples" / "distributions.csv"),
            "--slip-size",
            "2",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "hardrock" in out
    assert "Patrick Mahomes" in out
    assert "do not submit" in out.lower()
    assert (out_dir / "edges.csv").is_file()


def test_hardrock_run_example(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "hr"
    code = main(
        [
            "run",
            "--lines",
            str(ROOT / "examples" / "hardrock_lines.csv"),
            "--allow-rec-line",
            "--distributions",
            str(ROOT / "examples" / "distributions.csv"),
            "--platform",
            "hardrock",
            "--slip-size",
            "2",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "hardrock" in out
    assert "Patrick Mahomes" in out
    assert "Travis Kelce" in out
    assert (out_dir / "edges.csv").is_file()


def test_hardrock_displayed_odds_cli(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    # rewrite platform to hardrock
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",hardrock,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "+260" in out
    assert "M=3.6" in out


def test_hardrock_displayed_odds_on_example_ticket(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "rank",
            "--lines",
            str(ROOT / "examples" / "hardrock_ticket.csv"),
            "--allow-rec-line",
            "--distributions",
            str(ROOT / "examples" / "distributions.csv"),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "+260" in out
    assert "M=3.6" in out


def test_hardrock_displayed_odds_on_multi_row_slate_exits_two(
    tmp_path: Path, capsys
) -> None:
    code = main(
        [
            "rank",
            "--lines",
            str(ROOT / "examples" / "hardrock_lines.csv"),
            "--allow-rec-line",
            "--distributions",
            str(ROOT / "examples" / "distributions.csv"),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    err = capsys.readouterr().err
    assert code == 2
    assert "one ticket" in err
    assert not (tmp_path / "e.csv").is_file()


def test_hardrock_allow_integer_lines_still_drops(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(
                player_name="A One",
                platform="hardrock",
                team="KC",
                opp="BUF",
                line="250.0",
            ),
            _line_row(
                player_name="B One",
                platform="hardrock",
                team="KC",
                opp="BUF",
            ),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--allow-integer-lines",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "integer-line" in out


def test_wrong_team_dj_moore_is_dropped(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="DJ Moore", team="CHI", opp="CAR", stat_type="rec_yds"),
            _line_row(player_name="A One", team="KC", opp="BUF"),
        ],
    )
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",hardrock,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "wrong-team" in out
    assert "BUF" in out


def test_min_odds_filters_short_tickets(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",hardrock,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--min-odds",
            "400",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "odds-filter dropped" in out
    assert "No slips cleared the filters" in out


def test_legs_flag_overrides_slip_size(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",hardrock,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--displayed-odds",
            "260",
            "--slip-size",
            "2",
            "--legs",
            "3",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    err = capsys.readouterr()
    assert code == 2
    assert "one ticket" in err.err or "displayed odds" in err.err or "live legs" in err.err


def test_hardrock_flex_exits_two(tmp_path: Path) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",hardrock,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "hardrock",
            "--mode",
            "flex",
            "--displayed-odds",
            "200",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    assert code == 2


def test_version_is_0_7_0(capsys) -> None:
    import pytest

    with pytest.raises(SystemExit):
        main(["--version"])
    assert "0.7.0" in capsys.readouterr().out


def test_fetch_fixture_cli_prints_credits(tmp_path: Path, capsys) -> None:
    import csv

    from ceminiparlays.cli import SLATE_FIELDS

    out = tmp_path / "lines.csv"
    code = main(
        [
            "fetch",
            "--fixture",
            str(ROOT / "tests" / "fixtures" / "odds_api_nfl.json"),
            "--out",
            str(out),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "x-requests-remaining=472" in captured.out
    assert "do not submit" in captured.out.lower()
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert csv.DictReader(out.open(encoding="utf-8")).fieldnames == SLATE_FIELDS
    stats = {row["stat_type"] for row in rows}
    assert "pass_yds" in stats
    assert "anytime_td" in stats or "first_td" in stats


def test_slate_writes_moore_as_buf_with_blank_lines(tmp_path: Path, capsys) -> None:
    import csv

    out = tmp_path / "slate.csv"
    code = main(
        [
            "slate",
            "--games",
            str(ROOT / "examples" / "games_sunday_afternoon.csv"),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert rows
    moore = next(row for row in rows if row["player_name"] == "DJ Moore")
    assert moore["team"] == "BUF"
    assert moore["opp"] == "HOU"
    assert moore["line"] == ""
    assert {row["line"] for row in rows} == {""}
    assert "do not submit" in capsys.readouterr().out.lower()


def test_slate_week2_environment_has_no_missing_game_warn(
    tmp_path: Path, capsys
) -> None:
    out = tmp_path / "slate.csv"
    code = main(
        [
            "slate",
            "--games",
            str(ROOT / "examples" / "games_2026_w02_sun.csv"),
            "--environment",
            str(ROOT / "examples" / "2026-w02-sun-environment.csv"),
            "--out",
            str(out),
        ]
    )
    captured = capsys.readouterr().out
    assert code == 0
    assert "ENVIRONMENT_MISSING_GAME" not in captured
    assert "do not submit" in captured.lower()


def test_slate_week2_environment_warns_when_ind_kc_missing(
    tmp_path: Path, capsys
) -> None:
    src = (ROOT / "examples" / "2026-w02-sun-environment.csv").read_text(
        encoding="utf-8"
    )
    stripped = "\n".join(line for line in src.splitlines() if "IND@KC" not in line)
    env_path = tmp_path / "env.csv"
    env_path.write_text(stripped + "\n", encoding="utf-8")
    code = main(
        [
            "slate",
            "--games",
            str(ROOT / "examples" / "games_2026_w02_sun.csv"),
            "--environment",
            str(env_path),
            "--out",
            str(tmp_path / "slate.csv"),
        ]
    )
    captured = capsys.readouterr().out
    assert code == 0
    assert "ENVIRONMENT_MISSING_GAME: IND@KC" in captured
    assert "do not submit" in captured.lower()


def test_rank_blank_line_drops_no_line_and_exits_two(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [_line_row(player_name="Blank Line", team="KC", opp="BUF", line="")],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "no-line" in out
    assert not (tmp_path / "e.csv").is_file()


def test_rank_non_numeric_line_is_no_line(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [_line_row(player_name="Bad Line", team="KC", opp="BUF", line="abc")],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "dropped Bad Line: no-line" in out


def _env_with_present_spreads(tmp_path: Path) -> Path:
    """Copy the example env and put 0.0 in each blank spread cell.

    The product does not invent a book spread. This fixture only makes the
    cell present so the five-ticket path can pass the null-spread gate.
    """

    import csv

    source = ROOT / "examples" / "environment.csv"
    dest = tmp_path / "environment_spreads.csv"
    with source.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fieldnames = list(reader.fieldnames or [])
    for row in rows:
        if str(row.get("spread") or "").strip() == "":
            row["spread"] = "0.0"
    with dest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return dest


def test_compose_auto_writes_five_tickets(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "compose"
    env = _env_with_present_spreads(tmp_path)
    code = main(
        [
            "compose",
            "--auto",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "composed=5 requested=5" in out
    for index in range(1, 6):
        assert (out_dir / f"ticket-{index:03d}.csv").is_file()
    card = (out_dir / "card.txt").read_text(encoding="utf-8")
    assert "do not submit" in card.lower()
    assert "do not submit" in out.lower()
    itt = json.loads((out_dir / "compose_itt.json").read_text(encoding="utf-8"))
    assert itt["captured_at"].endswith("Z")
    assert itt["source"] == "environment_spreads.csv"
    assert itt["rows"]
    used_games = {
        tuple(sorted({row["team"], row["opp"]}))
        for row in itt["rows"]
    }
    ticket_games: set[tuple[str, ...]] = set()
    import csv

    for index in range(1, 6):
        for row in csv.DictReader((out_dir / f"ticket-{index:03d}.csv").open(encoding="utf-8")):
            ticket_games.add(tuple(sorted({row["team"], row["opp"]})))
    assert used_games == ticket_games
    for row in itt["rows"]:
        assert "implied_total" in row
        assert "spread" in row
        assert "roof" in row
        assert "weather_exposed" in row
        assert "wind_mph" in row
        assert "precip_pop" in row


def test_compose_without_environment_skips_itt(tmp_path: Path) -> None:
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert code == 0
    assert not (out_dir / "compose_itt.json").exists()


def test_compose_writes_empty_itt_when_no_tickets(tmp_path: Path, capsys) -> None:
    source = (ROOT / "examples" / "environment.csv").read_text(encoding="utf-8")
    filled: list[str] = []
    for index, line in enumerate(source.splitlines()):
        if index == 0 or not line.strip():
            filled.append(line)
            continue
        cells = line.split(",")
        if cells[4] == "":
            cells[4] = "21.0"
        if cells[5] == "":
            cells[5] = "3.0"
        filled.append(",".join(cells))
    env = tmp_path / "environment.csv"
    env.write_text("\n".join(filled) + "\n", encoding="utf-8")
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--min-odds",
            "1000",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    captured = capsys.readouterr()
    # composed=0 requested=5 is a hard fail. A complete env still writes the ITT file.
    assert code == 2
    assert "COMPOSED_SHORTFALL" in captured.out
    assert "ENV_ODDS_INCOMPLETE" not in captured.err
    itt = json.loads((out_dir / "compose_itt.json").read_text(encoding="utf-8"))
    assert itt["rows"] == []
    assert itt["captured_at"].endswith("Z")


def test_compose_auto_flags_override_defaults(tmp_path: Path, capsys) -> None:
    import csv

    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--markets",
            "rush_yds",
            "--n-tickets",
            "2",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "composed=2 requested=2" in out
    rows = list(csv.DictReader((out_dir / "ticket-001.csv").open(encoding="utf-8")))
    assert {row["stat_type"] for row in rows} == {"rush_yds"}


def _three_rush_lines(tmp_path: Path) -> Path:
    path = tmp_path / "rush_lines.csv"
    path.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Anchor Back,,CIN,TB,rush_yds,50.5,more,standard,,,-110,-110,-110\n"
        "s,hardrock,Second Back,,DET,NO,rush_yds,60.5,more,standard,,,-110,-110,-110\n"
        "s,hardrock,Third Back,,CHI,CAR,rush_yds,55.5,more,standard,,,-110,-110,-110\n",
        encoding="utf-8",
    )
    return path


def test_compose_from_ceminidfs_missing_file(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "missing_handoff.csv"
    code = main(
        [
            "compose",
            "--auto",
            "--n-tickets",
            "1",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--out-dir",
            str(tmp_path / "compose"),
            "--from-ceminidfs",
            str(missing),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert f"CEMINIDFS_HANDOFF_MISSING: {missing}" in out


def test_compose_from_ceminidfs_prints_exposure_notes(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "compose",
            "--auto",
            "--n-tickets",
            "1",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--from-ceminidfs",
            str(ROOT / "examples" / "ceminidfs_handoff.csv"),
            "--out-dir",
            str(tmp_path / "compose"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "ceminidfs exposure: Demo Back lineup_exposure_pct=42" in out
    assert "CEMINIDFS_HANDOFF_MISSING" not in out
    assert not (tmp_path / "compose" / "distributions.csv").exists()


def _rush_stack_lines(tmp_path: Path) -> Path:
    path = tmp_path / "rush_stack.csv"
    path.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Rush A,,CIN,TB,rush_yds,50.5,more,standard,,,-220,-220,-220\n"
        "s,hardrock,Rush B,,DET,NO,rush_yds,60.5,more,standard,,,-220,-220,-220\n"
        "s,hardrock,Rush C,,CHI,CAR,rush_yds,55.5,more,standard,,,-220,-220,-220\n",
        encoding="utf-8",
    )
    return path


def test_compose_auto_caps_same_market_unless_disabled(tmp_path: Path, capsys) -> None:
    import csv

    lines = _rush_stack_lines(tmp_path)
    base = [
        "compose",
        "--auto",
        "--no-live-strict",
        "--legs",
        "3",
        "--n-tickets",
        "1",
        "--lines",
        str(lines),
        "--out-dir",
        str(tmp_path / "capped"),
    ]
    code = main(base)
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=0 requested=1" in out
    assert not (tmp_path / "capped" / "ticket-001.csv").exists()

    code = main(
        [
            *base[:7],
            "--max-legs-per-market",
            "0",
            *base[7:],
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "composed=1 requested=1" in out
    rows = list(csv.DictReader((tmp_path / "capped" / "ticket-001.csv").open(encoding="utf-8")))
    assert len(rows) == 3
    assert {row["stat_type"] for row in rows} == {"rush_yds"}

    code = main(
        [
            "compose",
            "--auto",
            "--no-live-strict",
            "--legs",
            "3",
            "--n-tickets",
            "1",
            "--max-legs-per-market",
            "3",
            "--lines",
            str(lines),
            "--out-dir",
            str(tmp_path / "higher"),
        ]
    )
    capsys.readouterr()
    assert code == 0
    higher = list(csv.DictReader((tmp_path / "higher" / "ticket-001.csv").open(encoding="utf-8")))
    assert len(higher) == 3


def test_compose_weather_review_keeps_the_leg(tmp_path: Path, capsys) -> None:
    import csv

    lines = tmp_path / "weather_lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Windy TD,,NO,BAL,first_td,0.5,more,standard,,,,,400\n"
        "s,hardrock,Windy Pass,,MIN,CHI,pass_yds,250.5,more,standard,,,-110,-110,-110\n"
        "s,hardrock,Windy Rush,,IND,KC,rush_yds,60.5,more,standard,,,-110,-110,-110\n",
        encoding="utf-8",
    )
    env = tmp_path / "environment.csv"
    env.write_text(
        "game_id,team,opp,implied_total,spread,roof,weather_exposed,wind_mph,precip_pop\n"
        "NO@BAL,NO,BAL,24.0,-3.0,open,true,20,\n"
        "NO@BAL,BAL,NO,21.0,3.0,open,true,20,\n"
        "MIN@CHI,MIN,CHI,22.0,1.0,open,true,10,\n"
        "MIN@CHI,CHI,MIN,23.0,-1.0,open,true,10,\n"
        "IND@KC,IND,KC,20.0,2.5,open,true,20,\n"
        "IND@KC,KC,IND,25.0,-2.5,open,true,20,\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "3",
            "--n-tickets",
            "1",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    weather = [line for line in out.splitlines() if line.startswith("WEATHER_MARKET_REVIEW")]
    assert "WEATHER_MARKET_REVIEW: NO@BAL wind 20 first_td Windy TD" in weather
    assert "WEATHER_MARKET_REVIEW: MIN@CHI wind 10 pass_yds Windy Pass" in weather
    assert all("rush_yds" not in line and "Windy Rush" not in line for line in weather)
    ticket = out_dir / "ticket-001.csv"
    assert ticket.is_file()
    rows = list(csv.DictReader(ticket.open(encoding="utf-8")))
    assert {row["player_name"] for row in rows} == {"Windy TD", "Windy Pass", "Windy Rush"}


def test_compose_max_exposure_exits_two_when_set(tmp_path: Path, capsys) -> None:
    lines = _three_rush_lines(tmp_path)
    argv = [
        "compose",
        "--lines",
        str(lines),
        "--n-tickets",
        "2",
        "--markets",
        "rush_yds",
        "--out-dir",
        str(tmp_path / "compose"),
    ]
    code = main(argv)
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=1 requested=2" in out
    assert "same-family concentration" not in out

    code = main([*argv, "--max-exposure-per-player", "1"])
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=1 requested=2" in out
    assert "same-family concentration" not in out


def test_compose_card_md_is_redacted(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--n-tickets",
            "1",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--card-md",
            "--out-dir",
            str(out_dir),
        ]
    )
    capsys.readouterr()
    assert code == 0
    card_txt = out_dir / "card.txt"
    card_md = out_dir / "card.md"
    assert card_txt.is_file()
    text = card_md.read_text(encoding="utf-8")
    assert "do not submit" in text.lower()
    assert "$" not in text
    assert "THE_ODDS_API_KEY" not in text
    assert "wallet" not in text.lower()
    assert "stake" not in text.lower()


def test_compose_auto_window_can_leave_no_tickets(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--min-odds",
            "1000",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=0 requested=5" in out
    assert "No slips cleared the filters" in out


def test_compose_n_tickets_undershoot_exits_two(tmp_path: Path, capsys) -> None:
    """P0: composed < --n-tickets still prints composed= and exits 2.

    Three players can fill one 2-leg ticket. A second ticket would reuse a
    player prop, so the card stops at one and still reports the shortfall.
    """

    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Josh Allen,josh_allen,BUF,MIA,pass_yds,249.5,more,"
        "standard,,,-110,-110,100\n"
        "s,hardrock,Tyreek Hill,tyreek_hill,MIA,BUF,rec_yds,74.5,more,"
        "standard,,,-110,-110,120\n"
        "s,hardrock,Saquon Barkley,saquon_barkley,PHI,ATL,rush_yds,89.5,more,"
        "standard,,,-110,-110,105\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--allow-rec-line",
            "--platform",
            "hardrock",
            "--legs",
            "2",
            "--n-tickets",
            "5",
            "--no-strict",
            "--no-roster",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=1 requested=5" in out
    assert out.splitlines()[0].startswith("flags legs=2")
    assert "n_tickets=5" in out.splitlines()[0]
    assert "environment=-" in out.splitlines()[0]
    assert "handoff=-" in out.splitlines()[0]
    assert len(list(out_dir.glob("ticket-*.csv"))) == 1


def test_compose_blank_environment_raises_before_writes(tmp_path: Path, capsys) -> None:
    """P0: blank spread/implied_total on a ticket game fails before artifacts."""

    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Josh Allen,josh_allen,BUF,MIA,pass_yds,249.5,more,"
        "standard,,,-110,-110,100\n"
        "s,hardrock,Saquon Barkley,saquon_barkley,PHI,ATL,rush_yds,89.5,more,"
        "standard,,,-110,-110,105\n",
        encoding="utf-8",
    )
    env = tmp_path / "environment.csv"
    env.write_text(
        "game_id,team,opp,implied_total,spread,roof,weather_exposed,wind_mph,precip_pop\n"
        "BUF@MIA,BUF,MIA,,,open,true,12,20\n"
        "BUF@MIA,MIA,BUF,,,open,true,12,20\n"
        "PHI@ATL,PHI,ATL,,,retractable,false,,\n"
        "PHI@ATL,ATL,PHI,,,retractable,false,,\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--platform",
            "hardrock",
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-strict",
            "--no-roster",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    err = captured.err
    assert "implied_total" in err
    assert "BUF" in err or "PHI" in err or "@" in err
    assert not (out_dir / "card.txt").exists()
    assert not (out_dir / "compose_itt.json").exists()
    assert not list(out_dir.glob("ticket-*.csv"))
    assert "flags " in captured.out
    assert f"environment={env}" in captured.out.splitlines()[0]


def test_compose_blank_spread_exits_before_writes(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Josh Allen,josh_allen,BUF,MIA,pass_yds,249.5,more,"
        "standard,,,-110,-110,100\n"
        "s,hardrock,Saquon Barkley,saquon_barkley,PHI,ATL,rush_yds,89.5,more,"
        "standard,,,-110,-110,105\n",
        encoding="utf-8",
    )
    env = tmp_path / "environment.csv"
    env.write_text(
        "game_id,team,opp,implied_total,spread,roof,weather_exposed,wind_mph,precip_pop\n"
        "BUF@MIA,BUF,MIA,22.0,,open,true,12,20\n"
        "BUF@MIA,MIA,BUF,21.0,,open,true,12,20\n"
        "PHI@ATL,PHI,ATL,23.0,,retractable,false,,\n"
        "PHI@ATL,ATL,PHI,24.0,,retractable,false,,\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--platform",
            "hardrock",
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-strict",
            "--no-roster",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "null spread" in captured.err
    assert not (out_dir / "card.txt").exists()
    assert not list(out_dir.glob("ticket-*.csv"))


def test_compose_max_slips_keeps_the_requested_count(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--auto",
            "--lines",
            str(ROOT / "examples" / "sunday_lines.csv"),
            "--allow-rec-line",
            "--n-tickets",
            "5",
            "--max-slips",
            "2",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "composed=2 requested=5" in out
    assert len(list(out_dir.glob("ticket-*.csv"))) == 2


def test_bankroll_cli_prints_flat_and_kelly(capsys) -> None:
    assert main(["bankroll", "--bankroll", "25", "--n-tickets", "5"]) == 0
    out = capsys.readouterr().out
    assert "flat $5.00" in out
    assert "$1.25" in out


def test_rank_markets_filter_first_td_only(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "rank",
            "--lines",
            str(ROOT / "examples" / "first_td_ticket.csv"),
            "--distributions",
            str(ROOT / "examples" / "distributions.csv"),
            "--platform",
            "hardrock",
            "--markets",
            "first_td",
            "--no-roster",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "lines=2 live=2" in out
    assert "first_td" in out
    assert "ticket=ftd-001" in out


def test_rank_ticket_id_groups_displayed_odds(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "tickets.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,slip_odds,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,260,t1\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,260,t1\n"
        "s,hardrock,C One,,BUF,HOU,pass_yds,252.5,more,standard,-110,-110,150,t2\n"
        "s,hardrock,D One,,PHI,WAS,pass_yds,231.5,more,standard,-110,-110,150,t2\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(_write_distributions(tmp_path)),
            "--platform",
            "hardrock",
            "--no-roster",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "M=3.6 (+260 slip_odds)" in out
    assert "M=2.5 (+150 slip_odds)" in out
    assert "ticket=t1" in out
    assert "ticket=t2" in out


def test_rank_cli_displayed_odds_two_ticket_ids_exits_two(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "tickets.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,t1\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,t1\n"
        "s,hardrock,C One,,BUF,HOU,pass_yds,252.5,more,standard,-110,-110,t2\n"
        "s,hardrock,D One,,PHI,WAS,pass_yds,231.5,more,standard,-110,-110,t2\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(_write_distributions(tmp_path)),
            "--platform",
            "hardrock",
            "--no-roster",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    err = capsys.readouterr().err
    assert code == 2
    assert "one ticket" in err


def test_rank_cli_displayed_odds_one_ticket_id_still_needs_size(
    tmp_path: Path, capsys
) -> None:
    lines = tmp_path / "ticket.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,t1\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,t1\n"
        "s,hardrock,C One,,BUF,HOU,pass_yds,252.5,more,standard,-110,-110,t1\n",
        encoding="utf-8",
    )
    shared = [
        "rank",
        "--lines",
        str(lines),
        "--distributions",
        str(_write_distributions(tmp_path)),
        "--platform",
        "hardrock",
        "--no-roster",
        "--displayed-odds",
        "260",
        "--out",
        str(tmp_path / "e.csv"),
    ]
    assert main(shared) == 2
    err = capsys.readouterr().err
    assert "one ticket" in err
    assert "does not relax" in err
    assert main([*shared, "--legs", "3"]) == 0
    out = capsys.readouterr().out
    assert "M=3.6" in out


def test_polymarket_contract_product_is_unconfirmed(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "pm.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,contract_price\n"
        "s,polymarket,A One,,CIN,TB,pass_yds,265.5,more,standard,0.42\n"
        "s,polymarket,B One,,DET,NO,pass_yds,258.5,more,standard,0.55\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(_write_distributions(tmp_path)),
            "--platform",
            "polymarket",
            "--no-roster",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "contract_product" in out
    assert "unconfirmed" in out
    assert "quarter_kelly=0.0000" in out
    assert "PREDICTION COMBOS" in out


def test_polymarket_displayed_odds_is_confirmed(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "pm.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,contract_price\n"
        "s,kalshi,A One,,CIN,TB,pass_yds,265.5,more,standard,0.42\n"
        "s,kalshi,B One,,DET,NO,pass_yds,258.5,more,standard,0.55\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(_write_distributions(tmp_path)),
            "--platform",
            "kalshi",
            "--no-roster",
            "--displayed-odds",
            "400",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "M=5 (" in out
    assert "contract_product" not in out


def test_betmgm_platform_uses_displayed_american(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    text = lines.read_text(encoding="utf-8").replace(",underdog,", ",betmgm,")
    lines.write_text(text, encoding="utf-8")
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "betmgm",
            "--displayed-odds",
            "260",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "betmgm" in out
    assert "+260" in out


def test_rank_games_flag_drops_off_card_leg(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="Off Card", team="DET", opp="NO"),
        ],
    )
    dists = _write_distributions(tmp_path)
    games = tmp_path / "games.csv"
    games.write_text(
        "slate_id,kick,away,home,away_itt,home_itt,spread_home,total,roof\n"
        "s,13:00,KC,BUF,,,,,open\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--games",
            str(games),
            "--no-strict",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "dropped Off Card: off-card" in out


def test_rank_without_games_flag_does_not_filter(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="A One", team="KC", opp="BUF"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    dists = _write_distributions(tmp_path)
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "off-card" not in out


def test_rank_allow_rec_line_keeps_a_50_5(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [
            _line_row(player_name="Rec High", team="KC", opp="BUF", stat_type="rec_yds", line="50.5"),
            _line_row(player_name="B One", team="BUF", opp="KC"),
        ],
    )
    dists = _write_distributions(tmp_path)
    barred = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(tmp_path / "barred.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert barred == 2
    assert "rec-line-bar" in out
    kept = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--allow-rec-line",
            "--out",
            str(tmp_path / "kept.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert kept == 0
    assert "rec-line-bar" not in out


def test_compose_copies_typed_ticket_id_onto_the_card(tmp_path: Path, capsys) -> None:
    import csv

    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,B-7\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,B-7\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--platform",
            "hardrock",
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    rows = list(csv.DictReader((out_dir / "ticket-001.csv").open(encoding="utf-8")))
    assert {row["ticket_id"] for row in rows} == {"B-7"}
    assert "ticket=B-7" in out


def test_compose_keeps_compose_id_when_typed_id_is_blank(tmp_path: Path) -> None:
    import csv

    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compose"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--platform",
            "hardrock",
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert code == 0
    rows = list(csv.DictReader((out_dir / "ticket-001.csv").open(encoding="utf-8")))
    assert {row["ticket_id"] for row in rows} == {"compose-001"}


def test_compose_ticket_id_flag_is_exact_not_prefix(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,ticket_id\n"
        "s,hardrock,A One,,CIN,TB,pass_yds,265.5,more,standard,-110,-110,B-50\n"
        "s,hardrock,B One,,DET,NO,pass_yds,258.5,more,standard,-110,-110,B-50\n"
        "s,hardrock,C One,,BUF,HOU,pass_yds,252.5,more,standard,-110,-110,B-5\n",
        encoding="utf-8",
    )
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(_write_distributions(tmp_path)),
            "--platform",
            "hardrock",
            "--no-roster",
            "--ticket-id",
            "B-5",
            "--out",
            str(tmp_path / "e.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "lines=1" in out
    assert "B-50" not in out


def test_rank_min_edge_fails_closed_on_a_weak_edge(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [_line_row(player_name="A One", team="AAA", opp="BBB"), _line_row(player_name="B Two", team="CCC", opp="DDD")],
    )
    # Both legs project a low Over against a coin-flip book: model P loses the market.
    dists = _write_distributions(
        tmp_path,
        "A One,,pass_yds,150,30,lognormal\nB Two,,pass_yds,150,30,lognormal\n",
    )
    out_csv = tmp_path / "edges.csv"
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--min-edge",
            "0.01",
            "--out",
            str(out_csv),
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "EDGE-GATE weak-edge" in out
    assert not out_csv.is_file()


def test_rank_without_min_edge_annotates_only(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [_line_row(player_name="A One", team="AAA", opp="BBB"), _line_row(player_name="B Two", team="CCC", opp="DDD")],
    )
    dists = _write_distributions(
        tmp_path,
        "A One,,pass_yds,150,30,lognormal\nB Two,,pass_yds,150,30,lognormal\n",
    )
    out_csv = tmp_path / "edges.csv"
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--out",
            str(out_csv),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "EDGE-GATE weak-edge" in out


def test_rank_require_model_drops_a_book_only_leg(tmp_path: Path, capsys) -> None:
    lines = _write_lines(
        tmp_path,
        [_line_row(player_name="A One", team="AAA", opp="BBB"), _line_row(player_name="B Two", team="CCC", opp="DDD")],
    )
    dists = _write_distributions(tmp_path)
    out_csv = tmp_path / "edges.csv"
    code = main(
        [
            "rank",
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--platform",
            "underdog",
            "--require-model",
            "--no-strict",
            "--out",
            str(out_csv),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "no-model-marginal" in out
