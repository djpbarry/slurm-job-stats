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

## Environment

- Local machine: Windows, CPU only, with pixi installed (`~\.pixi\bin`). The pixi environment has not been installed (no `.pixi/`).
- Allowed local checks without installing anything: `python -m py_compile <file>` and `pixi run --no-install …`.
- Judging by the repo name, the tool will analyse SLURM job statistics. SLURM commands cannot run locally. Real runs happen on the HPC and Dave runs them. Running on Linux will need `linux-64` added to `platforms` in `pixi.toml`, which needs Dave's approval.
