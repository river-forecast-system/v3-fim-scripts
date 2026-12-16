"""
Map the 1.5- to 100-year return period floods of one DEM tile with nencarta, then optionally copy them to --copy-dir.

A tile named like N05W097_FABDEM_V1-2.tif is written to --output-dir/lon=-097/lat=05, named the hive way so that the
tiles read as a dataset partitioned by lon and lat, and copied to the same folders in --copy-dir. The DEMs, land cover
and streamlines nencarta reads around it are every --dem-dir/*/*.tif, --landcover-dir/*.tif and
--streamlines-dir/*.parquet.

Each tile is run twice, for nencarta's outlet exchange (with ARC's Standard_Step): --pass 1 on every tile makes its
inputs and writes the water at its outlets to --output-dir/outlet_exchange; --pass 2, once every tile has done pass 1,
maps it, its rivers leaving it at its neighbours' water instead of normal depth. Pass 1 clears the tile's earlier
outputs; only pass 2 copies the tile to --copy-dir, once its flood maps are made dry in the ocean (--ocean) and wet in
lakes (--lakes).
"""

import argparse
import glob
import math
import os
import shutil
import sys
from pathlib import Path

for _var in ("NUMBA_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS",
             "RAYON_NUM_THREADS", "NUMEXPR_NUM_THREADS", "GDAL_NUM_THREADS", "ARROW_IO_THREADS", "OMP_THREAD_LIMIT"):
    os.environ[_var] = "1"

import geopandas as gpd
import numpy as np
import shapely
from nencarta import process_watershed
from osgeo import gdal, ogr, osr
from pyproj import CRS, Geod, Transformer

# set_log_level("WARNING")


# Cross-section rotation (site-eval's rotate, rot_half_width, rot_steps): Degree_Manip = 2 x half width,
# Degree_Interval = half width / steps, so ARC tries 0 and +/- the half width.
ROT_HALF_WIDTH = 0  # degrees
ROT_STEPS = 1

# ARC's slope and direction windows in metres each way (site-eval's Gen_Slope_Dist_m, Gen_Dir_Dist_m), turned into
# cells with each tile's own cell size (see cells()).
GEN_SLOPE_DIST_M = 30
GEN_DIR_DIST_M = 1080


def arc_args(cell_size_m: float) -> dict:
    """ARC's settings for a DEM whose cells are ``cell_size_m`` across."""
    return {
        # --- Cross sections and slopes ---
        "Gen_Dir_Dist": cells(GEN_DIR_DIST_M, cell_size_m),
        "Gen_Slope_Dist": cells(GEN_SLOPE_DIST_M, cell_size_m),
        "Degree_Manip": 2 * ROT_HALF_WIDTH,
        "Degree_Interval": ROT_HALF_WIDTH / ROT_STEPS,
        "Low_Spot_Range": 0,  # nencarta's default is 2; the streams are moved onto the DEM's flow paths
        "Stream_Slope_Method": "local_fit",
        "Slope_Low_Percentile": 5,  # nencarta's default is 25/75
        "Slope_High_Percentile": 95,
        "Valley_Sections": True,
        "Valley_Dir_Widths": 16.0,
        "Valley_Dir_Dist": 40,
        "Subcell_Channels": False,
        "Drop_Edge_Sections": True,
        "Edge_Margin": 0.0,
        # --- Roughness and discharge ---
        "Depth_Varying_N": True,
        "k_decay": 33,
        "shallow_factor": 3.9,
        "slope_adjustment_factor": 1.0,
        "Standard_Step": True,
        "Standard_Step_Eddy_Length": 980,
        # --- Bathymetry (no depth power law: coefficient_depth and exponent_depth are left out) ---
        "Bathy_Use_Banks": False,
        "Bathy_Trap_H": 0.2,
        "Bathy_Smooth_Banks": True,
        "Bathy_Bed_Cap": False,  # Bathy_Smooth_Bed is left to ARC: off with Standard_Step and Bathy_Use_Banks
        "Bathy_Bankless_Max_Baseflow": 20.0,
        "coefficient_width": 2.44,
        "exponent_width": 0.34,
        # --- Rating curves ---
        "VDT_Database_NumIterations": 15,
        "Reach_Average_Curve_File": False,
    }


CURVE2FLOOD_ARGS = {
    "Make_Output_GPKG": False,
    "Flood_WaterLC_and_STRM_Cells": True,
    "Flood_Bathy_Mask": False,
    "FLDPLN_Min_Flood_Depth": 0.79,
    "TW_MultFact": 6,
    "TopWidthPlausibleLimit": 5000,
}

FLDPLN_LIBRARY_ARGS = {
    "solver": "iterative",
    "dh": 0.5,
    "fldmn": 0.1,
    "fldmx": 25.0,
    "spill_decay": 0.098,
    "max_reach_length": 13_700,
    "max_profile_deviation": 0.21,
}


# The return periods mapped, each to its own flood map: rp1.5.tif, rp2.tif, ...
RETURN_PERIODS = [1.5, 2, 5, 10, 25, 50, 100]
FLOOD_MAPS = [f"rp{rp:g}.tif" for rp in RETURN_PERIODS]


def cell_size_m(dem: Path) -> float:
    """
    The DEM's cell size in metres, as site-eval measures it: the geometric mean of a cell's width and height at
    the tile's centre.
    """
    ds = gdal.Open(str(dem))
    x0, dx, _, y0, _, dy = ds.GetGeoTransform()
    srs = ds.GetSpatialRef()
    if srs is None or not srs.IsGeographic():
        return math.sqrt(abs(dx * dy))

    lon, lat = x0 + dx * ds.RasterXSize / 2, y0 + dy * ds.RasterYSize / 2
    geod = Geod(ellps="WGS84")
    width = geod.inv(lon, lat, lon + dx, lat)[2]
    height = geod.inv(lon, lat, lon, lat + dy)[2]
    return math.sqrt(width * height)


def cells(metres: float, cell_size: float) -> int:
    """A distance in metres as a whole number of cells, at least 1."""
    return max(1, round(metres / cell_size))


def tile_lat_lon(stem: str) -> tuple[int, int]:
    """The latitude and longitude of a tile named like N40W100_FABDEM_V1-2."""
    lat, lon = int(stem[1:3]), int(stem[4:7])
    return (lat if stem[0] == "N" else -lat), (lon if stem[3] == "E" else -lon)


def outlet_exchange(pass_number: int, arc: dict) -> str | None:
    """
    nencarta's outlet_exchange in this pass: pass1 or pass2 with ARC's standard step. Without it there is nothing to
    exchange, so pass 1 has nothing to run (None) and pass 2 maps the tile on its own (off).
    """
    if arc.get("Standard_Step"):
        return f"pass{pass_number}"

    return None if pass_number == 1 else "off"


def watershed_config(args: argparse.Namespace) -> dict:
    """nencarta's settings for the tile ``args.dem`` in pass ``args.pass_number``."""
    lat, lon = tile_lat_lon(args.dem.stem)
    # latitude as two digits and longitude as three, after a minus sign south and west: lon=-097/lat=05
    lat_str = f"{'-' if lat < 0 else ''}{abs(lat):02d}"
    lon_str = f"{'-' if lon < 0 else ''}{abs(lon):03d}"
    output_dir = args.output_dir / f"lon={lon_str}"
    name = f"lat={lat_str}"

    # The source DEMs: just the tiles next to this one
    adjacent_dems = []
    for dem in glob.glob(str(args.dem_dir / "*/*.tif")):
        dem_lat, dem_lon = tile_lat_lon(Path(dem).stem)
        if abs(dem_lat - lat) <= 1 and abs(dem_lon - lon) <= 1:
            adjacent_dems.append(dem)

    arc = arc_args(cell_size_m(args.dem))
    exchange = outlet_exchange(args.pass_number, arc)

    return {
        "name": name,
        "output_dir": output_dir,
        # --- DEMs ---
        "dem": str(args.dem),
        "source_dems": adjacent_dems,
        "buffer": True,
        "buffer_distance": 0.1,
        "use_vrt": True,
        "project_to_utm": False,
        "use_warning_flags_to_download_dem": False,
        # --- Streams ---
        "source_flowlines": glob.glob(str(args.streamlines_dir / "*.parquet")),  # GEOGLOWS V3's: riverId, nextRiverId
        "StrmOrder_Field": "strahlerOrder",
        "drop_multilinestrings": True,
        "lakes": args.lakes,
        "ocean": args.ocean,
        "move_stream_network_to_thalweg": True,
        "new_strm_threshold_km2": 0.25,
        "burn_streams": True,
        "relocate_misplaced_streams": True,
        "use_dem_derived_channel_mask": True,
        "dem_flattens_rivers": "yes",  # FABDEM flattens every river wide enough to show
        "streams_as_parquet": True,
        "minimize_output_files": True,
        # --- Flows ---
        "streamflow_source": "geoglows_v3",
        "floodmap_mode": "return_period",
        "return_periods": RETURN_PERIODS,
        "return_period_file": args.return_period_file,  # None: GEOGLOWS V3's published ones
        "return_period_variables": args.return_period_variable,  # None: gumbel_hourly
        "include_fdc": True,
        "fdc_file": args.fdc_file,  # None: GEOGLOWS V3's published ones
        "fdc_variable": args.fdc_variable,  # None: hourly_annual
        "raise_errors_if_river_ids_missing": False,
        "specified_bathyflow_field": "p_exceed_45",  # the bankfull flow, as Bathy_Use_Banks is on
        "specified_highflow_field": "rp100_premium",
        # --- Land cover ---
        "land_cover_cache": glob.glob(str(args.landcover_dir / "*.tif")),
        "land_watervalue": 80,
        "mannings_text_file": args.n_file,
        # --- Bathymetry ---
        "disable_bathymetry": False,
        "clean_dem": False,
        "use_specified_depth_for_bathy_mask": False,
        # Rivers leave the tile at the water its neighbours' pass 1 found there, not at normal depth. The folder is
        # shared by every tile, across longitudes.
        "outlet_exchange": exchange,
        "outlet_exchange_dir": args.output_dir / "outlet_exchange",
        # --- Models ---
        "mapper": "Curve2Flood-FLDPLNpy",
        "arc_args": arc,
        "curve2flood_args": CURVE2FLOOD_ARGS,
        "fldpln_library_args": FLDPLN_LIBRARY_ARGS,
        # --- Outputs ---
        "make_vdt": True,
        "make_curvefile": False,
        "make_ap_database": False,
        "make_cross_section_file": False,
        "make_representative_cross_section_file": False,  # doubles ARC's memory where valleys are flat
        "make_fist_inputs": False,
        "make_depth_maps": False,
        "make_velocity_maps": False,
        "make_wse_maps": False,
        "estimate_consequences": False,
        "vdt_file_extension": "parquet",
        "use_parquet": True,
        "use_yaml": True,
        "compression": "ZSTD",
        "overwrite_floodmaps": True,
        "folder_paths": {
            "DEM": "{name}/nencarta_outputs",
            "ARC_InputFiles": "{name}/nencarta_outputs",
            "FloodMap": "{name}/return_period_maps",
            "Bathymetry": "{name}/nencarta_outputs",
            "DEM_Updated": "{name}/nencarta_outputs",
            "STRM": "{name}/nencarta_outputs",
            "LAND": "{name}/nencarta_outputs",
            "FLOW": "{name}/nencarta_outputs",
            "VDT": "{name}/arc",
            "FlowDirection": "{name}/nencarta_outputs",
            "FLDPLN": "{name}/fldpln",
        },
        "file_names": {
            "ARC_Flood": "",
            "VDT_Database_Bathy": "vdt",
        },
        "short_file_names": True,
        # --- Running ---
        "overwrite": exchange != "pass2",  # pass 2 uses the inputs pass 1 made
        "parallel": False,
        "profile": False,
        "quiet": True,
        "raise_errors_if_nothing_in_domain": False,
    }


def polygon_mask(path: Path, ds: gdal.Dataset) -> np.ndarray:
    """
    True in the cells of ``ds``'s grid whose centres are in the polygons of ``path``, a GeoParquet file in EPSG:4326
    with a bbox column, as the lakes and ocean files are: only its polygons around the grid are read.
    """
    gt, ncols, nrows = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    xs, ys = (gt[0], gt[0] + ncols * gt[1]), (gt[3], gt[3] + nrows * gt[5])
    bounds = (min(xs), min(ys), max(xs), max(ys))
    projection = ds.GetProjection()
    crs = CRS.from_wkt(projection)
    if crs.to_epsg() != 4326:
        bounds = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform_bounds(*bounds)

    mask = np.zeros((nrows, ncols), bool)
    polygons = gpd.read_parquet(path, columns=["geometry"], bbox=bounds)
    if polygons.empty:
        return mask

    if crs.to_epsg() != 4326:
        polygons = polygons.to_crs(projection)

    srs = osr.SpatialReference()
    srs.ImportFromWkt(projection)
    ogr_ds = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("polygons")
    layer = ogr_ds.CreateLayer("polygons", srs, ogr.wkbUnknown)
    for wkb in shapely.to_wkb(polygons.geometry.values):
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkb(wkb))
        layer.CreateFeature(feature)

    raster = gdal.GetDriverByName("MEM").Create("", ncols, nrows, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(gt)
    raster.SetProjection(projection)
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    return raster.GetRasterBand(1).ReadAsArray().astype(bool)


def dem_on_grid(dem: Path, ds: gdal.Dataset) -> np.ndarray:
    """The DEM's heights on ``ds``'s grid (float32, NaN where it has none): read as it is where the grids match, as the
    flood maps' and their tile's do, else warped onto it."""
    source = gdal.Open(str(dem))
    grid = (ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize)
    if (source.GetGeoTransform(), source.RasterXSize, source.RasterYSize) != grid:
        gt = grid[0]
        source = gdal.Warp("", source, format="MEM", width=grid[1], height=grid[2], dstSRS=ds.GetProjection(),
                           outputBounds=(gt[0], gt[3] + grid[2] * gt[5], gt[0] + grid[1] * gt[1], gt[3]),
                           resampleAlg="near")
    band = source.GetRasterBand(1)
    heights = band.ReadAsArray().astype(np.float32)
    if band.GetNoDataValue() is not None:
        heights[heights == band.GetNoDataValue()] = np.nan
    return heights


def dry_ocean_wet_lakes(maps: list[Path], dem: Path, ocean: Path, lakes: Path) -> None:
    """
    Make the flood ``maps`` dry (0) in the ocean and wet (100, flooded in every flow event) in lakes: the cells whose
    centres are in ``ocean``'s or ``lakes``' polygons. Only the ocean's cells at or below sea level on ``dem`` (or
    without a height) are dried: one above it is land, or a river the ocean's polygons reach up, as they do the lower
    Mississippi. Lakes win where the two meet. A map that changes is written again as it was written (its compression
    and predictor), beside it and then moved over it, so no map is ever left half written.
    """
    masks = {}  # by grid: every return period's map is on the tile's grid
    for path in maps:
        ds = gdal.Open(str(path))
        grid = (ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize, ds.GetProjection())
        if grid not in masks:
            sea = polygon_mask(ocean, ds)
            if sea.any():
                heights = dem_on_grid(dem, ds)
                sea &= ~(heights > 0)  # NaN, no height, is not above it
            masks[grid] = (sea, polygon_mask(lakes, ds))

        ocean_cells, lake_cells = masks[grid]
        band = ds.GetRasterBand(1)
        flood = band.ReadAsArray()
        fixed = flood.copy()
        fixed[ocean_cells] = 0
        fixed[lake_cells] = 100
        if np.array_equal(fixed, flood):
            continue

        structure = ds.GetMetadata("IMAGE_STRUCTURE")
        options = [f"COMPRESS={structure.get('COMPRESSION', 'NONE')}"]
        if structure.get("PREDICTOR"):
            options.append(f"PREDICTOR={structure['PREDICTOR']}")

        part = path.with_name(path.name + ".part")  # not *.tif, which the copy below counts
        out = gdal.GetDriverByName("GTiff").Create(str(part), ds.RasterXSize, ds.RasterYSize, 1, band.DataType,
                                                    options=options)
        out.SetGeoTransform(grid[0])
        out.SetProjection(grid[3])
        if band.GetNoDataValue() is not None:
            out.GetRasterBand(1).SetNoDataValue(band.GetNoDataValue())
        out.GetRasterBand(1).WriteArray(fixed)
        out = ds = None  # written and closed
        os.replace(part, path)


def compute(args: argparse.Namespace) -> None:
    watershed_dict = watershed_config(args)
    output_dir, name = watershed_dict["output_dir"], watershed_dict["name"]
    exchange = watershed_dict["outlet_exchange"]
    if exchange is None:
        print("ARC's Standard_Step is off, so there is no outlet exchange and pass 1 has nothing to do.")
        return

    if exchange == "pass1" and (output_dir / name).exists():
        # Pass 2 reuses what exists, so an earlier run's VDT, bathymetry or FLDPLN library would be mapped instead of
        # being made again with the neighbours' water
        shutil.rmtree(output_dir / name)

    if not process_watershed(watershed_dict):
        # nencarta prints the tile's error and carries on; failing makes sacct show it
        sys.exit(f"nencarta could not finish pass {args.pass_number} of {args.dem.name}; its error is above.")
    if exchange == "pass1":
        return

    # The flood maps dry in the ocean and wet in lakes, before they are copied
    maps_dir = output_dir / watershed_dict["folder_paths"]["FloodMap"].format(name=name)
    maps = [maps_dir / name for name in FLOOD_MAPS]
    maps = [path for path in maps if path.exists()]
    if maps:
        dry_ocean_wet_lakes(maps, args.dem, args.ocean, args.lakes)

    # Copy everything the tile wrote to the same lon=/lat= folders in --copy-dir, only if every return period has its
    # flood map (indicating success for a tile)
    if args.copy_dir and len(maps) == len(FLOOD_MAPS):
        shutil.copytree(str(output_dir / name), str(args.copy_dir / output_dir.name / name), dirs_exist_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pass', dest='pass_number', type=int, choices=[1, 2], required=True,
                        help="1: make the tile's inputs and the water at its outlets for its neighbours; 2, once "
                             "every tile has done 1: map it")
    parser.add_argument('--dem', type=Path, required=True, help='the DEM tile to map')
    parser.add_argument('--dem-dir', type=Path, required=True, help='folders of DEM tiles, <10x10 degree dir>/*.tif')
    parser.add_argument('--landcover-dir', type=Path, required=True, help='land cover tiles, *.tif')
    parser.add_argument('--streamlines-dir', type=Path, required=True, help='streamlines, *.parquet')
    parser.add_argument('--lakes', type=Path, required=True, help='lake polygons parquet')
    parser.add_argument('--ocean', type=Path, required=True, help='ocean polygons parquet')
    parser.add_argument('--n-file', type=Path, required=True, help="Manning's n by land cover class, tsv")
    parser.add_argument('--return-period-file',
                        help="return period flows (path or URL; zarr, netcdf, ...) to read instead of GEOGLOWS V3's "
                             "published ones, by river and return period")
    parser.add_argument('--return-period-variable',
                        help="the return period variable of the flows to map instead of gumbel_hourly")
    parser.add_argument('--fdc-file',
                        help="flow duration curves (path or URL) to read instead of GEOGLOWS V3's published ones, by "
                             "river and p_exceed (percent), for the tile's flow statistics")
    parser.add_argument('--fdc-variable', help="the flow duration curve variable to use instead of hourly_annual")
    parser.add_argument('--output-dir', type=Path, required=True, help='where nencarta writes each tile')
    parser.add_argument('--copy-dir', type=Path, help='where each finished tile is copied; omitted copies nothing')
    args = parser.parse_args()

    compute(args)
