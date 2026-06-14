#!/usr/bin/env python3
"""Report origin-drift compensation for Real2Sim 3DGS USD assets.

The room background is a very large ASCII point cloud, so it is parsed as text
instead of through BBoxCache. The foreground assets are small binary USD files
and are read through OpenUSD when available.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_DIR = Path(os.environ.get("REAL2SIM_ASSET_DIR", REPO_ROOT / "assets/objects/real2sim"))
OUTPUT_PATH = Path(os.environ.get("REAL2SIM_ALIGN_OUTPUT", "/tmp/align_3dgs_origins.json"))
LOG_PATH = Path(os.environ.get("REAL2SIM_ALIGN_LOG", "/tmp/align_3dgs_origins.progress"))
POINT_RE = re.compile(
    r"\((-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?),\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?),\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\)"
)
FOREGROUND_ASSETS = ["benchmark_cup_000", "benchmark_can_000", "benchmark_bag_000"]


def log(message: str) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as stream:
        stream.write(message + "\n")
    print(message, flush=True)


def bounds_from_points(points: Iterable[tuple[float, float, float]]) -> dict[str, object]:
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]
    count = 0
    for point in points:
        count += 1
        for i, value in enumerate(point):
            mins[i] = min(mins[i], value)
            maxs[i] = max(maxs[i], value)

    if count == 0:
        raise ValueError("no points found")

    center = [(mins[i] + maxs[i]) / 2 for i in range(3)]
    size = [maxs[i] - mins[i] for i in range(3)]
    compensation = [-value for value in center]
    return {
        "count": count,
        "min": mins,
        "max": maxs,
        "center": center,
        "size": size,
        "compensation": compensation,
    }


def parse_ascii_points(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    key = "point3f[] points = ["
    start = text.find(key)
    if start < 0:
        raise ValueError(f"points array not found in {path}")

    array_start = start + len(key)
    markers = ["\n        color3f[]", "\n        normal3f[]", "\n        float[]", "\n        int[]", "\n    }"]
    ends = [text.find(marker, array_start) for marker in markers]
    array_end = min(pos for pos in ends if pos >= 0)
    block = text[array_start:array_end]

    def points() -> Iterable[tuple[float, float, float]]:
        for match in POINT_RE.finditer(block):
            yield (float(match.group(1)), float(match.group(2)), float(match.group(3)))

    return bounds_from_points(points())


def load_pxr():
    try:
        from pxr import Usd, UsdGeom

        return None, Usd, UsdGeom
    except ModuleNotFoundError:
        from isaacsim import SimulationApp

        sim_app = SimulationApp({"headless": True})
        from pxr import Usd, UsdGeom

        return sim_app, Usd, UsdGeom


def pxr_bounds(path: Path, Usd, UsdGeom) -> dict[str, object]:
    stage = Usd.Stage.Open(str(path), load=Usd.Stage.LoadAll)
    if stage is None:
        raise ValueError(f"failed to open USD stage: {path}")

    root_prim = stage.GetDefaultPrim()
    if not root_prim or not root_prim.IsValid():
        root_prim = stage.GetPrimAtPath("/World")
    if not root_prim or not root_prim.IsValid():
        root_prim = stage.GetPseudoRoot()

    purposes = [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy]
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), purposes, False)
    box = cache.ComputeWorldBound(root_prim).ComputeAlignedBox()
    min_pt = box.GetMin()
    max_pt = box.GetMax()
    center = box.GetMidpoint()
    size = max_pt - min_pt
    return {
        "min": [float(min_pt[i]) for i in range(3)],
        "max": [float(max_pt[i]) for i in range(3)],
        "center": [float(center[i]) for i in range(3)],
        "size": [float(size[i]) for i in range(3)],
        "compensation": [-float(center[i]) for i in range(3)],
    }


def record_result(results: list[dict[str, object]], asset: str, path: Path, bounds: dict[str, object]) -> None:
    result = {"asset": asset, "path": str(path), **bounds}
    results.append(result)
    log(f"ASSET {asset}")
    log(f"  path: {path}")
    log(f"  center: {bounds['center']}")
    log(f"  size: {bounds['size']}")
    log(f"  compensation: {bounds['compensation']}")


def main() -> None:
    LOG_PATH.write_text("", encoding="utf-8")
    results: list[dict[str, object]] = []
    log(f"base_dir: {BASE_DIR}")

    room_path = BASE_DIR / "room_background" / "Aligned.usda"
    record_result(results, "room_background", room_path, parse_ascii_points(room_path))

    sim_app = None
    try:
        sim_app, Usd, UsdGeom = load_pxr()
        for asset in FOREGROUND_ASSETS:
            usd_path = BASE_DIR / asset / "Aligned.usd"
            record_result(results, asset, usd_path, pxr_bounds(usd_path, Usd, UsdGeom))
    finally:
        # Do not call SimulationApp.close() here. In Isaac Sim 5.1, close() can
        # terminate the Python process before buffered diagnostics and the JSON
        # output are flushed. This script is short-lived, so process exit is the
        # cleanup boundary.
        pass

    OUTPUT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    log(f"wrote: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
