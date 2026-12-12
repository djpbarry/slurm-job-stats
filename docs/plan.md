# Plan: SLURM job statistics

Status (2026-12-12): the November pilot ran end to end, and the period has been extended to **March–November 2026**. Twelve months aren't available: the accounting database only holds job records from late February 2026, and step usage from about 18 March. Next comes review with Dave. Site facts behind these choices (query costs, formats, volumes) are in `CLAUDE.md`, under "SLURM at this site".

## Scope

- **Pilot: November 2026**, then extended to **March–November 2026** (all the job records there are). Allocation figures cover March–November; CPU/memory efficiency figures cover April–November.
- **Two collections per period:**
  - all jobs at job level (`-n all -X -d 7`), for the whole-cluster picture
  - OnDemand jobs with steps, fetched by job ID: `ondemand_ids.sh` lists every OnDemand job in the all-jobs collection (including apps since removed), and `collect_sacct.sh -j` fetches them in batches of 50. Much cheaper on `slurmdbd` than a second time-window scan.
- **PPMS:** January–November 2026, one export per month; only sessions with recorded use count.
- **PPMS is included from the pilot onwards** (see "Stage 3: PPMS" below).

## Decisions

| Topic | Decision |
|---|---|
| Lab / group | SLURM `Account` (`u_<labhead>`); the Unix `Group` field is useless here |
| Where Python runs | Locally (Windows, 128 GB RAM, `win-64` pixi env), on dumps copied from the HPC |
| Plots | Static PNG/PDF |
| Anonymity | No names in any output. Show counts of unique users and accounts, plus unlabelled per-account distributions (see below) |
| Assigning jobs to periods | Job counts by start date. Core-hours and GPU-hours split in proportion to the time inside each period. Never-started jobs counted separately |
| CPU efficiency | `TotalCPU / (elapsed × CPUs)`, reported against both allocated CPUs (main figure) and requested CPUs. Allocated is often 2× requested because of hyperthreads |
| Requested vs allocated | Requests from `ReqTRES`, allocations from `AllocTRES`. `ReqCPUS` (kept as `reqcpus_field`) differs from `ReqTRES` in about half of OnDemand jobs and looks like the post-adjustment count, so it isn't used as the request |

### Per-account detail (decision 3, agreed 2026-12-10)

- Unlabelled distributions and concentration figures are allowed, e.g. "the top 10% of accounts use X% of GPU-hours", or a histogram of GPU-hours per account. No names, no labelled ranks.
- Small-number suppression applies only to plots shared beyond the HPC/core team. In those, any breakdown with fewer than 5 distinct users is shown as "<5", because a single heavy user in a small group could be identified.

## Stage 1: collection (`scripts/collect_sacct.sh`), done

On the HPC, run by Dave:

```bash
bash scripts/collect_sacct.sh -s 2026-11-01 -e 2026-12-01 -n all -X -d 7 -o ../all_2026-11
bash scripts/collect_sacct.sh -s 2026-11-01 -e 2026-12-01 -o ../ood_2026-11
```

## Stage 2: Python (local)

1. **Parse** each chunk:
   - Split job rows from step rows (`JobIDRaw` containing `.`). Each step row's parent job is the part of `JobIDRaw` before the `.`, so steps can be grouped under their job.
   - Per job, from the steps: peak `MaxRSS` (bytes) and `TotalCPU`.
   - Split `ReqTRES` and `AllocTRES` into cpu, mem, gres/gpu and billing columns.
   - Convert times to seconds. `TotalCPU` is `[D-]HH:MM:SS`, or `MM:SS.mmm` for small values. `ElapsedRaw` and `CPUTimeRAW` are already seconds, `TimelimitRaw` is minutes.
   - Normalise `State` to its first word (e.g. `CANCELLED by 123` becomes `CANCELLED`).
   - Map nodes to node types (below).
   - Classify each job:
     - OnDemand, with the app from `JobName`
     - Nextflow (`nf-` names, `sbatch .command.run`)
     - array (`JobID` has the form `123_45`)
     - interactive (`srun`/`salloc` in `SubmitLine`)
     - `--wrap`
     - other `sbatch`
   - Pull the requested time and GPU type out of `SubmitLine` where useful, then drop `SubmitLine` and `WorkDir`: they contain usernames and email addresses.
2. **Deduplicate** on `JobIDRaw`, since jobs repeat across chunks.
3. **Pseudonymise** `User` and `Account` with a salted hash. The salt lives in a local file outside the repo.
4. **Save** one Parquet job table per collection, outside the repo. pandas is enough at about 3M rows a month; for a year (about 40M rows), consider DuckDB or polars.
5. **Analyse and plot** (November in daily and weekly bins; monthly once there are more months):
   - **OnDemand's share of the cluster:** jobs, unique users and accounts, core-hours and GPU-hours, by app and node type.
   - **OnDemand sessions:**
     - requested vs used CPU and memory
     - actual duration vs time limit (including raised limits)
     - sessions that never started
     - GPUs held by sessions with low CPU and memory use
   - **Whole cluster:**
     - job types
     - partitions and node types
     - use as a share of capacity
     - queue waits
     - job-size distributions

**Layout (as built):** top-level package `slurm_job_stats/` with no `pyproject.toml` (`sacct.py`, `ppms.py`, `pseudonymise.py`, `nodes.py`, `analyse.py`, `plots.py`, `report.py`, `__main__.py`); `tests/` with synthetic rows modelled on the real formats (never real data); `config/`; pixi tasks. See "Code layout" in `CLAUDE.md`.

**Dependencies** (added by Dave): `python`, `pandas`, `pyarrow`, `matplotlib`, `pytest`. Nearly all `NodeList` values are single nodes, so a small node-list parser of our own will do, without `python-hostlist`.

## Stage 3: PPMS

Format details are in `CLAUDE.md`, under "PPMS data".

1. **Exports:** one month at a time, because PPMS caps exports at 15,000 rows. October and November 2026 are now in `ppms/` (gitignored): about 3,650 and 3,880 sessions, with no truncation. October is there to show the lag from acquisition to compute.
2. **Parse:**
   - skip the title and footer
   - session start = `Date` + `Hour`
   - use `Length used`, falling back to `Length booked`
   - classify each system as an acquisition instrument or an analysis workstation, using a small config file in `config/`
   - drop `Amount*`, `Account number`, `Notes`, `SE` and `Project`
3. **Joins:**
   - **Lab level:** PPMS `Group` to SLURM `Account` (`TurnerJ` becomes `u_turnerj`). Measure the match rate and fix the exceptions in a mapping file.
   - **User level:** PPMS has no login IDs. Crick usernames are built from the surname plus first initial: the sacct samples suggest the first 6 letters of the surname, spaces and hyphens removed, plus the first initial, with a digit or extra letter added when that's taken (e.g. `zhangw1`).
     - **Matching:** normalise each PPMS "Surname Firstname" (strip accents, spaces, hyphens and apostrophes), generate candidate usernames, and accept a match only when exactly one SLURM username fits *and* it belongs to the matching lab (PPMS `Group` = SLURM `Account`).
     - **Unmatched or ambiguous users** stay lab-level only. A "name-only" match (exactly one candidate username, but it didn't run jobs under the PPMS lab's account) is not accepted automatically; it is listed in the report for Dave to confirm in the overrides file.
     - **Report** the match rate, plus a list of unmatched names for Dave to check, kept outside the repo.
     - **Storage:** the mapping is personal data and stays outside the repo.
   - Both sides are pseudonymised with the same salt after normalising, so the joins still work on hashed IDs.
4. **Questions:**
   - Per lab (unlabelled): microscope hours vs HPC core-hours and GPU-hours.
   - Lag: HPC and OnDemand activity in the days after acquisition sessions.
   - Which instruments lead to the most compute (needs the user-level join).
   - Analysis workstations (CALM Stations, VMs) vs OnDemand desktops: are users moving from one to the other?

## Node types (`sinfo`, 2026-12-10)

Each node is in exactly one partition. "CPUs" are hardware threads, as `sinfo` counts them; memory is in MB.

| Partition | Nodes | CPUs/node | Mem/node | GPUs/node | Node type |
|---|---|---|---|---|---|
| `ncpu` (default) | 91: cn002–cn095, minus cn004, cn092, cn093 | 256 | 2,048,000 | none | CPU |
| `nint` | 2: cn092, cn093 | 256 | 2,048,000 | none | CPU (interactive) |
| `nhmem` | 2: hn000–hn001 | 256 | 4,126,426 | none | high-memory |
| `ga100` | 38: ga100–ga137 | 256 | 2,048,000 | 4× A100 80GB | A100 |
| `gh100` | 16: gh100–gh115 | 144 | 2,048,000 | 4× H100 80GB | H100 |
| `gl40` | 17: gl400–gl418, minus gl410, gl411 | 64 | 1,024,000 | 4× L40 | L40 |
| `vis` | 2: gl410, gl411 | 64 | 1,024,000 | 4× L40 | L40 (visualisation) |

Capacity: 37,568 CPUs and 292 GPUs (152 A100, 64 H100, 76 L40). This is a snapshot from 2026-12-10; nodes that were down when `sinfo` ran (e.g. cn001, cn004) aren't listed. The parser maps node names to types by prefix (`cn`, `hn`, `ga`, `gh`, `gl`), with partition as a fallback.

## Order of work

1. ~~Collection script~~, done and run for November.
2. ~~pixi dependencies~~, added by Dave.
3. ~~SLURM parser, pseudonymisation and tests~~, done.
4. ~~PPMS parser, the Group-to-Account join and its match rate~~, done: 67 of 102 labs and 85 users matched (see `CLAUDE.md`).
5. ~~Analysis and plots for November, SLURM and PPMS~~, done: `python -m slurm_job_stats report` writes 13 figures, CSV tables and `summary.md` to `data/report_2026-11/`.
6. ~~Extend the period~~, done for March–November 2026 (2026-12-12): collected by week and by OnDemand job ID, parsed, and reported in `data/report_2026-03_11/` with weekly time series, a monthly table and shaded low-use periods.
7. Review the March–November report with Dave. Open: whether "% of capacity" should separate the standing reservations (all H100/L40 GPUs since late March, 24 CPU nodes since June) from general-access capacity; small-number suppression for sharing beyond the team.
