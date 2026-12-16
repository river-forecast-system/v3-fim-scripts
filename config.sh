# Paths of every run, sourced by run_usa.sh, run_world.sh and compute.sh. Each is exported, and each keeps a value already set in the
# environment, so a run is configured without editing this file:
#
#   DATA_DIR=/home/lrr43/data OUTPUT_DIR=/home/lrr43/test COPY_DIR= ./compute.sh <dem.tif>


export NOBACKUP_DIR=${NOBACKUP_DIR:-/nobackup/autodelete/grp/grp_rchales} # Where computation happens
export DATA_DIR=${DATA_DIR:-$NOBACKUP_DIR/data}
export NENCARTA_CACHE_DIR=${NENCARTA_CACHE_DIR:-$NOBACKUP_DIR/}
export NUMBA_CACHES=${NUMBA_CACHES:-$NOBACKUP_DIR/numba-cache}  # numba's compiled code, left for later tasks (see compute.sh)

# ----------------------------------------------------------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------------------------------------------------------
export DEM_DIR=${DEM_DIR:-$DATA_DIR/fabdem}  # <10x10 degree dir>/<tile>.tif
# River Forecast System v3: s3://river-forecast-system-v3/hydrography/region=*/streams_*.geo.parquet
export STREAMLINES_DIR=${STREAMLINES_DIR:-$DATA_DIR/rfs_v3/streams}  # *.parquet
export LANDCOVER_DIR=${LANDCOVER_DIR:-$DATA_DIR/landcover}  # *.tif
export LAKES=${LAKES:-$DATA_DIR/all_lakes_filtered_trimmed_tiled.parquet}
export OCEAN=${OCEAN:-$DATA_DIR/World_Seas_IHO_v3_tiled.parquet}
export N_FILE=${N_FILE:-$DATA_DIR/n_file.tsv} 
export RETURN_PERIOD_FILE=${RETURN_PERIOD_FILE-}
export RETURN_PERIOD_VARIABLE=${RETURN_PERIOD_VARIABLE-}
export FDC_FILE=${FDC_FILE-}
export FDC_VARIABLE=${FDC_VARIABLE-}

# ----------------------------------------------------------------------------------------------------------------------
# Outputs
# ----------------------------------------------------------------------------------------------------------------------
export OUTPUT_DIR=${OUTPUT_DIR:-$NOBACKUP_DIR/flood-maps}  # nencarta writes each tile here, lon=<lon>/lat=<lat>
# each finished tile is copied here, lon=<lon>/lat=<lat>; empty (the default) copies nothing
export COPY_DIR=${COPY_DIR-}
