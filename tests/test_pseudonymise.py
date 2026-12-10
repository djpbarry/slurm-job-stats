import pandas as pd
import pytest

from slurm_job_stats.pseudonymise import (load_or_create_salt, pseudonym, pseudonymise_jobs,
                                          pseudonymise_series)

KEY = b"0" * 64


def test_pseudonym_is_stable_and_case_insensitive():
    assert pseudonym("testuser1", "user", KEY) == pseudonym(" TestUser1 ", "user", KEY)
    assert len(pseudonym("testuser1", "user", KEY)) == 16


def test_pseudonym_depends_on_salt_and_kind():
    assert pseudonym("testuser1", "user", KEY) != pseudonym("testuser1", "user", b"1" * 64)
    assert pseudonym("labone", "user", KEY) != pseudonym("labone", "account", KEY)


def test_series_keeps_blanks_missing():
    out = pseudonymise_series(pd.Series(["a", "", None, "a"], dtype="str"), "user", KEY)
    assert out.iloc[0] == out.iloc[3]
    assert out.iloc[1:3].isna().all()


def test_jobs_lose_real_names():
    jobs = pd.DataFrame({"user": ["testuser1"], "account": ["u_labone"], "job_id": ["1"]})
    out = pseudonymise_jobs(jobs, KEY)
    assert "testuser1" not in out.to_string() and "labone" not in out.to_string()
    assert jobs["user"].iloc[0] == "testuser1"  # input untouched


def test_salt_created_once_then_reused(tmp_path):
    path = tmp_path / "sub" / "salt.key"
    first = load_or_create_salt(path)
    assert len(first) == 64 and path.exists()
    assert load_or_create_salt(path) == first


def test_short_salt_rejected(tmp_path):
    path = tmp_path / "salt.key"
    path.write_text("abc")
    with pytest.raises(ValueError):
        load_or_create_salt(path)
