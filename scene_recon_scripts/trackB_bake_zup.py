"""Track B.1: Bake +90° X rotation into a Z_Up_clean USDA.

Input:  /geniesim/main/assets/objects/real2sim/room_background/Aligned.usda  (Y-up Points)
Output: /geniesim/main/scene_recon_scripts/staged/background/room_background_1_point_cloud_Z_Up_clean.usda

Run inside genie_sim_benchmark container:
    PYTHONPATH=/isaac-sim/extscache/omni.usd.libs-1.0.1+69cbf6ad.lx64.r.cp311:$PYTHONPATH
    /isaac-sim/python.sh /geniesim/main/scene_recon_scripts/trackB_bake_zup.py
"""
from pathlib import Path
from pxr import Usd, UsdGeom, Gf, Vt

src = Path("/geniesim/main/assets/objects/real2sim/room_background/Aligned.usda")
out_dir = Path("/geniesim/main/scene_recon_scripts/staged/background")
out_dir.mkdir(parents=True, exist_ok=True)
out = out_dir / "room_background_1_point_cloud_Z_Up_clean.usda"

stage_in = Usd.Stage.Open(str(src))
points_in = None
for p in stage_in.Traverse():
    if p.IsA(UsdGeom.Points):
        points_in = UsdGeom.Points(p)
        break
assert points_in is not None, "No UsdGeom.Points found"

raw_points = points_in.GetPointsAttr().Get()
raw_colors = points_in.GetDisplayColorAttr().Get()
raw_widths = points_in.GetWidthsAttr().Get()
print(f"INPUT points={len(raw_points)} colors={len(raw_colors) if raw_colors else 0} widths={len(raw_widths) if raw_widths else 0}")

# Bake current +90deg X rotation into the points:
# Y-up to Z-up via the same quaternion (0.7071068, 0.7071068, 0, 0) used in background.usda.
# That quaternion rotates +90deg about X: (x, y, z) -> (x, -z, y)
clean_points = Vt.Vec3fArray([Gf.Vec3f(p[0], -p[2], p[1]) for p in raw_points])

# Compute the extent for the new points
xs = [p[0] for p in clean_points]
ys = [p[1] for p in clean_points]
zs = [p[2] for p in clean_points]
w = float(raw_widths[0]) if raw_widths else 0.29126215
extent = Vt.Vec3fArray([
    Gf.Vec3f(min(xs) - w, min(ys) - w, min(zs) - w),
    Gf.Vec3f(max(xs) + w, max(ys) + w, max(zs) + w),
])

# Author new Z-up stage with single PointCloud prim, defaultPrim=/World
if out.exists():
    out.unlink()
stage_out = Usd.Stage.CreateNew(str(out))
UsdGeom.SetStageMetersPerUnit(stage_out, 1.0)
UsdGeom.SetStageUpAxis(stage_out, UsdGeom.Tokens.z)

world = UsdGeom.Xform.Define(stage_out, "/World")
stage_out.SetDefaultPrim(world.GetPrim())

pc = UsdGeom.Points.Define(stage_out, "/World/PointCloud")
pc.CreatePointsAttr().Set(clean_points)
if raw_colors:
    pc.CreateDisplayColorAttr().Set(raw_colors)
    pc.GetDisplayColorAttr().SetMetadata("interpolation", "vertex")
widths_attr = pc.CreateWidthsAttr()
widths_attr.Set(Vt.FloatArray([w] if not raw_widths else list(raw_widths)))
widths_attr.SetMetadata("interpolation", "constant")
pc.CreateExtentAttr().Set(extent)

stage_out.GetRootLayer().Save()
print(f"WROTE {out}  POINTS={len(clean_points)}  UP={UsdGeom.GetStageUpAxis(stage_out)}  BYTES={out.stat().st_size}")
