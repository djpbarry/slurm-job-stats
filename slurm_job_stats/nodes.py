"""Node lists and node types (config/node_types.toml)."""

from __future__ import annotations

import re
import tomllib
from functools import cache
from pathlib import Path

import pandas as pd

CONFIG = Path(__file__).resolve().parent.parent / "config" / "node_types.toml"


@cache
def load_config(path: Path = CONFIG) -> dict:
    """Read the prefix -> type and partition -> type tables."""
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def _split_top_level(nodelist: str) -> list[str]:
    """Split on commas that are not inside [...]: 'cn[1,2],ga100' -> ['cn[1,2]', 'ga100']."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(nodelist):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(nodelist[start:i])
            start = i + 1
    parts.append(nodelist[start:])
    return [p for p in parts if p]


def expand_nodelist(nodelist: str) -> list[str]:
    """Expand a SLURM host list, e.g. 'cn[009-011,020],ga124' -> cn009, cn010, cn011, cn020, ga124.

    Zero padding is kept from the lower bound of each range. 'None assigned'
    and '' give an empty list.
    """
    if not nodelist or nodelist == "None assigned":
        return []
    nodes = []
    for item in _split_top_level(nodelist):
        m = re.fullmatch(r"([^\[]*)\[([^\]]*)\](.*)", item)
        if not m:
            nodes.append(item)
            continue
        prefix, ranges, suffix = m.groups()
        for rng in ranges.split(","):
            lo, _, hi = rng.partition("-")
            if not hi:
                nodes.append(f"{prefix}{lo}{suffix}")
                continue
            width = len(lo)
            nodes.extend(f"{prefix}{i:0{width}d}{suffix}" for i in range(int(lo), int(hi) + 1))
    return nodes


def node_type(nodelist: pd.Series, partition: pd.Series, config: dict | None = None) -> pd.Series:
    """Node type of each job, from the prefix of its first node.

    Jobs without nodes fall back to their (first) partition, then 'Unknown'.
    A job spanning several node types gets the type of its first node.
    """
    config = config or load_config()
    by_prefix = nodelist.str.extract(r"^([a-z]+)", expand=False).map(config["prefix"])
    by_partition = partition.str.split(",").str[0].map(config["partition"])
    return by_prefix.fillna(by_partition).fillna("Unknown")
