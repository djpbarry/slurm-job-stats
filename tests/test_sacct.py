import math

import numpy as np
import pandas as pd
import pytest

from slurm_job_stats import sacct
from sacct_fixtures import (OOD_GPU_BATCH, OOD_GPU_EXTERN, OOD_GPU_JOB, OOD_NEVER_STARTED,
                            batch_job, write_dump)


# --- reading -------------------------------------------------------------------

def test_read_keeps_pipes_and_rejoins_multiline_records(tmp_path):
    tricky = batch_job("2001", "align|chr13)", 'sbatch --wrap "step one\nstep | two"')
    path = write_dump(tmp_path / "sacct_2026-11-01_2026-11-08.usv.gz", [tricky, OOD_NEVER_STARTED])

    raw, stats = sacct.read_dump(path)

    assert (stats.records, stats.multiline_records, stats.malformed_records) == (2, 1, 0)
    first = raw.iloc[0]
    assert first["JobName"] == "align|chr13)"
    assert first["SubmitLine"] == 'sbatch --wrap "step one\nstep | two"'
    assert first["State"] == "COMPLETED"


def test_read_rejoins_newlines_in_first_and_last_fields_before_a_step_row(tmp_path):
    job = batch_job("2101", "two\nline name", "sbatch --wrap 'a\n\nb'")
    step = batch_job("2101.batch", "batch", "")
    path = write_dump(tmp_path / "sacct_2026-11-01_2026-11-08.usv.gz", [job, step])

    raw, stats = sacct.read_dump(path)

    assert list(raw["JobIDRaw"]) == ["2101", "2101.batch"]
    assert raw["JobName"].iloc[0] == "two\nline name"
    assert raw["SubmitLine"].iloc[0] == "sbatch --wrap 'a\n\nb'"  # blank line inside kept
    assert (stats.records, stats.multiline_records, stats.malformed_records) == (2, 1, 0)


def test_read_rebuilds_records_with_the_delimiter_in_jobname_and_submitline(tmp_path):
    name = "pipe\x1fstep\x1f3"
    job = batch_job("2201", name, f"sbatch -J pipe\x1fstep\x1f3 --wrap 'x\x1fy'")
    path = write_dump(tmp_path / "sacct_2026-06-10_2026-06-17.usv.gz", [job, OOD_NEVER_STARTED])

    raw, stats = sacct.read_dump(path)

    assert (stats.records, stats.recovered_records, stats.malformed_records) == (2, 1, 0)
    first = raw.iloc[0]
    assert first["JobName"] == name
    assert first["SubmitLine"] == "sbatch -J pipe\x1fstep\x1f3 --wrap 'x\x1fy'"
    assert first["State"] == "COMPLETED"
    assert raw.iloc[1]["JobIDRaw"] == OOD_NEVER_STARTED["JobIDRaw"]
    assert raw.iloc[1]["State"] == OOD_NEVER_STARTED["State"]


def test_read_leaves_ambiguous_records_malformed(tmp_path):
    # A job name that itself looks like State and times can't be split safely.
    fake = "x\x1fCOMPLETED\x1f0:0\x1f2026-06-10T00:00:00\x1f2026-06-10T00:00:00\x1f2026-06-10T00:00:00"
    job = batch_job("2202", fake, "sbatch run.sh")
    path = write_dump(tmp_path / "sacct_2026-06-10_2026-06-17.usv.gz", [job])

    raw, stats = sacct.read_dump(path)

    assert (stats.records, stats.recovered_records, stats.malformed_records) == (0, 0, 1)


def test_read_old_pipe_format_drops_records_with_pipes(tmp_path):
    good = batch_job("2002", "fine_name", "sbatch run.sh")
    bad = batch_job("2003", "align|chr13)", "sbatch run.sh")
    path = write_dump(tmp_path / "sacct_2026-11-01_2026-11-08.psv.gz", [good, bad], delim="|")

    raw, stats = sacct.read_dump(path)

    assert list(raw["JobIDRaw"]) == ["2002"]
    assert stats.malformed_records == 1


def test_read_rejects_unexpected_header(tmp_path):
    path = tmp_path / "sacct_x.usv.gz"
    import gzip
    with gzip.open(path, "wt") as fh:
        fh.write("JobIDRaw\x1fUser\n1\x1fsomeone\n")
    with pytest.raises(ValueError, match="header lacks"):
        sacct.read_dump(path)


def test_read_collection_drops_jobs_repeated_across_chunks(tmp_path):
    long_job = batch_job("3001", "long", "sbatch long.sh")
    write_dump(tmp_path / "sacct_2026-11-01_2026-11-08.usv.gz", [long_job, batch_job("3002", "a", "sbatch a.sh")])
    write_dump(tmp_path / "sacct_2026-11-08_2026-11-15.usv.gz", [long_job])

    raw, stats = sacct.read_collection(tmp_path)

    assert sorted(raw["JobIDRaw"]) == ["3001", "3002"]
    assert (stats.files, stats.records, stats.duplicate_records) == (2, 3, 1)


def test_read_collection_needs_chunk_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        sacct.read_collection(tmp_path)


# --- field parsers -------------------------------------------------------------

@pytest.mark.parametrize("text, seconds", [
    ("4-01:29:17", 4 * 86400 + 3600 + 29 * 60 + 17),
    ("01:45:43", 3600 + 45 * 60 + 43),
    ("00:00:00", 0),
    ("12:05.123", 12 * 60 + 5.123),
    ("00:00.500", 0.5),
    ("", math.nan),
    ("garbage", math.nan),
])
def test_parse_cpu_time(text, seconds):
    result = sacct.parse_cpu_time(pd.Series([text], dtype="str")).iloc[0]
    assert (math.isnan(seconds) and math.isnan(result)) or result == pytest.approx(seconds)


def test_tres_values_and_memory_units():
    tres = pd.Series([
        "billing=20,cpu=20,gres/gpu=1,mem=384000M,node=1",
        "cpu=2,mem=4G,node=1",
        "cpu=1,mem=512,node=1",  # no unit: MB
        "",
    ], dtype="str")
    assert sacct.tres_value(tres, "cpu").tolist()[:3] == [20, 2, 1]
    assert np.isnan(sacct.tres_value(tres, "cpu").iloc[3])
    assert sacct.tres_value(tres, "gres/gpu").iloc[0] == 1
    assert np.isnan(sacct.tres_value(tres, "gres/gpu").iloc[1])
    mem = sacct.tres_mem_gib(tres)
    assert mem.iloc[:3].tolist() == pytest.approx([375.0, 4.0, 0.5])
    assert np.isnan(mem.iloc[3])


def test_tres_gpu_key_does_not_match_typed_gpu_entries():
    tres = pd.Series(["cpu=4,gres/gpu:a100_sxm4_80g=2,gres/gpu=2,mem=8G"], dtype="str")
    assert sacct.tres_value(tres, "gres/gpu").iloc[0] == 2


# --- classification ------------------------------------------------------------

def test_classify_job_kinds():
    jobs = [
        ("sys/dashboard/sys/bc_rstudio/CAMP", "/usr/bin/sbatch -J x", "1", "ondemand"),
        ("bash", "srun --pty bash", "2", "interactive"),
        ("interactive", "/usr/bin/salloc -p ncpu", "3", "interactive"),
        ("nf-NFCORE_RNASEQ_ALIGN_(S1)", "sbatch .command.run", "4", "nextflow"),
        ("other_name", "sbatch .command.run", "5", "nextflow"),
        ("3f2a9c", "sbatch --wrap python -m snakemake --snakefile x --wrapper-prefix y", "6", "snakemake"),
        ("flex", "sbatch --array=0-7 run.sh", "7_3", "array"),
        ("fix", "sbatch --parsable --wrap python fix.py", "8", "wrap"),
        ("plain", "sbatch plain.sh", "9", "batch"),
        ("nf-in-array", "sbatch .command.run", "10_1", "nextflow"),  # kind priority over array
    ]
    names, submits, ids, expected = (pd.Series(col, dtype="str") for col in zip(*jobs))

    result = sacct.classify(names, submits, ids)

    assert result["job_kind"].tolist() == expected.tolist()
    assert result["ondemand_app"].iloc[0] == "bc_rstudio"
    assert result["ondemand_app"].iloc[1:].isna().all()
    assert result["is_array"].tolist() == [i.endswith(("_3", "_1")) for i in ids]


# --- clean ---------------------------------------------------------------------

def _clean(rows, tmp_path):
    write_dump(tmp_path / "sacct_2026-11-01_2026-12-01.usv.gz", rows)
    raw, _ = sacct.read_collection(tmp_path)
    return sacct.clean(raw).set_index("job_id")


def test_clean_ondemand_gpu_job_with_steps(tmp_path):
    jobs = _clean([OOD_GPU_JOB, OOD_GPU_BATCH, OOD_GPU_EXTERN], tmp_path)

    assert list(jobs.index) == ["1001"]  # steps are folded into the job
    job = jobs.loc["1001"]
    assert job["job_kind"] == "ondemand" and job["ondemand_app"] == "bc_desktop"
    assert job["state"] == "CANCELLED"
    assert job["node_type"] == "A100"
    assert (job["req_cpus"], job["alloc_cpus"], job["reqcpus_field"]) == (10, 20, 20)
    assert (job["req_gpus"], job["alloc_gpus"]) == (1, 1)
    assert job["alloc_mem_gib"] == pytest.approx(375.0)
    assert job["used_cpu_s"] == pytest.approx(2.5 * 3600)  # 02:29:59.5 + 00:00.5
    assert job["max_rss_gib"] == pytest.approx(8.0)
    assert job["n_steps"] == 2
    assert job["start"] == pd.Timestamp("2026-11-02 09:05:00")
    assert job["elapsed_s"] == 86400 and job["timelimit_min"] == 6000


def test_clean_drops_identifying_free_text(tmp_path):
    jobs = _clean([OOD_GPU_JOB], tmp_path)
    for column in ("JobName", "WorkDir", "SubmitLine", "Group", "job_name", "workdir", "submit_line"):
        assert column not in jobs.columns


def test_clean_never_started_job(tmp_path):
    job = _clean([OOD_NEVER_STARTED], tmp_path).loc["1002"]

    assert job["state"] == "CANCELLED"
    assert pd.isna(job["start"])
    assert job["nodelist"] == ""
    assert job["node_type"] == "CPU"  # from the partition
    assert job["req_gpus"] == 0 and np.isnan(job["alloc_gpus"])  # no allocation at all
    assert np.isnan(job["used_cpu_s"]) and np.isnan(job["n_steps"])


def test_clean_without_steps_leaves_usage_unknown(tmp_path):
    # A -X collection: TotalCPU on the job row is 00:00:00 but means "not collected".
    jobs = _clean([batch_job("4001", "nf-X", "sbatch .command.run")], tmp_path)
    assert jobs[["used_cpu_s", "max_rss_gib", "n_steps"]].isna().all().all()
    assert jobs.loc["4001", "alloc_gpus"] == 0


def test_clean_caps_runaway_jobs_at_their_time_limit(tmp_path):
    # Still RUNNING in slurmdbd 30 days after start, with an 8-hour limit: the end was lost.
    runaway = batch_job("6001", "x", "sbatch x.sh", State="RUNNING", End="Unknown",
                        ElapsedRaw=str(30 * 86400), CPUTimeRAW=str(30 * 86400 * 6))
    running = batch_job("6002", "x", "sbatch x.sh", State="RUNNING", End="Unknown",
                        ElapsedRaw="3600", CPUTimeRAW=str(3600 * 6))
    jobs = _clean([runaway, running], tmp_path)
    r = jobs.loc["6001"]
    assert r["runaway"] and r["elapsed_s"] == 480 * 60 and r["cpu_time_alloc_s"] == 480 * 60 * 6
    assert r["end"] == pd.Timestamp("2026-11-09T18:34:03") + pd.Timedelta(minutes=480)
    ok = jobs.loc["6002"]
    assert not ok["runaway"] and ok["elapsed_s"] == 3600 and pd.isna(ok["end"])
    assert not jobs.loc[jobs.index.difference(["6001"]), "runaway"].any()


def test_clean_array_task(tmp_path):
    job = _clean([batch_job("5222", "flex", "sbatch --array=0-7 run.sh", jobid_display="5000_222")],
                 tmp_path).loc["5222"]
    assert job["is_array"] and job["array_job_id"] == "5000" and job["job_kind"] == "array"
