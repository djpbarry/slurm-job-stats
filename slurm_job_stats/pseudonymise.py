"""Replace usernames and account names with stable pseudonyms.

Pseudonyms are a keyed hash (HMAC-SHA256) of the lower-cased value, with a
secret salt kept outside git (default data/salt.key, which is gitignored).
The same salt must be used for SLURM and PPMS data so that joins still work
on the pseudonyms. Anyone with the salt and a list of candidate usernames can
reverse them, so keep the salt as private as the raw data.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

import pandas as pd

PERSONAL_COLUMNS = {"user": "user", "account": "account"}  # column -> pseudonym kind


def load_or_create_salt(path: Path) -> bytes:
    """Read the salt, creating a new random one if the file doesn't exist yet."""
    path = Path(path)
    if path.exists():
        key = path.read_text(encoding="ascii").strip()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_hex(32)
        path.write_text(key + "\n", encoding="ascii")
    if len(key) < 32:
        raise ValueError(f"Salt in {path} is too short; delete it to create a new one.")
    return key.encode("ascii")


def pseudonym(value: str, kind: str, key: bytes) -> str:
    """16-hex-character pseudonym. `kind` ('user', 'account') keeps the namespaces apart."""
    message = f"{kind}:{value.strip().lower()}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:16]


def pseudonymise_series(values: pd.Series, kind: str, key: bytes) -> pd.Series:
    """Pseudonymise each distinct value once; empty values become missing."""
    mapping = {v: pseudonym(v, kind, key) for v in values.dropna().unique() if str(v).strip()}
    return values.map(mapping)


def pseudonymise_jobs(jobs: pd.DataFrame, key: bytes) -> pd.DataFrame:
    """Copy of `jobs` with the user and account columns pseudonymised."""
    out = jobs.copy()
    for column, kind in PERSONAL_COLUMNS.items():
        out[column] = pseudonymise_series(out[column], kind, key)
    return out
