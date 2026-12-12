"""Read PPMS "Detailed list of sessions" exports and match PPMS users to SLURM users.

PPMS has no login IDs: `User` is "Surname Firstname" and `Group` names the lab
(e.g. `TurnerJ`, `TurnerJ(UCL)` for a partner-institution member). Crick
usernames are the first 6 letters of the surname plus the first initial, with
digits added when that's taken (`zhangw1`). A PPMS user is matched to a SLURM
username only when exactly one candidate username ran jobs under the account
of the user's PPMS lab. Everything else stays lab-level only, and is listed in
a private report so mismatches can be fixed in an overrides file.

The overrides file and the report hold real names: keep them in data/
(gitignored) and never commit them.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pandas as pd

from .pseudonymise import pseudonymise_series

SYSTEMS_CONFIG = Path(__file__).resolve().parent.parent / "config" / "ppms_systems.toml"

# Export column -> our name. The first column has a blank header and holds the session ID.
COLUMNS = {
    "Date": "date",
    "Hour": "hour",
    "Length booked": "booked_min",
    "Length used": "used_min",
    "System": "system",
    "User": "ppms_name",
    "Group": "group",
    "Affilation": "affiliation",  # sic: PPMS spells it this way
}
USERNAME_STEM_LENGTH = 6
ACCEPTED = {"override", "matched"}


@dataclass
class ReadStats:
    files: int = 0
    rows: int = 0
    non_session_rows: int = 0  # title/footer lines, e.g. the 15,000-row cap notice
    duplicate_sessions: int = 0
    capped_files: int = 0  # files with exactly 15,000 sessions: probably truncated


def read_export(path: Path) -> tuple[pd.DataFrame, int]:
    """One export as strings, session rows only. Returns (frame, rows dropped)."""
    df = pd.read_csv(path, encoding="utf-8-sig", skiprows=1, dtype=str, keep_default_na=False)
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"{path}: not a PPMS detailed session list (missing {missing}); "
                         f"columns are {list(df.columns)}")
    df = df.rename(columns={df.columns[0]: "session_id", **COLUMNS})
    is_session = df["session_id"].str.strip().str.fullmatch(r"\d+")
    return df.loc[is_session, ["session_id", *COLUMNS.values()]], int((~is_session).sum())


def read_exports(paths: list[Path]) -> tuple[pd.DataFrame, ReadStats]:
    """Several exports, de-duplicated on session ID."""
    stats, frames = ReadStats(), []
    for path in paths:
        df, dropped = read_export(path)
        stats.files += 1
        stats.rows += len(df)
        stats.non_session_rows += dropped
        stats.capped_files += len(df) == 15_000
        frames.append(df)
    if not frames:
        raise FileNotFoundError("No PPMS exports given")
    raw = pd.concat(frames, ignore_index=True)
    before = len(raw)
    raw = raw.drop_duplicates("session_id", keep="last")
    stats.duplicate_sessions = before - len(raw)
    return raw, stats


@cache
def load_analysis_systems(path: Path = SYSTEMS_CONFIG) -> frozenset[str]:
    with open(path, "rb") as f:
        return frozenset(tomllib.load(f)["analysis"]["systems"])


def clean(raw: pd.DataFrame, analysis_systems: frozenset[str] | None = None) -> pd.DataFrame:
    """Typed session table. Still holds `ppms_name` and `group`: pseudonymise before saving."""
    if analysis_systems is None:
        analysis_systems = load_analysis_systems()
    out = pd.DataFrame({"session_id": raw["session_id"].astype("int64")})
    # PPMS writes times past midnight as 24:xx (seen: 24:00, 24:15), so add the
    # hour to the date rather than parsing "H:MM" as a clock time.
    hm = raw["hour"].str.extract(r"^\s*(\d{1,2}):(\d\d)\s*$").astype("float64")
    if hm.isna().any().any():
        bad = raw.loc[hm.isna().any(axis=1), "hour"].iloc[0]
        raise ValueError(f"PPMS 'Hour' not in H:MM form: {bad!r}")
    out["start"] = (pd.to_datetime(raw["date"], format="%d/%m/%Y")
                    + pd.to_timedelta(hm[0] * 60 + hm[1], unit="min"))
    out["booked_min"] = pd.to_numeric(raw["booked_min"], errors="coerce")
    out["used_min"] = pd.to_numeric(raw["used_min"], errors="coerce")
    # Actual use only (decided 2026-12-12): booked time isn't a measure of use,
    # and 18 systems never record use at all. Sessions with no use are kept here
    # but left out of the analysis (see report.build).
    out["minutes"] = out["used_min"]
    out["end"] = out["start"] + pd.to_timedelta(out["minutes"], unit="min")
    out["system"] = raw["system"]
    out["system_kind"] = raw["system"].map(lambda s: "analysis" if s in analysis_systems else "acquisition")
    out["external"] = raw["affiliation"].str.strip().eq("EXT")
    out["institution"] = raw["group"].str.extract(r"\(([^)]*)\)\s*$", expand=False)
    out["ppms_name"] = raw["ppms_name"].str.strip()
    out["group"] = raw["group"].str.strip()
    return out.reset_index(drop=True)


# --- matching -------------------------------------------------------------

def _ascii_lower(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def lab_account(group: str) -> str | None:
    """PPMS Group -> SLURM account: `TurnerJ(UCL)` and `Turner-SmithJ` -> `u_turnerj`, `u_turnersmithj`."""
    base = re.sub(r"\([^)]*\)\s*$", "", group)
    base = re.sub(r"[^a-z0-9]", "", _ascii_lower(base))
    return f"u_{base}" if base else None


def name_words(name: str) -> list[str]:
    """'Núñez-García O'Brien Ana' -> ['nunezgarcia', 'obrien', 'ana']: hyphens and apostrophes join."""
    text = re.sub(r"[-'’`]", "", _ascii_lower(name))
    return re.sub(r"[^a-z\s]", " ", text).split()


def normalised_name(name: str) -> str:
    return " ".join(name_words(name))


def username_stems(name: str, length: int = USERNAME_STEM_LENGTH) -> set[str]:
    """Candidate username stems for 'Surname Firstname', trying every split of a multi-word name."""
    words = name_words(name)
    return {"".join(words[:k])[:length] + words[k][0] for k in range(1, len(words))}


def username_stem(username: str) -> str:
    """'zhangw1' -> 'zhangw'."""
    return re.sub(r"\d+$", "", username.strip().lower())


def load_overrides(path: Path | None) -> dict[str, dict[str, str]]:
    """Private overrides: [groups] PPMS Group -> account, [users] PPMS name -> username ('' = none)."""
    if path is None or not Path(path).exists():
        return {"groups": {}, "users": {}}
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return {"groups": dict(data.get("groups", {})),
            "users": {normalised_name(k): v.strip().lower() for k, v in data.get("users", {}).items()}}


def match_users(pairs: pd.DataFrame, slurm_users: pd.DataFrame,
                overrides: dict[str, dict[str, str]] | None = None) -> pd.DataFrame:
    """Match each (ppms_name, group) pair to a SLURM username.

    `slurm_users` has columns user, account (one row per pair seen in sacct).
    Returns the pairs with lab_account, lab_in_slurm, status, username, candidates.
    Status: override, matched (accepted); name_only (one candidate, lab not
    confirmed), ambiguous, no_candidate, no_name (not accepted).
    """
    overrides = overrides or {"groups": {}, "users": {}}
    users = slurm_users.assign(user=slurm_users["user"].str.strip().str.lower(),
                               account=slurm_users["account"].str.strip().str.lower())
    users = users[users["user"] != ""]
    accounts_of = users.groupby("user")["account"].agg(set).to_dict()
    by_stem: dict[str, set[str]] = defaultdict(set)
    for user in accounts_of:
        by_stem[username_stem(user)].add(user)
    known_accounts = set(users["account"])

    rows = []
    for name, group in pairs[["ppms_name", "group"]].drop_duplicates().itertuples(index=False):
        lab = overrides["groups"].get(group) or lab_account(group)
        candidates = sorted(set().union(*(by_stem.get(s, set()) for s in username_stems(name))))
        in_lab = [c for c in candidates if lab in accounts_of[c]]
        override = overrides["users"].get(normalised_name(name))
        if override is not None:
            status, username = ("override", override) if override else ("no_candidate", None)
        elif not name_words(name):
            status, username = "no_name", None
        elif len(in_lab) == 1:
            status, username = "matched", in_lab[0]
        elif len(in_lab) > 1 or len(candidates) > 1:
            status, username = "ambiguous", None
        elif len(candidates) == 1:
            status, username = "name_only", None
        else:
            status, username = "no_candidate", None
        rows.append({"ppms_name": name, "group": group, "lab_account": lab,
                     "lab_in_slurm": lab in known_accounts, "status": status,
                     "username": username, "candidates": ";".join(candidates)})
    return pd.DataFrame(rows)


def pseudonymise_sessions(sessions: pd.DataFrame, matches: pd.DataFrame, key: bytes) -> pd.DataFrame:
    """Attach matches and replace names with pseudonyms that join with the SLURM table.

    user: SLURM-user pseudonym for accepted matches, else missing.
    account: SLURM-account pseudonym of the PPMS lab.
    ppms_user: pseudonym of the normalised PPMS name, so unmatched users can still be counted.
    """
    m = matches.assign(username=matches["username"].where(matches["status"].isin(ACCEPTED)))
    out = sessions.merge(m[["ppms_name", "group", "lab_account", "lab_in_slurm", "status", "username"]],
                         on=["ppms_name", "group"], how="left", validate="many_to_one")
    out["user"] = pseudonymise_series(out["username"], "user", key)
    out["account"] = pseudonymise_series(out["lab_account"], "account", key)
    out["ppms_user"] = pseudonymise_series(out["ppms_name"].map(normalised_name), "ppms_user", key)
    out = out.rename(columns={"status": "match_status"})
    return out.drop(columns=["ppms_name", "group", "lab_account", "username"])
