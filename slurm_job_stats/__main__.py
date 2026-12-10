"""Command line: python -m slurm_job_stats sacct DUMP_DIR -o OUT.parquet"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import pseudonymise, sacct


def _sacct(args: argparse.Namespace) -> None:
    raw, stats = sacct.read_collection(args.input_dir)
    print(f"Read {stats.files} file(s): {stats.records:,} records "
          f"({stats.multiline_records:,} spanning several lines), "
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

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
