"""Command line:

python -m slurm_job_stats sacct DUMP_DIR -o OUT.parquet
python -m slurm_job_stats ppms PPMS_CSV_OR_DIR... -s DUMP_DIR -o OUT.parquet
python -m slurm_job_stats report --jobs ALL.parquet --ondemand OOD.parquet [--ppms PPMS.parquet] \
    --start 2026-11-01 --end 2026-12-01 [--efficiency-start DATE] -o OUT_DIR
python -m slurm_job_stats user-trends --jobs ALL.parquet --ondemand OOD.parquet --group-of USERNAME [--user USERNAME] \
    --start 2026-03-01 --end 2026-12-01 [--efficiency-start DATE] -o data/OUT_DIR
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from . import ppms, pseudonymise, sacct


def _sacct(args: argparse.Namespace) -> None:
    raw, stats = sacct.read_collection(args.input_dir)
    print(f"Read {stats.files} file(s): {stats.records:,} records "
          f"({stats.multiline_records:,} spanning several lines), "
          f"{stats.recovered_records:,} with the delimiter inside JobName/SubmitLine rebuilt, "
          f"{stats.malformed_records:,} malformed and dropped, "
          f"{stats.duplicate_records:,} repeated across chunks and dropped.")
    if stats.malformed_records:
        print("  Malformed records are expected only in old '|'-separated (.psv.gz) dumps.")
    jobs = sacct.clean(raw)
    del raw
    jobs = pseudonymise.pseudonymise_jobs(jobs, pseudonymise.load_or_create_salt(args.salt))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    jobs.to_parquet(args.output, index=False)

    print(f"Wrote {len(jobs):,} jobs to {args.output}: "
          f"{jobs['user'].nunique():,} users, {jobs['account'].nunique():,} accounts.")
    print("Jobs by kind:", jobs["job_kind"].value_counts().to_dict())
    print("Jobs by node type:", jobs["node_type"].value_counts().to_dict())
    if jobs["ondemand_app"].notna().any():
        print("OnDemand jobs by app:", jobs["ondemand_app"].value_counts().to_dict())
    print(f"Jobs with step usage: {jobs['n_steps'].notna().sum():,}; "
          f"never started: {jobs['start'].isna().sum():,}.")
    if jobs["runaway"].any():
        print(f"Runaway jobs (RUNNING past their time limit; end estimated as start + limit): "
              f"{jobs['runaway'].sum():,}.")


def _ppms(args: argparse.Namespace) -> None:
    paths = []
    for p in args.inputs:
        paths += sorted(p.glob("*.csv")) if p.is_dir() else [p]
    raw, stats = ppms.read_exports(paths)
    print(f"Read {stats.files} PPMS export(s): {stats.rows:,} sessions, "
          f"{stats.non_session_rows:,} non-session rows dropped, "
          f"{stats.duplicate_sessions:,} repeated sessions dropped.")
    if stats.capped_files:
        print(f"  WARNING: {stats.capped_files} file(s) have exactly 15,000 sessions, PPMS's export cap: "
              "they are probably truncated. Export one month at a time.")
    sessions = ppms.clean(raw)
    del raw

    frames = []
    for d in args.sacct:
        dump, _ = sacct.read_collection(d)
        frames.append(dump[["User", "Account"]].drop_duplicates())
    slurm_users = pd.concat(frames).drop_duplicates().rename(columns={"User": "user", "Account": "account"})
    print(f"SLURM users from {len(args.sacct)} dump folder(s): {slurm_users['user'].replace('', pd.NA).nunique():,}.")

    matches = ppms.match_users(sessions, slurm_users, ppms.load_overrides(args.overrides))
    counts = sessions.groupby(["ppms_name", "group"]).size().rename("sessions")
    report = matches.join(counts, on=["ppms_name", "group"]).sort_values(["status", "group", "ppms_name"])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(args.report, index=False)

    out = ppms.pseudonymise_sessions(sessions, matches, pseudonymise.load_or_create_salt(args.salt))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(args.output, index=False)

    print(f"Wrote {len(out):,} sessions to {args.output}: {out['ppms_user'].nunique():,} PPMS users, "
          f"{out['account'].nunique():,} labs, {out['system'].nunique():,} systems.")
    labs = matches.drop_duplicates("group")
    print(f"Labs found in SLURM: {labs['lab_in_slurm'].sum()} of {len(labs)} "
          f"({out['lab_in_slurm'].mean():.1%} of sessions).")
    print("PPMS users by match status:", matches["status"].value_counts().to_dict())
    print(f"Sessions with a matched SLURM user: {out['user'].notna().mean():.1%}.")
    print(f"Private match report (real names, do not commit): {args.report}")


def _report(args: argparse.Namespace) -> None:
    from . import report  # matplotlib is slow to import; only load it here

    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    jobs = pd.read_parquet(args.jobs)
    ood = pd.read_parquet(args.ondemand)
    sessions = pd.read_parquet(args.ppms) if args.ppms else None
    period = args.label or f"{start:%d %b %Y} to {end - pd.Timedelta(days=1):%d %b %Y}"
    eff_start = pd.Timestamp(args.efficiency_start) if args.efficiency_start else None
    summary = report.build(jobs, ood, sessions, start, end, args.output, period, eff_start)
    print(f"Wrote figures, tables and {summary}")


def _user_trends(args: argparse.Namespace) -> None:
    from . import user_trends  # matplotlib is slow to import; only load it here

    if not args.user and not args.group_of:
        raise SystemExit("Give at least one --user or --group-of username.")
    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    jobs = pd.read_parquet(args.jobs, columns=["user", "account", "start", "end", "alloc_cpus", "alloc_gpus",
                                               "cpu_time_alloc_s", "job_kind"])
    key = pseudonymise.load_or_create_salt(args.salt)
    try:
        labels = user_trends.resolve_users(jobs, key, args.user, args.group_of, start, end)
    except ValueError as e:
        raise SystemExit(str(e))
    ood = pd.read_parquet(args.ondemand)
    period = args.label or f"{start:%d %b %Y} to {end - pd.Timedelta(days=1):%d %b %Y}"
    eff_start = pd.Timestamp(args.efficiency_start) if args.efficiency_start else None
    written = user_trends.build(jobs, ood, labels, start, end, args.output, period, eff_start)
    print(f"{len(labels)} users: {', '.join(labels.values())}")
    print(f"Wrote {len(written)} files to {args.output} (private: names individual users, do not commit or share widely)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m slurm_job_stats")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("sacct", help="Parse a collect_sacct.sh dump folder into a pseudonymised Parquet job table.")
    p.add_argument("input_dir", type=Path, help="folder of sacct_*.usv.gz chunks")
    p.add_argument("-o", "--output", type=Path, required=True,
                   help="Parquet file to write; keep it in data/ (gitignored) or outside the repo")
    p.add_argument("--salt", type=Path, default=Path("data/salt.key"),
                   help="secret salt for pseudonyms, created if missing (default: data/salt.key)")
    p.set_defaults(func=_sacct)

    p = sub.add_parser("ppms", help="Parse PPMS session exports, match users to SLURM, write pseudonymised Parquet.")
    p.add_argument("inputs", type=Path, nargs="+", help="PPMS CSV exports, or folders of them")
    p.add_argument("-s", "--sacct", type=Path, action="append", required=True,
                   help="sacct dump folder to take usernames and accounts from (repeatable)")
    p.add_argument("-o", "--output", type=Path, required=True, help="Parquet file to write (keep it in data/)")
    p.add_argument("--report", type=Path, default=Path("data/ppms_user_matches.csv"),
                   help="private CSV of PPMS names and their matches (default: data/ppms_user_matches.csv)")
    p.add_argument("--overrides", type=Path, default=Path("data/ppms_overrides.toml"),
                   help="private TOML with [groups] and [users] fixes, used if it exists")
    p.add_argument("--salt", type=Path, default=Path("data/salt.key"),
                   help="secret salt for pseudonyms; must be the one used for sacct (default: data/salt.key)")
    p.set_defaults(func=_ppms)

    p = sub.add_parser("report", help="Figures, tables and a summary for one period, from the Parquet tables.")
    p.add_argument("--jobs", type=Path, required=True, help="all-jobs Parquet from `sacct`")
    p.add_argument("--ondemand", type=Path, required=True, help="OnDemand-with-steps Parquet from `sacct`")
    p.add_argument("--ppms", type=Path, help="PPMS sessions Parquet from `ppms` (optional)")
    p.add_argument("--start", required=True, help="period start, e.g. 2026-11-01")
    p.add_argument("--end", required=True, help="period end (exclusive), e.g. 2026-12-01")
    p.add_argument("--label", help="period name for titles, e.g. 'November 2026'")
    p.add_argument("--efficiency-start",
                   help="first day for CPU/memory efficiency figures, when step usage starts later than "
                        "--start (e.g. 2026-04-01)")
    p.add_argument("-o", "--output", type=Path, required=True, help="folder for figures and tables (keep it in data/)")
    p.set_defaults(func=_report)

    p = sub.add_parser("user-trends", help="Weekly trends for chosen users against the cluster median (private output).")
    p.add_argument("--jobs", type=Path, required=True, help="all-jobs Parquet from the sacct command")
    p.add_argument("--ondemand", type=Path, required=True, help="OnDemand Parquet (with step usage)")
    p.add_argument("--user", action="append", default=[], help="username to include, labelled by name (repeatable)")
    p.add_argument("--group-of", action="append", default=[],
                   help="username whose account(s) to include: every user with jobs there (repeatable); "
                        "users not named are labelled 'Colleague 1', 'Colleague 2', ...")
    p.add_argument("--start", required=True, help="period start, e.g. 2026-03-01")
    p.add_argument("--end", required=True, help="period end (exclusive), e.g. 2026-12-01")
    p.add_argument("--label", help="period name for titles, e.g. 'March to November 2026'")
    p.add_argument("--efficiency-start", help="first day for the OnDemand efficiency figures (e.g. 2026-04-01)")
    p.add_argument("--salt", type=Path, default=Path("data/salt.key"),
                   help="the salt the Parquet files were made with (default: data/salt.key)")
    p.add_argument("-o", "--output", type=Path, required=True, help="folder for figures and tables (keep it in data/)")
    p.set_defaults(func=_user_trends)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
