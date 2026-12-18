"""Per-user trends on synthetic jobs (made-up usernames and a test salt, no real data)."""

import pandas as pd
import pytest

from slurm_job_stats import user_trends as ut
from slurm_job_stats.__main__ import main
from slurm_job_stats.pseudonymise import pseudonym

from test_analyse import T, frame, job

KEY = b"0123456789abcdef0123456789abcdef"
START, END = T("2026-11-02"), T("2026-11-23")      # Monday to Monday: three whole weeks


def p(name):
    return pseudonym(name, "user", KEY)


def jobs_frame():
    rows = []
    # alice and bob share lab account "la"; carol is in another lab; dave too, and idle in week 3
    for wk, monday in enumerate(["2026-11-02", "2026-11-09", "2026-11-16"]):
        d = T(monday)
        rows += [job(f"a{wk}", d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=19), cpus=4, user=p("alice"),
                     account="la", cpu_time_alloc_s=4 * 10 * 3600),                                     # 40 core-h
                 job(f"b{wk}", d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=10), cpus=2, gpus=1, user=p("bob"),
                     account="la", job_kind="ondemand", cpu_time_alloc_s=2 * 3600),                     # 2 core-h, 1 GPU-h
                 job(f"c{wk}", d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=11), cpus=5, user=p("carol"),
                     account="lc", cpu_time_alloc_s=5 * 2 * 3600)]                                      # 10 core-h
        if wk < 2:
            rows.append(job(f"d{wk}", d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=10), cpus=6, user=p("dave"),
                            account="lc", cpu_time_alloc_s=6 * 3600))                                   # 6 core-h
    return frame(*rows)


def test_group_of_adds_lab_members_and_labels_unnamed_ones_by_core_hours():
    labels = ut.resolve_users(jobs_frame(), KEY, group_of=["bob"], start=START, end=END)
    assert labels == {p("alice"): "Colleague 1", p("bob"): "bob"}       # alice first: more core-hours
    labels = ut.resolve_users(jobs_frame(), KEY, users=["Alice"], group_of=["bob"], start=START, end=END)
    assert labels[p("alice")] == "alice"


def test_unknown_username_is_an_error():
    with pytest.raises(ValueError, match="nobody"):
        ut.resolve_users(jobs_frame(), KEY, users=["nobody"], start=START, end=END)


def test_whole_weeks_start_on_monday_and_drop_partial_weeks():
    assert list(ut.whole_weeks(T("2026-11-01"), T("2026-11-20"))) == [T("2026-11-02"), T("2026-11-09")]


def test_user_series_against_median_of_active_users():
    jobs = jobs_frame()
    weekly = ut.weekly_use(jobs, START, END)
    labels = {p("alice"): "alice", p("bob"): "bob"}
    core = ut.user_series(weekly, labels, START, END, "core_hours")
    assert list(core.columns) == ["alice", "bob", "Cluster median"]
    assert core["alice"].tolist() == [40, 40, 40] and core["bob"].tolist() == [2, 2, 2]
    # weeks 1-2: 40, 2, 10, 6 -> median 8; week 3 (dave idle, so not counted): 40, 2, 10 -> 10
    assert core["Cluster median"].tolist() == [8, 8, 10]
    gpu = ut.user_series(weekly, labels, START, END, "gpu_hours")
    assert gpu["alice"].tolist() == [0, 0, 0] and gpu["Cluster median"].tolist() == [1, 1, 1]
    assert ut.user_series(weekly, labels, START, END, "jobs")["Cluster median"].tolist() == [1, 1, 1]


def test_monthly_mix_has_whole_cluster_and_chosen_users():
    mix = ut.monthly_mix(jobs_frame(), {p("bob"): "bob"}, START, END).set_index(["who", "category"])["core_hours"]
    assert mix[("bob", "OnDemand GPU")] == 6
    assert mix[("All users", "CPU batch")] == 3 * 40 + 3 * 10 + 2 * 6
    assert ("bob", "CPU batch") not in mix.index


def test_monthly_efficiency_uses_sessions_with_steps_only():
    ood = frame(job("o1", "2026-11-03 09:00", "2026-11-03 11:00", cpus=2, user=p("bob"), job_kind="ondemand",
                    used_cpu_s=0.5 * 2 * 2 * 3600, max_rss_gib=2.0, n_steps=2),
                job("o2", "2026-11-04 09:00", "2026-11-04 11:00", cpus=2, user=p("carol"), job_kind="ondemand",
                    used_cpu_s=0.1 * 2 * 2 * 3600, max_rss_gib=4.0, n_steps=2),
                job("o3", "2026-11-05 09:00", "2026-11-05 11:00", cpus=2, user=p("bob"), job_kind="ondemand"))
    eff = ut.monthly_efficiency(ood, {p("bob"): "bob"}, START, END).set_index("who")
    assert eff.loc["bob", "sessions"] == 1 and eff.loc["bob", "cpu_eff"] == pytest.approx(0.5)
    assert eff.loc["bob", "mem_eff"] == pytest.approx(0.25)
    assert eff.loc["Cluster median", "cpu_eff"] == pytest.approx(0.3)


def test_command_writes_figures_and_tables_with_only_chosen_names(tmp_path):
    jobs = jobs_frame()
    ood = frame(job("o1", "2026-11-03 09:00", "2026-11-03 11:00", cpus=2, user=p("bob"), account="la",
                    job_kind="ondemand", used_cpu_s=3600.0, max_rss_gib=2.0, n_steps=2, cpu_time_alloc_s=7200))
    (tmp_path / "salt.key").write_text(KEY.decode())
    jobs.to_parquet(tmp_path / "jobs.parquet")
    ood.to_parquet(tmp_path / "ood.parquet")
    out = tmp_path / "out"
    main(["user-trends", "--jobs", str(tmp_path / "jobs.parquet"), "--ondemand", str(tmp_path / "ood.parquet"),
          "--group-of", "bob", "--start", "2026-11-02", "--end", "2026-11-23", "--salt", str(tmp_path / "salt.key"),
          "-o", str(out)])
    names = {f.name for f in out.iterdir()}
    assert {"01_core_hours_per_week.png", "02_gpu_hours_per_week.png", "03_jobs_per_week.png",
            "04_job_mix_per_month.png", "05_ondemand_cpu_eff_per_month.png", "weekly.csv"} <= names
    text = "".join((out / f).read_text() for f in names if f.endswith(".csv"))
    assert "bob" in text and "Colleague 1" in text
    for name in ("alice", "carol", "dave", p("alice"), p("carol")):   # no other names, no pseudonyms
        assert name not in text
