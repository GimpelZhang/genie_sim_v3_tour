#!/usr/bin/env python3
"""G4b: Render head camera frame from real2sim scene via Isaac Sim.
Verify the textured mesh actually shows variation in pixels (not flat color).

Saves: /tmp/g4b_head_camera_render.jpg
"""
from __future__ import annotations
import os, sys
os.environ.setdefault("ALIEN_HEADLESS", "1")
os.environ.setdefault("SIM_REPO_ROOT", "/geniesim/main")

from isaacsim import SimulationApp
app = SimulationApp({"headless": True})

import numpy as np
from PIL import Image as PILImage
from pxr import Usd, UsdGeom, Sdf, Gf

# Open scene
SCENE = "/geniesim/main/source/geniesim/benchmark/config/llm_task/pick_real2sim_object/0/scene.usda"
ENV = "/geniesim/main/assets/real2sim/environment_assets/room_background/room_background.usda"

print(f"Loading background: {ENV}")
print(f"Loading scene: {SCENE}")

# Create combined stage
combined = Usd.Stage.CreateInMemory()
UsdGeom.SetStageMetersPerUnit(combined, 1.0)
UsdGeom.SetStageUpAxis(combined, UsdGeom.Tokens.z)
world_xf = UsdGeom.Xform.Define(combined, "/World")
combined.SetDefaultPrim(world_xf.GetPrim())

env_xform = UsdGeom.Xform.Define(combined, "/World/Environment")
env_xform.GetPrim().GetReferences().AddReference(ENV)
scene_xform = UsdGeom.Xform.Define(combined, "/World/Scene")
scene_xform.GetPrim().GetReferences().AddReference(SCENE)

combined_path = "/tmp/g4b_combined.usda"
combined.Export(combined_path)
print(f"Wrote combined stage: {combined_path}")

# Load into simulation
from isaacsim.core.utils.stage import open_stage, get_current_stage
open_stage(combined_path)
stage = get_current_stage()
print(f"Loaded stage with {sum(1 for _ in stage.Traverse())} prims")

# Add a head camera
cam_path = "/World/HeadCamera"
camera = UsdGeom.Camera.Define(stage, cam_path)
cam_xform = UsdGeom.Xformable(camera.GetPrim())
# Position camera looking at the table: table is at z=0.71, objects on it.
# Camera at (-0.8, 0, 1.3) looking toward (0, 0, 0.7)
cam_xform.AddTranslateOp().Set(Gf.Vec3d(-0.8, 0.0, 1.3))
# Look-at: rotate -30 deg X (look down) then 90 deg Y to face +X
cam_xform.AddRotateXOp().Set(-30.0)
cam_xform.AddRotateYOp().Set(-90.0)
camera.CreateFocalLengthAttr(20.0)
camera.CreateHorizontalApertureAttr(36.0)
camera.CreateClippingRangeAttr(Gf.Vec2f(0.05, 50.0))

# Force a few steps for hydra to compose
from isaacsim.core.api import World
try:
    world = World()
    world.reset()
    for i in range(20):
        world.step(render=True)
    print("World stepped 20 times")
except Exception as e:
    print(f"World step error (continuing): {e}")

# Try to capture an image via the replicator or directly via render product
try:
    import omni.replicator.core as rep
    rp = rep.create.render_product(cam_path, (640, 480))
    rgb_annot = rep.AnnotatorRegistry.get_annotator("rgb")
    rgb_annot.attach(rp)
    rep.orchestrator.step()
    img = rgb_annot.get_data()
    print(f"Captured RGB: shape={img.shape if hasattr(img,'shape') else None}")
    if hasattr(img, "shape") and img.size > 0:
        if img.dtype != np.uint8:
            img = (img * 255).clip(0,255).astype(np.uint8)
        arr = img[..., :3]
        PILImage.fromarray(arr).save("/tmp/g4b_head_camera_render.jpg", quality=92)
        # Texture metric on table region (center 50%)
        h, w = arr.shape[:2]
        roi = arr[int(0.35*h):int(0.78*h), int(0.25*w):int(0.75*w)]
        std = float(roi.reshape(-1,3).std(axis=0).mean())
        unique = int(np.unique((arr//32).reshape(-1,3).view(np.dtype((np.void, 3))), return_counts=False).size)
        print(f"RENDER_OK saved=/tmp/g4b_head_camera_render.jpg roi_std={std:.2f} unique_chunks={unique}")
    else:
        print(f"No image data: img={img}")
except Exception as e:
    import traceback
    traceback.print_exc()
    print(f"Replicator path failed: {e}")

app.close()
print("DONE")
