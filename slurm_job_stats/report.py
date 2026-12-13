"""Build the figures, CSV tables and a Markdown summary for one period.

Everything written is aggregated: no user or account IDs, labelled or hashed.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import analyse as an
from . import plots


def _md_table(df: pd.DataFrame) -> str:
    """Markdown table: whole-number columns as integers, `*eff*` columns as percentages."""
    def column(name: str, values: pd.Series) -> list[str]:
        v = pd.to_numeric(values, errors="coerce")
        if v.isna().all():
            return values.astype(str).tolist()
        if "eff" in name:
            return ["" if pd.isna(x) else f"{x:.1%}" for x in v]
        if (v.dropna() % 1 == 0).all():
            return ["" if pd.isna(x) else f"{x:,.0f}" for x in v]
        return ["" if pd.isna(x) else f"{x:,.2f}" for x in v]
    cells = [df.index.astype(str).tolist()] + [column(str(c), df[c]) for c in df.columns]
    cols = [df.index.name or ""] + [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(row) + " |" for row in zip(*cells)]
    return "\n".join(lines)


def _pct(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Copy with `columns` formatted as whole percentages (as text, for _md_table)."""
    out = df.copy()
    for c in columns:
        if c in out:
            out[c] = out[c].map(lambda x: f"{x:.0%}" if c != "OnDemand share of core-hours" else f"{x:.1%}")
    return out


def build(jobs: pd.DataFrame, ood: pd.DataFrame, sessions: pd.DataFrame | None,
          start: pd.Timestamp, end: pd.Timestamp, outdir: Path, period: str,
          efficiency_start: pd.Timestamp | None = None) -> Path:
    """Write the report for [start, end).

    Figures that need step usage (CPU and memory efficiency) use only sessions
    started from `efficiency_start`, if later than `start`.
    """
    outdir.mkdir(parents=True, exist_ok=True)
    cluster = an.load_cluster()
    jobs = jobs.assign(kind=plots.fold_kinds(jobs["job_kind"]))
    eff_start = max(start, efficiency_start) if efficiency_start is not None else start
    eff_period = period if eff_start == start else f"{eff_start:%d %b} to {end - an.DAY:%d %b %Y}"
    md = [f"# SLURM job statistics: {period}", "",
          "Aggregates only. Figures and tables are in this folder.", ""]
    if eff_start > start:
        md += [f"CPU and memory efficiency figures cover sessions started from {eff_start:%d %B %Y} "
               "only: SLURM recorded no step usage before about 18 March 2026.", ""]

    # Whole cluster
    usage = an.daily_usage(jobs, start, end, "kind")
    bin_days = 7 if (end - start) > pd.Timedelta(days=62) else 1
    shaded = [p for p in cluster.get("low_use", [])
              if pd.Timestamp(p["start"]) < end and pd.Timestamp(p["end"]) > start]
    plots.daily_usage(an.binned_usage(usage, start, bin_days), cluster["capacity"],
                      outdir / "01_cluster_use_by_kind.png", period, bin_days=bin_days, shaded=shaded, end=end)
    days_total = (end - start) / an.DAY
    util = pd.Series({"CPU": usage["core_hours"].to_numpy().sum() / (cluster["capacity"]["cpus"] * 24 * days_total),
                      "GPU": usage["gpu_hours"].to_numpy().sum() / (cluster["capacity"]["gpus"] * 24 * days_total)})
    started = an.in_window(jobs, start, end)
    kinds = pd.DataFrame({"jobs started": started["kind"].value_counts(),
                          "users": started.groupby("kind")["user"].nunique(),
                          "core-hours": usage["core_hours"].sum(), "GPU-hours": usage["gpu_hours"].sum()})
    kinds = kinds.reindex([k for k in plots.KIND_ORDER if k in kinds.index]).fillna(0)
    kinds.to_csv(outdir / "cluster_by_kind.csv")
    md += ["## Whole cluster", "",
           f"- Jobs started: {len(started):,}, by {started['user'].nunique():,} users in "
           f"{started['account'].nunique():,} accounts. Never started (submitted in period): "
           f"{len(an.never_started(jobs, start, end)):,}.",
           f"- Mean use of capacity: CPUs {util['CPU']:.0%}, GPUs {util['GPU']:.0%}.",
           f"- Runaway jobs (still RUNNING in slurmdbd past their time limit; counted as running to the limit): "
           f"{int(started.get('runaway', pd.Series(dtype=bool)).sum()):,}.",
           "- Use of capacity counts what jobs were allocated. `sreport cluster utilization` reads higher "
           "for CPUs and lower for GPUs; its per-user totals match ours, and the CPU difference fits idle "
           "time in standing reservations being counted as allocated (not yet confirmed).", ""]
    if shaded:
        md += ["- Low-use periods (grey on the time series): "
               + "; ".join(f"{pd.Timestamp(p['start']):%d %b} to "
                           f"{pd.Timestamp(p['end']) - an.DAY:%d %b %Y} ({p['label']})" for p in shaded) + ".", ""]
    md += [_md_table(kinds.round()), ""]

    if end - start > pd.Timedelta(days=45):
        monthly = an.monthly_summary(jobs, usage, start, end, cluster["capacity"])
        monthly.to_csv(outdir / "monthly.csv")
        md += ["### By month", "",
               _md_table(_pct(monthly.round({"core-hours": 0, "GPU-hours": 0}),
                              ["CPU use", "GPU use", "OnDemand share of core-hours"])), ""]

    share = an.share_table(jobs, start, end, jobs["job_kind"] == "ondemand")
    share.to_csv(outdir / "ondemand_share.csv")
    plots.share_bars(share, outdir / "02_ondemand_share.png", period)

    sizes = an.size_distribution(jobs, start, end)
    plots.size_distribution(sizes, outdir / "03_job_sizes.png", period)

    s = started.assign(wait_h=an.queue_wait_hours(started))
    waits = s.groupby("node_type")["wait_h"].agg(jobs="size", median="median", p90=lambda w: w.quantile(0.9))
    od = s[s["job_kind"] == "ondemand"]["wait_h"]
    waits.loc["OnDemand sessions"] = [len(od), od.median(), od.quantile(0.9)]
    waits["jobs"] = waits["jobs"].astype(int)
    waits.to_csv(outdir / "queue_waits.csv")
    plots.queue_waits(waits.assign(median=waits["median"].clip(lower=1 / 60), p90=waits["p90"].clip(lower=1 / 60)),
                      outdir / "04_queue_waits.png", period)
    md += ["### Queue waits (hours)", "", _md_table(waits), ""]

    per_account = an.split_by_day(jobs, start, end, ["account"]).groupby("account")[["core_hours", "gpu_hours"]].sum()
    curves = {"Core-hours": an.concentration(per_account["core_hours"]),
              "GPU-hours": an.concentration(per_account["gpu_hours"])}
    tops = {k: an.top_share(per_account[c]) for k, c in (("Core-hours", "core_hours"), ("GPU-hours", "gpu_hours"))}
    plots.concentration(curves, tops, outdir / "05_account_concentration.png", period)
    md += [f"- Top 10% of accounts: {tops['Core-hours']:.0%} of core-hours, {tops['GPU-hours']:.0%} of GPU-hours.", ""]

    breakdown_nodes = an.cpu_hours_breakdown(jobs, start, end, "node_type")
    breakdown_nodes.to_csv(outdir / "cpu_breakdown_by_node_type.csv")
    plots.cpu_breakdown(breakdown_nodes, outdir / "06_cpu_breakdown_by_node_type.png", period,
                        "Allocated core-hours: requested vs added, all jobs")

    # OnDemand
    apps = an.app_summary(ood, start, end, eff_start)
    apps.to_csv(outdir / "ondemand_apps.csv")
    plots.app_sessions(apps, outdir / "07_ondemand_apps.png", period)
    sess = an.add_efficiency(an.in_window(ood, start, end))
    sess_eff = sess[sess["start"] >= eff_start]
    plots.efficiency_ecdf(sess_eff[sess_eff["used_cpu_s"].notna()], outdir / "08_ondemand_efficiency.png", eff_period)
    breakdown_apps = an.cpu_hours_breakdown(ood, start, end, "ondemand_app")
    breakdown_apps.to_csv(outdir / "cpu_breakdown_by_app.csv")
    plots.cpu_breakdown(breakdown_apps, outdir / "09_ondemand_cpu_breakdown.png", period,
                        "OnDemand allocated core-hours: requested vs added")
    plots.time_used(sess, outdir / "10_ondemand_time_used.png", period)
    bands = an.gpu_hours_by_cpu_eff(ood, eff_start, end)
    bands.to_csv(outdir / "ondemand_gpu_hours_by_cpu_eff.csv")
    plots.gpu_idle(bands, outdir / "11_ondemand_gpu_idle.png", eff_period)
    sess_core_h = an.split_by_day(ood, start, end, ["job_id"]).groupby("job_id")["core_hours"].sum()
    top5 = an.top_share(sess_core_h, 0.05)
    long_share = (sess["elapsed_s"] > 7 * 86400).mean()
    added = breakdown_apps.drop(columns="requested").to_numpy().sum() / breakdown_apps.to_numpy().sum()
    added_mem = breakdown_apps["added: memory"].sum() / breakdown_apps.to_numpy().sum()
    md += ["## OnDemand", "",
           f"- Share of the cluster: {share.loc['jobs started', 'share']:.1%} of jobs, "
           f"{share.loc['users', 'share']:.0%} of users, {share.loc['core-hours', 'share']:.1%} of core-hours, "
           f"{share.loc['GPU-hours', 'share']:.1%} of GPU-hours.",
           f"- Median session{'' if eff_start == start else f' ({eff_period})'}: CPU used / allocated "
           f"{sess_eff['cpu_eff_alloc'].median():.1%}, peak memory / allocated {sess_eff['mem_eff_alloc'].median():.1%}.",
           f"- The top 5% of sessions by core-hours hold {top5:.0%} of OnDemand core-hours; "
           f"{long_share:.1%} of sessions ran longer than 7 days.",
           f"- {added:.0%} of OnDemand allocated core-hours are CPUs beyond those requested; "
           f"{added_mem:.0%} were added to cover memory requests.",
           f"- GPU-hours held by sessions using under 1% of their CPUs{'' if eff_start == start else f' ({eff_period})'}: "
           f"{bands.get('<1%', 0):,.0f} of {bands.sum():,.0f} ({bands.get('<1%', 0) / bands.sum():.0%}).",
           "", _md_table(apps.round({"median_hours": 1, "core_hours": 0, "gpu_hours": 0})), ""]

    # PPMS
    if sessions is not None:
        # Actual use only: sessions with no recorded use (including every session on
        # systems that never record use) are left out.
        in_period = (sessions["start"] >= start) & (sessions["start"] < end)
        no_use = in_period & ~(sessions["minutes"] > 0)
        no_use_systems = (sessions.groupby("system")["minutes"].sum().le(0).sum()
                          if "system" in sessions else 0)
        sessions = sessions[sessions["minutes"] > 0]
        labs = an.lab_comparison(sessions, jobs, start, end)
        plots.lab_scatter(labs, outdir / "12_ppms_labs.png", period)
        act = an.activity_around_sessions(sessions, jobs, start, end)
        act.to_csv(outdir / "ppms_activity_around_sessions.csv", index=False)
        if not act.empty:
            plots.activity_around_sessions(act, outdir / "13_ppms_activity_around_sessions.png", period)
        flow_notes = []
        if "system" in sessions:
            n_matched = sessions[in_period.loc[sessions.index] & sessions["user"].notna()
                                 & (sessions["system_kind"] == "acquisition")]["user"].nunique()
            core_flows = None
            use = an.user_category_use(sessions, jobs, start, end)
            for metric, number, label in (("core_hours", "14", "core-hours"), ("gpu_hours", "15", "GPU-hours")):
                flows = an.microscope_to_hpc(sessions, jobs, start, end, metric, use=use)
                core_flows = flows if core_flows is None else core_flows
                flows.to_csv(outdir / f"ppms_to_hpc_{metric}.csv", index=False)
                plots.sankey(
                    flows, outdir / f"{number}_ppms_to_hpc_{label.replace('-', '_')}.png",
                    f"Microscope use and HPC use, by {label}, {period}",
                    "Each user's microscope hours, split by how that user's HPC use divides across job types",
                    f"{n_matched} matched users. Shows who uses what, not that one led to the other. "
                    "Where a microscope type has fewer than 5 matched users, its HPC use is not shown. "
                    "Sessions with no recorded use are left out.")
            for metric, number, label in (("core_hours", "16", "core-hours"), ("gpu_hours", "17", "GPU-hours")):
                uflows = an.microscope_to_hpc(sessions, jobs, start, end, metric, unit="users", use=use)
                uflows.to_csv(outdir / f"ppms_to_hpc_users_{metric}.csv", index=False)
                plots.sankey(
                    uflows, outdir / f"{number}_ppms_to_hpc_users_{label.replace('-', '_')}.png",
                    f"Microscope users and HPC use, by {label}, {period}",
                    f"Each user counts once per microscope type, split by how that user's {label} divide across job types",
                    "Counts people, not hours, to compare with figures 14 and 15. A user of two microscope types counts in both.\n"
                    "People with no matched HPC account are distinct PPMS users. "
                    "Where a microscope type has fewer than 5 matched users, its HPC use is not shown.",
                    value="users", unit_label="users")
            reach = an.microscope_hpc_reach(sessions, jobs, start, end, use=use)
            reach.to_csv(outdir / "ppms_hpc_reach.csv", index=False)
            plots.reach_matrix(
                reach, outdir / "18_ppms_hpc_reach.png", f"Microscope users who used each kind of HPC job, {period}",
                "Whole users: a person counts in every category they used, so rows can add up to more than 100%",
                "Percentages are of all users of that microscope type, including people with no matched HPC account.\n"
                "A dash means fewer than 5 matched users of that type, so their HPC use is not shown.\n"
                "Right of the line, from PPMS (all users, matched or not): Windows VMs on the HPC (VM_*) and other analysis "
                "workstations, with recorded use. VM_IM_2 records no use, so it is left out.")
            by_cat = core_flows.groupby("category")["hours"].sum()
            flow_notes = [f"- Microscope-to-HPC figures (14, 15): {n_matched} matched microscope users. "
                          f"{by_cat.get('No matched HPC account', 0) / by_cat.sum():.0%} of acquisition hours belong to "
                          "sessions with no matched HPC account, so the right-hand side describes only the matched users."]
        ws = an.workstation_vs_desktop(sessions, ood, start, end)
        ps = sessions[(sessions["start"] >= start) & (sessions["start"] < end)]
        corr = labs[(labs["acquisition_hours"] > 0) & (labs["core_hours"] > 0)][["acquisition_hours", "core_hours"]]
        rho = corr.rank().corr().iloc[0, 1] if len(corr) > 2 else float("nan")
        md += ["## PPMS", "",
               f"- Only sessions with recorded use count: {int(no_use.sum()):,} sessions with none were left out, "
               f"including all sessions on {int(no_use_systems)} systems that never record use.",
               f"- Sessions in period: {len(ps):,} by {ps['ppms_user'].nunique():,} PPMS users in "
               f"{ps['account'].nunique():,} labs; {ps['user'].notna().mean():.0%} of sessions have a matched HPC user.",
               f"- Labs with microscope sessions: {(labs['acquisition_hours'] + labs['analysis_hours'] > 0).sum()}, "
               f"of which {((labs['acquisition_hours'] + labs['analysis_hours'] > 0) & (labs['core_hours'] > 0)).sum()} "
               f"also used the HPC. Rank correlation of acquisition hours with core-hours across labs using both: {rho:.2f}.",
               "- Matched microscope users, analysis workstations vs OnDemand desktops: "
               + ", ".join(f"{k} {v}" for k, v in ws.items()) + ".",
               *flow_notes,
               "- Only users who ran SLURM jobs in this period can be matched, so user-level results describe HPC users.", ""]

    summary = outdir / "summary.md"
    summary.write_text("\n".join(md), encoding="utf-8")
    return summary
