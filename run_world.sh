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

# The tiles named (e.g. N39W110, S10E020), each found in whichever 10x10 degree folder holds it, or every tile in
# DEM_DIR: the whole world
candidates() {
    if (( $# )); then
        for tile in "$@"; do
            if [[ ! $tile =~ ^([NS])([0-9]+)([EW])([0-9]+)$ ]]; then
                echo "Not a tile name like N39W110 or S10E020: $tile" >&2
                exit 1
            fi
            name=$(printf "%s%02d%s%03d" "${BASH_REMATCH[1]}" "$(( 10#${BASH_REMATCH[2]} ))" "${BASH_REMATCH[3]}" \
                "$(( 10#${BASH_REMATCH[4]} ))")
            dems=("$DEM_DIR"/*/"${name}_FABDEM_V1-2.tif")
            echo "${dems[0]}"
        done
    else
        find "$DEM_DIR" -mindepth 2 -maxdepth 2 -name "*_FABDEM_V1-2.tif" | sort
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
TILES=$(wc -l < "$ARGFILE")
echo "Found $TILES DEMs"
NAME=$( (( $# )) && echo tiles || echo world )
# SLURM takes at most 5000 tasks in a job array, so with more tiles than that each array task maps several at once, each
# on a core and with the memory of its own: the world's 17,340 tiles go 4 to a task, on 4 cores. (Left to itself,
# slurm-auto-array would instead pack them into 4 tasks of 72 cores and 3 days each.)
PER_TASK=$(( (TILES + 4999) / 5000 ))

# Submit one pass over every tile with this memory (in g), and any further sbatch arguments, and print its job id
submit() {
    local pass=$1 mem=$2
    shift 2
    local task_size="$(( CPUS * PER_TASK )),0,$(( ${mem%[gG]} * PER_TASK ))g,$TASK_TIME"
    slurm-auto-array -n "$CPUS" --mem "$mem" -t "$TIME" -T "$task_size" -J "${NAME}_pass$pass" "$@" \
        -- "$SCRIPTS_DIR/compute.sh" "$pass" :::: "$ARGFILE" | awk '{print $NF}'
}

pass1=$(submit 1 "$PASS1_MEM")
# afterany: pass 2 maps every tile even if some fail pass 1; their neighbours' rivers then leave at normal depth
pass2=$(submit 2 "$PASS2_MEM" --dependency="afterany:$pass1")
echo "Pass 1: job $pass1. Pass 2: job $pass2, once all of pass 1 has finished."
