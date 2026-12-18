"""Trends over time for chosen users, against the cluster median.

Unlike the main report, these outputs describe named individuals: keep them in
data/ (gitignored) and don't share them beyond the people shown. Users are
chosen by username; the job tables only hold pseudonyms, so usernames are
turned into pseudonyms with the same salt (data/salt.key) to find their jobs.
Colleagues found through `group_of` but not named are labelled
"Colleague 1", "Colleague 2", ... by core-hours.

Measures, per whole week (Monday to Sunday) unless stated:
- core-hours and GPU-hours (allocated; jobs split across days by run time)
- jobs started
- core-hours by HPC category (OnDemand CPU/GPU, CPU/GPU batch, other), per month
- OnDemand CPU and memory efficiency (median per month, sessions with step data
  only: the all-jobs collection has no usage within batch jobs)

The cluster median for a week is the median over the users who had any of that
measure in that week (so it is "a typical active user", not diluted by idle users).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import analyse as an
from . import plots
from .pseudonymise import pseudonym

WEEK = pd.Timedelta(days=7)


def resolve_users(jobs: pd.DataFrame, key: bytes, users: list[str] = (), group_of: list[str] = (),
                  start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> dict[str, str]:
    """Pseudonym -> label for the chosen users, ordered by core-hours (most first).

    `users` are usernames, labelled by name. `group_of` usernames add every user
    with jobs in the same account(s) (within [start, end) if given); those not
    named in `users` or `group_of` become "Colleague 1", "Colleague 2", ...
    Raises ValueError for a username with no jobs.
    """
    j = jobs if start is None else jobs[(jobs["start"] >= start) & (jobs["start"] < end)]
    named = {pseudonym(u, "user", key): u.strip().lower() for u in [*users, *group_of]}
    missing = sorted(name for p, name in named.items() if not (j["user"] == p).any())
    if missing:
        raise ValueError(f"No jobs in the window for: {', '.join(missing)}")
    chosen = set(named)
    for u in group_of:
        accounts = set(j.loc[j["user"] == pseudonym(u, "user", key), "account"].dropna())
        chosen |= set(j.loc[j["account"].isin(accounts), "user"].dropna())
    core = (j.loc[j["user"].isin(chosen)].assign(ch=lambda d: d["cpu_time_alloc_s"].fillna(0) / 3600)
            .groupby("user")["ch"].sum())
    order = sorted(chosen, key=lambda p: (-core.get(p, 0.0), p))
    labels, n = {}, 0
    for p in order:
        if p in named:
            labels[p] = named[p]
        else:
            n += 1
            labels[p] = f"Colleague {n}"
    return labels


def whole_weeks(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    """Mondays of the whole weeks inside [start, end)."""
    first = start + pd.Timedelta(days=(7 - start.weekday()) % 7)
    weeks = pd.date_range(first, end, freq="7D")
    return weeks[weeks + WEEK <= end]


def _week_of(t: pd.Series) -> pd.Series:
    t = t.dt.floor("D")
    return t - pd.to_timedelta(t.dt.day_of_week, unit="D")


def weekly_use(jobs: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """core_hours, gpu_hours and jobs (started) per (user, week) for every user, whole weeks only.

    Long-format table with only the (user, week) pairs that had any use.
    """
    cols = ["user", "start", "end", "alloc_cpus", "alloc_gpus"]
    j = jobs[cols].assign(user=jobs["user"].astype("category"))
    days = an.split_by_day(j, start, end, ["user"])
    days["week"] = days["day"] - pd.to_timedelta(days["day"].dt.day_of_week, unit="D")
    use = days.groupby(["user", "week"], observed=True)[["core_hours", "gpu_hours"]].sum()
    started = an.in_window(j, start, end)
    n = started.groupby([started["user"], _week_of(started["start"]).rename("week")], observed=True).size()
    out = use.join(n.rename("jobs"), how="outer").fillna(0.0).reset_index()
    out = out[out["week"].isin(whole_weeks(start, end))]
    out["user"] = out["user"].astype(str)
    return out


def user_series(weekly: pd.DataFrame, labels: dict[str, str], start: pd.Timestamp, end: pd.Timestamp,
                measure: str) -> pd.DataFrame:
    """Weeks x chosen users (columns = labels, in `labels` order) for one measure, 0 where no use,
    plus a "Cluster median" column: the median over users with any of the measure that week."""
    weeks = whole_weeks(start, end)
    wide = (weekly[weekly["user"].isin(labels)].pivot_table(index="week", columns="user", values=measure, aggfunc="sum")
            .reindex(index=weeks, columns=list(labels)).fillna(0.0).rename(columns=labels))
    active = weekly[weekly[measure] > 0]
    wide["Cluster median"] = active.groupby("week")[measure].median().reindex(weeks)
    wide.index.name = "week"
    return wide


def monthly_mix(jobs: pd.DataFrame, labels: dict[str, str], start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Core-hours per (who, month, HPC category), `who` a chosen user's label or "All users"."""
    j = jobs[["user", "start", "end", "alloc_cpus", "alloc_gpus", "job_kind"]]
    j = j.assign(_category=an.hpc_category(j).astype("category"),
                 who=j["user"].map(labels).fillna("All users").astype("category"))
    days = an.split_by_day(j, start, end, ["who", "_category"])
    days["month"] = days["day"].dt.to_period("M").dt.to_timestamp()
    per = days.groupby(["who", "month", "_category"], observed=True)["core_hours"].sum()
    everyone = per.groupby(level=["month", "_category"]).sum()
    everyone = pd.concat({"All users": everyone}, names=["who"])
    chosen = per.drop("All users", level="who", errors="ignore")
    out = pd.concat([everyone, chosen]).rename("core_hours").reset_index().rename(columns={"_category": "category"})
    out["who"] = out["who"].astype(str)
    out["category"] = out["category"].astype(str)
    return out


def monthly_efficiency(ood: pd.DataFrame, labels: dict[str, str], start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """OnDemand sessions with step data started in [start, end): median CPU and memory efficiency
    (against allocation) and session count per (who, month); who = a chosen user's label or "Cluster median"."""
    s = an.add_efficiency(an.in_window(ood, start, end))
    s = s[s["n_steps"].notna() & s["cpu_eff_alloc"].notna()]
    s = s.assign(month=s["start"].dt.to_period("M").dt.to_timestamp())
    agg = dict(cpu_eff=("cpu_eff_alloc", "median"), mem_eff=("mem_eff_alloc", "median"), sessions=("cpu_eff_alloc", "size"))
    everyone = s.groupby("month").agg(**agg).reset_index().assign(who="Cluster median")
    mine = s[s["user"].isin(labels)].assign(who=lambda d: d["user"].map(labels))
    per_user = mine.groupby(["who", "month"]).agg(**agg).reset_index()
    return pd.concat([everyone, per_user], ignore_index=True)[["who", "month", "sessions", "cpu_eff", "mem_eff"]]


# --- figures -------------------------------------------------------------------

def _grid(n: int, ncols: int = 3, height: float = 1.9, **kw):
    nrows = int(np.ceil(n / ncols))
    fig, axes = plots._figure(10, 1.4 + height * nrows, nrows=nrows, ncols=ncols, sharex=True, squeeze=False, **kw)
    axes = axes.ravel()
    for ax in axes[n:]:
        ax.set_visible(False)
    return fig, axes[:n]


def _header(fig, title: str, subtitle: str, handles=None, labels=None) -> None:
    """Title, grey subtitle and an optional one-row legend in a fixed band above the panels.

    Kept out of constrained layout, which otherwise widens the first panel's column to fit them.
    """
    height = fig.get_size_inches()[1]
    band = (0.75 + (0.25 if handles else 0)) / height
    fig.get_layout_engine().set(rect=(0, 0, 1, 1 - band))
    top = 1 - 0.12 / height
    fig.text(0.01, top, title, fontsize=11, fontweight="bold", color=plots.INK, va="top", ha="left")
    fig.text(0.01, top - 0.28 / height, subtitle, fontsize=8, color=plots.INK_2, va="top", ha="left")
    if handles:
        fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, top - 0.48 / height), ncols=len(handles),
                   handlelength=1, fontsize=7.5).set_in_layout(False)


def _month_axis(ax) -> None:
    import matplotlib.dates as mdates
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[3, 5, 7, 9, 11]))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))


def user_panels(wide: pd.DataFrame, path: Path, title: str, subtitle: str, ylabel: str, note: str,
                log: bool = True, percent: bool = False) -> Path:
    """One small panel per user (columns of `wide` except "Cluster median"), each with the cluster median dashed."""
    from matplotlib.ticker import FuncFormatter, PercentFormatter
    users = [c for c in wide.columns if c != "Cluster median"]
    fig, axes = _grid(len(users), sharey=True)
    for ax, u in zip(axes, users):
        y = wide[u].where(wide[u] > 0) if log else wide[u]
        ax.plot(wide.index, wide["Cluster median"], color=plots.INK_2, linewidth=1, linestyle=(0, (4, 3)))
        ax.plot(wide.index, y, color=plots.SERIES[0], linewidth=1.4, marker="o", markersize=2)
        ax.set_title(u, fontsize=9, pad=4)
        if log:
            ax.set_yscale("log")
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
        if percent:
            ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        _month_axis(ax)
    for ax in axes[:: 3]:
        ax.set_ylabel(ylabel)
    _header(fig, title, subtitle)
    plots._note(fig, note)
    return plots._save(fig, path)


def mix_panels(mix: pd.DataFrame, path: Path, title: str, subtitle: str, note: str, order: list[str] = ()) -> Path:
    """Per user (and "All users" first): share of core-hours by HPC category, stacked bars per month.

    Users are drawn in `order` (the labels' order), then any others in the table.
    """
    from matplotlib.ticker import PercentFormatter
    present = set(mix["who"])
    whos = ["All users"] + [w for w in order if w in present]
    whos += [w for w in mix["who"].drop_duplicates() if w not in whos]
    cats = [c for c in an.HPC_CATEGORIES if c in set(mix["category"])]
    fig, axes = _grid(len(whos), sharey=True)
    for ax, w in zip(axes, whos):
        wide = mix[mix["who"] == w].pivot_table(index="month", columns="category", values="core_hours", aggfunc="sum")
        wide = wide.reindex(columns=cats).fillna(0.0)
        share = wide.div(wide.sum(axis=1).where(lambda t: t > 0), axis=0).fillna(0.0)
        bottom = np.zeros(len(share))
        for c in cats:
            ax.bar(share.index, share[c], width=24, bottom=bottom, color=plots.HPC_NODE_COLOUR[c],
                   label=c, linewidth=0)
            bottom += share[c].to_numpy()
        ax.set_title(w, fontsize=9, pad=4)
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.set_ylim(0, 1)
        _month_axis(ax)
    handles, names = axes[0].get_legend_handles_labels()
    _header(fig, title, subtitle, handles, names)
    plots._note(fig, note)
    return plots._save(fig, path)


def build(jobs: pd.DataFrame, ood: pd.DataFrame, labels: dict[str, str], start: pd.Timestamp, end: pd.Timestamp,
          outdir: Path, period: str, efficiency_start: pd.Timestamp | None = None) -> list[Path]:
    """Write the figures and CSVs for the chosen users into `outdir`; returns the files written."""
    outdir.mkdir(parents=True, exist_ok=True)
    eff_start = max(start, efficiency_start) if efficiency_start is not None else start
    private = "Private: names individual users. "
    written = []

    weekly = weekly_use(jobs, start, end)
    median_note = ("Dashed: cluster median over users with any {what} that week. "
                   "Whole weeks only (Monday to Sunday); log scale, so weeks with none are gaps.")
    tables = {}
    for number, measure, what, unit in (("01", "core_hours", "core-hours", "core-hours"),
                                        ("02", "gpu_hours", "GPU-hours", "GPU-hours"),
                                        ("03", "jobs", "jobs started", "jobs")):
        wide = user_series(weekly, labels, start, end, measure)
        tables[measure] = wide
        written.append(user_panels(
            wide, outdir / f"{number}_{measure}_per_week.png", f"{what[0].upper() + what[1:]} per week, {period}",
            f"Each panel one user (blue) against the cluster median (dashed)", f"{unit} per week",
            private + median_note.format(what=what) + (" Jobs split across days by run time." if measure != "jobs" else "")))
    weekly_csv = pd.concat(tables, axis=1)
    weekly_csv.columns = [f"{m}:{u}" for m, u in weekly_csv.columns]
    weekly_csv.to_csv(outdir / "weekly.csv")
    written.append(outdir / "weekly.csv")

    mix = monthly_mix(jobs, labels, start, end)
    mix.to_csv(outdir / "monthly_mix.csv", index=False)
    written += [outdir / "monthly_mix.csv", mix_panels(
        mix, outdir / "04_job_mix_per_month.png", f"How core-hours divide across job types, per month, {period}",
        "Share of each user's core-hours by HPC category; first panel: the whole cluster",
        private + "Partial months at the window ends are included. A month with no use is empty.",
        order=list(labels.values()))]

    eff = monthly_efficiency(ood, labels, eff_start, end)
    eff.to_csv(outdir / "monthly_ondemand_efficiency.csv", index=False)
    written.append(outdir / "monthly_ondemand_efficiency.csv")
    months = pd.date_range(eff_start.to_period("M").to_timestamp(), end, freq="MS", inclusive="left")
    for number, measure, what in (("05", "cpu_eff", "CPU"), ("06", "mem_eff", "memory")):
        wide = eff.pivot_table(index="month", columns="who", values=measure).reindex(
            index=months, columns=[*labels.values(), "Cluster median"])
        wide = wide.drop(columns=[c for c in labels.values() if wide[c].isna().all()])
        if wide.shape[1] < 2:
            continue
        written.append(user_panels(
            wide, outdir / f"{number}_ondemand_{measure}_per_month.png",
            f"OnDemand {what} efficiency, median per month, {eff_start:%B} to {end - pd.Timedelta(days=1):%B %Y}",
            f"{what[0].upper() + what[1:]} used as a share of {what} allocated; each panel one user against the cluster median",
            f"median {what} efficiency", private + "OnDemand sessions with step data only (the all-jobs data has no "
            "usage within batch jobs). Users with no OnDemand sessions are left out. Dashed: median over all sessions.",
            log=False, percent=True))
    return written
