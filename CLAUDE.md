# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Working agreement

Read `WORKING_AGREEMENT.md` before acting. It is the authority on what Claude may do without asking, what needs a "yes" first, and what is never allowed. `.claude/settings.json` enforces the hard limits. Key points:

- Planning is not permission: wait for an explicit "go ahead" before implementing.
- Claude edits and checks; Dave commits and pushes. Any state-changing git command needs a "yes" first.
- Installing or changing environments (`pixi install/add/lock/...`, editing `pixi.toml`) needs a "yes" first. Never hand-edit `pixi.lock`.
- Scratch scripts and outputs go in the session scratchpad, never in the repo.
- Keep this file in step when behaviour, flags or plans change.
- SLURM access is read-only: never write code that cancels or modifies jobs.
- Never commit real SLURM or PPMS data: it identifies people. `.gitignore` covers the dump folders, `*.psv*` and `ppms/`. Tests use synthetic data only.

## Commands

```bash
pixi run test                                   # all tests (pytest, synthetic data only)
pixi run test -k nodelist                       # tests matching a name
pixi run parse-sacct all_2026-11_v2 -o data/all_2026-11.parquet   # dump folder -> pseudonymised Parquet
pixi run parse-ppms ppms -s all_2026-11_v2 -o data/ppms_2026-10_11.parquet
                                                # PPMS exports -> pseudonymised sessions + private match report
pixi run python -m slurm_job_stats report --jobs data/all_2026-11.parquet --ondemand data/ood_2026-11.parquet \
    --ppms data/ppms_2026-10_11.parquet --start 2026-11-01 --end 2026-12-01 --label "November 2026" -o data/report_2026-11
                                                # figures (PNG), CSV tables and summary.md; about 30 s
```

Run Python as `pixi run python -m …` from the repo root: the package is a plain top-level folder with no `pyproject.toml`, and `python -m` puts the repo root on the import path. For scratch scripts: `pixi run --no-install python -I <scratchpad script>`.

## Code layout

- `scripts/collect_sacct.sh`: run on the HPC; writes `sacct_<start>_<end>.usv.gz` chunks, separated by 0x1F because `|` occurs in job names. Records can span lines (newlines in `JobName`/`SubmitLine`).
- `scripts/ondemand_ids.sh DUMP_DIR > ids.txt`: lists the `JobIDRaw` of every OnDemand job (`JobName` `sys/dashboard/(sys|dev)/<app>`, the same rule as `sacct.py`) in an all-jobs collection, with a per-app count on stderr. It finds the columns from each file's header and skips continuation and step lines. Meant to feed a by-ID collection of OnDemand steps, which avoids a second time-window scan and includes apps that have since been removed.
- `slurm_job_stats/sacct.py`: `read_dump`/`read_collection` rebuild records split across lines (a record ends when the next line starts with `<JobIDRaw><delim>`) and drop jobs repeated across chunks. `clean` folds step rows into per-job usage (`used_cpu_s`, `max_rss_gib`; NaN without steps), parses TRES into numeric columns, classifies `job_kind`, then drops `JobName`/`WorkDir`/`SubmitLine` because they identify people.
- `slurm_job_stats/pseudonymise.py`: HMAC-SHA256 pseudonyms keyed by `data/salt.key` (gitignored, created on first run). The same salt must be used for PPMS so joins work.
- `slurm_job_stats/nodes.py` + `config/node_types.toml`: host-list expansion and node type by name prefix, falling back to the partition.
- `slurm_job_stats/ppms.py` + `config/ppms_systems.toml`: reads PPMS exports (session rows only, de-duplicated on session ID), labels each system as analysis or acquisition, maps `Group` to a SLURM account (drops a bracketed institution suffix such as `(UCL)` and hyphens, then adds `u_`), and matches PPMS names to usernames. A name gives candidate stems (first 6 letters of the surname + first initial, trying every word split); usernames are compared with trailing digits removed. A match is accepted only when exactly one candidate ran jobs under the PPMS lab's account. Fixes go in the private `data/ppms_overrides.toml` (`[groups]` and `[users]`); the private report `data/ppms_user_matches.csv` lists every name with its status. Both hold real names. Usernames come from the raw sacct dumps (`-s`), so only users with jobs in the dumped period can match.
- `slurm_job_stats/analyse.py` + `config/cluster.toml` (capacity, MaxMemPerCPU per partition): aggregates only. `split_by_day` is the core: one row per job per day inside the window, with hours, core-hours and GPU-hours, so usage is split across days by run time. A job with no end is counted to the window end. `extra_cpu_reason` and `cpu_hours_breakdown` split allocated core-hours into those requested, those added for memory, and other.
- `slurm_job_stats/plots.py`: one function per figure, taking aggregated tables only. Styled to the dataviz reference palette: fixed colour per job kind, so a kind is the same colour in every figure. `slurm_job_stats/report.py` builds every figure, the CSV tables and `summary.md`.
- `sacct.clean` caps **runaway jobs**: still `RUNNING` in slurmdbd after their time limit has passed. End is set to start + limit, elapsed and CPUTimeRAW are capped, and the job is flagged `runaway`.
- Tests build synthetic dumps from `tests/sacct_fixtures.py`; `tests/test_ppms.py` writes synthetic PPMS exports; `tests/test_analyse.py` includes a report smoke test checking that no IDs reach the outputs.

## Current state

- **Done:** collection script, SLURM parser and pseudonymisation, PPMS parser and user matching, the November analysis and figures (`data/report_2026-11/`), with tests.
- **Next:** review the November report with Dave, then extend the period (see `docs/plan.md`). Paused here on 2026-12-10.
- **Open questions, waiting on Dave:**
  - His review of `data/report_2026-11/` (what to drop, add or reframe).
  - What caused the drop on 15–16 November (maintenance?). If it was maintenance, shade it on the time-series figures.
  - Small-number suppression (show "<5" for groups of fewer than 5 users, per `docs/plan.md`) isn't implemented. Add a `--public` report option before sharing beyond the team?
  - Add a `report = "python -m slurm_job_stats report"` pixi task (needs his OK, since it edits `pixi.toml`).
  - Tell the HPC team about the 1,035 runaway jobs in slurmdbd. Cleaning them up needs admin rights, so it's their call.
- November 2026 headlines (after capping runaways):
  - Mean use of capacity was 34% of CPUs and 58% of GPUs. Use dips sharply on 15–16 Nov (cause unknown).
  - Top 10% of accounts: 74% of core-hours, 76% of GPU-hours.
  - OnDemand: 0.1% of jobs but 42% of users, 7.9% of core-hours and 9.7% of GPU-hours.
  - The median OnDemand session uses 0.6% of its allocated CPU and 5.9% of its allocated memory; 60% of sessions (1,181 of 1,952) end at their time limit.
  - 28% of OnDemand allocated core-hours are CPUs added to cover memory requests.
  - 62% of OnDemand GPU-hours are held by sessions using under 1% of their CPUs.
  - PPMS: no visible rise in HPC use in the days after a microscope session, only a weekly cycle. Lab microscope hours and HPC core-hours aren't correlated (rank correlation −0.2).
- **Runaway jobs:** 1,035 jobs in the November dump are still `RUNNING` in slurmdbd past their time limit (22 of them OnDemand). Uncapped, they made GPU use look above 100% of capacity and inflated CPU use from 34% to 57%.
- PPMS October and November 2026, parsed to `data/ppms_2026-10_11.parquet`:
  - 7,528 sessions; 335 PPMS users; 100 labs once suffixes are merged.
  - 67 of the 102 PPMS groups ran SLURM jobs in November, covering 78.5% of sessions.
  - Users: 85 matched; 23 name-only (one candidate, but the lab isn't confirmed); 1 ambiguous; 227 with no candidate (most probably don't use the HPC); 1 with a blank name.
  - 31.5% of sessions have a matched SLURM user.
- November 2026 dumps (0x1F format, re-collected 2026-12-10) are in `all_2026-11_v2/` and `ood_2026-11_v2/`, parsed to `data/all_2026-11.parquet` (3,182,284 jobs, 539 users, 122 accounts; 0 malformed) and `data/ood_2026-11.parquet` (2,165 jobs with step usage, 229 users, 85 accounts). The OnDemand count matches between the two.

## Plan

The agreed design is in `docs/plan.md`: a bash `sacct` extractor run on the HPC, then Python run locally to parse, pseudonymise, join with PPMS microscope bookings and make static plots. Keep it up to date as work progresses. Plots show only aggregates (unique users and unique accounts, never names).

## SLURM at this site (checked 2026-12-10)

- SLURM 25.11.4. `SubmitLine`, `SLUID` and the `TRESUsageIn*` fields are available (`sacct --helpformat`).
- `PrivateData = none`, so any user can see every user's jobs with `sacct -a`. Admin rights aren't needed.
- `JobAcctGatherType = jobacct_gather/cgroup`, sampling tasks every 30 s, so step-level `MaxRSS`, `TotalCPU` and `TRESUsageInMax` are recorded. Filesystem accounting is off (`filesystem=0`), so disk I/O fields will be empty.
- **Labs are identified by `Account`** (`u_<labhead>`, e.g. `u_costaa`). The Unix `Group` field is `domain users` for everyone, which makes it useless.
- **OnDemand jobs** have `JobName` = `sys/dashboard/sys/<app>/<cluster>` (e.g. `sys/dashboard/sys/bc_desktop/CAMP`) and `WorkDir` under `~/ondemand/data/sys/dashboard/batch_connect/sys/<app>/...`. All users' jobs from 2026-12-01 to 2026-12-10 showed 9 apps and about 820 jobs (roughly 30k a year), all named `sys/dashboard/sys/<app>/CAMP`: `bc_desktop` (most used, about 54%), `bc_rstudio`, `bc_jupyter_server`, `bc_matlab`, `bc_codeserver`, `bc_claude_container`, `bc_rstudio_container`, `bc_claude_container_test`, `bc_ai_ondemand_aiod`. No `sys/dashboard/dev/...` jobs were seen. Apps that existed earlier in the year but have since been removed won't appear in this list.
- **Volume and query cost:** `sacct -a -X -o JobIDRaw` for one day (Sunday 2026-11-01) returned 141,763 job records and took 2 min 48 s. Almost all of that time was spent waiting for `slurmdbd`, not CPU on the node. That suggests roughly 50M job records a year. A repeat run with nothing else querying took 2 min 27 s, so the time is real. Adding `--name=<bc_desktop>` (19 rows) took 3 min 9 s, so the name filter shrinks the output but **does not save query time**. Yet all users' jobs from 2026-12-01 to now (10 days) took only seconds. **Confirmed 2026-12-10: query cost depends on how far back `-S` is from today, not on the window length.** `-S 2026-11-01 -E 2026-12-01` with the name filter took 2 min 23 s, the same as one day from that date. `-S 2026-12-09 -E 2026-12-10` took 8.5 s and returned 244,817 jobs (a weekday). So splitting a period into chunks multiplies the cost; `collect_sacct.sh` therefore makes one query for the whole range by default.
- **Lookups by job ID are almost free (tested 2026-12-12):** `sacct -a -j <id>` for a November OnDemand job took 0.02 s and returned its step rows (`.batch`, `.extern` with `TotalCPU`, `MaxRSS`). Five IDs (comma-separated, no spaces) took 0.04 s. A one-day time-window scan from 2026-11-01 with the name filter took 1 min 42 s on the same day. But 1,000 consecutive IDs in one call took 1 min 43 s (4,729 rows), as slow as the scan, so long ID lists seem to switch the database to a table scan. Batch timings: 20 IDs 0.03 s, 50 IDs 0.06 s, 100 IDs 0.07 s, 200 IDs 1 min 49 s. The cut-off between 100 and 200 fits MySQL's default `eq_range_index_dive_limit` of 200 (not confirmed). Fetch known job IDs in batches of 50.
- **The accounting database only starts in early 2026 (checked 2026-12-12).** There is one cluster (`camp`) and nothing is purged or archived (`PurgeJobAfter = NONE`, `ArchiveJobs = no`), yet queries for December 2025, January and 1 February 2026 return no jobs, and there are no job IDs below 42M. Probing blocks of 50 IDs: nothing at 42.9M, then ID 43,000,010 submitted 2026-02-27; 44M on 2026-03-10; 46M on 2026-04-25; 50M on 2026-07-08; 60M on 2026-10-07. The probes suggested the first job is between IDs 42.9M and 43.0M, but the collection holds IDs from 42,706,324 (50-ID probes can miss sparse IDs). The database itself is old: `sacctmgr show transactions` goes back to at least 2020-01-06, and `sreport` usage summaries cover June 2025 – March 2026 (100M allocated of 279M reported CPU-hours, 36%). So only the individual job records before about 2026-02-27 are gone, probably removed deliberately (a one-off archive or purge, or a cleared job table during an upgrade). Ask the HPC team whether they were archived. A 12-month window of job records isn't available: March 2026 is the first complete month. `sreport` can still give monthly cluster totals and per-account totals before March.
- **`sreport cluster utilization` by month (checked 2026-12-12):** CPU allocated 30–39% from June 2025 to March 2026, then 41–55% from April to October 2026 and 64% in November. GPU allocated 16–38%, 43% in November. Capacity: CPUs steady at about 37,600–38,300; GPUs about 300, but 334 in April and 348 in June 2026, and 292 in November. **sreport's November figures (CPU 64%, GPU 43%) don't match our report (CPU 34% capped / 57% uncapped; GPU 58% capped / over 100% uncapped).** The CPU gap fits sreport counting runaway jobs as allocated (believed, not confirmed). The GPU gap goes the wrong way for that, so our GPU-hours are probably overcounted. The exact `gres/gpu=` match in `sacct.tres_value` rules out double counting `gres/gpu:<type>`. To investigate once the March–November data is parsed.
- **March–November 2026 collection (2026-12-12), `all_2025-12_2026-11/`:** 22.6M rows (including jobs repeated across chunks), 792 MB gzipped, 96 min of queries. Run as a batch job: 31-day chunks ran out of memory in `sacct` with `--mem=2G` (it holds the whole answer in memory), so 4 March onwards was re-run with `-d 7 --mem=16G` into the same folder. Weekly chunks took 38–297 s, roughly following the number of rows (about 100 s for 200–500k rows, 200–300 s for over 1M), and **did not** fall towards the present: the November weeks took 180–230 s, against 266 s down to 26 s on 2026-12-10. So the "cost depends on how far back `-S` is" rule above doesn't hold in general; load on the database probably matters too. Weekly rows jumped from 200–600k to 0.9–1.6M from 19 August. **18–25 March has only 50,628 rows** (possible outage or missing records; check against sreport for that week). `ondemand_ids.sh` finds 20,284 OnDemand jobs in it (2 min 47 s locally), across 16 apps: `bc_desktop` 11,068, `bc_rstudio` 3,785, `bc_jupyter_server` 3,650, `bc_matlab` 644, `bc_codeserver` 405, `bc_ai_ondemand_aiod` 274, `bc_rstudio_container` 183, and 9 apps not in `config/ondemand_apps.txt` (since removed or renamed): `bc_jupyter_container_test` 118, `bc_rstudio_container_test` 72, `bc_iss_tilepicker` 46, `bc_napari_ddt` 17, `bc_ai_ondemand_aiod_test` 10, `bc_iss_tilepicker_test` 7, `bc_tensorboard` 2, `bc_container_build_test` 2, `bc_rstudio_test` 1. `collect_sacct.sh -j` tested on the HPC (2026-12-12): 120 November IDs gave 343 rows with `.batch`/`.extern` steps in about 1 s. The 120 lowest IDs gave job rows only, with `TotalCPU` 0: e.g. job 42722521 ran 2026-02-25 to 03-01 but has no step records even when queried by hand. Probably jobs that started before the database was recording lost their steps; check how far into March this goes. The lowest job ID in the collection is 42,706,324, so the database starts a little earlier than the ID probes (which found nothing at 42.9M) suggested.
- `slurmdbd` has `MaxQueryTimeRange = 32-00:00:00` (from `sacctmgr show config`): a single query can't span more than 32 days, so `collect_sacct.sh` caps chunks at 31 days.
- **OnDemand requests vs allocations (November 2026):**
  - Allocated CPUs are often a multiple of the CPUs requested in `ReqTRES`: 2× for 380 jobs, 4× for 250, 6× for 180, 8× for 79, 10× for 77 (of 1,973 started; rechecked on the re-collected dump). This is memory-driven: `ncpu` has `DefMemPerCPU=12000 MaxMemPerCPU=28000` (MB), so SLURM adds CPUs until memory/CPU ≤ 28,000 MB. `max(req_cpus, ceil(req_mem_mb/28000))`, rounded up to an even number (whole cores), matches 1,151 of 1,210 started OnDemand jobs on `ncpu`. `ga100` has `DefMemPerCPU=16000 MaxMemPerCPU=32085`, and the same rule matches 717 of 754 jobs there. The roughly 4% that don't fit are mostly large-memory jobs, many of them multi-node, where the rounding seems to apply per node. Other partitions' caps haven't been checked.
  - The `ReqCPUS` field differs from `ReqTRES` cpu in about half of OnDemand jobs. It looks like the CPU count after this adjustment, not the user's request.
  - The median OnDemand session used under 1% of its allocated CPU time and about 6% of its allocated memory.
- **November 2026 volumes:** 1,192 `bc_desktop` jobs. All jobs at job level, in weekly chunks: 3.2M rows in total (including jobs repeated across chunks), 125 MB gzipped (about 40 bytes per row), 12 min of queries. Chunk times fell from 266 s to 26 s as the chunk start got closer to the query date, as the cost rule above predicts.
- A time-window query (`-S`/`-E`) returns every job that was running at any point in the window, so long jobs appear in more than one monthly chunk. Deduplicate on `JobIDRaw`.

## PPMS data (checked 2026-12-10)

- Export: "Detailed list of sessions" CSV, saved under `ppms/` (gitignored: it holds names and billing details). It is UTF-8 with a BOM. Line 1 is a title, line 2 the header; the first column has no name and holds the session ID. Dates are `dd/mm/yyyy`, `Hour` is `H:MM`, and `Length booked`/`Length used` are in minutes. `Amount*` has a trailing `*`.
- **PPMS caps exports at 15,000 rows,** with a footer saying so. The first file asked for all of 2026 but stops on 2026-04-27. Export one month at a time.
- `User` is "Surname Firstname" (checked: reversing the order finds no matches), with no Unix username. Usernames are mostly 7 characters: 6 letters of surname + initial (343 of 539); 43 end in digits.
- `Group` is the lab, e.g. `TurnerJ` → SLURM account `u_turnerj`. Accounts use the full surname, not a truncated one. A bracketed suffix names a partner institution (`(UCL)`, `(KCL)`, `(ICL)`, `(Institute)`, `(HESCU)`): 15 of the 21 such groups match a Crick lab once the suffix is removed. `Affilation` is `EXT` for external users.
- Consecutive monthly exports share a few sessions (9 between October and November), so de-duplicate on session ID.
- 59 systems: acquisition instruments, plus analysis workstations (`CALM Station 1–3`, `VM_IM`, `VM_IM_2`, `Livecyte Analysis PC`, `Mac mini (HREM prossesing)`). 27% of sessions have `Length booked` = 0 (mostly the CALM Stations).

## Environment

- Local machine: Windows, CPU only, 128 GB RAM, with pixi installed (`~\.pixi\bin`). The environment is installed: Python 3.15 from conda-forge, and pandas, pyarrow, matplotlib and pytest from PyPI. There is no `python` on the plain PATH, so run Python through pixi.
- Allowed local checks without installing anything: `python -m py_compile <file>` and `pixi run --no-install …`.
- Judging by the repo name, the tool will analyse SLURM job statistics. SLURM commands cannot run locally. Real runs happen on the HPC and Dave runs them. Running on Linux will need `linux-64` added to `platforms` in `pixi.toml`, which needs Dave's approval.
