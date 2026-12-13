"""Aggregate the pseudonymised job and PPMS tables into the numbers behind the plots.

Rules (see docs/plan.md, "Decisions"):
- Job counts go by start date; jobs that never started are counted separately.
- Core-hours and GPU-hours are split across periods in proportion to the time
  inside each period. A job still running when collected ends at the window end.
- CPU efficiency = used CPU time / (elapsed x CPUs), against allocated CPUs
  (main figure) and requested CPUs.

Every function returns aggregates only; nothing here outputs a user or account ID.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd

CLUSTER_CONFIG = Path(__file__).resolve().parent.parent / "config" / "cluster.toml"
MICROSCOPE_TYPES_CONFIG = Path(__file__).resolve().parent.parent / "config" / "microscope_types.toml"
HOUR = pd.Timedelta(hours=1)
DAY = pd.Timedelta(days=1)


@cache
def load_cluster(path: Path = CLUSTER_CONFIG) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# --- time accounting --------------------------------------------------------

def split_by_day(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                 columns: list[str] = ()) -> pd.DataFrame:
    """One row per job per day it ran inside [start, end), with `hours` in that day.

    Carries `columns` across from `jobs` and adds core_hours and gpu_hours
    (allocated CPUs/GPUs x hours). Jobs without a start time are skipped.
    """
    s = jobs[jobs["start"].notna()]
    t0 = s["start"].clip(lower=start)
    t1 = s["end"].fillna(end).clip(upper=end)
    keep = (t1 > t0).to_numpy()
    s, t0, t1 = s[keep], t0[keep].to_numpy(), t1[keep].to_numpy()
    first_day = t0.astype("datetime64[D]")
    last_day = (t1 - np.timedelta64(1, "us")).astype("datetime64[D]")
    n_days = (last_day - first_day).astype(int) + 1
    row = np.repeat(np.arange(len(s)), n_days)
    offset = np.arange(len(row)) - np.repeat(np.cumsum(n_days) - n_days, n_days)
    day = first_day[row] + offset.astype("timedelta64[D]")
    day_start = day.astype("datetime64[us]")
    seg0 = np.maximum(t0[row], day_start)
    seg1 = np.minimum(t1[row], day_start + np.timedelta64(1, "D"))
    out = pd.DataFrame({"day": day_start, "hours": (seg1 - seg0) / np.timedelta64(1, "h")})
    for c in ("alloc_cpus", "alloc_gpus", *columns):
        out[c] = s[c].to_numpy()[row]
    out["core_hours"] = out["hours"] * out["alloc_cpus"].fillna(0)
    out["gpu_hours"] = out["hours"] * out["alloc_gpus"].fillna(0)
    return out


def daily_usage(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, by: str) -> pd.DataFrame:
    """Core-hours and GPU-hours per day and per value of `by` (wide: one column per value)."""
    days = split_by_day(jobs, start, end, [by])
    full = pd.date_range(start, end - DAY, freq="D")
    return {m: days.pivot_table(index="day", columns=by, values=m, aggfunc="sum")
                   .reindex(full).fillna(0.0)
            for m in ("core_hours", "gpu_hours")}


def binned_usage(usage: dict[str, pd.DataFrame], start: pd.Timestamp, days: int) -> dict[str, pd.DataFrame]:
    """Daily usage (from `daily_usage`) as the mean per day over bins of `days` days.

    Still in core-hours/GPU-hours per day, so dividing by capacity x 24 gives
    the share in use. Weekly bins (days=7) run Monday to Sunday; for other
    lengths bins start at `start`. Only whole bins are kept (a partial week at
    either end would be an average over one or two days), unless that would
    leave nothing.
    """
    if days == 1:
        return usage
    origin = start - pd.Timedelta(days=start.weekday()) if days == 7 else start
    out = {}
    for m, u in usage.items():
        r = u.resample(f"{days}D", origin=origin)
        binned, whole = r.mean(), r.size() == days
        out[m] = binned[whole] if whole.any() else binned
    return out


def monthly_summary(jobs: pd.DataFrame, usage: dict[str, pd.DataFrame],
                    start: pd.Timestamp, end: pd.Timestamp, capacity: dict[str, int]) -> pd.DataFrame:
    """One row per calendar month in [start, end): jobs, users, accounts, use of capacity, OnDemand share.

    `usage` is `daily_usage(jobs, start, end, by)`, reused so the jobs aren't split by day again.
    """
    started = in_window(jobs, start, end)
    month = started["start"].dt.to_period("M")
    ns = never_started(jobs, start, end)
    core = usage["core_hours"].groupby(usage["core_hours"].index.to_period("M"))
    gpu = usage["gpu_hours"].groupby(usage["gpu_hours"].index.to_period("M"))
    hours = core.size() * 24  # days of the month inside the window x 24
    t = pd.DataFrame({
        "jobs started": started.groupby(month).size(),
        "users": started.groupby(month)["user"].nunique(),
        "accounts": started.groupby(month)["account"].nunique(),
        "never started": ns.groupby(ns["submit"].dt.to_period("M")).size(),
        "core-hours": core.sum().sum(axis=1),
        "GPU-hours": gpu.sum().sum(axis=1),
    })
    t["CPU use"] = t["core-hours"] / (capacity["cpus"] * hours)
    t["GPU use"] = t["GPU-hours"] / (capacity["gpus"] * hours)
    od = started["job_kind"] == "ondemand"
    t["OnDemand sessions"] = started[od].groupby(month[od]).size()
    if "ondemand" in usage["core_hours"]:
        t["OnDemand share of core-hours"] = core.sum()["ondemand"] / t["core-hours"]
    t.index = t.index.astype(str)
    t.index.name = "month"
    return t.fillna(0)


def in_window(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Jobs that started inside [start, end)."""
    return jobs[(jobs["start"] >= start) & (jobs["start"] < end)]


def never_started(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Jobs that never started and were submitted inside [start, end)."""
    return jobs[jobs["start"].isna() & (jobs["submit"] >= start) & (jobs["submit"] < end)]


# --- whole cluster vs OnDemand ----------------------------------------------

def share_table(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                subset: pd.Series) -> pd.DataFrame:
    """Jobs, unique users and accounts, core-hours and GPU-hours: all jobs vs `subset`."""
    started = in_window(jobs, start, end)
    days = split_by_day(jobs.assign(_sub=subset), start, end, ["_sub"])
    rows = {}
    for label, j, d in (("all", started, days), ("subset", started[subset.loc[started.index]], days[days["_sub"]])):
        rows[label] = {"jobs started": len(j), "users": j["user"].nunique(),
                       "accounts": j["account"].nunique(),
                       "core-hours": d["core_hours"].sum(), "GPU-hours": d["gpu_hours"].sum()}
    t = pd.DataFrame(rows)
    t["share"] = t["subset"] / t["all"]
    return t


def concentration(values: pd.Series) -> pd.DataFrame:
    """Lorenz-style curve: share of accounts (largest first) vs cumulative share of the total."""
    v = values[values > 0].sort_values(ascending=False).to_numpy()
    if len(v) == 0:
        return pd.DataFrame({"share_of_accounts": [0.0], "share_of_total": [0.0]})
    return pd.DataFrame({"share_of_accounts": np.r_[0, np.arange(1, len(v) + 1) / len(v)],
                         "share_of_total": np.r_[0, np.cumsum(v) / v.sum()]})


def top_share(values: pd.Series, fraction: float = 0.1) -> float:
    """Share of the total held by the top `fraction` of accounts (of those with any use)."""
    v = values[values > 0].sort_values(ascending=False)
    if v.empty:
        return float("nan")
    k = max(1, int(np.ceil(len(v) * fraction)))
    return float(v.iloc[:k].sum() / v.sum())


def queue_wait_hours(jobs: pd.DataFrame) -> pd.Series:
    """Hours from eligible to start, for jobs that started."""
    return (jobs["start"] - jobs["eligible"]) / HOUR


# SLURM allocates whole cores (2 hardware threads), so 1-CPU jobs show up as 2.
CPU_BINS = [0, 2, 4, 8, 16, 32, 64, 128, np.inf]
CPU_BIN_LABELS = ["1–2", "3–4", "5–8", "9–16", "17–32", "33–64", "65–128", ">128"]


def size_distribution(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Share of started jobs and of core-hours by allocated-CPU bin."""
    started = in_window(jobs, start, end)
    days = split_by_day(jobs, start, end)
    jobs_bin = pd.cut(started["alloc_cpus"], CPU_BINS, labels=CPU_BIN_LABELS)
    hours_bin = pd.cut(days["alloc_cpus"], CPU_BINS, labels=CPU_BIN_LABELS)
    out = pd.DataFrame({"jobs": jobs_bin.value_counts(sort=False),
                        "core_hours": days.groupby(hours_bin, observed=False)["core_hours"].sum()})
    return out / out.sum()


# --- OnDemand sessions -------------------------------------------------------

def add_efficiency(jobs: pd.DataFrame) -> pd.DataFrame:
    """CPU and memory efficiency against allocated and requested resources (NaN when unknown)."""
    out = jobs.copy()
    elapsed = out["elapsed_s"].where(out["elapsed_s"] > 0)
    out["cpu_eff_alloc"] = out["used_cpu_s"] / (elapsed * out["alloc_cpus"])
    out["cpu_eff_req"] = out["used_cpu_s"] / (elapsed * out["req_cpus"].where(out["req_cpus"] > 0))
    out["mem_eff_alloc"] = out["max_rss_gib"] / out["alloc_mem_gib"].where(out["alloc_mem_gib"] > 0)
    out["mem_eff_req"] = out["max_rss_gib"] / out["req_mem_gib"].where(out["req_mem_gib"] > 0)
    out["time_used"] = out["elapsed_s"] / (out["timelimit_min"].where(out["timelimit_min"] > 0) * 60)
    return out


def extra_cpu_reason(jobs: pd.DataFrame, caps: dict[str, float] | None = None) -> pd.Series:
    """Why a job holds more CPUs than it asked for: none, memory, other, or unknown cap.

    memory: the request needs more CPUs than asked for under the partition's
    MaxMemPerCPU (memory requested / cap > CPUs requested).
    """
    if caps is None:
        caps = load_cluster()["max_mem_per_cpu_mb"]
    partition = jobs["partition"].str.split(",").str[0]
    cap = partition.map(caps).astype(float)
    mem_cpus = np.ceil(jobs["req_mem_gib"] * 1024 / cap)
    reason = pd.Series("other", index=jobs.index)
    reason[mem_cpus > jobs["req_cpus"]] = "memory"
    reason[cap.isna()] = "unknown cap"
    reason[~(jobs["alloc_cpus"] > jobs["req_cpus"])] = "none"
    return reason


def cpu_hours_breakdown(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                        by: str, caps: dict[str, float] | None = None) -> pd.DataFrame:
    """Allocated core-hours split into CPUs requested, CPUs added for memory, and other extra CPUs."""
    j = jobs.assign(_reason=extra_cpu_reason(jobs, caps))
    days = split_by_day(j, start, end, [by, "req_cpus", "_reason"])
    extra = (days["alloc_cpus"] - days["req_cpus"]).clip(lower=0) * days["hours"]
    days["requested"] = days["core_hours"] - extra
    for reason in ("memory", "other", "unknown cap"):
        days[f"added: {reason}"] = extra.where(days["_reason"] == reason, 0.0)
    cols = ["requested", "added: memory", "added: other", "added: unknown cap"]
    return days.groupby(by)[cols].sum()


def app_summary(ood: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                efficiency_start: pd.Timestamp | None = None) -> pd.DataFrame:
    """Per OnDemand app: sessions, users, accounts, hours, GPU-hours, median efficiencies.

    Median efficiencies use only sessions started from `efficiency_start` (when
    step usage is recorded); everything else uses the whole window.
    """
    e = add_efficiency(in_window(ood, start, end))
    days = split_by_day(ood, start, end, ["ondemand_app"])
    t = e.groupby("ondemand_app").agg(
        sessions=("job_id", "size"), users=("user", "nunique"), accounts=("account", "nunique"),
        median_hours=("elapsed_s", lambda s: s.median() / 3600),
        timeouts=("state", lambda s: (s == "TIMEOUT").sum()))
    eff = e[e["start"] >= max(start, efficiency_start or start)]
    t["median_cpu_eff"] = eff.groupby("ondemand_app")["cpu_eff_alloc"].median()
    t["median_mem_eff"] = eff.groupby("ondemand_app")["mem_eff_alloc"].median()
    t["never_started"] = never_started(ood, start, end).groupby("ondemand_app").size()
    t["core_hours"] = days.groupby("ondemand_app")["core_hours"].sum()
    t["gpu_hours"] = days.groupby("ondemand_app")["gpu_hours"].sum()
    t = t[["sessions", "users", "accounts", "median_hours", "median_cpu_eff", "median_mem_eff",
           "timeouts", "never_started", "core_hours", "gpu_hours"]]
    return t.fillna({"never_started": 0}).sort_values("sessions", ascending=False)


EFF_BANDS = [0, 0.01, 0.05, 0.25, np.inf]
EFF_BAND_LABELS = ["<1%", "1–5%", "5–25%", "≥25%"]


def gpu_hours_by_cpu_eff(ood: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    """GPU-hours held by OnDemand sessions, by the session's CPU efficiency band."""
    e = add_efficiency(ood)
    e["band"] = pd.cut(e["cpu_eff_alloc"], EFF_BANDS, labels=EFF_BAND_LABELS, right=False)
    e["band"] = e["band"].cat.add_categories("unknown").fillna("unknown")
    days = split_by_day(e, start, end, ["band"])
    order = [*EFF_BAND_LABELS, "unknown"]
    return days.groupby("band")["gpu_hours"].sum().reindex(order, fill_value=0.0)


# --- PPMS --------------------------------------------------------------------

def lab_comparison(sessions: pd.DataFrame, jobs: pd.DataFrame,
                   start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Per lab (pseudonymised account): microscope hours vs HPC core-hours and GPU-hours."""
    s = sessions[(sessions["start"] >= start) & (sessions["start"] < end)]
    micro = s.pivot_table(index="account", columns="system_kind", values="minutes",
                          aggfunc="sum", fill_value=0) / 60
    days = split_by_day(jobs, start, end, ["account"])
    hpc = days.groupby("account")[["core_hours", "gpu_hours"]].sum()
    out = micro.join(hpc, how="left").fillna(0.0)
    for c in ("acquisition", "analysis"):
        if c not in out:
            out[c] = 0.0
    return out.rename(columns={"acquisition": "acquisition_hours", "analysis": "analysis_hours"})


def activity_around_sessions(sessions: pd.DataFrame, jobs: pd.DataFrame,
                             start: pd.Timestamp, end: pd.Timestamp,
                             offsets: range = range(-7, 15)) -> pd.DataFrame:
    """Mean HPC core-hours per matched user per day, by days from an acquisition session.

    One row per day offset. Only (session, offset) pairs whose day falls inside
    [start, end) count, so every offset is averaged over days with SLURM data.
    Several sessions by one user on one day count once.
    """
    s = sessions[(sessions["system_kind"] == "acquisition") & sessions["user"].notna()]
    events = s.assign(day=s["start"].dt.floor("D"))[["user", "day"]].drop_duplicates()
    days = split_by_day(jobs[jobs["user"].isin(set(events["user"]))], start, end, ["user", "job_kind"])
    days["ondemand_hours"] = days["hours"].where(days["job_kind"] == "ondemand", 0.0)
    per_day = days.groupby(["user", "day"])[["core_hours", "ondemand_hours"]].sum()
    rows = []
    for k in offsets:
        target = events.assign(day=events["day"] + k * DAY)
        target = target[(target["day"] >= start) & (target["day"] < end)]
        if target.empty:
            continue
        v = target.join(per_day, on=["user", "day"]).fillna({"core_hours": 0.0, "ondemand_hours": 0.0})
        rows.append({"offset_days": k, "events": len(v),
                     "core_hours": v["core_hours"].mean(), "ondemand_hours": v["ondemand_hours"].mean(),
                     "any_job": (v["core_hours"] > 0).mean()})
    return pd.DataFrame(rows)


@cache
def load_microscope_types(path: Path = MICROSCOPE_TYPES_CONFIG) -> dict[str, str]:
    """PPMS system name -> microscope type, from config/microscope_types.toml."""
    with open(path, "rb") as f:
        types = tomllib.load(f)["types"]
    return {system: kind for kind, systems in types.items() for system in systems}


MIN_USERS = 5  # types with fewer matched users have their HPC use hidden (small-number rule)
HPC_CATEGORIES = ["OnDemand CPU", "OnDemand GPU", "CPU batch", "GPU batch", "Other HPC"]
# PPMS analysis systems, for the reach matrix only (they have wall-clock hours, not core-hours).
# "VM_*" systems are Windows virtual machines running on the HPC.
WORKSTATION_CATEGORIES = ["Windows VM (HPC)", "Analysis workstation"]


def workstation_category(system: pd.Series) -> pd.Series:
    """PPMS analysis system -> "Windows VM (HPC)" for VM_* systems, else "Analysis workstation"."""
    return pd.Series(np.where(system.str.startswith("VM_"), WORKSTATION_CATEGORIES[0], WORKSTATION_CATEGORIES[1]),
                     index=system.index)
HPC_HIDDEN = "HPC use not shown (<5 matched users)"


def hpc_category(jobs: pd.DataFrame) -> pd.Series:
    """How a job was run: OnDemand, or batch (batch/array/Nextflow/Snakemake), by whether it had a GPU.

    Everything else (srun/salloc sessions, --wrap jobs) is "Other HPC".
    """
    gpu = jobs["alloc_gpus"].fillna(0) > 0
    kind = jobs["job_kind"]
    batch = kind.isin(["batch", "array", "nextflow", "snakemake"])
    cat = pd.Series("Other HPC", index=jobs.index)
    cat[batch & ~gpu] = "CPU batch"
    cat[batch & gpu] = "GPU batch"
    cat[(kind == "ondemand") & ~gpu] = "OnDemand CPU"
    cat[(kind == "ondemand") & gpu] = "OnDemand GPU"
    return cat


def user_category_use(sessions: pd.DataFrame, jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """core_hours and gpu_hours per (user, HPC category) for matched acquisition users in [start, end).

    Split-by-day over the jobs is the slow, memory-hungry step, so the report
    does it once and hands the result to the microscope figures.
    """
    s = sessions[(sessions["start"] >= start) & (sessions["start"] < end)
                 & (sessions["system_kind"] == "acquisition") & (sessions["minutes"] > 0) & sessions["user"].notna()]
    j = jobs[jobs["user"].isin(set(s["user"]))]
    days = split_by_day(j.assign(_category=hpc_category(j)), start, end, ["user", "_category"])
    return days.groupby(["user", "_category"])[["core_hours", "gpu_hours"]].sum()


def microscope_to_hpc(sessions: pd.DataFrame, jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                      metric: str = "core_hours", min_users: int = MIN_USERS,
                      unit: str = "hours", use: pd.DataFrame | None = None) -> pd.DataFrame:
    """Microscope hours by microscope type, apportioned over how each user then uses the HPC.

    One row per (type, category) with `hours` (or `users` when `unit="users"`:
    each user counts 1 per microscope type, split over HPC categories by the
    same shares, and unmatched people are distinct PPMS users from `ppms_user`;
    a user of two types counts in both). Each matched user's microscope
    hours in a type are split over HPC categories in proportion to that user's
    `metric` ("core_hours" or "gpu_hours") in the same window. A user with none
    goes to "No HPC use" / "No GPU use"; sessions with no matched HPC user go to
    "No matched HPC account". This shows who uses what, not that one led to the other.

    Only acquisition sessions with recorded use count. For a type with 1 to
    `min_users - 1` matched users the hours stay (the microscope side is not
    about HPC use), but where they go on the HPC side is reported as
    "HPC use not shown (<5 matched users)": with so few people, one person can
    supply most of the hours, and the flows would be their own pattern.
    Merging such types would not help. "Other" is the systems not in
    config/microscope_types.toml.
    """
    s = sessions[(sessions["start"] >= start) & (sessions["start"] < end)
                 & (sessions["system_kind"] == "acquisition") & (sessions["minutes"] > 0)].copy()
    s["type"] = s["system"].map(load_microscope_types()).fillna("Other")
    s["hours"] = s["minutes"] / 60
    n_users = s.groupby("type")["user"].nunique()
    small = set(n_users[(n_users > 0) & (n_users < min_users)].index)

    matched = s[s["user"].notna()]
    if use is None:
        use = user_category_use(sessions, jobs, start, end)
    mix = use[metric]
    mix = mix[mix > 0]
    share = (mix / mix.groupby(level="user").transform("sum")).rename("share").reset_index()

    if unit == "users":
        micro = matched.groupby(["user", "type"]).size().rename("hours").reset_index()
        micro["hours"] = 1.0
    else:
        micro = matched.groupby(["user", "type"])["hours"].sum().reset_index()
    flows = micro.merge(share, on="user", how="left")
    flows["category"] = flows["_category"].fillna("No HPC use" if metric == "core_hours" else "No GPU use")
    flows["hours"] = flows["hours"] * flows["share"].fillna(1.0)
    flows.loc[flows["type"].isin(small), "category"] = HPC_HIDDEN
    out = flows.groupby(["type", "category"], as_index=False)["hours"].sum()

    gone = s[s["user"].isna()]
    if unit == "users":
        unmatched = gone.groupby("type")["ppms_user"].nunique().rename("hours").reset_index()
    else:
        unmatched = gone.groupby("type", as_index=False)["hours"].sum()
    unmatched["category"] = "No matched HPC account"
    res = pd.concat([out, unmatched[["type", "category", "hours"]]], ignore_index=True)
    return res.rename(columns={"hours": unit})


def microscope_hpc_reach(sessions: pd.DataFrame, jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                         min_users: int = MIN_USERS, use: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per microscope type, how many of its users used each HPC category (whole users, not split).

    One row per type: `users` (distinct PPMS users with acquisition use in the
    window), one column per HPC category with the number of matched users who
    ran any job in it (a user can be in several), "No HPC use" (matched, no
    jobs) and "No matched HPC account". Same small-number rule as the Sankeys:
    for a type with 1 to `min_users - 1` matched users the matched-user columns
    are NaN. Unmatched people are distinct PPMS users (`ppms_user`).

    Then one column per `WORKSTATION_CATEGORIES`: users of the type (matched or
    not, by `ppms_user`, since this comes from PPMS itself) with recorded use of
    such an analysis system in the window. Systems that never record use
    (VM_IM_2 among them) therefore drop out. NaN for a type with 1 to
    `min_users - 1` users in all.
    """
    in_window_ = (sessions["start"] >= start) & (sessions["start"] < end) & (sessions["minutes"] > 0)
    a = sessions[in_window_ & (sessions["system_kind"] == "analysis")]
    ws = pd.DataFrame({"ppms_user": a["ppms_user"], "category": workstation_category(a["system"])}).drop_duplicates()
    s = sessions[in_window_ & (sessions["system_kind"] == "acquisition")].copy()
    s["type"] = s["system"].map(load_microscope_types()).fillna("Other")
    matched = s[s["user"].notna()]
    if use is None:
        use = user_category_use(sessions, jobs, start, end)
    used = use[use["core_hours"] > 0].index.to_frame(index=False)
    pairs = matched[["user", "type"]].drop_duplicates()
    cats = [c for c in HPC_CATEGORIES]
    out = pd.DataFrame(index=sorted(s["type"].unique()), columns=["users", *cats, "No HPC use", "No matched HPC account",
                                                                 *WORKSTATION_CATEGORIES, "matched"], dtype=float)
    for t, g in s.groupby("type"):
        people = set(g["ppms_user"].dropna())
        for c in WORKSTATION_CATEGORIES:
            out.loc[t, c] = np.nan if len(people) < min_users else len(people & set(ws.loc[ws["category"] == c, "ppms_user"]))
        users = set(g["user"].dropna())
        out.loc[t, "users"] = len(users) + g.loc[g["user"].isna(), "ppms_user"].nunique()
        out.loc[t, "matched"] = len(users)
        u = used[used["user"].isin(users)]
        for c in cats:
            out.loc[t, c] = u.loc[u["_category"] == c, "user"].nunique()
        out.loc[t, "No HPC use"] = len(users - set(u["user"]))
        out.loc[t, "No matched HPC account"] = g.loc[g["user"].isna(), "ppms_user"].nunique()
        if 0 < len(users) < min_users:
            out.loc[t, [*cats, "No HPC use"]] = np.nan
    return out.drop(columns="matched").reset_index(names="type")


def workstation_vs_desktop(sessions: pd.DataFrame, ood: pd.DataFrame,
                           start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    """Matched users who used analysis workstations, OnDemand desktops, or both, in [start, end)."""
    s = sessions[(sessions["start"] >= start) & (sessions["start"] < end) & sessions["user"].notna()]
    ws = set(s.loc[s["system_kind"] == "analysis", "user"])
    microscope_users = set(s["user"])
    o = in_window(ood, start, end)
    desk = set(o.loc[o["ondemand_app"] == "bc_desktop", "user"]) & microscope_users
    return pd.Series({"workstation only": len(ws - desk), "both": len(ws & desk),
                      "OnDemand desktop only": len(desk - ws),
                      "neither": len(microscope_users - ws - desk)})
