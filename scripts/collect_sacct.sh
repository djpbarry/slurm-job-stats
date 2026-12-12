#!/usr/bin/env bash
# Dump SLURM accounting records (all users) with sacct, as gzipped delimited
# text files. Two ways to choose the jobs:
#   - a time range (-s/-e), one file per time chunk. By default only OnDemand
#     jobs (job names listed in config/ondemand_apps.txt) are fetched, with
#     their job steps;
#   - a list of job IDs (-j), fetched in small batches, with their steps.
#     Much cheaper on slurmdbd than a time-window scan when the IDs are known,
#     e.g. from ondemand_ids.sh run on an all-jobs collection.
#
# Read-only: only calls sacct. Files that already exist are skipped, so an
# interrupted run can be resumed by running the same command again.
#
# Usage:
#   collect_sacct.sh -s START -e END -o OUTDIR [-n FILE|all] [-X] [-d DAYS] [-p SECONDS]
#   collect_sacct.sh -j IDS_FILE -o OUTDIR [-X] [-b BATCH] [-p SECONDS]
#
#   -s START    first day to collect, YYYY-MM-DD (inclusive, from 00:00:00)
#   -e END      day to stop at, YYYY-MM-DD (exclusive, up to 00:00:00)
#   -j FILE     file of job IDs (JobIDRaw, digits only), one per line, #
#               comments allowed; replaces -s/-e/-n/-d
#   -o OUTDIR   output directory (created if missing); keep it outside the repo
#   -n FILE     file of job names to fetch, matched exactly; one per line, #
#               comments allowed (default: config/ondemand_apps.txt next to
#               this script). Use "-n all" to fetch every job (very large).
#   -X          job-level rows only, no job steps (no MaxRSS/TotalCPU usage)
#   -d DAYS     split the range into chunks of DAYS days, at most 31 (default:
#               one chunk for the whole range, or 31-day chunks if the range is
#               longer, because slurmdbd here refuses queries spanning more than
#               MaxQueryTimeRange = 32 days). sacct holds a whole chunk in
#               memory, so use -d 7 for all jobs: a 31-day chunk of all jobs
#               needed more than 2 GB. Weekly chunks of all jobs took about
#               1-5 minutes each in 2026.
#   -b BATCH    with -j: job IDs per sacct call (default 50, at most 100). In a
#               test, 100 IDs took 0.07 s but 200 took 1 min 49 s: past some
#               list length slurmdbd scans the job table instead.
#   -p SECONDS  pause between sacct queries (with -j, between output files), to
#               go easy on slurmdbd (default 2)
#
# Examples:
#   ./collect_sacct.sh -s 2026-11-01 -e 2026-12-01 -o /path/outside/repo/ood_2026-11
#   ./collect_sacct.sh -s 2026-03-01 -e 2026-12-01 -n all -X -d 7 -o /path/all_2026
#   ./collect_sacct.sh -j ood_ids.txt -o /path/outside/repo/ood_2026
#
# Output: sacct_<start>_<end>.usv.gz per time chunk, or with -j
# sacct_ids_<first>_<last>.usv.gz per 1,000 job IDs (IDs sorted; each file is
# named after the first and last ID in its group). Each file has one header
# row. Fields are separated by the ASCII unit separator (0x1F), not '|': job
# names, paths and submit lines do contain '|' here. Free-text fields
# (SubmitLine, JobName) can also contain newlines, so one record may span
# several lines; the parser rejoins lines until a record has all its fields.
# To eyeball a file:
#   gzip -dc FILE | tr '\037' '|' | less -S
# sacct returns every job that was running at any point in a time chunk, so
# long jobs appear in more than one chunk; the Python parser deduplicates on
# JobIDRaw. An output directory holds one kind of collection only (same names
# or ID list, steps setting and fields): the script refuses to mix them.

set -euo pipefail

FIELDS="JobIDRaw,JobID,User,Account,Group,Partition,QOS,JobName,State,ExitCode,\
Submit,Eligible,Start,End,ElapsedRaw,TimelimitRaw,NNodes,NodeList,ReqCPUS,\
AllocCPUS,ReqMem,ReqTRES,AllocTRES,CPUTimeRAW,TotalCPU,MaxRSS,TRESUsageInMax,\
WorkDir,SubmitLine"
IDS_PER_FILE=1000

usage() {
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0" >&2
    exit "${1:-1}"
}

check_date() {
    # Must be YYYY-MM-DD and a real date; prints it normalised.
    [[ "$1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] && date -d "$1" +%F 2>/dev/null \
        || { echo "Not a valid YYYY-MM-DD date: $1" >&2; exit 1; }
}

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
START="" END="" OUTDIR="" DAYS="" PAUSE=2 STEPS=1 IDS_FILE="" BATCH="" NAMES_SET=0
NAMES_FILE="$SCRIPT_DIR/../config/ondemand_apps.txt"
while getopts ":s:e:o:n:d:p:j:b:Xh" opt; do
    case "$opt" in
        s) START="$OPTARG" ;;
        e) END="$OPTARG" ;;
        o) OUTDIR="$OPTARG" ;;
        n) NAMES_FILE="$OPTARG"; NAMES_SET=1 ;;
        X) STEPS=0 ;;
        d) DAYS="$OPTARG" ;;
        p) PAUSE="$OPTARG" ;;
        j) IDS_FILE="$OPTARG" ;;
        b) BATCH="$OPTARG" ;;
        h) usage 0 ;;
        :) echo "Option -$OPTARG needs a value." >&2; usage ;;
        *) echo "Unknown option -$OPTARG." >&2; usage ;;
    esac
done

[[ -n "$OUTDIR" ]] || usage
[[ "$PAUSE" =~ ^[0-9]+$ ]] || { echo "-p must be a whole number of seconds." >&2; exit 1; }

if [[ -n "$IDS_FILE" ]]; then
    [[ -z "$START$END$DAYS" ]] && (( ! NAMES_SET )) \
        || { echo "-j can't be combined with -s, -e, -d or -n." >&2; exit 1; }
    [[ -r "$IDS_FILE" ]] || { echo "Cannot read job-ID file: $IDS_FILE" >&2; exit 1; }
    BATCH=${BATCH:-50}
    [[ "$BATCH" =~ ^[1-9][0-9]*$ ]] && (( BATCH <= 100 )) \
        || { echo "-b must be a whole number from 1 to 100." >&2; exit 1; }
    # Job IDs: digits only, sorted, without repeats.
    IDS=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$IDS_FILE" | grep -v '^$' | sort -u) || true
    [[ -n "$IDS" ]] || { echo "No job IDs found in $IDS_FILE" >&2; exit 1; }
    bad=$(grep -v '^[0-9][0-9]*$' <<< "$IDS" | head -3 | paste -sd' ' -) || true
    [[ -z "$bad" ]] || { echo "Job IDs must be digits only (JobIDRaw); found e.g.: $bad" >&2; exit 1; }
    IDS=$(sort -n <<< "$IDS")
    N_IDS=$(wc -l <<< "$IDS")
    SELECTION="jobids=$N_IDS sha256=$(sha256sum <<< "$IDS" | cut -d' ' -f1)"
    RANGE_DESC="$N_IDS job IDs from $IDS_FILE, $BATCH per sacct call, $IDS_PER_FILE per file"
    NAMES_DESC="(selected by job ID)"
else
    [[ -n "$START" && -n "$END" ]] || usage
    [[ -z "$BATCH" ]] || { echo "-b only applies with -j." >&2; exit 1; }
    START=$(check_date "$START")
    END=$(check_date "$END")
    [[ "$START" < "$END" ]] || { echo "START ($START) must be before END ($END)." >&2; exit 1; }
    MAX_DAYS=31   # slurmdbd MaxQueryTimeRange is 32 days; keep a day's margin
    [[ -z "$DAYS" || "$DAYS" =~ ^[1-9][0-9]*$ ]] || { echo "-d must be a positive whole number of days." >&2; exit 1; }
    [[ -z "$DAYS" ]] || (( DAYS <= MAX_DAYS )) || { echo "-d must be at most $MAX_DAYS (slurmdbd MaxQueryTimeRange)." >&2; exit 1; }
    if [[ -z "$DAYS" ]] && (( ($(date -d "$END" +%s) - $(date -d "$START" +%s)) / 86400 > MAX_DAYS )); then
        DAYS=$MAX_DAYS
        echo "Range is longer than $MAX_DAYS days: using $MAX_DAYS-day chunks." >&2
    fi

    # Job-name filter: comma-separated list for sacct --name, or none.
    NAMES=""
    if [[ "$NAMES_FILE" != "all" ]]; then
        [[ -r "$NAMES_FILE" ]] || { echo "Cannot read job-name file: $NAMES_FILE" >&2; exit 1; }
        NAMES=$(sed -e 's/#.*//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$NAMES_FILE" \
                | grep -v '^$' | sort -u | paste -sd, -)
        [[ -n "$NAMES" ]] || { echo "No job names found in $NAMES_FILE" >&2; exit 1; }
        [[ "$NAMES" != *" "* ]] || { echo "Job names must not contain spaces ($NAMES_FILE)." >&2; exit 1; }
    fi
    SELECTION="names=${NAMES:-ALL}"
    RANGE_DESC="$START to $END (exclusive), $([[ -n "$DAYS" ]] && echo "chunks of $DAYS days" || echo "one chunk")"
    NAMES_DESC="${NAMES:-ALL (no filter)}"
fi
command -v sacct >/dev/null || { echo "sacct not found on PATH." >&2; exit 1; }

DELIM=$'\x1f'   # ASCII unit separator; '|' occurs inside job names here
SACCT_ARGS=(-a --parsable2 --delimiter="$DELIM" --noconvert -o "$FIELDS")
(( STEPS )) || SACCT_ARGS+=(-X)
[[ -z "${NAMES:-}" ]] || SACCT_ARGS+=(--name="$NAMES")

mkdir -p "$OUTDIR"

# Refuse to mix different kinds of collection in one directory, since files
# that already exist are skipped rather than re-fetched.
SIGNATURE="$SELECTION
steps=$STEPS
delimiter=0x1f
fields=$FIELDS"
if [[ -f "$OUTDIR/collection.conf" ]]; then
    if [[ "$(cat "$OUTDIR/collection.conf")" != "$SIGNATURE" ]]; then
        echo "$OUTDIR already holds a collection with different job names or IDs," >&2
        echo "steps setting or fields (see $OUTDIR/collection.conf). Use a new directory." >&2
        exit 1
    fi
else
    printf '%s\n' "$SIGNATURE" > "$OUTDIR/collection.conf"
fi

# Run metadata, appended so repeated or resumed runs are all recorded.
{
    echo "=== run started $(date '+%F %T %z') ==="
    echo "host:      $(hostname)"
    echo "sacct:     $(sacct --version)"
    echo "command:   $0 $*"
    echo "range:     $RANGE_DESC"
    echo "names:     $NAMES_DESC"
    echo "steps:     $( (( STEPS )) && echo yes || echo 'no (-X)')"
} >> "$OUTDIR/metadata.txt"

LOG="$OUTDIR/chunks.tsv"
[[ -f "$LOG" ]] || printf 'chunk_start\tchunk_end\trows\tbytes_gz\tseconds\n' > "$LOG"

# On Ctrl-C or kill, remove the half-written file.
tmp=""
trap '[[ -n "$tmp" ]] && rm -f "$tmp"; echo " interrupted." >&2; exit 130' INT TERM

first=1
EMPTY=0

# fetch OUT LABEL_START LABEL_END: run the queries in the function "query"
# into OUT via a temporary file, renamed only on success, so a failed or
# interrupted run never leaves a file that looks complete.
fetch() {
    local out=$1 from=$2 to=$3 t0 secs rows bytes
    if [[ -s "$out" ]]; then
        echo "skip  $from to $to (already have $(basename "$out"))" >&2
        return
    fi
    (( first )) || sleep "$PAUSE"
    first=0
    echo -n "fetch $from to $to ... " >&2
    tmp="$out.partial"
    t0=$(date +%s)
    if query | gzip > "$tmp"; then
        mv "$tmp" "$out"
        tmp=""
        secs=$(( $(date +%s) - t0 ))
        rows=$(( $(gzip -dc "$out" | wc -l) - 1 ))   # minus the header
        bytes=$(stat -c %s "$out")
        printf '%s\t%s\t%s\t%s\t%s\n' "$from" "$to" "$rows" "$bytes" "$secs" >> "$LOG"
        echo "$rows rows, $bytes bytes gzipped, ${secs}s" >&2
        if (( rows <= 0 )); then
            EMPTY=$((EMPTY + 1))
            echo "WARNING: no records for $from to $to. If that's wrong, delete $out and re-run." >&2
        fi
    else
        rm -f "$tmp"
        echo "FAILED" >&2
        echo "sacct failed for $from to $to; stopping. Re-run to resume." >&2
        exit 1
    fi
}

if [[ -n "$IDS_FILE" ]]; then
    # Groups of IDS_PER_FILE IDs, one output file each; within a group, one
    # sacct call per BATCH IDs, with the header row from the first call only.
    mapfile -t ALL_IDS <<< "$IDS"
    for (( g = 0; g < N_IDS; g += IDS_PER_FILE )); do
        group=("${ALL_IDS[@]:g:IDS_PER_FILE}")
        query() {
            local b ids header=()
            for (( b = 0; b < ${#group[@]}; b += BATCH )); do
                ids=$(IFS=,; echo "${group[*]:b:BATCH}")
                (( b == 0 )) || { header=(--noheader); sleep 0.2; }
                sacct "${SACCT_ARGS[@]}" "${header[@]}" -j "$ids" || return 1
            done
        }
        fetch "$OUTDIR/sacct_ids_${group[0]}_${group[-1]}.usv.gz" "${group[0]}" "${group[-1]}"
    done
else
    chunk_start="$START"
    while [[ "$chunk_start" < "$END" ]]; do
        chunk_end="$END"
        if [[ -n "$DAYS" ]]; then
            chunk_end=$(date -d "$chunk_start + $DAYS days" +%F)
            [[ "$chunk_end" < "$END" ]] || chunk_end="$END"
        fi
        query() {
            sacct "${SACCT_ARGS[@]}" -S "${chunk_start}T00:00:00" -E "${chunk_end}T00:00:00"
        }
        fetch "$OUTDIR/sacct_${chunk_start}_${chunk_end}.usv.gz" "$chunk_start" "$chunk_end"
        chunk_start="$chunk_end"
    done
fi

(( EMPTY == 0 )) || echo "WARNING: $EMPTY file(s) had no records (see above)." >&2
echo "Done. Per-file timings and sizes: $LOG" >&2
