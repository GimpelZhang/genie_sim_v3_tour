"""Track B.4: Author Y-up outer wrapper room_background.usd (mimics house_2.usd).

Output: /geniesim/main/scene_recon_scripts/staged/room_background.usd

Wraps the inner Z-up USDZ; quaternion (1,0,0,0) since rotation is baked into the points.
"""
from pathlib import Path
from pxr import Usd, UsdGeom, Sdf

root = Path("/geniesim/main/scene_recon_scripts/staged")
wrapper = root / "room_background.usd"
wrapper_usda = root / "room_background_wrapper.usda"

if wrapper.exists():
    wrapper.unlink()
if wrapper_usda.exists():
    wrapper_usda.unlink()

stage = Usd.Stage.CreateNew(str(wrapper_usda))
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
world = UsdGeom.Xform.Define(stage, "/World")
stage.SetDefaultPrim(world.GetPrim())
bg = UsdGeom.Xform.Define(stage, "/World/background")
bg.GetPrim().GetReferences().AddReference("./background/room_background_1_point_cloud_Z_Up_clean.usdz")
stage.GetRootLayer().Save()

# Export to binary USDC (.usd)
src_layer = Sdf.Layer.FindOrOpen(str(wrapper_usda))
assert src_layer is not None, "Cannot reopen wrapper USDA"
src_layer.Export(str(wrapper))
print(f"WRAPPER_USD {wrapper} BYTES={wrapper.stat().st_size}")
