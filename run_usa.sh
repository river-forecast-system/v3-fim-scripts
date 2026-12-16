#!/bin/bash
CPUS=1  # compute.py runs every stage on one thread: a pass uses 60-90% of one core, the rest waiting on files
PASS1_MEM=${PASS1_MEM:-8g}
PASS2_MEM=${PASS2_MEM:-12g}
TIME="01:10:00"       # each tile's pass (pass 1 took up to 9 minutes, pass 2 up to 28)
TASK_TIME="01:25:00"  # each array task's, so that a task maps one tile
SCRIPTS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)  # this repository, wherever it was cloned
source "$SCRIPTS_DIR/config.sh"  # DEM_DIR, and every path compute.sh passes to compute.py

module load slurm-auto-array parallel
set -euo pipefail

# The FABDEM tile at <lat> N, <lon> W, in its 10x10 degree folder
dem_path() {
    local lat=$1 lon=$2 south west
    south=$(( lat / 10 * 10 ))
    west=$(( (lon + 9) / 10 * 10 ))
    printf "%s/N%02dW%03d-N%02dW%03d_FABDEM_V1-2/N%02dW%03d_FABDEM_V1-2.tif\n" \
        "$DEM_DIR" "$south" "$west" "$(( south + 10 ))" "$(( west - 10 ))" "$lat" "$lon"
}

# The tiles named, or every USA tile (the whole world would be: find "$DEM_DIR" -type f -name "*.tif" | sort)
candidates() {
    if (( $# )); then
        for tile in "$@"; do
            if [[ ! $tile =~ ^N([0-9]+)W([0-9]+)$ ]]; then
                echo "Not a tile name like N39W110: $tile" >&2
                exit 1
            fi
            dem_path "$(( 10#${BASH_REMATCH[1]} ))" "$(( 10#${BASH_REMATCH[2]} ))"
        done
    else
        for lat in $(seq 24 52); do
            for lon in $(seq 66 125); do
                dem_path "$lat" "$lon"
            done
        done
    fi
}

ARGFILE=$(mktemp)
trap 'rm -f "$ARGFILE"' EXIT
candidates "$@" | while read -r dem; do
    if [[ -f $dem ]]; then
        echo "$dem"
    elif (( $# )); then
        echo "No DEM $dem" >&2
    fi
done > "$ARGFILE"
echo "Found $(wc -l < "$ARGFILE") DEMs"
NAME=$( (( $# )) && echo tiles || echo usa )

# Submit one pass over every tile with this memory, and any further sbatch arguments, and print its job id
submit() {
    local pass=$1 mem=$2
    shift 2
    slurm-auto-array -n "$CPUS" --mem "$mem" -t "$TIME" -T "$CPUS,0,$mem,$TASK_TIME" -J "${NAME}_pass$pass" "$@" \
        -- "$SCRIPTS_DIR/compute.sh" "$pass" :::: "$ARGFILE" | awk '{print $NF}'
}

pass1=$(submit 1 "$PASS1_MEM")
# afterany: pass 2 maps every tile even if some fail pass 1; their neighbours' rivers then leave at normal depth
pass2=$(submit 2 "$PASS2_MEM" --dependency="afterany:$pass1")
echo "Pass 1: job $pass1. Pass 2: job $pass2, once all of pass 1 has finished."
