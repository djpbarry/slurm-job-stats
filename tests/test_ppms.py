"""PPMS parsing and user matching, on synthetic exports only (fake names and labs)."""

import pandas as pd
import pytest

from slurm_job_stats import ppms
from slurm_job_stats.__main__ import main
from slurm_job_stats.pseudonymise import pseudonym

from sacct_fixtures import batch_job, write_dump

HEADER = (' ,Date,Hour,Length booked,Length used,System,User,Group,Affilation,Account number,,,,'
          'Amount*,Project,SE,Notes,SE2 comments,Prepaid')
TITLE = '"Detailed list of sessions - period: 01/11/2026-30/11/2026, all systems"'
SESSIONS = [
    "101,03/11/2026,9:00,60,45,Scope A,Testperson Alice,LaboneA,,CC1,,, ,£10,,,,,",
    "102,03/11/2026,14:30,120,,Scope A,Testperson Alice,LaboneA,,CC1,,, ,£10,,,,,",
    "103,04/11/2026,10:00,0,30,Analysis PC,Smith-Jones Bob,LabtwoB(UCL),EXT,CC2,,, ,£0,,,,,",
    '104,05/11/2026,11:15,30,30,"Scope, B",Nobody Carol,LaboneA,,CC1,,, ,£5,,,,,',
]


def write_export(path, sessions=SESSIONS, footer=None):
    lines = [TITLE, HEADER, *sessions] + ([footer] if footer else [])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


def test_read_export_skips_title_and_footer(tmp_path):
    df, dropped = ppms.read_export(write_export(tmp_path / "a.csv", footer='"Limited to 15000 rows",,,'))
    assert list(df["session_id"]) == ["101", "102", "103", "104"]
    assert dropped == 1
    assert df.loc[3, "system"] == "Scope, B"


def test_read_export_rejects_other_csv(tmp_path):
    path = tmp_path / "other.csv"
    path.write_text("title\na,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a PPMS"):
        ppms.read_export(path)


def test_read_exports_drops_repeated_sessions(tmp_path):
    a = write_export(tmp_path / "a.csv", SESSIONS[:2])
    b = write_export(tmp_path / "b.csv", SESSIONS[1:])
    raw, stats = ppms.read_exports([a, b])
    assert len(raw) == 4 and stats.duplicate_sessions == 1 and stats.files == 2


def test_clean_types_and_classification(tmp_path):
    raw, _ = ppms.read_exports([write_export(tmp_path / "a.csv")])
    s = ppms.clean(raw, analysis_systems=frozenset({"Analysis PC"}))
    assert s.loc[0, "start"] == pd.Timestamp("2026-11-03 09:00")
    assert s.loc[1, "start"] == pd.Timestamp("2026-11-03 14:30")
    assert s["minutes"].tolist()[0] == 45 and pd.isna(s.loc[1, "minutes"])  # used only, no booked fallback
    assert list(s["minutes"].iloc[2:]) == [30, 30]
    assert s.loc[0, "end"] == pd.Timestamp("2026-11-03 09:45")
    assert list(s["system_kind"]) == ["acquisition", "acquisition", "analysis", "acquisition"]
    assert list(s["external"]) == [False, False, True, False]
    assert s.loc[2, "institution"] == "UCL" and pd.isna(s.loc[0, "institution"])


def test_clean_reads_hours_past_midnight_as_next_day(tmp_path):
    late = ["105,20/04/2026,24:15,345,0,Scope A,Testperson Alice,LaboneA,,CC1,,, ,£0,,,,,"]
    raw, _ = ppms.read_exports([write_export(tmp_path / "a.csv", late)])
    s = ppms.clean(raw, analysis_systems=frozenset())
    assert s.loc[0, "start"] == pd.Timestamp("2026-04-21 00:15")


def test_clean_rejects_unreadable_hour(tmp_path):
    bad = ["106,20/04/2026,noon,60,60,Scope A,Testperson Alice,LaboneA,,CC1,,, ,£0,,,,,"]
    raw, _ = ppms.read_exports([write_export(tmp_path / "a.csv", bad)])
    with pytest.raises(ValueError, match="H:MM"):
        ppms.clean(raw, analysis_systems=frozenset())


@pytest.mark.parametrize("group, account", [
    ("TurnerJ", "u_turnerj"),
    ("TurnerJ(UCL)", "u_turnerj"),
    ("Turner-SmithJ", "u_turnersmithj"),
    ("NúñezA (KCL)", "u_nuneza"),
    ("", None),
])
def test_lab_account(group, account):
    assert ppms.lab_account(group) == account


@pytest.mark.parametrize("name, stems", [
    ("Testperson Alice", {"testpea"}),
    ("Lee Kim", {"leek"}),
    ("Smith-Jones Bob", {"smithjb"}),
    ("O'Brien Ann", {"obriena"}),
    ("Núñez García Ana", {"nunezg", "nunezga"}),  # every surname/first-name split is tried
    ("", set()),
])
def test_username_stems(name, stems):
    assert ppms.username_stems(name) == stems


SLURM_USERS = pd.DataFrame({
    "user":    ["testpea", "smithjb", "smithjb", "duplici", "duplici1", "elsewhb", "", "lonerz"],
    "account": ["u_labonea", "u_labtwob", "u_other", "u_labonea", "u_labonea", "u_other", "u_labonea", "u_other"],
})


def pairs(*rows):
    return pd.DataFrame(rows, columns=["ppms_name", "group"])


def status_of(rows, overrides=None):
    m = ppms.match_users(pairs(*rows), SLURM_USERS, overrides)
    return [(s, None if pd.isna(u) else u) for s, u in zip(m["status"], m["username"])]


def test_match_by_name_and_lab():
    assert status_of([("Testperson Alice", "LaboneA")]) == [("matched", "testpea")]
    assert status_of([("Smith-Jones Bob", "LabtwoB(UCL)")]) == [("matched", "smithjb")]


def test_digit_suffixed_usernames_are_candidates_and_can_be_ambiguous():
    m = ppms.match_users(pairs(("Duplicate Ian", "LaboneA")), SLURM_USERS)
    assert m.loc[0, "status"] == "ambiguous" and m.loc[0, "candidates"] == "duplici;duplici1"


def test_name_only_match_is_not_accepted():
    # one candidate, but they ran jobs only under another lab
    assert status_of([("Elsewhere Bob", "LaboneA")]) == [("name_only", None)]
    # the PPMS lab ran no jobs, so it can't be checked
    m = ppms.match_users(pairs(("Loner Zed", "NojobsQ")), SLURM_USERS)
    assert (m.loc[0, "status"], m.loc[0, "lab_in_slurm"]) == ("name_only", False)


def test_no_candidate_and_no_name():
    assert status_of([("Nobody Carol", "LaboneA"), ("", "")]) == [("no_candidate", None), ("no_name", None)]


def test_overrides():
    overrides = {"groups": {"NojobsQ": "u_other"}, "users": {"nobody carol": "lonerz", "testperson alice": ""}}
    got = status_of([("Nobody  Carol", "LaboneA"), ("Testperson Alice", "LaboneA"), ("Loner Zed", "NojobsQ")],
                    overrides)
    assert got == [("override", "lonerz"), ("no_candidate", None), ("matched", "lonerz")]


def test_load_overrides(tmp_path):
    path = tmp_path / "o.toml"
    path.write_text('[groups]\n"OddG" = "u_odd"\n[users]\n"Smith  John" = "SmithJ2"\n', encoding="utf-8")
    assert ppms.load_overrides(path) == {"groups": {"OddG": "u_odd"}, "users": {"smith john": "smithj2"}}
    assert ppms.load_overrides(tmp_path / "missing.toml") == {"groups": {}, "users": {}}


def test_pseudonymised_sessions_join_with_slurm_and_hold_no_names(tmp_path):
    key = b"k" * 32
    raw, _ = ppms.read_exports([write_export(tmp_path / "a.csv")])
    sessions = ppms.clean(raw, analysis_systems=frozenset())
    matches = ppms.match_users(sessions, SLURM_USERS)
    out = ppms.pseudonymise_sessions(sessions, matches, key)
    assert not {"ppms_name", "group", "username", "lab_account"} & set(out.columns)
    assert out.loc[0, "user"] == pseudonym("testpea", "user", key)
    assert out.loc[0, "account"] == pseudonym("u_labonea", "account", key)
    assert out.loc[2, "account"] == pseudonym("u_labtwob", "account", key)
    assert pd.isna(out.loc[3, "user"]) and out.loc[3, "match_status"] == "no_candidate"
    assert out["ppms_user"].nunique() == 3
    text = out.astype(str).to_string().lower()
    assert not any(n in text for n in ("testperson", "alice", "smith", "nobody", "labone"))


def test_cli_end_to_end(tmp_path, capsys):
    ppms_dir = tmp_path / "ppms"
    ppms_dir.mkdir()
    write_export(ppms_dir / "nov.csv")
    dump = tmp_path / "dump"
    dump.mkdir()
    write_dump(dump / "sacct_2026-11-01_2026-12-01.usv.gz", [
        batch_job("1", "job", "sbatch job.sh", User="testpea", Account="u_labonea"),
        batch_job("2", "job", "sbatch job.sh", User="smithjb", Account="u_labtwob"),
    ])
    out, report = tmp_path / "data" / "ppms.parquet", tmp_path / "data" / "matches.csv"
    main(["ppms", str(ppms_dir), "-s", str(dump), "-o", str(out), "--report", str(report),
          "--overrides", str(tmp_path / "none.toml"), "--salt", str(tmp_path / "salt.key")])
    sessions = pd.read_parquet(out)
    assert len(sessions) == 4 and sessions["user"].notna().sum() == 3
    assert set(pd.read_csv(report)["status"]) == {"matched", "no_candidate"}
    assert "PPMS users by match status" in capsys.readouterr().out
