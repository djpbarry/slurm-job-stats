#!/usr/bin/env bash
# Dump SLURM accounting records (jobs and job steps, all users) with sacct,
# one gzipped pipe-separated file per time chunk.
#
# Read-only: only calls sacct. Chunks that already exist are skipped, so an
# interrupted run can be resumed by running the same command again.
#
# Usage:
#   collect_sacct.sh -s START -e END -o OUTDIR [-d DAYS] [-p SECONDS]
#
#   -s START    first day to collect, YYYY-MM-DD (inclusive, from 00:00:00)
#   -e END      day to stop at, YYYY-MM-DD (exclusive, up to 00:00:00)
#   -o OUTDIR   output directory (created if missing); keep it outside the repo
#   -d DAYS     chunk length in days (default 7)
#   -p SECONDS  pause between sacct queries, to go easy on slurmdbd (default 2)
#
# Example (one week, as a first test):
#   ./collect_sacct.sh -s 2026-11-01 -e 2026-11-08 -o /path/to/scratch/sacct_dumps
#
# Output per chunk: sacct_<start>_<end>.psv.gz, with a header row. Fields are
# separated by '|'. SubmitLine is the last field because it is free text that
# may itself contain '|'. Note that sacct returns every job that was running
# at any point in the chunk, so long jobs appear in more than one chunk; the
# Python parser deduplicates on JobIDRaw.

set -euo pipefail

FIELDS="JobIDRaw,JobID,User,Account,Group,Partition,QOS,JobName,State,ExitCode,\
Submit,Eligible,Start,End,ElapsedRaw,TimelimitRaw,NNodes,NodeList,ReqCPUS,\
AllocCPUS,ReqMem,ReqTRES,AllocTRES,CPUTimeRAW,TotalCPU,MaxRSS,TRESUsageInMax,\
WorkDir,SubmitLine"

usage() {
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0" >&2
    exit "${1:-1}"
}

START="" END="" OUTDIR="" DAYS=7 PAUSE=2
while getopts ":s:e:o:d:p:h" opt; do
    case "$opt" in
        s) START="$OPTARG" ;;
        e) END="$OPTARG" ;;
        o) OUTDIR="$OPTARG" ;;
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
[[ "$DAYS" =~ ^[1-9][0-9]*$ ]] || { echo "-d must be a positive whole number of days." >&2; exit 1; }
[[ "$PAUSE" =~ ^[0-9]+$ ]] || { echo "-p must be a whole number of seconds." >&2; exit 1; }
command -v sacct >/dev/null || { echo "sacct not found on PATH." >&2; exit 1; }

mkdir -p "$OUTDIR"

# Run metadata, appended so repeated or resumed runs are all recorded.
{
    echo "=== run started $(date '+%F %T %z') ==="
    echo "host:      $(hostname)"
    echo "sacct:     $(sacct --version)"
    echo "command:   $0 $*"
    echo "range:     $START to $END (exclusive), chunks of $DAYS days"
    echo "fields:    $FIELDS"
} >> "$OUTDIR/metadata.txt"

LOG="$OUTDIR/chunks.tsv"
[[ -f "$LOG" ]] || printf 'chunk_start\tchunk_end\trows\tbytes_gz\tseconds\n' > "$LOG"

chunk_start="$START"
first=1
while [[ "$chunk_start" < "$END" ]]; do
    chunk_end=$(date -d "$chunk_start + $DAYS days" +%F)
    [[ "$chunk_end" < "$END" ]] || chunk_end="$END"

    out="$OUTDIR/sacct_${chunk_start}_${chunk_end}.psv.gz"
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
        if sacct -a --parsable2 --delimiter='|' --noconvert \
                -S "${chunk_start}T00:00:00" -E "${chunk_end}T00:00:00" \
                -o "$FIELDS" | gzip > "$tmp"; then
            mv "$tmp" "$out"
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
