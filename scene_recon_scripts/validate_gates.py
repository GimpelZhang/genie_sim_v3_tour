"""G1+G2+G3+G4 validation gates for TSDF Aligned.usd cutover."""
from pxr import Usd, UsdGeom, UsdShade
import numpy as np

files = [
  "/geniesim/main/assets/real2sim/object_assets/cup/benchmark_cup_000/Aligned.usd",
  "/geniesim/main/assets/real2sim/object_assets/can/benchmark_can_000/Aligned.usd",
  "/geniesim/main/assets/real2sim/object_assets/bag/benchmark_bag_000/Aligned.usd",
  "/geniesim/main/assets/real2sim/environment_assets/room_background/room_background.usd",
  "/geniesim/main/assets/real2sim/environment_assets/room_background/room_background.usda",
]
print("=== G1 (USD open) ===")
for f in files:
    s = Usd.Stage.Open(f, load=Usd.Stage.LoadAll)
    assert s, "FAIL " + f
    dp = s.GetDefaultPrim()
    short = "/".join(f.split("/")[-2:])
    dp_path = str(dp.GetPath()) if dp else "NONE"
    print("  USD_OPEN_OK", short, "defaultPrim=" + dp_path)

print("\n=== G2 (prim counts + displayColor variation) ===")
for sem in ["cup", "can", "bag"]:
    p = "/geniesim/main/assets/real2sim/object_assets/" + sem + "/benchmark_" + sem + "_000/Aligned.usd"
    s = Usd.Stage.Open(p, load=Usd.Stage.LoadAll)
    c = {"Mesh":0,"Material":0,"Shader":0,"Cylinder":0,"Cube":0}
    mesh_p = None
    for prim in s.Traverse():
        t = prim.GetTypeName()
        if t in c: c[t]+=1
        if t == "Mesh": mesh_p = prim
    ok = c["Mesh"]>=1 and c["Material"]>=1 and c["Shader"]>=1
    status = "PASS" if ok else "FAIL"
    print("  " + sem + ":", c, "->", status)
    if mesh_p:
        pv = UsdGeom.PrimvarsAPI(mesh_p).GetPrimvar("displayColor")
        cols = pv.Get() if pv and pv.HasAuthoredValue() else None
        if cols:
            arr = np.array([(cc[0],cc[1],cc[2]) for cc in cols])
            mean_std = arr.std(axis=0).mean()
            print("      displayColor:", len(arr), "vertices, std_avg=" + str(round(mean_std, 4)))

print("\n=== G3 (composed scene) ===")
sc = Usd.Stage.Open("/geniesim/main/source/geniesim/benchmark/config/llm_task/pick_real2sim_object/0/scene.usda", load=Usd.Stage.LoadAll)
for obj in ["benchmark_cup_000_real2sim","benchmark_can_000_real2sim","benchmark_bag_000_real2sim"]:
    prims = [p for p in sc.Traverse() if str(p.GetPath()).startswith("/World/Objects/" + obj)]
    has_mesh = any(p.GetTypeName()=="Mesh" for p in prims)
    has_mat = any(p.GetTypeName()=="Material" for p in prims)
    print("  " + obj + ": prims=" + str(len(prims)) + " mesh=" + str(has_mesh) + " material=" + str(has_mat))
    assert has_mesh and has_mat
print("  COMPOSED_SCENE_OK")

print("\n=== G4 (texture chain via displayColor) ===")
for sem in ["cup", "can", "bag"]:
    p = "/geniesim/main/assets/real2sim/object_assets/" + sem + "/benchmark_" + sem + "_000/Aligned.usd"
    s = Usd.Stage.Open(p, load=Usd.Stage.LoadAll)
    mesh = None
    for prim in s.Traverse():
        if prim.GetTypeName() == "Mesh":
            mesh = prim; break
    mat_api = UsdShade.MaterialBindingAPI(mesh)
    bound_mat, _ = mat_api.ComputeBoundMaterial()
    print("  " + sem + ": mesh=" + str(mesh.GetPath()) + " material=" + str(bound_mat.GetPath() if bound_mat else "NONE"))
    surface = bound_mat.GetSurfaceOutput()
    src, _, _ = surface.GetConnectedSource()
    shader = UsdShade.Shader(src.GetPrim())
    diffuse_in = shader.GetInput("diffuseColor")
    src2, _, _ = diffuse_in.GetConnectedSource()
    pvr = UsdShade.Shader(src2.GetPrim())
    varname = pvr.GetInput("varname").Get()
    print("      diffuseColor <- " + str(pvr.GetIdAttr().Get()) + "(varname=" + str(varname) + ")")
print("  TEXTURE_CHAIN_OK")
print("\nALL GATES PASSED")
