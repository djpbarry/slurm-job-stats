import pandas as pd
import pytest

from slurm_job_stats.nodes import expand_nodelist, load_config, node_type


@pytest.mark.parametrize("nodelist, expected", [
    ("ga124", ["ga124"]),
    ("cn[001-003,007]", ["cn001", "cn002", "cn003", "cn007"]),
    ("cn[09-11]", ["cn09", "cn10", "cn11"]),
    ("ga[100-101],gh105", ["ga100", "ga101", "gh105"]),
    ("gh[105,107],cn[020-021]", ["gh105", "gh107", "cn020", "cn021"]),
    ("None assigned", []),
    ("", []),
])
def test_expand_nodelist(nodelist, expected):
    assert expand_nodelist(nodelist) == expected


def test_node_type_from_prefix_then_partition():
    nodelists = pd.Series(["ga124", "cn[001-002]", "hn000", "gl410", "", "", "xx01"], dtype="str")
    partitions = pd.Series(["ga100", "ncpu", "nhmem", "vis", "gh100", "ga100,gl40", "mystery"], dtype="str")
    assert node_type(nodelists, partitions).tolist() == [
        "A100", "CPU", "High-memory", "L40", "H100", "A100", "Unknown"]


def test_config_covers_every_partition_seen_in_sinfo():
    config = load_config()
    assert set(config["partition"]) == {"ncpu", "nint", "nhmem", "ga100", "gh100", "gl40", "vis"}
