#!/usr/bin/env bash
# Dump SLURM accounting records (all users) with sacct, one gzipped
# delimited text file per time chunk. By default only OnDemand jobs (job names
# listed in config/ondemand_apps.txt) are fetched, with their job steps.
#
# Read-only: only calls sacct. Chunks that already exist are skipped, so an
# interrupted run can be resumed by running the same command again.
#
# Usage:
#   collect_sacct.sh -s START -e END -o OUTDIR [-n FILE|all] [-X] [-d DAYS] [-p SECONDS]
#
#   -s START    first day to collect, YYYY-MM-DD (inclusive, from 00:00:00)
#   -e END      day to stop at, YYYY-MM-DD (exclusive, up to 00:00:00)
#   -o OUTDIR   output directory (created if missing); keep it outside the repo
#   -n FILE     file of job names to fetch, matched exactly; one per line, #
#               comments allowed (default: config/ondemand_apps.txt next to
#               this script). Use "-n all" to fetch every job (very large).
#   -X          job-level rows only, no job steps (no MaxRSS/TotalCPU usage)
#   -d DAYS     split the range into chunks of DAYS days, at most 31 (default:
#               one chunk for the whole range, or 31-day chunks if the range is
#               longer, because slurmdbd here refuses queries spanning more than
#               MaxQueryTimeRange = 32 days). Splitting costs more: slurmdbd's
#               query time depends on how far back a chunk's start is from
#               today, not on its length, so every chunk pays roughly the
#               cost of a query from its start to now. Only split for
#               resumability on very large ranges.
#   -p SECONDS  pause between sacct queries, to go easy on slurmdbd (default 2)
#
# Example (OnDemand jobs for November 2026):
#   ./collect_sacct.sh -s 2026-11-01 -e 2026-12-01 -o /path/outside/repo/ood_2026-11
#
# Output per chunk: sacct_<start>_<end>.usv.gz, with a header row. Fields are
# separated by the ASCII unit separator (0x1F), not '|': job names, paths and
# submit lines do contain '|' here. Free-text fields (SubmitLine, JobName) can
# also contain newlines, so one record may span several lines; the parser
# rejoins lines until a record has all its fields. To eyeball a file:
#   gzip -dc FILE | tr '\037' '|' | less -S
# sacct returns every job that was running at any
# point in the chunk, so long jobs appear in more than one chunk; the Python
# parser deduplicates on JobIDRaw. An output directory holds one kind of
# collection only (same names, steps setting and fields): the script refuses
# to mix them.

set -euo pipefail

FIELDS="JobIDRaw,JobID,User,Account,Group,Partition,QOS,JobName,State,ExitCode,\
Submit,Eligible,Start,End,ElapsedRaw,TimelimitRaw,NNodes,NodeList,ReqCPUS,\
AllocCPUS,ReqMem,ReqTRES,AllocTRES,CPUTimeRAW,TotalCPU,MaxRSS,TRESUsageInMax,\
WorkDir,SubmitLine"

usage() {
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0" >&2
    exit "${1:-1}"
}

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
START="" END="" OUTDIR="" DAYS="" PAUSE=2 STEPS=1
NAMES_FILE="$SCRIPT_DIR/../config/ondemand_apps.txt"
while getopts ":s:e:o:n:d:p:Xh" opt; do
    case "$opt" in
        s) START="$OPTARG" ;;
        e) END="$OPTARG" ;;
        o) OUTDIR="$OPTARG" ;;
        n) NAMES_FILE="$OPTARG" ;;
        X) STEPS=0 ;;
        d) DAYS="$OPTARG" ;;
        p) PAUSE="$OPTARG" ;;
        h) usage 0 ;;
        :) echo "Option -$OPTARG needs a value." >&2; usage ;;
        *) echo "Unknown option -$OPTARG." >&2; usage ;;
    esac
done

[[ -n "$START" && -n "$END" && -n "$OUTDIR" ]] || usage

check_date() {
    # Must be YYYY-MM-DD and a real date; prints it normalised.
    [[ "$1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] && date -d "$1" +%F 2>/dev/null \
        || { echo "Not a valid YYYY-MM-DD date: $1" >&2; exit 1; }
}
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
[[ "$PAUSE" =~ ^[0-9]+$ ]] || { echo "-p must be a whole number of seconds." >&2; exit 1; }
command -v sacct >/dev/null || { echo "sacct not found on PATH." >&2; exit 1; }

# Job-name filter: comma-separated list for sacct --name, or none.
NAMES=""
if [[ "$NAMES_FILE" != "all" ]]; then
    [[ -r "$NAMES_FILE" ]] || { echo "Cannot read job-name file: $NAMES_FILE" >&2; exit 1; }
    NAMES=$(sed -e 's/#.*//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$NAMES_FILE" \
            | grep -v '^$' | sort -u | paste -sd, -)
    [[ -n "$NAMES" ]] || { echo "No job names found in $NAMES_FILE" >&2; exit 1; }
    [[ "$NAMES" != *" "* ]] || { echo "Job names must not contain spaces ($NAMES_FILE)." >&2; exit 1; }
fi

DELIM=$'\x1f'   # ASCII unit separator; '|' occurs inside job names here
SACCT_ARGS=(-a --parsable2 --delimiter="$DELIM" --noconvert -o "$FIELDS")
(( STEPS )) || SACCT_ARGS+=(-X)
[[ -z "$NAMES" ]] || SACCT_ARGS+=(--name="$NAMES")

mkdir -p "$OUTDIR"

# Refuse to mix different kinds of collection in one directory, since chunks
# that already exist are skipped rather than re-fetched.
SIGNATURE="names=${NAMES:-ALL}
steps=$STEPS
delimiter=0x1f
fields=$FIELDS"
if [[ -f "$OUTDIR/collection.conf" ]]; then
    if [[ "$(cat "$OUTDIR/collection.conf")" != "$SIGNATURE" ]]; then
        echo "$OUTDIR already holds a collection with different job names, steps" >&2
        echo "setting or fields (see $OUTDIR/collection.conf). Use a new directory." >&2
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
    echo "range:     $START to $END (exclusive), $([[ -n "$DAYS" ]] && echo "chunks of $DAYS days" || echo "one chunk")"
    echo "names:     ${NAMES:-ALL (no filter)}"
    echo "steps:     $( (( STEPS )) && echo yes || echo 'no (-X)')"
} >> "$OUTDIR/metadata.txt"

LOG="$OUTDIR/chunks.tsv"
[[ -f "$LOG" ]] || printf 'chunk_start\tchunk_end\trows\tbytes_gz\tseconds\n' > "$LOG"

# On Ctrl-C or kill, remove the half-written chunk.
tmp=""
trap '[[ -n "$tmp" ]] && rm -f "$tmp"; echo " interrupted." >&2; exit 130' INT TERM

chunk_start="$START"
first=1
while [[ "$chunk_start" < "$END" ]]; do
    chunk_end="$END"
    if [[ -n "$DAYS" ]]; then
        chunk_end=$(date -d "$chunk_start + $DAYS days" +%F)
        [[ "$chunk_end" < "$END" ]] || chunk_end="$END"
    fi

    out="$OUTDIR/sacct_${chunk_start}_${chunk_end}.usv.gz"
    if [[ -s "$out" ]]; then
        echo "skip  $chunk_start to $chunk_end (already have $(basename "$out"))" >&2
    else
        (( first )) || sleep "$PAUSE"
        first=0
        echo -n "fetch $chunk_start to $chunk_end ... " >&2
        tmp="$out.partial"
        t0=$(date +%s)
        # Write to a temporary name and rename only on success, so a failed or
        # interrupted query never leaves a chunk that looks complete.
        if sacct "${SACCT_ARGS[@]}" -S "${chunk_start}T00:00:00" -E "${chunk_end}T00:00:00" \
                | gzip > "$tmp"; then
            mv "$tmp" "$out"
            tmp=""
            secs=$(( $(date +%s) - t0 ))
            rows=$(( $(gzip -dc "$out" | wc -l) - 1 ))   # minus the header
            bytes=$(stat -c %s "$out")
            printf '%s\t%s\t%s\t%s\t%s\n' "$chunk_start" "$chunk_end" "$rows" "$bytes" "$secs" >> "$LOG"
            echo "$rows rows, $bytes bytes gzipped, ${secs}s" >&2
        else
            rm -f "$tmp"
            echo "FAILED" >&2
            echo "sacct failed for $chunk_start to $chunk_end; stopping. Re-run to resume." >&2
            exit 1
        fi
    fi
    chunk_start="$chunk_end"
done

echo "Done. Per-chunk timings and sizes: $LOG" >&2
