"""Track B.2: Package Z_Up_clean USDA into USDZ via UsdUtils.CreateNewUsdzPackage.

Input:  /geniesim/main/scene_recon_scripts/staged/background/room_background_1_point_cloud_Z_Up_clean.usda
Output: /geniesim/main/scene_recon_scripts/staged/background/room_background_1_point_cloud_Z_Up_clean.usdz
"""
from pathlib import Path
from pxr import Usd, UsdUtils, UsdGeom

root = Path("/geniesim/main/scene_recon_scripts/staged/background/room_background_1_point_cloud_Z_Up_clean.usda")
usdz = Path("/geniesim/main/scene_recon_scripts/staged/background/room_background_1_point_cloud_Z_Up_clean.usdz")

assert root.exists(), f"Missing input: {root}"
if usdz.exists():
    usdz.unlink()

ok = UsdUtils.CreateNewUsdzPackage(str(root), str(usdz))
assert ok, "CreateNewUsdzPackage failed"

# Sanity: open USDZ, count points, confirm defaultPrim
stage = Usd.Stage.Open(str(usdz))
default_prim = stage.GetDefaultPrim()
print(f"USDZ defaultPrim={default_prim.GetPath() if default_prim else 'NONE'}")
count = 0
for p in stage.Traverse():
    if p.IsA(UsdGeom.Points):
        count += len(UsdGeom.Points(p).GetPointsAttr().Get())
print(f"USDZ_OK {usdz} POINTS={count} BYTES={usdz.stat().st_size}")
