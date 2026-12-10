"""Synthetic sacct rows modelled on real formats. No real users, labs or paths."""

from __future__ import annotations

import gzip
from pathlib import Path

from slurm_job_stats.sacct import FIELDS, UNIT_SEP


def row(**values: str) -> dict[str, str]:
    """A record with every field blank except those given."""
    unknown = set(values) - set(FIELDS)
    assert not unknown, unknown
    return {f: "" for f in FIELDS} | values


def write_dump(path: Path, rows: list[dict[str, str]], delim: str = UNIT_SEP) -> Path:
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as fh:
        fh.write(delim.join(FIELDS) + "\n")
        for r in rows:
            fh.write(delim.join(r[f] for f in FIELDS) + "\n")
    return path


# An OnDemand desktop on a GPU node, cancelled after running, with its two steps.
OOD_GPU_JOB = row(
    JobIDRaw="1001", JobID="1001", User="testuser1", Account="u_labone", Group="domain users",
    Partition="ga100", QOS="normal", JobName="sys/dashboard/sys/bc_desktop/CAMP",
    State="CANCELLED by 0", ExitCode="0:0", Submit="2026-11-02T09:00:00",
    Eligible="2026-11-02T09:00:00", Start="2026-11-02T09:05:00", End="2026-11-03T09:05:00",
    ElapsedRaw="86400", TimelimitRaw="6000", NNodes="1", NodeList="ga124", ReqCPUS="20",
    AllocCPUS="20", ReqMem="384000M", ReqTRES="billing=10,cpu=10,gres/gpu=1,mem=384000M,node=1",
    AllocTRES="billing=20,cpu=20,gres/gpu=1,mem=384000M,node=1", CPUTimeRAW="1728000",
    TotalCPU="02:30:00", WorkDir="/home/testuser1/ondemand/output/x",
    SubmitLine="/usr/bin/sbatch -J sys/dashboard/sys/bc_desktop/CAMP --mail-user testuser1@example.org -p ga100",
)
OOD_GPU_BATCH = row(
    JobIDRaw="1001.batch", JobID="1001.batch", Account="u_labone", JobName="batch", State="CANCELLED",
    ExitCode="0:15", ElapsedRaw="86400", NNodes="1", NodeList="ga124", ReqCPUS="20", AllocCPUS="20",
    AllocTRES="cpu=20,gres/gpu=1,mem=384000M,node=1", CPUTimeRAW="1728000", TotalCPU="02:29:59.500",
    MaxRSS="8589934592", TRESUsageInMax="cpu=02:29:59,mem=8589934592",
)
OOD_GPU_EXTERN = row(
    JobIDRaw="1001.extern", JobID="1001.extern", Account="u_labone", JobName="extern",
    State="COMPLETED", ExitCode="0:0", ElapsedRaw="86400", NNodes="1", NodeList="ga124",
    AllocTRES="billing=20,cpu=20,gres/gpu=1,mem=384000M,node=1", TotalCPU="00:00.500", MaxRSS="1048576",
)

# An OnDemand Jupyter session cancelled before it started.
OOD_NEVER_STARTED = row(
    JobIDRaw="1002", JobID="1002", User="testuser2", Account="u_labtwo", Partition="ncpu",
    QOS="short", JobName="sys/dashboard/sys/bc_jupyter_server/CAMP", State="CANCELLED by 30000001",
    ExitCode="0:0", Submit="2026-11-03T10:00:00", Eligible="2026-11-03T10:00:00", Start="None",
    End="2026-11-03T10:02:00", ElapsedRaw="0", TimelimitRaw="120", NNodes="1",
    NodeList="None assigned", ReqCPUS="2", AllocCPUS="0", ReqMem="16384M",
    ReqTRES="billing=2,cpu=2,mem=16384M,node=1", CPUTimeRAW="0", TotalCPU="00:00:00",
    SubmitLine="/usr/bin/sbatch -J sys/dashboard/sys/bc_jupyter_server/CAMP -p ncpu",
)


def batch_job(job_id: str, job_name: str, submit_line: str, jobid_display: str | None = None, **extra) -> dict:
    """A completed single-node CPU job (as in a -X collection: no steps, TotalCPU 00:00:00)."""
    return row(
        JobIDRaw=job_id, JobID=jobid_display or job_id, User="testuser3", Account="u_labthree",
        Partition="ncpu", QOS="normal", JobName=job_name, State="COMPLETED", ExitCode="0:0",
        Submit="2026-11-09T18:34:00", Eligible="2026-11-09T18:34:00", Start="2026-11-09T18:34:03",
        End="2026-11-09T18:36:29", ElapsedRaw="146", TimelimitRaw="480", NNodes="1", NodeList="cn094",
        ReqCPUS="6", AllocCPUS="6", ReqMem="36864M", ReqTRES="billing=6,cpu=6,mem=36864M,node=1",
        AllocTRES="billing=6,cpu=6,mem=36864M,node=1", CPUTimeRAW="876", TotalCPU="00:00:00",
        SubmitLine=submit_line,
    ) | extra
