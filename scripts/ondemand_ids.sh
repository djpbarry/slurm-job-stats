#!/usr/bin/env bash
# List the job IDs of all OnDemand jobs in an all-jobs collection made by
# collect_sacct.sh (-n all), one JobIDRaw per line on stdout, sorted and
# without repeats. Feed the list to collect_sacct.sh -j to fetch those jobs
# with their steps, without another time-window query.
#
# OnDemand jobs are those whose JobName starts with sys/dashboard/sys/ or
# sys/dashboard/dev/ (the same rule as slurm_job_stats/sacct.py), so apps that
# have since been removed are included too.
#
# Read-only: reads the dump files, writes only to stdout and stderr.
#
# Usage:
#   ondemand_ids.sh DUMP_DIR [DUMP_DIR ...] > ids.txt
#
# A per-app count is printed to stderr as a check.

set -euo pipefail

usage() {
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0" >&2
    exit "${1:-1}"
}

[[ $# -ge 1 ]] || usage
[[ "$1" != "-h" && "$1" != "--help" ]] || usage 0

files=()
for dir in "$@"; do
    [[ -d "$dir" ]] || { echo "Not a directory: $dir" >&2; exit 1; }
    shopt -s nullglob
    found=("$dir"/sacct_*.usv.gz)
    shopt -u nullglob
    (( ${#found[@]} )) || { echo "No sacct_*.usv.gz files in $dir" >&2; exit 1; }
    files+=("${found[@]}")
done

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

for f in "${files[@]}"; do
    # Column positions come from each file's header. Records can span lines
    # (newlines in JobName or SubmitLine); continuation lines don't start with
    # a numeric JobIDRaw, so they are skipped. Step rows ("123.batch") are
    # skipped too, so the script also works on collections with steps.
    gzip -dc "$f" | awk -F '\037' -v file="$f" '
        NR == 1 {
            for (i = 1; i <= NF; i++) {
                if ($i == "JobIDRaw") id = i
                if ($i == "JobName") name = i
            }
            if (!id || !name) {
                print "No JobIDRaw/JobName columns in the header of " file > "/dev/stderr"
                exit 2
            }
            next
        }
        $id ~ /^[0-9]+$/ && $name ~ /^sys\/dashboard\/(sys|dev)\/[^\/]+/ {
            split($name, p, "/")
            print $id "\t" p[4]
        }
    ' >> "$tmp"
done

# One line per job (a job can appear in two chunks).
sort -u -k1,1n "$tmp" > "$tmp.u"
mv "$tmp.u" "$tmp"

{
    echo "OnDemand jobs by app:"
    cut -f2 "$tmp" | sort | uniq -c | sort -rn
    echo "total: $(wc -l < "$tmp") jobs"
} >&2

cut -f1 "$tmp"
