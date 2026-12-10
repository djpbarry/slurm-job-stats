# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Working agreement

Read `WORKING_AGREEMENT.md` before acting. It is the authority on what Claude may do without asking, what needs a "yes" first, and what is never allowed. `.claude/settings.json` enforces the hard limits. Key points:

- Planning is not permission: wait for an explicit "go ahead" before implementing.
- Claude edits and checks; Dave commits and pushes. Any state-changing git command needs a "yes" first.
- Installing or changing environments (`pixi install/add/lock/...`, editing `pixi.toml`) needs a "yes" first. Never hand-edit `pixi.lock`.
- Scratch scripts and outputs go in the session scratchpad, never in the repo.
- Keep this file in step when behaviour, flags or plans change.

- SLURM access is read-only: never write code that cancels or modifies jobs. Don't commit real job data, because it identifies other users.

## Current state

The repo is a fresh skeleton with no commits yet: a pixi workspace (`pixi.toml`, conda-forge channel, `win-64` platform only) with no dependencies, no tasks and no source code. Nothing can be built, linted or tested yet. Update this file once code, dependencies and pixi tasks exist.

## Plan

The agreed design is in `docs/plan.md`: a bash `sacct` extractor run on the HPC, Python run locally to parse, pseudonymise and make static plots, and a later PPMS correlation. Keep it up to date as work progresses. Plots show only aggregates (unique users and unique accounts, never names).

## SLURM at this site (checked 2026-12-10)

- SLURM 25.11.4. `SubmitLine`, `SLUID` and the `TRESUsageIn*` fields are available (`sacct --helpformat`).
- `PrivateData = none`, so any user can see every user's jobs with `sacct -a`. Admin rights aren't needed.
- `JobAcctGatherType = jobacct_gather/cgroup`, sampling tasks every 30 s, so step-level `MaxRSS`, `TotalCPU` and `TRESUsageInMax` are recorded. Filesystem accounting is off (`filesystem=0`), so disk I/O fields will be empty.
- **Labs are identified by `Account`** (`u_<labhead>`, e.g. `u_costaa`). The Unix `Group` field is `domain users` for everyone, which makes it useless.
- **OnDemand jobs** have `JobName` = `sys/dashboard/sys/<app>/<cluster>` (e.g. `sys/dashboard/sys/bc_desktop/CAMP`) and `WorkDir` under `~/ondemand/data/sys/dashboard/batch_connect/sys/<app>/...`. All users' jobs from 2026-12-01 to 2026-12-10 showed 9 apps and about 820 jobs (roughly 30k a year), all named `sys/dashboard/sys/<app>/CAMP`: `bc_desktop` (most used, about 54%), `bc_rstudio`, `bc_jupyter_server`, `bc_matlab`, `bc_codeserver`, `bc_claude_container`, `bc_rstudio_container`, `bc_claude_container_test`, `bc_ai_ondemand_aiod`. No `sys/dashboard/dev/...` jobs were seen. Apps that existed earlier in the year but have since been removed won't appear in this list.
- **Volume and query cost:** `sacct -a -X -o JobIDRaw` for one day (Sunday 2026-11-01) returned 141,763 job records and took 2 min 48 s. Almost all of that time was spent waiting for `slurmdbd`, not CPU on the node. That suggests roughly 50M job records a year. A repeat run with nothing else querying took 2 min 27 s, so the time is real. Adding `--name=<bc_desktop>` (19 rows) took 3 min 9 s, so the name filter shrinks the output but **does not save query time**. Yet all users' jobs from 2026-12-01 to now (10 days) took only seconds. **Confirmed 2026-12-10: query cost depends on how far back `-S` is from today, not on the window length.** `-S 2026-11-01 -E 2026-12-01` with the name filter took 2 min 23 s, the same as one day from that date. `-S 2026-12-09 -E 2026-12-10` took 8.5 s and returned 244,817 jobs (a weekday). So splitting a period into chunks multiplies the cost; `collect_sacct.sh` therefore makes one query for the whole range by default.
- `slurmdbd` has `MaxQueryTimeRange = 32-00:00:00` (from `sacctmgr show config`): a single query can't span more than 32 days, so `collect_sacct.sh` caps chunks at 31 days.
- **November 2026 volumes:** 1,192 `bc_desktop` jobs. All jobs at job level, in weekly chunks: 3.2M rows in total (including jobs repeated across chunks), 125 MB gzipped (about 40 bytes per row), 12 min of queries. Chunk times fell from 266 s to 26 s as the chunk start got closer to the query date, as the cost rule above predicts.
- A time-window query (`-S`/`-E`) returns every job that was running at any point in the window, so long jobs appear in more than one monthly chunk. Deduplicate on `JobIDRaw`.

## Environment

- Local machine: Windows, CPU only, with pixi installed (`~\.pixi\bin`). The pixi environment has not been installed (no `.pixi/`).
- Allowed local checks without installing anything: `python -m py_compile <file>` and `pixi run --no-install …`.
- Judging by the repo name, the tool will analyse SLURM job statistics. SLURM commands cannot run locally. Real runs happen on the HPC and Dave runs them. Running on Linux will need `linux-64` added to `platforms` in `pixi.toml`, which needs Dave's approval.
