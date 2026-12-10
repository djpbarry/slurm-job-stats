# Plan: SLURM job statistics

Status: agreed design, not yet implemented (2026-12-10). Site facts behind these choices are in `CLAUDE.md` ("SLURM at this site").

> **Update 2026-12-10: focus narrowed to OnDemand jobs.** A whole-cluster dump is too heavy: about 142k jobs a day, and about 3 min of `slurmdbd` time per day queried, even at job level (see `CLAUDE.md`). We now collect only OnDemand jobs, filtered in the query by job name (`sacct --name`). The rest of this plan applies to that subset; the whole-cluster analysis is on hold. **Build the whole pipeline on one month (November 2026) first;** extend to one or two years only if the results look promising. Before going back past December 2026, check with the HPC team for retired OnDemand apps, which `config/ondemand_apps.txt` won't list.

## Decisions

| Topic | Decision |
|---|---|
| Time range | Last 12 months, binned by month |
| Usage data | Collect job steps too (MaxRSS, TotalCPU, TRESUsageInMax), for requested vs used |
| Lab / group | SLURM `Account` (`u_<labhead>`); Unix `Group` is useless here |
| Where Python runs | Locally (Windows, `win-64` pixi env), on dumps copied from the HPC |
| Plots | Static PNG/PDF |
| Anonymity | Plots show only aggregates (job counts, core-hours, "unique users", "unique accounts"), never names or per-user/per-lab labels |

## Stage 1: extraction (`scripts/collect_sacct.sh`, run on the HPC by Dave)

- Arguments: start date, end date, output directory (outside the repo).
- Loops over **weekly** chunks. At a rough guess from job IDs, the cluster runs 0.5–1M jobs a month, and with steps a monthly query would be large and heavy on the database. Each chunk is piped through `gzip`. Chunks that already exist are skipped, so a run can be resumed.
- `sacct -a -P --delimiter='|' -S <start> -E <end>` without `-X`, so the output holds job and step rows.
- Fields: `JobIDRaw, JobID, User, Account, Group, Partition, QOS, JobName, State, ExitCode, Submit, Eligible, Start, End, ElapsedRaw, TimelimitRaw, NNodes, NodeList, ReqCPUS, AllocCPUS, ReqMem, ReqTRES, AllocTRES, CPUTimeRAW, TotalCPU, MaxRSS, TRESUsageInMax, WorkDir, SubmitLine`.
- Writes `metadata.txt` with the command, SLURM version, hostname and run time.
- Read-only: only `sacct` and `sinfo`; no `scontrol update`, `scancel` and so on.

## Stage 2: parse and plot (Python, local)

Raw dumps contain usernames and paths, so they stay outside the repo (paths given on the command line), as do all derived data.

1. **Parse** each chunk on its own, to keep memory low:
   - split the job rows from the step rows
   - reduce the steps to per-job peaks (max RSS, summed TotalCPU)
   - parse the TRES strings into `cpu`, `mem`, `gpu` columns
   - expand the node lists
   - classify each job: OnDemand plus its app (`^sys/dashboard/(sys|dev)/([^/]+)`), array (`_` in `JobID`), interactive (from `SubmitLine`: `srun`/`salloc`) or batch
2. **Pseudonymise:** replace `User` and `Account` with salted hashes. The salt lives in a local file outside the repo. Hashed IDs stay stable across runs, so "unique users" counts and the later PPMS join still work.
3. **Combine** the chunks, deduplicate on `JobIDRaw` (keeping the latest record), and write one Parquet job table.
4. **Node types:** `config/nodes.toml`, built from `sinfo -N` output, maps nodes to types (CPU, high-memory, GPU model).
5. **Plots** (monthly):
   - jobs, core-hours and GPU-hours by partition and by node type
   - unique users and unique accounts
   - OnDemand share of jobs, users and core-hours, by app
   - requested vs used CPU, memory and time, as ratio distributions
   - queue wait times
   - job-size distributions

Proposed layout: `src/slurm_job_stats/` (`parse.py`, `pseudonymise.py`, `plots.py`, `cli.py`), `tests/` with small **synthetic** fixtures (never real data), and pixi tasks `parse`, `plot` and `test`.

Dependencies to add (needs Dave's OK): `python`, `pandas`, `pyarrow`, `matplotlib`, `pytest`, plus `python-hostlist` for node lists (check it's on conda-forge, otherwise take it from PyPI or write a small parser).

## Stage 3: PPMS correlation (later)

- Bookings come from the PPMS API or a CSV export.
- Mapping PPMS users to Unix usernames is personal data and stays outside the repo. The PPMS side is hashed with the same salt.
- Example questions: HPC use around microscope sessions, compute per instrument, lag from acquisition to processing.

## Order of work

1. Bash script. Dave runs it for one week first to check speed and size, then for 12 months.
2. Dave runs `sinfo -N -h -o "%N|%P|%c|%m|%G|%f"` and the OnDemand app count (commands in the chat of 2026-12-10), to fill `config/nodes.toml`.
3. pixi dependencies (needs a "yes"), then the parser and its tests on synthetic data.
4. Plots.
5. PPMS.
