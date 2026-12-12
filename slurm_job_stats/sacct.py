"""Read and clean the sacct dumps written by scripts/collect_sacct.sh.

A dump folder holds sacct_<start>_<end>.usv.gz chunks: one header row, fields
separated by the ASCII unit separator (0x1F). Free-text fields (JobName,
SubmitLine) can contain newlines, so a record may span several lines; lines
are joined until the next line starts a new record (a JobIDRaw followed by
the delimiter).

Older dumps (.psv.gz) used '|', which also occurs inside job names: those can
still be read, but a record with a '|' in a field has too many fields and is
dropped and counted as malformed.

The 0x1F delimiter itself occurs in some job names (and so in their submit
lines). Such a record has too many fields; it is rebuilt by finding the State
column (see `_recoverer`) and counted as recovered.

`clean` turns the raw text into one row per job: job steps (rows whose
JobIDRaw contains '.') are reduced to per-job usage, TRES strings become
numeric columns, and free-text fields that can identify people (JobName,
WorkDir, SubmitLine) are dropped after use.
"""

from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, fields
from pathlib import Path

import numpy as np
import pandas as pd

from . import nodes

UNIT_SEP = "\x1f"

# Same order as FIELDS in scripts/collect_sacct.sh.
FIELDS = (
    "JobIDRaw", "JobID", "User", "Account", "Group", "Partition", "QOS", "JobName", "State",
    "ExitCode", "Submit", "Eligible", "Start", "End", "ElapsedRaw", "TimelimitRaw", "NNodes",
    "NodeList", "ReqCPUS", "AllocCPUS", "ReqMem", "ReqTRES", "AllocTRES", "CPUTimeRAW",
    "TotalCPU", "MaxRSS", "TRESUsageInMax", "WorkDir", "SubmitLine",
)

OOD_APP_RE = r"^sys/dashboard/(?:sys|dev)/([^/]+)"

# Bytes per unit for TRES memory; no suffix means MB.
_MEM_FACTOR = {"": 2**20, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40, "P": 2**50}


@dataclass
class ReadStats:
    files: int = 0
    records: int = 0
    multiline_records: int = 0
    malformed_records: int = 0
    recovered_records: int = 0
    duplicate_records: int = 0

    def add(self, other: ReadStats) -> None:
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))


_STATE_RE = re.compile(
    r"(?:BOOT_FAIL|CANCELLED|COMPLETED|DEADLINE|FAILED|NODE_FAIL|OUT_OF_MEMORY|PENDING"
    r"|PREEMPTED|REQUEUED|RESIZING|REVOKED|RUNNING|SUSPENDED|TIMEOUT)\b")
_TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d|None|Unknown")


def _recoverer(columns: list[str]):
    """A function that rebuilds a record whose JobName and/or SubmitLine contain
    the delimiter itself (seen in 2026: some pipeline puts 0x1F in job names),
    or None if the header doesn't have the expected layout.

    The columns before JobName and between JobName and SubmitLine are fixed, so
    the record splits unambiguously once State is found: the position after
    JobName where State, Submit and Start all look right. A record is rebuilt
    only when exactly one such position exists; otherwise it stays malformed.
    """
    try:
        name, state, submit, start, last = (columns.index(c) for c in
                                            ("JobName", "State", "Submit", "Start", "SubmitLine"))
    except ValueError:
        return None
    if state != name + 1 or last != len(columns) - 1 or not (state < submit < start < last):
        return None
    middle = last - state  # fields from State up to, not including, SubmitLine

    def recover(parts: list[str]) -> list[str] | None:
        fits = [j for j in range(state, len(parts) - middle)
                if _STATE_RE.match(parts[j])
                and _TIME_RE.fullmatch(parts[j + submit - state])
                and _TIME_RE.fullmatch(parts[j + start - state])]
        if len(fits) != 1:
            return None
        j = fits[0]
        return (parts[:name] + [UNIT_SEP.join(parts[name:j])] + parts[j:j + middle]
                + [UNIT_SEP.join(parts[j + middle:])])

    return recover


def read_dump(path: Path) -> tuple[pd.DataFrame, ReadStats]:
    """Read one chunk file into a DataFrame of strings (columns as in its header)."""
    stats = ReadStats(files=1)
    rows: list[list[str]] = []
    with gzip.open(path, "rt", encoding="utf-8", errors="replace", newline="\n") as fh:
        header = fh.readline().removesuffix("\n")
        delim = UNIT_SEP if UNIT_SEP in header else "|"
        columns = header.split(delim)
        missing = set(FIELDS) - set(columns)
        if missing:
            raise ValueError(f"{path}: header lacks {sorted(missing)}")
        expected = len(columns) - 1  # delimiters per record
        # A record starts with its JobIDRaw (123, 123.batch, 123.0, ...) and a
        # delimiter. A record with all its delimiters may still continue on the
        # next line (a newline in the last field), so it ends only when the next
        # record starts.
        record_start = re.compile(rf"\d+(?:\.[\w+-]+)?{re.escape(delim)}")
        recover = _recoverer(columns) if delim == UNIT_SEP else None

        def finish(record: str) -> None:
            parts = record.split(delim)
            if len(parts) - 1 != expected:
                parts = recover(parts) if recover and len(parts) - 1 > expected else None
                if parts is None:
                    stats.malformed_records += 1
                    return
                stats.recovered_records += 1
            rows.append(parts)
            stats.records += 1
            stats.multiline_records += "\n" in record

        buf: str | None = None
        for line in fh:
            line = line.removesuffix("\n")
            if buf is not None and buf.count(delim) >= expected and record_start.match(line):
                finish(buf)
                buf = None
            if buf is None:
                if line:
                    buf = line
            else:
                buf = f"{buf}\n{line}"
        if buf is not None:
            finish(buf)
    return pd.DataFrame(rows, columns=columns, dtype="str"), stats


def read_collection(directory: Path) -> tuple[pd.DataFrame, ReadStats]:
    """Read every chunk in a dump folder and drop records repeated across chunks."""
    directory = Path(directory)
    paths = sorted(directory.glob("sacct_*.usv.gz")) + sorted(directory.glob("sacct_*.psv.gz"))
    if not paths:
        raise FileNotFoundError(f"No sacct_*.usv.gz or sacct_*.psv.gz files in {directory}")
    frames, stats = [], ReadStats()
    for path in paths:
        frame, file_stats = read_dump(path)
        frames.append(frame)
        stats.add(file_stats)
    raw = pd.concat(frames, ignore_index=True)
    before = len(raw)
    # Every chunk of a collection is fetched in one run, so repeats are identical;
    # keep the last (latest chunk) anyway.
    raw = raw.drop_duplicates(subset="JobIDRaw", keep="last", ignore_index=True)
    stats.duplicate_records = before - len(raw)
    return raw, stats


def parse_cpu_time(values: pd.Series) -> pd.Series:
    """Seconds from sacct CPU times: '[D-]HH:MM:SS' or 'MM:SS.mmm'. Blank gives NaN."""
    m = values.str.extract(r"^(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$")
    days, hours, minutes, seconds = (pd.to_numeric(m[i], errors="coerce") for i in range(4))
    return days.fillna(0) * 86400 + hours.fillna(0) * 3600 + minutes * 60 + seconds


def tres_value(tres: pd.Series, key: str) -> pd.Series:
    """Numeric value of one TRES entry (e.g. 'cpu', 'gres/gpu', 'billing'); NaN if absent."""
    pattern = rf"(?:^|,){key}=([0-9.]+)(?:,|$)"
    return pd.to_numeric(tres.str.extract(pattern, expand=False), errors="coerce")


def tres_mem_gib(tres: pd.Series) -> pd.Series:
    """The TRES 'mem' entry in GiB ('384000M' -> 375.0); NaN if absent."""
    m = tres.str.extract(r"(?:^|,)mem=([0-9.]+)([KMGTP]?)(?:,|$)")
    value = pd.to_numeric(m[0], errors="coerce")
    factor = m[1].fillna("").map(_MEM_FACTOR)
    return value * factor / 2**30


def _gpus(tres: pd.Series) -> pd.Series:
    """GPU count: 0 when TRES is present without GPUs, NaN when TRES is empty."""
    gpus = tres_value(tres, "gres/gpu")
    return gpus.mask(gpus.isna() & (tres != ""), 0.0)


def classify(job_name: pd.Series, submit_line: pd.Series, job_id: pd.Series) -> pd.DataFrame:
    """Job kind (first matching rule wins), OnDemand app and array flag.

    Kinds: ondemand (JobName sys/dashboard/...), interactive (submitted with
    srun/salloc), nextflow ('nf-' names or .command.run), snakemake ('snakemake'
    in the submit line), array (JobID '123_45'), wrap (sbatch --wrap), batch.
    """
    app = job_name.str.extract(OOD_APP_RE, expand=False)
    command = submit_line.str.extract(r"^\s*(\S+)", expand=False).fillna("").str.rsplit("/", n=1).str[-1]
    is_array = job_id.str.contains("_", regex=False)
    rules = [
        ("ondemand", app.notna()),
        ("interactive", command.isin(["srun", "salloc"])),
        ("nextflow", job_name.str.startswith("nf-") | submit_line.str.contains(r"\.command\.run\b")),
        ("snakemake", submit_line.str.contains("snakemake", case=False, regex=False)),
        ("array", is_array),
        ("wrap", submit_line.str.contains(r"--wrap\b")),
    ]
    kind = np.select([cond.to_numpy(dtype=bool) for _, cond in rules], [k for k, _ in rules], default="batch")
    return pd.DataFrame({"job_kind": kind, "ondemand_app": app, "is_array": is_array}, index=job_name.index)


def _step_usage(steps: pd.DataFrame) -> pd.DataFrame:
    """Per-job CPU time used (sum over steps) and peak memory (max over steps), indexed by job id."""
    usage = pd.DataFrame({
        "job_id": steps["JobIDRaw"].str.split(".", n=1).str[0].to_numpy(),
        "cpu": parse_cpu_time(steps["TotalCPU"]).to_numpy(),
        "rss": pd.to_numeric(steps["MaxRSS"], errors="coerce").to_numpy(),  # bytes (--noconvert)
    })
    g = usage.groupby("job_id")
    return pd.DataFrame({
        "used_cpu_s": g["cpu"].sum(min_count=1),
        "max_rss_gib": g["rss"].max() / 2**30,
        "n_steps": g.size().astype(float),
    })


def _cap_runaway(out: pd.DataFrame) -> pd.DataFrame:
    """Give runaway jobs an estimated end at start + time limit, flagged in `runaway`.

    A runaway is a job slurmdbd still lists as RUNNING after its time limit
    has passed: SLURM would have ended it, but the end was never recorded.
    sacct then reports an elapsed time that keeps growing until the query, so
    elapsed and CPUTimeRAW are capped to the time limit as well. That is the
    longest the job can have run, so usage from these jobs is an upper bound.
    """
    limit_s = out["timelimit_min"] * 60
    runaway = (out["state"] == "RUNNING") & (limit_s > 0) & (out["elapsed_s"] > limit_s)
    out["runaway"] = runaway
    if runaway.any():
        r = runaway
        out.loc[r, "end"] = out.loc[r, "start"] + pd.to_timedelta(limit_s[r], unit="s")
        out.loc[r, "cpu_time_alloc_s"] = (limit_s[r] * out.loc[r, "alloc_cpus"].fillna(0)).round().astype("int64")
        out.loc[r, "elapsed_s"] = limit_s[r]
    return out


def clean(raw: pd.DataFrame, node_config: dict | None = None) -> pd.DataFrame:
    """One row per job with numeric resources, usage, job kind and node type.

    Usage columns (used_cpu_s, max_rss_gib, n_steps) are NaN for jobs without
    step rows: jobs that never ran, and every job in a -X collection.
    Times are as sacct prints them (cluster local time, no time zone).
    """
    raw = raw.fillna("")
    is_step = raw["JobIDRaw"].str.contains(".", regex=False)
    jobs = raw[~is_step].reset_index(drop=True)

    num = lambda col: pd.to_numeric(jobs[col], errors="coerce")  # noqa: E731
    when = lambda col: pd.to_datetime(jobs[col], format="%Y-%m-%dT%H:%M:%S", errors="coerce")  # noqa: E731

    out = pd.DataFrame({
        "job_id": jobs["JobIDRaw"],
        "array_job_id": jobs["JobID"].str.extract(r"^(\d+)_", expand=False),
        "user": jobs["User"],
        "account": jobs["Account"],
        "partition": jobs["Partition"],
        "qos": jobs["QOS"],
        "state": jobs["State"].str.split(" ", n=1).str[0],
        "exit_code": jobs["ExitCode"],
        "submit": when("Submit"),
        "eligible": when("Eligible"),
        "start": when("Start"),
        "end": when("End"),
        "elapsed_s": num("ElapsedRaw"),
        "timelimit_min": num("TimelimitRaw"),
        "nnodes": num("NNodes"),
        "nodelist": jobs["NodeList"].replace("None assigned", ""),
        "req_cpus": tres_value(jobs["ReqTRES"], "cpu"),
        "req_mem_gib": tres_mem_gib(jobs["ReqTRES"]),
        "req_gpus": _gpus(jobs["ReqTRES"]),
        "reqcpus_field": num("ReqCPUS"),
        "alloc_cpus": tres_value(jobs["AllocTRES"], "cpu"),
        "alloc_mem_gib": tres_mem_gib(jobs["AllocTRES"]),
        "alloc_gpus": _gpus(jobs["AllocTRES"]),
        "alloc_billing": tres_value(jobs["AllocTRES"], "billing"),
        "cpu_time_alloc_s": num("CPUTimeRAW"),
    })
    out = out.join(classify(jobs["JobName"], jobs["SubmitLine"], jobs["JobID"]))
    out["node_type"] = nodes.node_type(out["nodelist"], out["partition"], node_config)
    out = _cap_runaway(out)

    if is_step.any():
        out = out.join(_step_usage(raw[is_step]), on="job_id")
    else:
        out[["used_cpu_s", "max_rss_gib", "n_steps"]] = np.nan
    return out
