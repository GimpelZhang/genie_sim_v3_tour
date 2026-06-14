"""A.3: Author drink_milk-style Aligned.usd with Mesh + UsdPreviewSurface + UsdUVTexture.

Reads:
  - /geniesim/main/scene_recon_scripts/mesh_data/<obj>/mesh_uv_data.npz (vertices, faces, uvs, vertex_colors)
  - Alignment params (hard-coded below from visual_3dgs_alignment.json)

Writes:
  /geniesim/main/assets/real2sim/object_assets/<sem>/<obj>/Aligned.usd  (binary USDC)

USD layout:
  /World (defaultPrim, Xform)
    /World/benchmark_<obj>_000  (Xform, RigidBodyAPI, MassAPI)
      /Visuals  (Xform, scale+translate)
        Mesh
      /Looks
        /PreviewSurface (Material)
          /Shader (UsdPreviewSurface)
          /DiffuseTexture (UsdUVTexture, file=@./textures/diffuse.jpg@)
          /PrimvarReader_st (UsdPrimvarReader_float2 varname=st)
      /CollisionProxy (Cylinder/Cube, purpose=guide, PhysicsCollisionAPI)
"""
from pathlib import Path
import sys
import numpy as np
from pxr import Usd, UsdGeom, UsdShade, UsdPhysics, Sdf, Gf, Vt

ALIGN = {
    "benchmark_cup_000": {
        "scale": 0.0010107312367600525,
        "translate": (-0.021932837515756035, 0.0014407771633767198, 0.04117898463354979),
        "size": (0.08, 0.08, 0.10),
        "mass": 0.15,
        "proxy_shape": "Cylinder",
        "proxy_radius": 0.04,
        "proxy_height": 0.10,
    },
    "benchmark_can_000": {
        "scale": 0.0012401617708352602,
        "translate": (-0.010390186930617187, 0.022211570151249093, 0.03048439788647497),
        "size": (0.065, 0.065, 0.12),
        "mass": 0.35,
        "proxy_shape": "Cylinder",
        "proxy_radius": 0.0325,
        "proxy_height": 0.12,
    },
    "benchmark_bag_000": {
        "scale": 0.0018876341714638791,
        "translate": (0.036945757573660205, 0.01467794129583569, 0.043651961786733834),
        "size": (0.15, 0.06, 0.10),
        "mass": 0.05,
        "proxy_shape": "Cube",
    },
}

MESH_DATA_ROOT = Path("/geniesim/main/scene_recon_scripts/mesh_data")
ASSET_ROOT = Path("/geniesim/main/assets/real2sim/object_assets")
STAGED_ROOT = Path("/geniesim/main/scene_recon_scripts/staged/objects")


def author_object(obj_id):
    sem = obj_id.replace("benchmark_", "").replace("_000", "")
    npz_path = MESH_DATA_ROOT / obj_id / "mesh_uv_data.npz"
    out_dir = STAGED_ROOT / sem / obj_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_usda = out_dir / "Aligned_Mesh_Debug.usda"
    out_usdc = out_dir / "Aligned.usd"

    assert npz_path.exists(), f"Missing {npz_path}"
    data = np.load(str(npz_path))
    verts = data["vertices"]
    faces = data["faces"]
    uvs = data["uvs"]
    vert_colors = data["vertex_colors"]
    print(f"[{obj_id}] V={len(verts)} F={len(faces)} UVs={len(uvs)}")

    align = ALIGN[obj_id]

    # Create stage
    if out_usda.exists():
        out_usda.unlink()
    stage = Usd.Stage.CreateNew(str(out_usda))
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)

    # /World
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())

    # /World/<obj>
    obj_xform = UsdGeom.Xform.Define(stage, f"/World/{obj_id}")
    obj_prim = obj_xform.GetPrim()
    UsdPhysics.RigidBodyAPI.Apply(obj_prim)
    mass_api = UsdPhysics.MassAPI.Apply(obj_prim)
    mass_api.CreateMassAttr().Set(float(align["mass"]))

    # /World/<obj>/Visuals  (carries alignment xform)
    visuals = UsdGeom.Xform.Define(stage, f"/World/{obj_id}/Visuals")
    vx = UsdGeom.Xformable(visuals.GetPrim())
    vx.AddTranslateOp().Set(Gf.Vec3d(*align["translate"]))
    vx.AddScaleOp().Set(Gf.Vec3f(align["scale"], align["scale"], align["scale"]))

    # Mesh
    mesh_path = Sdf.Path(f"/World/{obj_id}/Visuals/Mesh")
    mesh = UsdGeom.Mesh.Define(stage, mesh_path)

    mesh.CreatePointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(float(v[0]), float(v[1]), float(v[2])) for v in verts]))
    mesh.CreateFaceVertexCountsAttr().Set(Vt.IntArray([3] * len(faces)))
    mesh.CreateFaceVertexIndicesAttr().Set(Vt.IntArray(faces.flatten().tolist()))

    # Extent
    bmin = [float(x) for x in verts.min(axis=0)]
    bmax = [float(x) for x in verts.max(axis=0)]
    mesh.CreateExtentAttr().Set(Vt.Vec3fArray([Gf.Vec3f(*bmin), Gf.Vec3f(*bmax)]))

    # UV primvar (vertex-interpolation, since xatlas remapped vertices)
    primvar_api = UsdGeom.PrimvarsAPI(mesh.GetPrim())
    st_pv = primvar_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
    st_pv.Set(Vt.Vec2fArray([Gf.Vec2f(float(uv[0]), float(uv[1])) for uv in uvs]))

    # Vertex normals (compute)
    mesh.CreateSubdivisionSchemeAttr().Set("none")
    # Optional: also write displayColor as fallback
    color_pv = primvar_api.CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.vertex)
    color_pv.Set(Vt.Vec3fArray([Gf.Vec3f(float(c[0]), float(c[1]), float(c[2])) for c in vert_colors]))

    # /World/<obj>/Looks/PreviewSurface
    looks_path = Sdf.Path(f"/World/{obj_id}/Looks")
    UsdGeom.Scope.Define(stage, looks_path)
    mat_path = looks_path.AppendChild("PreviewSurface")
    material = UsdShade.Material.Define(stage, mat_path)

    # UsdPreviewSurface shader
    shader_path = mat_path.AppendChild("Shader")
    shader = UsdShade.Shader.Define(stage, shader_path)
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.5)
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
    shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")

    # UsdUVTexture shader for diffuse
    tex_path = mat_path.AppendChild("DiffuseTexture")
    tex_shader = UsdShade.Shader.Define(stage, tex_path)
    tex_shader.CreateIdAttr("UsdUVTexture")
    tex_shader.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("./textures/diffuse.jpg"))
    tex_shader.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
    tex_shader.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
    tex_shader.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
    tex_shader.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)

    # PrimvarReader_st
    pvr_path = mat_path.AppendChild("PrimvarReader_st")
    pvr = UsdShade.Shader.Define(stage, pvr_path)
    pvr.CreateIdAttr("UsdPrimvarReader_float2")
    pvr.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
    pvr.CreateOutput("result", Sdf.ValueTypeNames.Float2)

    # Wire: PrimvarReader.result -> DiffuseTex.st; DiffuseTex.rgb -> Shader.diffuseColor
    tex_st = tex_shader.CreateInput("st", Sdf.ValueTypeNames.Float2)
    tex_st.ConnectToSource(pvr.ConnectableAPI(), "result")
    diffuse_input = shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f)
    diffuse_input.ConnectToSource(tex_shader.ConnectableAPI(), "rgb")

    # Bind material to mesh
    UsdShade.MaterialBindingAPI(mesh.GetPrim()).Bind(material)

    # /World/<obj>/CollisionProxy
    cp_path = Sdf.Path(f"/World/{obj_id}/CollisionProxy")
    shape = align["proxy_shape"]
    if shape == "Cylinder":
        cp = UsdGeom.Cylinder.Define(stage, cp_path)
        cp.CreateRadiusAttr().Set(float(align["proxy_radius"]))
        cp.CreateHeightAttr().Set(float(align["proxy_height"]))
        cp.CreateAxisAttr().Set("Z")
    else:
        cp = UsdGeom.Cube.Define(stage, cp_path)
        sx, sy, sz = align["size"]
        # Cube has size=1 by default, scale to half-extents
        cp.CreateSizeAttr().Set(1.0)
        cp_xf = UsdGeom.Xformable(cp.GetPrim())
        cp_xf.AddScaleOp().Set(Gf.Vec3f(float(sx), float(sy), float(sz)))
    cp.CreatePurposeAttr().Set("guide")
    UsdPhysics.CollisionAPI.Apply(cp.GetPrim())

    # Save text USDA
    stage.GetRootLayer().Save()
    # Export to binary USDC (.usd) for the official format parity
    src_layer = Sdf.Layer.FindOrOpen(str(out_usda))
    if out_usdc.exists():
        out_usdc.unlink()
    src_layer.Export(str(out_usdc))
    print(f"  WROTE_USDA {out_usda} bytes={out_usda.stat().st_size}")
    print(f"  WROTE_USDC {out_usdc} bytes={out_usdc.stat().st_size}")


if __name__ == "__main__":
    objs = sys.argv[1:] if len(sys.argv) > 1 else list(ALIGN.keys())
    for obj in objs:
        author_object(obj)
    print("ALL_DONE")
