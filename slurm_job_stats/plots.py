"""Static PNG figures. Each takes already-aggregated tables: nothing here sees an ID.

Style follows the dataviz reference palette: categorical colours in a fixed
order, thin marks, recessive grid, text in ink colours, direct labels where few.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK_2 = "#191919", "#666666"
GRID, AXIS = "#e7e7e7", "#c2c2c2"
NEUTRAL = "#b5b5b5"

# Fixed colour per job kind, so the same kind looks the same in every figure.
KIND_ORDER = ["nextflow", "array", "batch", "snakemake", "other", "ondemand"]
KIND_COLOUR = dict(zip(KIND_ORDER, SERIES))
KIND_LABEL = {"nextflow": "Nextflow", "array": "Array", "batch": "Batch",
              "snakemake": "Snakemake", "other": "Other (--wrap, srun/salloc)", "ondemand": "OnDemand"}


def _style() -> None:
    plt.rcParams.update({
        "font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 9,
        "text.color": INK, "axes.labelcolor": INK_2, "axes.edgecolor": AXIS,
        "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.titlecolor": INK, "axes.titlepad": 20, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
        "xtick.color": INK_2, "ytick.color": INK_2, "xtick.labelsize": 8, "ytick.labelsize": 8,
        "legend.frameon": False, "legend.fontsize": 8, "lines.linewidth": 2,
        "figure.facecolor": "white", "axes.facecolor": "white", "savefig.dpi": 200,
    })


def _figure(width: float = 7.0, height: float = 4.0, **kw):
    _style()
    return plt.subplots(figsize=(width, height), layout="constrained", **kw)


def _subtitle(ax, text: str) -> None:
    """Grey line between the title (padded by axes.titlepad) and the plot."""
    ax.annotate(text, (0, 1), xycoords="axes fraction", xytext=(0, 5), textcoords="offset points",
                fontsize=8, color=INK_2, va="bottom", ha="left")


def _note(fig, text: str) -> None:
    """Footnote; laid out by constrained layout so it never overlaps tick labels."""
    fig.supxlabel(text, x=0.01, ha="left", fontsize=7, color=INK_2)


def _save(fig, path: Path) -> Path:
    fig.savefig(path)
    plt.close(fig)
    return path


def _thousands(x, _pos):
    return f"{x:,.0f}"


def fold_kinds(kind: pd.Series) -> pd.Series:
    return kind.where(kind.isin(KIND_ORDER), "other")


# --- whole cluster -----------------------------------------------------------

def daily_usage(usage: dict[str, pd.DataFrame], capacity: dict[str, int], path: Path, period: str,
                bin_days: int = 1, shaded: list[dict] = (), end: pd.Timestamp | None = None) -> Path:
    """Two stacked-area panels: CPU and GPU use as % of capacity, by job kind.

    `usage` holds mean core-/GPU-hours per day for bins of `bin_days` days (index
    = bin start); `end` is the window end, where the last (maybe short) bin stops. `shaded`: dicts with start, end (exclusive) and label, drawn as
    grey bands with the label on the top panel.
    """
    fig, axes = _figure(7.5 if bin_days == 1 else 9, 5.2, nrows=2, sharex=True)
    unit = "day" if bin_days == 1 else ("week" if bin_days == 7 else f"{bin_days} days")
    for ax, metric, cap, label in ((axes[0], "core_hours", capacity["cpus"], "CPUs"),
                                   (axes[1], "gpu_hours", capacity["gpus"], "GPUs")):
        wide = usage[metric].T.groupby(lambda k: k if k in KIND_ORDER else "other").sum().T
        wide = wide.reindex(columns=[k for k in KIND_ORDER if k in wide]) / (cap * 24)
        # Plot each bin as a flat step from its start to the next bin's start.
        last = wide.index[-1] + pd.Timedelta(days=bin_days)
        x = wide.index.append(pd.DatetimeIndex([min(last, end) if end is not None else last]))
        values = wide.T.to_numpy()
        ax.stackplot(x, np.column_stack([values, values[:, -1]]), step="post", colors=[KIND_COLOUR[k] for k in wide.columns],
                     labels=[KIND_LABEL[k] for k in wide.columns], linewidth=0.4, edgecolor="white")
        for s in shaded:
            ax.axvspan(pd.Timestamp(s["start"]), pd.Timestamp(s["end"]), color=GRID, alpha=0.9, zorder=0, linewidth=0)
        ax.axhline(1, color=INK_2, linewidth=1, linestyle=(0, (4, 3)))
        ax.annotate("capacity", (x[0], 1), xytext=(4, 2), textcoords="offset points",
                    color=INK_2, fontsize=7, va="bottom", ha="left")
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.set_ylim(0, max(1.05, wide.sum(axis=1).max() * 1.05))
        ax.set_ylabel(f"{label} in use (mean per {unit})")
        ax.set_xlim(x[0], x[-1])
    for s in shaded:
        mid = pd.Timestamp(s["start"]) + (pd.Timestamp(s["end"]) - pd.Timestamp(s["start"])) / 2
        axes[0].annotate(s["label"], (mid, 1), xytext=(0, -3), textcoords="offset points", rotation=90,
                         color=INK_2, fontsize=6.5, va="top", ha="center")
    axes[0].set_title(f"Cluster use by job kind, {period}")
    _subtitle(axes[0], f"Share of capacity in use, mean per {unit}; jobs split across days by run time"
                       + ("; whole weeks only (Monday to Sunday)" if bin_days == 7 else "")
                       + ("; grey bands: low-use periods" if shaded else ""))
    if bin_days == 1:
        axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    else:
        axes[1].xaxis.set_major_locator(mdates.MonthLocator())
        axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
    axes[0].legend(loc="upper left", bbox_to_anchor=(1.01, 1), handlelength=1)
    _note(fig, f"Capacity: {capacity['cpus']:,} CPUs (hardware threads), {capacity['gpus']} GPUs, "
               "from sinfo on 2026-12-10.")
    return _save(fig, path)


def share_bars(table: pd.DataFrame, path: Path, period: str, what: str = "OnDemand") -> Path:
    """Horizontal bars: the subset's share of jobs, users, accounts, core-hours, GPU-hours."""
    fig, ax = _figure(6.5, 2.8)
    t = table.iloc[::-1]
    ax.barh(t.index, t["share"], color=SERIES[0], height=0.55)
    for y, (share, sub, tot) in enumerate(zip(t["share"], t["subset"], t["all"])):
        ax.text(share, y, f"  {share:.1%}  ({sub:,.0f} of {tot:,.0f})", va="center", fontsize=8, color=INK)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlim(0, min(1, max(0.05, t["share"].max() * 2.2)))
    ax.grid(axis="y", visible=False)
    ax.set_title(f"{what}'s share of the cluster, {period}")
    _subtitle(ax, "Jobs, users and accounts counted from jobs started in the period")
    return _save(fig, path)


def size_distribution(dist: pd.DataFrame, path: Path, period: str) -> Path:
    """Paired bars: share of jobs and of core-hours by allocated-CPU bin."""
    fig, ax = _figure(7, 3.4)
    x = np.arange(len(dist))
    w = 0.38
    ax.bar(x - w / 2 - 0.01, dist["jobs"], w, color=SERIES[0], label="Jobs")
    ax.bar(x + w / 2 + 0.01, dist["core_hours"], w, color=SERIES[1], label="Core-hours")
    ax.set_xticks(x, dist.index)
    ax.set_xlabel("CPUs allocated per job")
    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper right")
    ax.set_title(f"Job sizes, {period}")
    _subtitle(ax, "Share of jobs started and of core-hours, by CPUs allocated")
    return _save(fig, path)


def queue_waits(waits: pd.DataFrame, path: Path, period: str) -> Path:
    """Dot plot: median and 90th-percentile wait per node type."""
    fig, ax = _figure(6.5, 3.0)
    t = waits.sort_values("p90")
    y = np.arange(len(t))
    ax.hlines(y, t["median"], t["p90"], color=GRID, linewidth=3)
    ax.scatter(t["median"], y, s=36, color=SERIES[0], zorder=3, label="Median", edgecolor="white", linewidth=1)
    ax.scatter(t["p90"], y, s=36, color=SERIES[1], zorder=3, label="90th percentile", edgecolor="white", linewidth=1)
    ax.set_yticks(y, [f"{i}  ({n:,} jobs)" for i, n in zip(t.index, t["jobs"])])
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:g} h"))
    ax.set_xlabel("Hours from eligible to start (log scale; waits under 1 minute shown at 1 minute)")
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right")
    ax.set_title(f"Queue waits by node type, {period}")
    _subtitle(ax, "Jobs that started in the period")
    return _save(fig, path)


def concentration(curves: dict[str, pd.DataFrame], tops: dict[str, float], path: Path, period: str) -> Path:
    """Lorenz-style curves of use across accounts; the legend carries the top-10% figures."""
    fig, ax = _figure(5.2, 4.2)
    for (label, c), colour, top in zip(curves.items(), SERIES, tops.values()):
        ax.plot(c["share_of_accounts"], c["share_of_total"], color=colour,
                label=f"{label}: top 10% of accounts use {top:.0%}")
        ax.scatter([0.1], [np.interp(0.1, c["share_of_accounts"], c["share_of_total"])],
                   s=30, color=colour, zorder=3, edgecolor="white")
    ax.legend(loc="lower right")
    ax.plot([0, 1], [0, 1], color=AXIS, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(0.55, 0.5, "equal use", color=INK_2, fontsize=7, rotation=38)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlabel("Accounts, heaviest first")
    ax.set_ylabel("Cumulative share of use")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.01)
    ax.set_title(f"How concentrated use is across accounts, {period}")
    _subtitle(ax, "Accounts with any use in the period; unlabelled")
    return _save(fig, path)


# --- OnDemand ----------------------------------------------------------------

def app_sessions(apps: pd.DataFrame, path: Path, period: str) -> Path:
    """Horizontal bars of sessions per app, labelled with users and median efficiency."""
    fig, ax = _figure(7, 3.6)
    t = apps.iloc[::-1]
    ax.barh(t.index, t["sessions"], color=SERIES[0], height=0.6)
    for y, r in enumerate(t.itertuples()):
        users = f"{r.users} user" + ("" if r.users == 1 else "s")
        ax.text(r.sessions, y, f"  {r.sessions:,} sessions, {users}", va="center", fontsize=8)
    ax.set_xlim(0, t["sessions"].max() * 1.45)
    ax.xaxis.set_major_formatter(FuncFormatter(_thousands))
    ax.grid(axis="y", visible=False)
    ax.set_title(f"OnDemand sessions by app, {period}")
    _subtitle(ax, "Sessions that started in the period")
    return _save(fig, path)


def efficiency_ecdf(sessions: pd.DataFrame, path: Path, period: str) -> Path:
    """Cumulative distributions of CPU and memory efficiency, log x; medians marked and in the legend."""
    fig, ax = _figure(7, 4)
    series = [("cpu_eff_alloc", "CPU used / allocated", SERIES[0]),
              ("cpu_eff_req", "CPU used / requested", SERIES[1]),
              ("mem_eff_alloc", "Peak memory / allocated", SERIES[2])]
    for col, label, colour in series:
        v = np.sort(sessions[col].dropna().clip(lower=1e-4).to_numpy())
        if len(v) == 0:
            continue
        med = float(np.median(v))
        ax.plot(v, np.arange(1, len(v) + 1) / len(v), color=colour, drawstyle="steps-post",
                label=f"{label} (median {med:.1%})")
        ax.scatter([med], [0.5], s=30, color=colour, zorder=3, edgecolor="white")
    ax.axhline(0.5, color=AXIS, linewidth=0.8)
    ax.legend(loc="upper left")
    ax.set_xscale("log")
    ax.set_xlim(1e-4, 2)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:.2%}".rstrip("0").rstrip(".") if v < 0.01 else f"{v:.0%}"))
    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlabel("Efficiency (log scale; values below 0.01% shown at 0.01%)")
    ax.set_ylabel("Share of sessions at or below")
    ax.set_title(f"How much of what OnDemand sessions hold they use, {period}")
    _subtitle(ax, f"{len(sessions):,} started sessions with usage recorded")
    return _save(fig, path)


BREAKDOWN_COLOURS = {"requested": SERIES[0], "added: memory": SERIES[1],
                     "added: other": SERIES[2], "added: unknown cap": NEUTRAL}
BREAKDOWN_LABELS = {"requested": "CPUs requested", "added: memory": "Added to cover memory request",
                    "added: other": "Added for other reasons (e.g. rounding up to whole cores)", "added: unknown cap": "Added, partition cap not known"}


def cpu_breakdown(table: pd.DataFrame, path: Path, period: str, title: str) -> Path:
    """Stacked horizontal bars of allocated core-hours: requested vs added CPUs."""
    t = table.loc[table.sum(axis=1).sort_values().index]
    t = t.loc[:, t.sum() > 0]
    fig, ax = _figure(7.5, 0.9 + 0.32 * len(t))
    left = np.zeros(len(t))
    for col in t.columns:
        ax.barh(t.index, t[col], left=left, color=BREAKDOWN_COLOURS[col], height=0.6,
                label=BREAKDOWN_LABELS[col], edgecolor="white", linewidth=1)
        left += t[col].to_numpy()
    total = t.sum(axis=1)
    added = 1 - t["requested"] / total
    for y, (tot, a) in enumerate(zip(total, added)):
        ax.text(tot, y, f"  {a:.0%} added", va="center", fontsize=8)
    ax.set_xlim(0, total.max() * 1.18)
    ax.xaxis.set_major_formatter(FuncFormatter(_thousands))
    ax.set_xlabel("Allocated core-hours")
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right", handlelength=1)
    ax.set_title(title)
    _subtitle(ax, f"{period}; SLURM adds CPUs when memory per CPU requested exceeds the partition's MaxMemPerCPU")
    return _save(fig, path)


def time_used(sessions: pd.DataFrame, path: Path, period: str) -> Path:
    """Histogram of elapsed / time limit, stacked by how the session ended."""
    fig, ax = _figure(7, 3.4)
    bins = np.linspace(0, 1, 21)
    groups = [("TIMEOUT", "Hit the time limit", SERIES[1]),
              ("CANCELLED", "Cancelled (usually ended by the user)", SERIES[0]),
              (None, "Other end state, or still running", NEUTRAL)]
    state = sessions["state"]
    known = {g[0] for g in groups if g[0]}
    data = [sessions.loc[state == s, "time_used"] if s else sessions.loc[~state.isin(known), "time_used"]
            for s, _, _ in groups]
    ax.hist([d.clip(upper=1).dropna() for d in data], bins=bins, stacked=True,
            color=[g[2] for g in groups], label=[f"{g[1]} ({len(d):,})" for g, d in zip(groups, data)],
            edgecolor="white", linewidth=1)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlabel("Run time as a share of the time limit")
    ax.set_ylabel("Sessions")
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper left")
    ax.set_title(f"How long OnDemand sessions run against their time limit, {period}")
    _subtitle(ax, "Sessions that started in the period")
    return _save(fig, path)


def gpu_idle(bands: pd.Series, path: Path, period: str) -> Path:
    """Bars: OnDemand GPU-hours by the session's CPU efficiency band."""
    fig, ax = _figure(6, 3)
    share = bands / bands.sum()
    colours = [NEUTRAL if b == "unknown" else SERIES[0] for b in bands.index]
    ax.bar(bands.index.astype(str), bands, color=colours, width=0.6)
    for x, (v, s) in enumerate(zip(bands, share)):
        ax.text(x, v, f"{v:,.0f}\n({s:.0%})", ha="center", va="bottom", fontsize=8)
    ax.set_ylim(0, bands.max() * 1.25)
    ax.yaxis.set_major_formatter(FuncFormatter(_thousands))
    ax.set_xlabel("Session's CPU used / allocated")
    ax.set_ylabel("GPU-hours")
    ax.grid(axis="x", visible=False)
    ax.set_title(f"GPU-hours held by OnDemand sessions, by CPU use, {period}")
    _subtitle(ax, "Low CPU use suggests, but doesn't prove, an idle GPU: GPU use isn't recorded")
    return _save(fig, path)


# --- PPMS --------------------------------------------------------------------

def lab_scatter(labs: pd.DataFrame, path: Path, period: str) -> Path:
    """Per lab: microscope acquisition hours vs HPC core-hours, log-log, unlabelled."""
    fig, ax = _figure(5.6, 4.4)
    both = labs[(labs["acquisition_hours"] > 0) & (labs["core_hours"] > 0)]
    gpu = both["gpu_hours"] > 0
    ax.scatter(both.loc[~gpu, "acquisition_hours"], both.loc[~gpu, "core_hours"], s=40, color=SERIES[0],
               edgecolor="white", linewidth=1, label="Lab used no GPUs")
    ax.scatter(both.loc[gpu, "acquisition_hours"], both.loc[gpu, "core_hours"], s=40, color=SERIES[1],
               edgecolor="white", linewidth=1, label="Lab used GPUs")
    ax.set_xscale("log")
    ax.set_yscale("log")
    log_fmt = FuncFormatter(lambda v, _p: f"{v:,.0f}" if v >= 1 else f"{v:g}")
    ax.xaxis.set_major_formatter(log_fmt)
    ax.yaxis.set_major_formatter(log_fmt)
    ax.set_xlabel("Microscope acquisition hours (log scale)")
    ax.set_ylabel("HPC core-hours (log scale)")
    ax.legend(loc="lower left")
    no_hpc = int(((labs["acquisition_hours"] > 0) & (labs["core_hours"] == 0)).sum())
    ax.set_title(f"Microscope use vs HPC use per lab, {period}")
    _subtitle(ax, f"{len(both)} labs used both; {no_hpc} more used microscopes but not the HPC")
    return _save(fig, path)


HPC_HIDDEN = "HPC use not shown (<5 matched users)"   # same text as analyse.HPC_HIDDEN (tested)
HPC_NODE_ORDER = ["OnDemand CPU", "OnDemand GPU", "CPU batch", "GPU batch", "Other HPC",
                  "No HPC use", "No GPU use", HPC_HIDDEN, "No matched HPC account"]
# Same hue as the job kind in the other figures; GPU variants are a lighter tint.
HPC_NODE_COLOUR = {"OnDemand CPU": KIND_COLOUR["ondemand"], "OnDemand GPU": "#7cc486",
                   "CPU batch": KIND_COLOUR["batch"], "GPU batch": "#7fdcc9",
                   "Other HPC": KIND_COLOUR["other"], "No HPC use": "#d9d9d9",
                   "No GPU use": "#d9d9d9", HPC_HIDDEN: "#ededed",
                   "No matched HPC account": NEUTRAL}


def sankey(flows: pd.DataFrame, path: Path, title: str, subtitle: str, note: str,
           value: str = "hours", unit_label: str = "h") -> Path:
    """Two columns of nodes (microscope type, HPC category) joined by ribbons.

    `flows` has `type`, `category` and a value column (`hours` or `users`). Ribbons take the colour of their
    HPC category. Left nodes are ordered by hours, with "Other" last; a type whose HPC use
    is hidden (fewer than 5 matched users) sends its ribbon to a node that says so.
    """
    fig, ax = _figure(9, 6)
    left_total = flows.groupby("type")[value].sum().sort_values(ascending=False)
    left = [t for t in left_total.index if t != "Other"] + (["Other"] if "Other" in left_total.index else [])
    right_total = flows.groupby("category")[value].sum()
    right = [c for c in HPC_NODE_ORDER if c in right_total.index]
    gap = 0.015 * left_total.sum()

    def stack(names, totals):
        pos, y = {}, 0.0
        for n in names:
            pos[n] = y
            y += totals[n] + gap
        return pos, y - gap

    lpos, lh = stack(left, left_total)
    rpos, rh = stack(right, right_total)
    height = max(lh, rh)
    lcur = {n: y + (height - lh) / 2 for n, y in lpos.items()}
    rcur = {n: y + (height - rh) / 2 for n, y in rpos.items()}
    lstart, rstart = dict(lcur), dict(rcur)

    w = 0.025  # node width, in x units (the plot runs from 0 to 1)
    t = np.linspace(0, 1, 60)
    smooth = 3 * t**2 - 2 * t**3
    x = w + (1 - 2 * w) * t
    for lt in left:
        for cat in right:
            v = flows.loc[(flows["type"] == lt) & (flows["category"] == cat), value].sum()
            if v <= 0:
                continue
            a, b = lcur[lt], rcur[cat]
            ax.fill_between(x, a + (b - a) * smooth, a + v + (b - a) * smooth,
                            color=HPC_NODE_COLOUR[cat], alpha=0.6, linewidth=0)
            lcur[lt] += v
            rcur[cat] += v
    total = left_total.sum()
    for n in left:
        ax.add_patch(plt.Rectangle((0, lstart[n]), w, left_total[n], color=INK_2, linewidth=0))
        ax.text(-0.012, lstart[n] + left_total[n] / 2,
                f"{n}  ·  {left_total[n]:,.0f} {unit_label}  ({left_total[n] / total:.0%})",
                ha="right", va="center", fontsize=7.5)
    for n in right:
        ax.add_patch(plt.Rectangle((1 - w, rstart[n]), w, right_total[n], color=HPC_NODE_COLOUR[n], linewidth=0))
        ax.text(1.012, rstart[n] + right_total[n] / 2, f"{n}  ·  {right_total[n] / total:.0%}",
                ha="left", va="center", fontsize=7.5)
    ax.set_xlim(-0.36, 1.28)
    ax.set_ylim(height, 0)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(title)
    _subtitle(ax, subtitle)
    _note(fig, note)
    return _save(fig, path)


def reach_matrix(reach: pd.DataFrame, path: Path, title: str, subtitle: str, note: str) -> Path:
    """Microscope types (rows) by HPC category (columns): users of the type who used the category.

    A user counts in every category they used, so a row can exceed 100%. Cells
    hidden by the small-number rule (NaN) show a dash. Shading is the share of
    the type's users; the number printed is the count.
    """
    from matplotlib.colors import LinearSegmentedColormap

    cols = [c for c in HPC_NODE_ORDER if c in reach.columns and c not in ("No GPU use", HPC_HIDDEN)]
    n_jobs_cols = len(cols)
    cols += [c for c in ("Windows VM (HPC)", "Analysis workstation") if c in reach.columns]   # from PPMS, after a gap
    reach = reach.sort_values("users", ascending=False)
    reach = pd.concat([reach[reach["type"] != "Other"], reach[reach["type"] == "Other"]])
    share = reach[cols].div(reach["users"], axis=0).to_numpy(dtype=float)
    fig, ax = _figure(9, 0.55 * len(reach) + 2.4)
    cmap = LinearSegmentedColormap.from_list("reach", ["#ffffff", SERIES[0]])
    ax.imshow(np.nan_to_num(share), cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for i, (_, row) in enumerate(reach.iterrows()):
        for k, c in enumerate(cols):
            v = row[c]
            colour = "white" if share[i, k] > 0.6 else INK
            ax.text(k, i, "–" if pd.isna(v) else f"{v:,.0f}\n{v / row['users']:.0%}", ha="center", va="center",
                    fontsize=7.5, color=INK_2 if pd.isna(v) else colour)
    if n_jobs_cols < len(cols):   # SLURM jobs on the left, PPMS analysis systems on the right
        ax.axvline(n_jobs_cols - 0.5, color=INK_2, linewidth=1.2)
    ax.set_xticks(range(len(cols)), [c.replace("No matched HPC", "No matched\nHPC").replace("No HPC use", "No HPC\nuse")
                                     .replace("Windows VM ", "Windows VM\n").replace("Analysis workstation", "Analysis\nworkstation")
                                     .replace("OnDemand ", "OnDemand\n").replace(" batch", "\nbatch").replace("Other HPC", "Other\nHPC")
                                     for c in cols], rotation=0)
    ax.set_yticks(range(len(reach)), [f"{t}  ·  {int(u):,} users" for t, u in zip(reach["type"], reach["users"])])
    ax.xaxis.tick_top()
    ax.tick_params(which="both", length=0)
    ax.set_xticks(np.arange(-0.5, len(cols)), minor=True)
    ax.set_yticks(np.arange(-0.5, len(reach)), minor=True)
    ax.grid(False)
    ax.grid(which="minor", color="white", linewidth=1.5)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(title, pad=44)
    ax.annotate(subtitle, (0, 1), xycoords="axes fraction", xytext=(-200, 26), textcoords="offset points",
                fontsize=8, color=INK_2, va="bottom", ha="left")   # above the column headers
    _note(fig, note)
    return _save(fig, path)


def activity_around_sessions(act: pd.DataFrame, path: Path, period: str) -> Path:
    """Two panels by days from an acquisition session: share with any job, and mean core-hours."""
    fig, axes = _figure(7, 4.6, nrows=2, sharex=True)
    for ax, col, label, fmt in ((axes[0], "any_job", "Users with any HPC job that day", PercentFormatter(1, decimals=0)),
                                (axes[1], "core_hours", "Mean core-hours per user that day", FuncFormatter(_thousands))):
        ax.plot(act["offset_days"], act[col], color=SERIES[0], marker="o", markersize=4)
        ax.axvline(0, color=INK_2, linewidth=1, linestyle=(0, (4, 3)))
        ax.yaxis.set_major_formatter(fmt)
        ax.set_ylabel(label)
        ax.set_ylim(bottom=0)
    axes[0].annotate("session day", (0, 0), xytext=(4, 4), textcoords="offset points",
                     color=INK_2, fontsize=7, va="bottom")
    axes[1].set_xlabel("Days from a microscope acquisition session")
    axes[0].set_title(f"HPC use around microscope sessions, matched users, {period}")
    _subtitle(axes[0], f"Each point averages {act['events'].min():,}–{act['events'].max():,} user-days")
    return _save(fig, path)
