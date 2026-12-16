#!/bin/bash
# Run one pass of compute.py on one DEM tile: ./compute.sh <pass> <dem.tif>. Run by run_usa.sh or run_world.sh:
# pass 1 on every tile, then pass 2 (see compute.py).
#
# Its settings are in config.sh 
# In braces, so that bash reads all of it before running any: a run's tasks aren't broken by editing it
{
set -euo pipefail
umask 002  # what it writes, the group can change: anyone in it can rerun a tile, or leave compiled code (see below)
source "$(dirname "${BASH_SOURCE[0]}")/config.sh"

module purge
module load miniforge3 http_proxy
conda activate flood

PASS=$1
DEM=$2

# numba's compiled code, 2 minutes of a pass to compile. Tasks on many nodes compiling into the packages' own cache at
# once, over NFS, break it ("Stale file handle", or a function loaded with another's code), so each task compiles into
# a cache of its own on the node's disk. It starts as a copy of the fullest one left in NUMBA_CACHES for this pass,
# this CPU and these versions of the packages, and the task leaves its own there if it ends fuller.
packages=$(python -c "import importlib.util as u; print(*(u.find_spec(p).submodule_search_locations[0] for p in ('arc', 'curve2flood', 'nencarta')))")
cpu=$(grep -m2 -E '^(model name|flags)\s*:' /proc/cpuinfo | sha1sum | cut -c1-10)
code=$(find $packages -name '*.py' -printf '%p %T@ %s\n' | sort | sha1sum | cut -c1-10)
caches="$NUMBA_CACHES/pass$PASS-$cpu-$code"
fullest() { { ls "$caches" 2>/dev/null || true; } | sort | tail -1; }  # each named <compiled, 6 digits>-<task>
export NUMBA_CACHE_DIR=$(mktemp -d "${TMPDIR:-/tmp}/numba.XXXXXX")
trap 'rm -rf "$NUMBA_CACHE_DIR"' EXIT
seed=$(fullest)
if [[ -n $seed ]] && ! cp -r "$caches/$seed/." "$NUMBA_CACHE_DIR"; then
    find "$NUMBA_CACHE_DIR" -mindepth 1 -delete  # a file copied in part would be loaded: compile everything instead
fi

python "$(dirname "${BASH_SOURCE[0]}")/compute.py" \
    --pass "$PASS" \
    --dem "$DEM" \
    --dem-dir "$DEM_DIR" \
    --landcover-dir "$LANDCOVER_DIR" \
    --streamlines-dir "$STREAMLINES_DIR" \
    --lakes "$LAKES" \
    --ocean "$OCEAN" \
    --n-file "$N_FILE" \
    ${RETURN_PERIOD_FILE:+--return-period-file "$RETURN_PERIOD_FILE"} \
    ${RETURN_PERIOD_VARIABLE:+--return-period-variable "$RETURN_PERIOD_VARIABLE"} \
    ${FDC_FILE:+--fdc-file "$FDC_FILE"} \
    ${FDC_VARIABLE:+--fdc-variable "$FDC_VARIABLE"} \
    --output-dir "$OUTPUT_DIR" \
    ${COPY_DIR:+--copy-dir "$COPY_DIR"}

# Leave this task's cache for later tasks if it is the fullest, by a rename, so none copies one half written; and
# drop the emptier ones left long enough ago that none is still being copied
compiled=$(find "$NUMBA_CACHE_DIR" -name '*.nbc' | wc -l)
best=$(fullest)
best=${best:-0}
if (( compiled > 10#${best%%-*} )); then
    name=$(printf "%06d-%s-%s" "$compiled" "${SLURM_JOB_ID:-local}" "$$")
    mkdir -p "$caches" && cp -r "$NUMBA_CACHE_DIR" "$caches/.$name" && chmod -R g+rwX "$caches/.$name" &&
        mv -T "$caches/.$name" "$caches/$name" || rm -rf "$caches/.$name"  # a tile that mapped doesn't fail for this
    for old in $(find "$caches" -mindepth 1 -maxdepth 1 -name '[0-9]*' -mmin +10); do
        old_name=${old##*/}
        if (( 10#${old_name%%-*} < compiled )); then rm -rf "$old" || true; fi  # or another user's
    done
fi
exit
}
