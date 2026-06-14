#!/usr/bin/env python3
"""G4 render-frame test for textured mesh assets.

Steps the scene briefly and prints whether textures are observed via primvar+material binding.
We don't need full Hydra rendering — just verify the USD composition has the material bound.
"""
from __future__ import annotations
import os, sys
os.environ.setdefault("ALIEN_HEADLESS", "1")

from pxr import Usd, UsdGeom, UsdShade, Sdf

SCENE = "/geniesim/main/source/geniesim/benchmark/config/llm_task/pick_real2sim_object/0/scene.usda"
stage = Usd.Stage.Open(SCENE, load=Usd.Stage.LoadAll)
print(f"Opened scene: {SCENE}")

problems = []
for obj in ["benchmark_cup_000", "benchmark_can_000", "benchmark_bag_000"]:
    root_xform_path = f"/World/Objects/{obj}_real2sim"
    print(f"\n=== {obj} ===")

    # Look under the composed obj for Mesh + Material
    visuals_path = f"{root_xform_path}/{obj}/Visuals"
    visuals_prim = stage.GetPrimAtPath(visuals_path)
    print(f"  Visuals prim: exists={visuals_prim.IsValid()}, path={visuals_path}")
    if visuals_prim.IsValid():
        for child in visuals_prim.GetChildren():
            print(f"    child: {child.GetName()} type={child.GetTypeName()}")

    # Find Mesh
    mesh_found = None
    for p in stage.Traverse():
        sp = str(p.GetPath())
        if sp.startswith(root_xform_path) and p.GetTypeName() == "Mesh":
            mesh_found = p
            break
    if not mesh_found:
        print(f"  FAIL: no Mesh prim under {root_xform_path}")
        problems.append(obj)
        continue
    print(f"  Mesh: {mesh_found.GetPath()}")
    mesh_geom = UsdGeom.Mesh(mesh_found)
    points = mesh_geom.GetPointsAttr().Get()
    fvi = mesh_geom.GetFaceVertexIndicesAttr().Get()
    print(f"    points={len(points) if points else 0} faces={(len(fvi)//3) if fvi else 0}")

    # Check material binding
    mat_api = UsdShade.MaterialBindingAPI(mesh_found)
    bound_mat, _ = mat_api.ComputeBoundMaterial()
    print(f"  Material binding: {bound_mat.GetPath() if bound_mat else 'NONE'}")
    if not bound_mat:
        print(f"  FAIL: no material binding")
        problems.append(obj)
        continue

    # Check shader chain
    surface = bound_mat.GetSurfaceOutput()
    if surface and surface.HasConnectedSource():
        src, _, _ = surface.GetConnectedSource()
        shader = UsdShade.Shader(src.GetPrim())
        print(f"  Surface shader: {shader.GetPath()} id={shader.GetIdAttr().Get()}")
        # Find diffuseColor input chain
        diffuse_input = shader.GetInput("diffuseColor")
        if diffuse_input and diffuse_input.HasConnectedSource():
            src2, _, _ = diffuse_input.GetConnectedSource()
            tex_shader = UsdShade.Shader(src2.GetPrim())
            print(f"    diffuseColor connected to: {tex_shader.GetPath()} id={tex_shader.GetIdAttr().Get()}")
            file_in = tex_shader.GetInput("file")
            if file_in:
                f = file_in.Get()
                print(f"    texture file asset: {f}")
            else:
                print(f"    WARNING: no file input on texture shader")
                problems.append(obj)
        else:
            print(f"    WARNING: diffuseColor has no connection")
            problems.append(obj)
    else:
        print(f"  WARNING: surface output has no connection")
        problems.append(obj)

    # Check UV primvar
    pv_api = UsdGeom.PrimvarsAPI(mesh_found)
    st_pv = pv_api.GetPrimvar("st")
    if st_pv and st_pv.HasAuthoredValue():
        uvs = st_pv.Get()
        print(f"  UV primvar 'st': {len(uvs) if uvs else 0} elements, interpolation={st_pv.GetInterpolation()}")
    else:
        print(f"  WARNING: no UV primvar 'st'")
        problems.append(obj)

print(f"\n=== Result: {'ALL_TEXTURED_OK' if not problems else 'PROBLEMS: ' + ','.join(problems)} ===")
sys.exit(0 if not problems else 1)
