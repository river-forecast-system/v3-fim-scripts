# v3-fim-scripts

Scripts that make flood inundation maps (FIMs) for the River Forecast System v3 (GEOGLOWS V3). For each 1° × 1° FABDEM
tile they map the 1.5-, 2-, 5-, 10-, 25-, 50- and 100-year floods with
[nencarta](https://github.com/jlgutenson/nencarta), which builds rating curves with ARC and maps them with curve2flood.
The flows are the return periods published in `s3://river-forecast-system-v3/retrospective/`, on the RFS v3 stream
network.

The scripts are written for BYU's supercomputer (the Office of Research Computing, ORC): they submit SLURM jobs and
load its modules (`miniforge3`, `http_proxy`, `slurm-auto-array`, `parallel`).

| File | What it does |
| --- | --- |
| `run_usa.sh` | Submits the jobs that map the USA's tiles, or the USA tiles you name. |
| `run_world.sh` | Submits the jobs that map every tile in the world, or the tiles you name anywhere. |
| `compute.sh` | Runs one pass of `compute.py` on one tile. The two run scripts call it. |
| `compute.py` | Sets nencarta up for a tile and runs it. Holds the model settings (ARC, curve2flood, FLDPLN). |
| `config.sh` | Where the input data is and where the outputs go. |
| `environment.yml` | The conda environment the scripts run in. |

## Installing

You do this once, on a login node.

If you are in the `grp_rchales` group on BYU's supercomputer, the group already has the environment, with the three
packages installed: [use the group's environment](#in-the-grp_rchales-group-use-the-groups-environment) and skip the
steps below. Anyone else makes their own environment, in steps 1 to 3.

### In the grp_rchales group: use the group's environment

Download the scripts, and tell conda where the group's environments are:

```bash
mkdir -p ~/fim
git clone https://github.com/river-forecast-system/v3-fim-scripts.git ~/fim/v3-fim-scripts
module load miniforge3
conda config --add envs_dirs ~/groups/grp_rchales/.conda/envs
```

`conda config` is how BYU shares environments within a group (see its page,
[Conda Environments](https://rc.byu.edu/wiki/?id=Conda+Environments)). It lists the group's folder first in your
`~/.condarc`, so `flood` is now the group's environment, `/grphome/grp_rchales/.conda/envs/flood`
(`~/groups/grp_rchales` is that same folder). That's the environment `compute.sh` activates. If you had a `flood` of
your own, it's still there but isn't used. A side effect: `conda create` now puts new environments in the group's
folder too. To undo it, run `conda config --remove envs_dirs ~/groups/grp_rchales/.conda/envs`.

To check it worked:

```bash
conda activate flood
echo $CONDA_PREFIX  # /home/<you>/groups/grp_rchales/.conda/envs/flood
python -c "import arc, curve2flood, nencarta; print('ok')"
```

Everyone in the group can change this environment, for everyone. Don't install or update anything in it, except to
update it for the group (see [Updating](#updating)). To try other versions of the packages, run the `conda config
--remove` above and make a `flood` of your own (steps 1 to 3): `compute.sh` uses whichever `flood` conda finds first.

### 1. Get conda

On BYU's supercomputer, load it:

```bash
module load miniforge3
```

Anywhere else, install [Miniforge](https://github.com/conda-forge/miniforge).

### 2. Download the code

These scripts need nencarta, ARC (Automated Rating Curve) and curve2flood. Make a folder for everything, clone this
repository into it, and clone the three packages into a `packages` folder inside it:

```bash
mkdir -p ~/fim/packages
cd ~/fim
git clone https://github.com/river-forecast-system/v3-fim-scripts.git
cd ~/fim/packages
git clone https://github.com/jlgutenson/nencarta.git
git clone https://github.com/MikeFHS/automated-rating-curve.git
git clone https://github.com/MikeFHS/curve2flood.git
```

These are the packages' official repositories, on their `main` branches:
[jlgutenson/nencarta](https://github.com/jlgutenson/nencarta),
[MikeFHS/automated-rating-curve](https://github.com/MikeFHS/automated-rating-curve) and
[MikeFHS/curve2flood](https://github.com/MikeFHS/curve2flood).

Keep the packages in their own folder. Python looks for packages in the folder you run it from first, so running it
next to the `curve2flood` or `nencarta` clone would load that folder instead of the installed package and fail with
`cannot import name ... (unknown location)`.

### 3. Make the environment

Create the conda environment, then install the three packages into it:

```bash
cd ~/fim
conda env create -f v3-fim-scripts/environment.yml
conda activate flood
pip install --no-deps -e packages/automated-rating-curve -e packages/curve2flood -e packages/nencarta
```

Creating the environment takes about 10 minutes.

The environment must stay named `flood`: `compute.sh` activates it by that name. `-e` installs the packages "editable":
Python runs the code in the folders you cloned, so updating them (see [Updating](#updating)) needs no reinstalling.
`--no-deps` stops pip from installing anything conda already has.

To check it worked:

```bash
python -c "import arc, curve2flood, nencarta; print('ok')"
```

## The input data

`config.sh` says where the data is. By default that's the group's folder,
`/nobackup/autodelete/grp/grp_rchales/data`. If you are in the `grp_rchales` group there is nothing to download.

| In the data folder | What it is |
| --- | --- |
| `fabdem/<10° folder>/<tile>_FABDEM_V1-2.tif` | FABDEM v1-2 elevation tiles, 17,340 of them, all the world's, e.g. `fabdem/N30W110-N40W100_FABDEM_V1-2/N39W110_FABDEM_V1-2.tif`. Only tiles directly in a 10° folder are used. |
| `landcover/*.tif` | Land cover tiles, which set each cell's roughness |
| `n_file.tsv` | The calibrated Manning's n of each land cover class |
| `rfs_v3/streams/streams_*.geo.parquet` | The RFS v3 stream network, all 47 regions |
| `all_lakes_filtered_trimmed_tiled.parquet` | Lake polygons: lakes are always mapped as flooded |
| `World_Seas_IHO_v3_tiled.parquet` | Ocean and sea polygons: the sea is mapped dry where FABDEM puts it at or below sea level |

The streams can be downloaded again from the RFS v3 bucket (no account needed):

```bash
s5cmd --no-sign-request cp --flatten "s3://river-forecast-system-v3/hydrography/region=*/streams_*.geo.parquet" streams/
```

The flows aren't stored. Each tile reads its rivers' flows from the bucket while it runs:

* The return periods are from `retrospective/return-periods.zarr`. The bucket publishes several fits; the maps use
  `gumbel_hourly`, a Gumbel distribution fit to the hourly annual maxima.
* The flow duration curve is from `retrospective/fdc.zarr` (`hourly_annual`). These flows (exceeded 0%, 1%, 5%, ...
  100% of the time) go in each tile's flow table, `Reanalysis.csv`, but aren't mapped.

`/nobackup/autodelete` deletes files nobody has used for a while. If the data is gone, copy it back, or set `DATA_DIR`
to a copy of your own (see [Settings](#settings)).

## Running

There are two run scripts, which work the same way:

* `run_usa.sh` maps the USA: every tile from 24° to 52° N and 66° to 125° W, 1,368 tiles.
* `run_world.sh` maps the world: every tile in the data, 17,340 tiles.

You don't need to activate the environment to submit jobs: each job activates it. Run the scripts from a login node, in
an empty folder, because the SLURM logs are written to the folder you are in.

### Try one tile first

```bash
mkdir -p ~/fim/logs/test
cd ~/fim/logs/test
OUTPUT_DIR=/nobackup/autodelete/grp/grp_rchales/test ~/fim/v3-fim-scripts/run_usa.sh N39W110
```

`OUTPUT_DIR=...` sends this test's maps to a folder of their own instead of the real outputs. The script prints two job
IDs and returns at once. Watch the jobs with:

```bash
squeue -u $USER
```

A tile takes about 5 minutes per pass (2 minutes more the first time; see
[Compiled code](#compiled-code)). When both jobs have left the queue, its maps should be in
`/nobackup/autodelete/grp/grp_rchales/test/lon=XXX/lat=XX/return_period_maps/`. To see whether the jobs failed and
how long they took, give `sacct` the job IDs the script printed:

```bash
sacct -j <job id> -o JobID,State,Elapsed,MaxRSS
```

A tile that failed shows `FAILED` (or `OUT_OF_MEMORY`, or `TIMEOUT`), and the error is at the end of its log in the
folder you ran the script from, `slurm-auto-array-<job id>_<task>.out`. A tile with no rivers, out at sea or in a
desert, has nothing to map and shows `COMPLETED`.

### Map the USA or the world

```bash
~/fim/v3-fim-scripts/run_usa.sh
```

```bash
~/fim/v3-fim-scripts/run_world.sh
```

SLURM takes at most 5,000 tasks in a job array, so `run_world.sh` maps 4 tiles at once in each task, each on a core and
with its own memory: 4,335 tasks of 4 cores per pass.

### Map some tiles

Name the tiles after either script, with or without leading zeros. `run_usa.sh` takes tiles north and west, like
`N39W110`; `run_world.sh` takes any, like `S10E020`:

```bash
~/fim/v3-fim-scripts/run_usa.sh N39W110 N34W092 N30W92
```

```bash
~/fim/v3-fim-scripts/run_world.sh N39W110 S10E020 N51E000
```

### Why there are two passes

Rivers cross from one tile into the next. So that a river leaves a tile at the water level its neighbour finds there,
and not at a guess, each tile is run twice. The run scripts submit pass 1 for every tile. They submit pass 2 at the
same time, but pass 2 waits until all of pass 1 has finished.

* **Pass 1** prepares the tile and writes the water at its edges to `outlet_exchange/`.
* **Pass 2** maps the tile, starting its rivers from its neighbours' water.

Pass 2 runs even if some tiles failed pass 1; next to those, rivers leave at their usual depth. A pass takes from a few
minutes to about half an hour. Each pass is given 6 GB (pass 1) or 12 GB (pass 2) of memory. If a tile runs out of memory, run it again with more:

```bash
PASS2_MEM=24g ~/fim/v3-fim-scripts/run_usa.sh N34W092
```

A pass that takes longer than 1 hour 10 minutes is stopped, and its tile fails.

### Compiled code

ARC, curve2flood and nencarta compile much of their code (with numba) the first time it runs, which adds about 2
minutes to a pass. Each task compiles into a folder of its own on its node, since tasks on many nodes compiling into one
shared folder break it. To skip compiling, a task starts with a copy of the compiled code an earlier task left in
`NUMBA_CACHES`, for the same pass, the same kind of CPU and the same versions of the packages. So a run after you update
a package, or the first on a new kind of node, takes about 2 minutes longer a pass; the runs after it don't.

`NUMBA_CACHES` is shared by the group, like the outputs: what a task writes, the rest of the group can change, so anyone
in it can run a tile again over another's outputs.

### One tile by hand

For debugging, a tile's passes can be run one at a time on a compute node. Get one, then run both passes:

```bash
salloc --mem=12G --time=01:00:00
DEM=/nobackup/autodelete/grp/grp_rchales/data/fabdem/N30W110-N40W100_FABDEM_V1-2/N39W110_FABDEM_V1-2.tif
~/fim/v3-fim-scripts/compute.sh 1 $DEM
~/fim/v3-fim-scripts/compute.sh 2 $DEM
```

## Settings

Every path in `config.sh` can be changed for one run without editing it, by setting it in front of the command, as
`OUTPUT_DIR=...` above does. The ones you are most likely to want:

| Setting | Default | What it is |
| --- | --- | --- |
| `OUTPUT_DIR` | `/nobackup/autodelete/grp/grp_rchales/flood-maps` | Where the tiles' outputs go |
| `DATA_DIR` | `/nobackup/autodelete/grp/grp_rchales/data` | The input data (see above) |
| `COPY_DIR` | empty | If set, each tile that finishes with all its maps is also copied there |
| `RETURN_PERIOD_VARIABLE` | empty (`gumbel_hourly`) | Another of the bucket's return period fits, e.g. `logpearson3_hourly` |
| `RETURN_PERIOD_FILE`, `FDC_FILE` | empty (the bucket's) | Other copies of the return periods and flow duration curves, e.g. local copies of the zarr stores |
| `PASS1_MEM`, `PASS2_MEM` | `6g`, `12g` | Memory for each tile's pass, in g (the run scripts only) |
| `NUMBA_CACHES` | `/nobackup/autodelete/grp/grp_rchales/numba-cache` | Compiled code left for later tasks (see [Compiled code](#compiled-code)) |

The model settings (ARC's, curve2flood's and FLDPLN's, and which return periods are mapped) are at the top of
`compute.py`.

## Outputs

Under `OUTPUT_DIR` each tile gets a folder `lon=<longitude>/lat=<latitude>`, e.g. `lon=-110/lat=39`:

| In a tile's folder | What it is |
| --- | --- |
| `return_period_maps/rp1.5.tif` ... `rp100.tif` | The flood maps: 100 where flooded, 0 elsewhere |
| `nencarta_outputs/Reanalysis.csv` | Each river's flows: the return periods (`rp1.5` ... `rp100`) and flow duration curve (`p_exceed_0` ... `p_exceed_100`), in m³/s |
| `arc/`, `fldpln/` | The rating curves and the FLDPLN library the maps were made from |

The folders are named `key=value` (the "hive" layout), so tools such as DuckDB can read the same file from every tile
at once (every `arc/vdt.parquet`, say) and add `lon` and `lat` columns to it.

`OUTPUT_DIR/outlet_exchange/` holds the water passed between tiles (see
[Why there are two passes](#why-there-are-two-passes)).

## Updating

To get the latest version of the scripts, pull them:

```bash
git -C ~/fim/v3-fim-scripts pull
```

After the packages are updated, the next run's tasks compile their code again (see [Compiled code](#compiled-code)).

### The packages in the group's environment

The group's environment has its own copy of the three packages, installed from their official repositories (not editable), so updating
them updates them for everyone in the group. Don't do it while a run is going: its tasks that start afterwards would
run the new versions.

```bash
module load miniforge3
conda activate /grphome/grp_rchales/.conda/envs/flood
umask 002
pip install --no-deps --force-reinstall \
    git+https://github.com/MikeFHS/automated-rating-curve.git@main \
    git+https://github.com/MikeFHS/curve2flood.git@main \
    git+https://github.com/jlgutenson/nencarta.git@main
```

`umask 002` leaves what pip installs changeable by the rest of the group. `--force-reinstall` installs the packages
even when their version numbers haven't changed. If `environment.yml` changed, update the rest of the environment too:

```bash
conda env update -p /grphome/grp_rchales/.conda/envs/flood -f ~/fim/v3-fim-scripts/environment.yml
find /grphome/grp_rchales/.conda/envs/flood -user $USER ! -perm -g+w -exec chmod g+w {} +
```

Conda keeps the permissions its packages come with, whatever the `umask`, so the `find` makes the files you added
changeable by the group.

To make the group's environment again from scratch, make it in the same folder the way step 3 does, but with
`conda env create -p /grphome/grp_rchales/.conda/envs/flood -f ~/fim/v3-fim-scripts/environment.yml`, the
`pip install` above and the `find`. Then copy in nencarta's copy of ESA WorldCover's tile grid. It's in nencarta's
repository (`nencarta/.esa_worldcover_grid.parquet`) but pip doesn't install it, and without it each task downloads the
grid, which fails on the compute nodes with a certificate error. Reinstalling with pip leaves the copy in place.

```bash
git clone https://github.com/jlgutenson/nencarta.git /tmp/nencarta
cp /tmp/nencarta/nencarta/.esa_worldcover_grid.parquet \
    /grphome/grp_rchales/.conda/envs/flood/lib/python3.14/site-packages/nencarta/
rm -rf /tmp/nencarta
```

### The packages in an environment of your own

Pull each clone:

```bash
cd ~/fim
for repo in packages/nencarta packages/automated-rating-curve packages/curve2flood; do
    git -C $repo pull
done
```

If `environment.yml` changed, update the environment too:

```bash
conda env update -n flood -f v3-fim-scripts/environment.yml
```
