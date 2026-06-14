#!/usr/bin/env python3
"""Off-screen render validation: load the scene, step, capture viewport."""
import os
os.environ["ALIEN_HEADLESS"] = "1"

from isaacsim import SimulationApp
app = SimulationApp({"headless": True})

from isaacsim.core.api import World
from pxr import Usd, UsdGeom
import numpy as np
from PIL import Image

SCENE = "/geniesim/main/source/geniesim/benchmark/config/llm_task/pick_real2sim_object/0/scene.usda"
stage = Usd.Stage.Open(SCENE, load=Usd.Stage.LoadAll)
print("Scene loaded, validating...")

for obj in ["benchmark_cup_000", "benchmark_can_000", "benchmark_bag_000"]:
    vp = f"/World/Objects/{obj}_real2sim/{obj}/Visuals"
    prim = stage.GetPrimAtPath(vp)
    pts = UsdGeom.Points(prim)
    pa = pts.GetPointsAttr().Get()
    dc = pts.GetDisplayColorPrimvar()
    cv = dc.Get() if dc.HasAuthoredValue() else None
    print(f"  {obj}: points={len(pa) if pa else 0} colors={len(cv) if cv else 0}")

world = World()
world.reset()
print("World reset")

for i in range(10):
    world.step(render=True)
print("10 steps done")

out_dir = "/tmp/10_SAMPLES_DYN_FIX"
os.makedirs(out_dir, exist_ok=True)

try:
    import omni.kit.viewport.utility as vu
    viewport = vu.get_active_viewport()
    texture = viewport.get_texture()
    if texture is not None:
        raw = texture.get_cpu_array()
        if raw is not None:
            arr = raw[:,:,:3]
            fname = os.path.join(out_dir, "viewport_capture.jpg")
            Image.fromarray(arr).save(fname)
            r,g,b = arr[:,:,0].mean(), arr[:,:,1].mean(), arr[:,:,2].mean()
            uniq = len(np.unique(arr.reshape(-1,3), axis=0))
            print(f"viewport_capture.jpg: mean={arr.mean():.1f} std={arr.std():.1f} R={r:.1f} G={g:.1f} B={b:.1f} uniq={uniq}")
            print("CAPTURE_OK")
        else:
            print("get_cpu_array=None")
    else:
        print("texture=None")
except Exception as e:
    print(f"Viewport failed: {e}")
    try:
        import omni.replicator.core as rep
        cam = rep.create.camera(clipping_range=(0.01, 1000))
        rp = rep.create.render_product(cam, resolution=(640, 480))
        rgb_annot = rep.AnnotatorRegistry.get_annotator("rgb")
        rgb_annot.attach([rp])
        world.step(render=True)
        data = rgb_annot.get_data()
        if data is not None and len(data) > 0:
            arr = data[:,:,:3]
            fname = os.path.join(out_dir, "replicator_capture.jpg")
            Image.fromarray(arr).save(fname)
            r,g,b = arr[:,:,0].mean(), arr[:,:,1].mean(), arr[:,:,2].mean()
            uniq = len(np.unique(arr.reshape(-1,3), axis=0))
            print(f"replicator_capture.jpg: mean={arr.mean():.1f} std={arr.std():.1f} R={r:.1f} G={g:.1f} B={b:.1f} uniq={uniq}")
            print("CAPTURE_OK")
        rp.destroy()
    except Exception as e2:
        print(f"Replicator failed: {e2}")

app.close()
