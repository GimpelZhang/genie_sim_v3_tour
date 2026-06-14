"""Author drink_milk-style Aligned.usd for room_background.

Uses the mesh + UV-mapped diffuse.jpg from PGSR TSDF.
Replaces the old Points-based USDZ wrapper.
"""
import numpy as np
from pxr import Usd, UsdGeom, UsdShade, UsdPhysics, Sdf, Gf, Vt
from pathlib import Path

# Plan-specified alignment for room_background (from background.usda original)
# scale=0.103, translate=(0.049, 0.914, 0.330), quaternion (0.7071068, 0.7071068, 0, 0) = +90° X
SCALE = 0.103
TRANSLATE = (0.049, 0.914, 0.330)
QUAT = (0.7071068, 0.7071068, 0.0, 0.0)  # w, x, y, z

NPZ = "/geniesim/main/scene_recon_scripts/mesh_uv_data/room_uv.npz"
OUT_DIR = Path("/geniesim/main/assets/real2sim/environment_assets/room_background")
out_usda = OUT_DIR / "Aligned_UV_Debug.usda"
out_usdc = OUT_DIR / "Aligned.usd"

data = np.load(NPZ)
verts = data["vertices"]
faces = data["faces"]
uvs = data["uvs"]
vert_colors = data["vertex_colors"]
print(f"V={len(verts)} F={len(faces)} UVs={len(uvs)}")

if out_usda.exists():
    out_usda.unlink()
stage = Usd.Stage.CreateNew(str(out_usda))
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)

world = UsdGeom.Xform.Define(stage, "/World")
stage.SetDefaultPrim(world.GetPrim())

room = UsdGeom.Xform.Define(stage, "/World/room_background")
rx = UsdGeom.Xformable(room.GetPrim())
rx.AddTranslateOp().Set(Gf.Vec3d(*TRANSLATE))
rx.AddOrientOp().Set(Gf.Quatf(QUAT[0], QUAT[1], QUAT[2], QUAT[3]))
rx.AddScaleOp().Set(Gf.Vec3f(SCALE, SCALE, SCALE))

mesh_path = Sdf.Path("/World/room_background/Mesh")
mesh = UsdGeom.Mesh.Define(stage, mesh_path)
mesh.CreatePointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(float(v[0]), float(v[1]), float(v[2])) for v in verts]))
mesh.CreateFaceVertexCountsAttr().Set(Vt.IntArray([3] * len(faces)))
mesh.CreateFaceVertexIndicesAttr().Set(Vt.IntArray(faces.flatten().tolist()))

bmin = [float(x) for x in verts.min(axis=0)]
bmax = [float(x) for x in verts.max(axis=0)]
mesh.CreateExtentAttr().Set(Vt.Vec3fArray([Gf.Vec3f(*bmin), Gf.Vec3f(*bmax)]))
mesh.CreateSubdivisionSchemeAttr().Set("none")

pv_api = UsdGeom.PrimvarsAPI(mesh.GetPrim())
st_pv = pv_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
st_pv.Set(Vt.Vec2fArray([Gf.Vec2f(float(uv[0]), float(uv[1])) for uv in uvs]))
color_pv = pv_api.CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.vertex)
color_pv.Set(Vt.Vec3fArray([Gf.Vec3f(float(c[0]), float(c[1]), float(c[2])) for c in vert_colors]))

# Material chain
looks_path = Sdf.Path("/World/room_background/Looks")
UsdGeom.Scope.Define(stage, looks_path)
mat_path = looks_path.AppendChild("PreviewSurface")
material = UsdShade.Material.Define(stage, mat_path)

shader_path = mat_path.AppendChild("Shader")
shader = UsdShade.Shader.Define(stage, shader_path)
shader.CreateIdAttr("UsdPreviewSurface")
shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.7)
shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")

pvr_path = mat_path.AppendChild("PrimvarReader_st")
pvr = UsdShade.Shader.Define(stage, pvr_path)
pvr.CreateIdAttr("UsdPrimvarReader_float2")
pvr.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
pvr.CreateOutput("result", Sdf.ValueTypeNames.Float2)

tex_path = mat_path.AppendChild("DiffuseTexture")
tex_shader = UsdShade.Shader.Define(stage, tex_path)
tex_shader.CreateIdAttr("UsdUVTexture")
tex_shader.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("./textures/diffuse.jpg"))
tex_shader.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
tex_shader.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
tex_shader.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
tex_st_input = tex_shader.CreateInput("st", Sdf.ValueTypeNames.Float2)
tex_st_input.ConnectToSource(pvr.ConnectableAPI(), "result")
tex_shader.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)

diffuse_input = shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f)
diffuse_input.ConnectToSource(tex_shader.ConnectableAPI(), "rgb")

UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
UsdShade.MaterialBindingAPI(mesh.GetPrim()).Bind(material)

# GroundProxyCollider (was in background.usda)
cp = UsdGeom.Plane.Define(stage, "/World/GroundProxyCollider")
cp.CreateAxisAttr().Set("Z")
cp.CreatePurposeAttr().Set("guide")
UsdPhysics.CollisionAPI.Apply(cp.GetPrim())

stage.GetRootLayer().Save()
src_layer = Sdf.Layer.FindOrOpen(str(out_usda))
if out_usdc.exists():
    out_usdc.unlink()
src_layer.Export(str(out_usdc))
print(f"WROTE_USDA {out_usda.stat().st_size}B  WROTE_USDC {out_usdc.stat().st_size}B")
