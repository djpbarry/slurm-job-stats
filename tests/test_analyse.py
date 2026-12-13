"""Analysis and report on small synthetic tables (pseudonym-like IDs, no real data)."""

import numpy as np
import pandas as pd
import pytest

from slurm_job_stats import analyse as an
from slurm_job_stats import report

T = pd.Timestamp
START, END = T("2026-11-01"), T("2026-11-04")


def job(job_id, start, end, cpus=2, gpus=0, **kw):
    base = dict(job_id=job_id, user="u1", account="a1", partition="ncpu", state="COMPLETED",
                submit=T(start) if start else T("2026-11-02"), eligible=T(start) if start else T("2026-11-02"),
                start=T(start) if start else pd.NaT, end=T(end) if end else pd.NaT,
                elapsed_s=0, timelimit_min=600, req_cpus=cpus, req_mem_gib=8.0, alloc_cpus=float(cpus),
                alloc_mem_gib=8.0, alloc_gpus=float(gpus), job_kind="batch", ondemand_app=None,
                node_type="CPU", used_cpu_s=np.nan, max_rss_gib=np.nan, runaway=False)
    base.update(kw)
    if base["start"] is not pd.NaT and base["end"] is not pd.NaT:
        base["elapsed_s"] = int((base["end"] - base["start"]).total_seconds())
    return base


def frame(*rows):
    return pd.DataFrame(rows)


def test_split_by_day_crosses_midnight_and_clips_to_window():
    jobs = frame(job("1", "2026-11-01 22:00", "2026-11-02 02:00", cpus=4, gpus=1),
                 job("2", "2026-10-31 12:00", "2026-11-01 06:00"),          # starts before the window
                 job("3", "2026-11-03 20:00", None),                         # still running: ends at window end
                 job("4", None, None))                                       # never started
    d = an.split_by_day(jobs, START, END, ["job_id"]).set_index(["job_id", "day"])
    assert d.loc[("1", T("2026-11-01")), "hours"] == 2 and d.loc[("1", T("2026-11-02")), "hours"] == 2
    assert d.loc[("1", T("2026-11-02")), "core_hours"] == 8 and d.loc[("1", T("2026-11-02")), "gpu_hours"] == 2
    assert d.loc[("2", T("2026-11-01")), "hours"] == 6 and len(d.loc["2"]) == 1
    assert d.loc[("3", T("2026-11-03")), "hours"] == 4
    assert "4" not in d.index.get_level_values(0)


def test_split_by_day_job_ending_exactly_at_midnight_has_no_empty_day():
    d = an.split_by_day(frame(job("1", "2026-11-01 20:00", "2026-11-02 00:00")), START, END)
    assert list(d["day"]) == [T("2026-11-01")] and d["hours"].sum() == 4


def test_daily_usage_fills_every_day():
    usage = an.daily_usage(frame(job("1", "2026-11-02 10:00", "2026-11-02 12:00", gpus=1)), START, END, "job_kind")
    assert list(usage["core_hours"].index) == list(pd.date_range(START, END - pd.Timedelta(days=1)))
    assert usage["core_hours"]["batch"].tolist() == [0, 4, 0] and usage["gpu_hours"]["batch"].sum() == 2


def test_share_table():
    jobs = frame(job("1", "2026-11-01 00:00", "2026-11-01 10:00", user="u1", account="a1", job_kind="ondemand"),
                 job("2", "2026-11-01 00:00", "2026-11-01 10:00", user="u2", account="a1"),
                 job("3", "2026-11-01 00:00", "2026-11-01 20:00", user="u3", account="a2"))
    t = an.share_table(jobs, START, END, jobs["job_kind"] == "ondemand")
    assert t.loc["jobs started", "share"] == pytest.approx(1 / 3)
    assert t.loc["accounts", "share"] == 0.5
    assert t.loc["core-hours", "subset"] == 20 and t.loc["core-hours", "all"] == 80


@pytest.mark.parametrize("req_cpus, req_mem_gib, alloc_cpus, partition, reason", [
    (2, 8.0, 2, "ncpu", "none"),
    (1, 200.0, 8, "ncpu", "memory"),        # 200 GiB / 28,000 MB per CPU needs 8 CPUs
    (1, 8.0, 2, "ncpu", "other"),           # rounded up to a whole core
    (1, 200.0, 8, "gl40", "unknown cap"),
    (1, 100.0, 4, "ga100,gl40", "memory"),  # first partition's cap
])
def test_extra_cpu_reason(req_cpus, req_mem_gib, alloc_cpus, partition, reason):
    jobs = frame(job("1", "2026-11-01", "2026-11-02", cpus=req_cpus, req_mem_gib=req_mem_gib,
                     alloc_cpus=float(alloc_cpus), partition=partition))
    caps = {"ncpu": 28000, "ga100": 32085}
    assert an.extra_cpu_reason(jobs, caps).iloc[0] == reason


def test_cpu_hours_breakdown_adds_up_to_allocated():
    jobs = frame(job("1", "2026-11-01 00:00", "2026-11-01 10:00", cpus=1, req_mem_gib=200.0, alloc_cpus=8.0),
                 job("2", "2026-11-01 00:00", "2026-11-01 10:00", cpus=2))
    b = an.cpu_hours_breakdown(jobs, START, END, "partition", {"ncpu": 28000})
    assert b.loc["ncpu", "requested"] == 30 and b.loc["ncpu", "added: memory"] == 70
    assert b.to_numpy().sum() == 100


def test_concentration_and_top_share():
    values = pd.Series([90.0, 5, 5, 0, 0, 0, 0, 0, 0, 0])
    c = an.concentration(values)
    assert c["share_of_total"].iloc[1] == 0.9 and c["share_of_accounts"].iloc[-1] == 1
    assert an.top_share(values, 0.1) == 0.9   # top 10% of the 3 accounts with use = 1 account
    assert np.isnan(an.top_share(pd.Series([0.0])))


def test_add_efficiency():
    e = an.add_efficiency(frame(job("1", "2026-11-01 00:00", "2026-11-01 01:00", cpus=2, alloc_cpus=4.0,
                                    used_cpu_s=720.0, max_rss_gib=2.0, req_mem_gib=4.0, alloc_mem_gib=8.0)))
    r = e.iloc[0]
    assert r["cpu_eff_alloc"] == 0.05 and r["cpu_eff_req"] == 0.1
    assert r["mem_eff_alloc"] == 0.25 and r["mem_eff_req"] == 0.5 and r["time_used"] == 0.1


def test_gpu_hours_by_cpu_eff_keeps_band_order():
    ood = frame(job("1", "2026-11-01 00:00", "2026-11-01 10:00", gpus=1, used_cpu_s=1.0),
                job("2", "2026-11-01 00:00", "2026-11-01 05:00", gpus=1))
    bands = an.gpu_hours_by_cpu_eff(ood, START, END)
    assert list(bands.index) == [*an.EFF_BAND_LABELS, "unknown"]
    assert bands["<1%"] == 10 and bands["unknown"] == 5


def sessions_frame(*rows):
    cols = ["start", "minutes", "system_kind", "user", "account", "ppms_user"]
    return pd.DataFrame(rows, columns=cols).assign(start=lambda d: pd.to_datetime(d["start"]))


def test_activity_around_sessions_only_counts_days_with_slurm_data():
    sessions = sessions_frame(("2026-11-02 09:00", 60, "acquisition", "u1", "a1", "p1"),
                              ("2026-11-02 15:00", 60, "acquisition", "u1", "a1", "p1"),  # same day: one event
                              ("2026-11-02 09:00", 60, "analysis", "u2", "a1", "p2"),
                              ("2026-11-02 09:00", 60, "acquisition", None, "a1", "p3"))
    jobs = frame(job("1", "2026-11-03 00:00", "2026-11-03 05:00", user="u1", cpus=2))
    act = an.activity_around_sessions(sessions, jobs, START, END, range(-2, 3)).set_index("offset_days")
    assert list(act.index) == [-1, 0, 1]          # -2 and +2 fall outside the window
    assert act.loc[1, "core_hours"] == 10 and act.loc[1, "any_job"] == 1 and act.loc[0, "events"] == 1


def test_workstation_vs_desktop():
    sessions = sessions_frame(("2026-11-02", 60, "analysis", "u1", "a", "p1"),
                              ("2026-11-02", 60, "analysis", "u2", "a", "p2"),
                              ("2026-11-02", 60, "acquisition", "u3", "a", "p3"),
                              ("2026-11-02", 60, "acquisition", "u4", "a", "p4"))
    ood = frame(job("1", "2026-11-02", "2026-11-02 05:00", user="u2", job_kind="ondemand", ondemand_app="bc_desktop"),
                job("2", "2026-11-02", "2026-11-02 05:00", user="u3", job_kind="ondemand", ondemand_app="bc_desktop"),
                job("3", "2026-11-02", "2026-11-02 05:00", user="u9", job_kind="ondemand", ondemand_app="bc_desktop"))
    ws = an.workstation_vs_desktop(sessions, ood, START, END)
    assert ws.to_dict() == {"workstation only": 1, "both": 1, "OnDemand desktop only": 1, "neither": 1}


def test_report_builds_and_outputs_no_ids(tmp_path):
    ids = ["user0aaaaaaaaaaa", "user1bbbbbbbbbbb", "acct0ccccccccccc", "acct1ddddddddddd"]
    jobs = frame(
        job("1", "2026-11-01 08:00", "2026-11-01 20:00", user=ids[0], account=ids[2], cpus=4, gpus=1,
            partition="ga100", node_type="A100", job_kind="ondemand", ondemand_app="bc_desktop",
            used_cpu_s=3600.0, max_rss_gib=1.0),
        job("2", "2026-11-02 08:00", "2026-11-02 09:00", user=ids[1], account=ids[3], job_kind="nextflow"),
        job("3", None, None, user=ids[1], account=ids[3], job_kind="ondemand", ondemand_app="bc_rstudio"),
    )
    ood = jobs[jobs["job_kind"] == "ondemand"].reset_index(drop=True)
    sessions = sessions_frame(("2026-11-01 09:00", 120, "acquisition", ids[0], ids[2], "ppms0eeeeeeeeeee"),
                              ("2026-11-02 09:00", 60, "analysis", None, ids[3], "ppms1fffffffffff"))
    summary = report.build(jobs, ood, sessions, START, END, tmp_path / "out", "test period")
    out = tmp_path / "out"
    assert summary.exists() and len(list(out.glob("*.png"))) >= 12
    text = "".join(p.read_text(encoding="utf-8") for p in out.glob("*") if p.suffix in (".md", ".csv"))
    assert not any(i in text for i in [*ids, "ppms0eeeeeeeeeee", "ppms1fffffffffff"])

    # A long window: weekly bins, a monthly table, and efficiency from a later start.
    long_out = tmp_path / "long"
    summary = report.build(jobs, ood, sessions, pd.Timestamp("2026-09-01"), END, long_out, "long period",
                           efficiency_start=pd.Timestamp("2026-10-01"))
    text = summary.read_text(encoding="utf-8")
    assert "### By month" in text and "sessions started from 01 October 2026" in text
    monthly = pd.read_csv(long_out / "monthly.csv", index_col="month")
    assert list(monthly.index) == ["2026-09", "2026-10", "2026-11"]
    assert monthly.loc["2026-11", "jobs started"] == 2 and monthly.loc["2026-09", "jobs started"] == 0
    assert monthly.loc["2026-11", "core-hours"] == pytest.approx(4 * 12 + 2 * 1)  # job 1: 4 CPUs x 12 h; job 2: 2 CPUs x 1 h


def microscope_sessions(*rows):
    """(user, system, hours) -> acquisition sessions on 2026-11-02, user None = unmatched."""
    return pd.DataFrame([dict(start=T("2026-11-02 09:00"), minutes=h * 60, system_kind="acquisition",
                              user=u, system=s) for u, s, h in rows])


def test_microscope_to_hpc_apportions_by_each_users_mix_and_merges_small_types():
    spin = "Nikon CSU-W1 SoRa Spinning Disk"      # Spinning disc
    sted = "Abberior STED"                         # Super-resolution
    users = [f"u{i}" for i in range(6)]
    sessions = microscope_sessions(*[(u, spin, 10) for u in users], ("u0", sted, 4), ("u1", sted, 4),
                                   (None, spin, 5), ("nojobs", spin, 10))
    jobs = frame(*[job(f"c{u}", "2026-11-01 00:00", "2026-11-01 10:00", cpus=2, user=u) for u in users],
                 # u0 also runs an OnDemand GPU session: 4 CPUs x 10 h = 40 core-hours vs 20 for batch
                 job("g", "2026-11-01 00:00", "2026-11-01 10:00", cpus=4, gpus=1, user="u0", job_kind="ondemand"))
    flows = an.microscope_to_hpc(sessions, jobs, START, END).set_index(["type", "category"])["hours"]

    assert flows[("Spinning disc", "CPU batch")] == pytest.approx(5 * 10 + 10 * 20 / 60)  # u1-u5, and u0's third
    assert flows[("Spinning disc", "OnDemand GPU")] == pytest.approx(10 * 40 / 60)
    assert flows[("Spinning disc", "No matched HPC account")] == 5
    assert flows[("Spinning disc", "No HPC use")] == 10                   # "nojobs": matched but no jobs
    # STED has only 2 matched users (< 5): it keeps its own node and hours, but its HPC use is not shown
    assert flows[("Super-resolution", an.HPC_HIDDEN)] == pytest.approx(8)
    assert ("Super-resolution", "CPU batch") not in flows.index
    assert ("Super-resolution", "OnDemand GPU") not in flows.index
    assert flows.sum() == pytest.approx(60 + 8 + 5 + 10)                  # no hours lost or invented


def test_microscope_to_hpc_users_counts_people_with_the_same_split():
    spin = "Nikon CSU-W1 SoRa Spinning Disk"
    users = [f"u{i}" for i in range(6)]
    sessions = microscope_sessions(*[(u, spin, 10) for u in users], (None, spin, 5), (None, spin, 5), ("nojobs", spin, 10))
    sessions["ppms_user"] = sessions["user"].fillna("ext")           # both unmatched sessions: one person
    jobs = frame(*[job(f"c{u}", "2026-11-01 00:00", "2026-11-01 10:00", cpus=2, user=u) for u in users],
                 job("g", "2026-11-01 00:00", "2026-11-01 10:00", cpus=4, gpus=1, user="u0", job_kind="ondemand"))
    flows = an.microscope_to_hpc(sessions, jobs, START, END, unit="users").set_index(["type", "category"])["users"]
    assert flows[("Spinning disc", "OnDemand GPU")] == pytest.approx(2 / 3)    # u0: 40 of 60 core-hours
    assert flows[("Spinning disc", "CPU batch")] == pytest.approx(5 + 1 / 3)
    assert flows[("Spinning disc", "No HPC use")] == 1
    assert flows[("Spinning disc", "No matched HPC account")] == 1
    assert flows.sum() == pytest.approx(8)


def test_microscope_to_hpc_gpu_metric_sends_cpu_only_users_to_no_gpu_use():
    spin = "Nikon CSU-W1 SoRa Spinning Disk"
    users = [f"u{i}" for i in range(5)]
    sessions = microscope_sessions(*[(u, spin, 10) for u in users])
    jobs = frame(*[job(f"c{u}", "2026-11-01 00:00", "2026-11-01 10:00", user=u) for u in users],
                 job("g", "2026-11-01 00:00", "2026-11-01 10:00", gpus=2, user="u0"))
    flows = an.microscope_to_hpc(sessions, jobs, START, END, "gpu_hours").set_index(["type", "category"])["hours"]
    assert flows[("Spinning disc", "GPU batch")] == 10 and flows[("Spinning disc", "No GPU use")] == 40


def test_hpc_category():
    jobs = frame(job("1", None, None, job_kind="ondemand", gpus=1), job("2", None, None, job_kind="ondemand"),
                 job("3", None, None, job_kind="nextflow"), job("4", None, None, job_kind="array", gpus=1),
                 job("5", None, None, job_kind="interactive", gpus=1), job("6", None, None, job_kind="wrap"))
    assert an.hpc_category(jobs).tolist() == ["OnDemand GPU", "OnDemand CPU", "CPU batch", "GPU batch",
                                              "Other HPC", "Other HPC"]


def test_every_listed_microscope_system_has_one_type():
    from slurm_job_stats import plots
    assert plots.HPC_HIDDEN == an.HPC_HIDDEN
    types = an.load_microscope_types()
    assert types["CALMscope PN1"] == types["Nikon LTTL 1"] == "Long-term timelapse"
    assert types["Confocal.NL NL5+"] == "Scanning confocal" and types["Leica Deep"] == "Light sheet / light field"
    assert types["Optical Projection Tomography"] == types["HREM 5"] == "HREM and OPT"


def test_binned_usage_is_monday_to_sunday_and_keeps_whole_weeks_only():
    days = pd.date_range("2026-11-01", periods=10, freq="D")   # Sunday 1 Nov to Tuesday 10 Nov
    usage = {"core_hours": pd.DataFrame({"batch": range(10)}, index=days, dtype=float),
             "gpu_hours": pd.DataFrame({"batch": [0.0] * 10}, index=days)}
    weekly = an.binned_usage(usage, days[0], 7)["core_hours"]["batch"]
    # Only Mon 2 Nov to Sun 8 Nov is a whole week: days 1..7. The Sunday before and Mon-Tue after are left out.
    assert list(weekly.index) == [T("2026-11-02")]
    assert weekly.tolist() == [4.0]
    # A window shorter than a week keeps what it has rather than nothing
    short = an.binned_usage({k: v.iloc[:3] for k, v in usage.items()}, days[0], 7)["core_hours"]["batch"]
    assert len(short) >= 1


def test_microscope_hpc_reach_counts_whole_users_and_hides_small_types():
    spin = "Nikon CSU-W1 SoRa Spinning Disk"
    sted = "Abberior STED"
    users = [f"u{i}" for i in range(6)]
    sessions = microscope_sessions(*[(u, spin, 10) for u in users], (None, spin, 5), ("nojobs", spin, 10),
                                   ("u0", sted, 4), ("u1", sted, 4))
    sessions["ppms_user"] = sessions["user"].fillna("ext")
    jobs = frame(*[job(f"c{u}", "2026-11-01 00:00", "2026-11-01 10:00", cpus=2, user=u) for u in users],
                 job("g", "2026-11-01 00:00", "2026-11-01 10:00", cpus=4, gpus=1, user="u0", job_kind="ondemand"))
    reach = an.microscope_hpc_reach(sessions, jobs, START, END).set_index("type")
    spin_row = reach.loc["Spinning disc"]
    assert spin_row["users"] == 8 and spin_row["CPU batch"] == 6          # u0 is in CPU batch and OnDemand GPU
    assert spin_row["OnDemand GPU"] == 1 and spin_row["No HPC use"] == 1
    assert spin_row["No matched HPC account"] == 1
    assert reach.loc["Super-resolution", ["CPU batch", "No HPC use"]].isna().all()   # 2 matched users: hidden
    assert reach.loc["Super-resolution", "users"] == 2


def test_microscope_hpc_reach_adds_workstations_from_ppms_with_recorded_use_only():
    spin = "Nikon CSU-W1 SoRa Spinning Disk"
    users = [f"u{i}" for i in range(6)]
    sessions = microscope_sessions(*[(u, spin, 10) for u in users], (None, spin, 5),
                                   ("u0", "VM_IM", 2), ("u1", "VM_IM_2", 0),        # VM_IM_2: no recorded use
                                   ("u1", "CALM Station 1", 3), ("u2", "CALM Station 2", 3), (None, "CALM Station 3", 1))
    sessions["ppms_user"] = sessions["user"].fillna("ext")
    sessions.loc[sessions["system"].isin(["VM_IM", "VM_IM_2", "CALM Station 1", "CALM Station 2", "CALM Station 3"]),
                 "system_kind"] = "analysis"
    jobs = frame(*[job(f"c{u}", "2026-11-01 00:00", "2026-11-01 10:00", cpus=2, user=u) for u in users])
    row = an.microscope_hpc_reach(sessions, jobs, START, END).set_index("type").loc["Spinning disc"]
    assert row["users"] == 7
    assert row["Windows VM (HPC)"] == 1                 # u0 only: u1's VM_IM_2 session records no use
    assert row["Analysis workstation"] == 3             # u1, u2 and the unmatched PPMS user "ext"
    assert row["CPU batch"] == 6                        # analysis sessions don't change the HPC columns
