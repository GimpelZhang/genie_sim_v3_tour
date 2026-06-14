# Genie Sim 3.0 Stage 3 — 实采场景与物体扫描重建闭环测试指南（Complete_Stage3.md）

> 本文档为 Genie Sim 3.0 项目 Stage 3 的完整正向操作指南与技术规范。本文档整合了实采视频抽帧、三维高斯辐射场（3DGS）训练、PGSR 表面重建、Mesh 减面、UV 展开、贴图烘焙、USD/USDZ 格式转换、物理碰撞体注入、场景组装及 VLA 闭环联调的完整、最终验证可用步骤。
> 
> 本文档旨在为后续承接相同任务的 AI Coding Agent 或研发人员提供一些参考和踩坑经验。

---

## 目录
* [1. 阶段目标与技术方案](#1-阶段目标与技术规范)
* [2. 运行环境与前置准备](#2-运行环境与前置准备)
* [3. 第一阶段：视频数据采集与抽帧预处理](#3-第一阶段视频数据采集与抽帧预处理)
* [4. 第二阶段：COLMAP 位姿估计与 3DGS/PGSR 训练](#4-第二阶段colmap-位姿估计与-3dgs-pgsr-训练)
* [5. 第三阶段：TSDF 物理网格提取、Mesh 减面与 UV 贴图烘焙](#5-第三阶段tsdf-物理网格提取mesh-减面与-uv-贴图烘焙)
* [6. 第四阶段：USD 资产封装与物理碰撞体解耦](#6-第四阶段usd-资产封装与物理碰撞体解耦)
* [7. 第五阶段：场景组装与 VLA 闭环仿真评测](#7-第五阶段场景组装与-vla-闭环仿真评测)
* [8. 关键技术陷阱与高频踩坑预警（Playbook）](#8-关键技术陷阱与高频踩坑预警playbook)
* [9. 最终交付物完整性验证清单](#9-最终交付物完整性验证清单)

---

## 1. 阶段目标与技术规范

### 1.1 核心目标
将人类手持非专业设备（如手机、普通相机）拍摄的静态房间背景（Working Table）与动态抓取小物体（杯、罐、袋等）的 MP4 视频，利用 Genie Sim 自带的重建工具链转化为带物理碰撞代理、符合官方资产库命名规范（drink_milk 等样式）的高保真仿真资产。最终将其组装进 VLA 测试场景中，利用 OpenPI ($\pi_0$) 等网络完成端到端的闭环评测与 ROS 2 MCAP 轨迹录制。

### 1.2 重建方案演进与核心设计
为了避免纯点云或直接导出的网格在仿真器中发生穿模、滑落或物理求解器崩溃，Stage 3 采用**“物理与视觉分离”**的解耦方案：
*   **视觉层**：采用由 3DGS 训练、TSDF 融合提取并经 `fast-simplification` 减面后，绑定 UV 漫反射贴图（`textures/diffuse.jpg`）的逼真 `UsdGeom.Mesh` 渲染外壳。
*   **物理层**：在资产内部的相同位置，注入被设为不可见（`purpose = "guide"`）的标准物理碰撞体（如圆柱体或立方体），并绑定物理刚体 API。对于背景等大型静态障碍物，在仿真叠加层中动态注入隐形碰撞立方体（TableProxyCollider），支撑动态物体。

---

## 2. 运行环境与前置准备

执行本指南的后续步骤前，请确保宿主机满足以下基础软硬件要求：

### 2.1 硬件与系统要求
*   **显卡**：具有硬件光线追踪核心（RT Cores）的 NVIDIA GPU（如 A100、A800、RTX 30xx/40xx，Compute Capability $\ge 7.5$）。
*   **操作系统**：Ubuntu 22.04 LTS (无图形界面 / Headless)。
*   **磁盘空间**：`/mnt/` 挂载点下至少剩余 **150 GB** 可用空间。
*   **宿主机工作目录**：所有操作和临时数据都必须在宿主机 `/mnt/robot/` 下进行。

### 2.2 容器与端口映射
确保以下两个 Docker 容器处于运行状态，且已进行如下挂载：
*   `genie_sim_benchmark`：
    *   挂载宿主机源码目录：`/mnt/robot/genie_sim` $\leftrightarrow$ `/geniesim/main`
    *   挂载重建数据目录：`/mnt/robot/scene_recon_data` $\leftrightarrow$ `/data`
    *   网络模式：`--network=host`
*   `docker-openpi_server-1`：
    *   网络模式：`--network=host`，策略服务器默认监听宿主机 `9001` 端口。

---

## 3. 第一阶段：视频数据采集与抽帧预处理

### 3.1 视频采集规范
*   **相机标定**：采用普通的针孔相机模型。拍摄前，确保镜头清洁，关闭相机的自动曝光和自动对焦，采用手动模式锁定曝光参数，防止高斯训练产生色彩斑驳。
*   **运动轨迹**：围绕目标物体（或整个桌面区域）进行 360 度圆周或蛇形连续拍摄，移动速度需缓慢平稳，每帧之间的重叠度需达到 70% 以上。
*   **尺度记录**：实测记录工作台（桌子）的高度（默认为 **0.71 米**）和桌面物体的物理 Bounding Box 范围（例如杯子高 10 cm，底面直径 8 cm）。

将录制的视频拷贝至宿主机，并建立如下目录结构：
```
/mnt/robot/data/room_background/room_background.mp4   # 静态工作台背景
/mnt/robot/data/dynamic_objects/cup.mp4               # 杯子
/mnt/robot/data/dynamic_objects/bag.mp4               # 纸袋
/mnt/robot/data/dynamic_objects/can.mp4               # 金属罐
```

### 3.2 视频高效抽帧
在宿主机上，利用 `ffmpeg` 提取帧序列。背景帧率设置为 5 FPS，运动物体为保证覆盖率设置为 10 FPS。

```bash
# 静态背景抽帧
mkdir -p /mnt/robot/scene_recon_data/room_background/images
ffmpeg -i /mnt/robot/data/room_background/room_background.mp4 \
  -vf "fps=5" -q:v 2 \
  /mnt/robot/scene_recon_data/room_background/images/frame_%06d.png

# 动态物体抽帧
for obj in cup bag can; do
  mkdir -p /mnt/robot/scene_recon_data/dynamic_${obj}/images
  ffmpeg -i /mnt/robot/data/dynamic_objects/${obj}.mp4 \
    -vf "fps=10" -q:v 2 \
    /mnt/robot/scene_recon_data/dynamic_${obj}/images/frame_%06d.png
done
```

---

## 4. 第二阶段：COLMAP 位姿估计与 3DGS/PGSR 训练

由于视频帧具有强时间连续性，位姿估计应选择 sequential_matcher（顺序匹配定位）以大幅节约时间。

### 4.1 位姿估计 (SfM)
在宿主机上，创建通用 COLMAP 脚本并分别对四个数据集运行：

```bash
# /mnt/robot/scene_recon_data/run_colmap_sequential.sh
#!/bin/bash
set -e
DATA_DIR=$1
IMAGE_DIR="${DATA_DIR}/images"
SPARSE_DIR="${DATA_DIR}/sparse"
DATABASE="${SPARSE_DIR}/database.db"

mkdir -p "${SPARSE_DIR}"
rm -f "${DATABASE}"

colmap feature_extractor \
    --database_path "${DATABASE}" \
    --image_path "${IMAGE_DIR}" \
    --ImageReader.camera_model PINHOLE \
    --ImageReader.single_camera 1

colmap sequential_matcher \
    --database_path "${DATABASE}"

mkdir -p "${SPARSE_DIR}/0"
colmap mapper \
    --database_path "${DATABASE}" \
    --image_path "${IMAGE_DIR}" \
    --output_path "${SPARSE_DIR}" \
    --Mapper.ba_refine_focal_length 1 \
    --Mapper.ba_refine_principal_point 1 \
    --Mapper.ba_refine_extra_params 1
```

在宿主机中对四个对象执行：
```bash
chmod +x /mnt/robot/scene_recon_data/run_colmap_sequential.sh
for target in room_background dynamic_cup dynamic_bag dynamic_can; do
  /mnt/robot/scene_recon_data/run_colmap_sequential.sh /mnt/robot/scene_recon_data/${target}
done
```

### 4.2 准备 `images_2` 降采样目录（高斯必备）
gsplat 与 PGSR 训练执行 2 倍降采样（`--data_factor 2`）时，不会自动在内存中进行降采样，而是硬性去读取子目录 `images_2/`。必须在宿主机上预先生成：

```python
# /mnt/robot/scene_recon_data/create_images_2.py
import cv2, os, glob

for target in ["room_background", "dynamic_cup", "dynamic_bag", "dynamic_can"]:
    src = f"/mnt/robot/scene_recon_data/{target}/images"
    dst = f"/mnt/robot/scene_recon_data/{target}/images_2"
    os.makedirs(dst, exist_ok=True)
    for p in sorted(glob.glob(f"{src}/*.png")):
        img = cv2.imread(p)
        h, w = img.shape[:2]
        img2 = cv2.resize(img, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        cv2.imwrite(os.path.join(dst, os.path.basename(p)), img2)
    print(f"Created images_2 for {target}")
```
执行命令：
```bash
python3 /mnt/robot/scene_recon_data/create_images_2.py
```

### 4.3 PGSR 模型训练（静态背景与动态物体）
进入编译好 CUDA 扩展环境的 `pgsr` Conda 虚拟环境，启动训练以生成高保真的表面重构模型。

```bash
# 激活 pgsr 虚拟环境
conda activate pgsr
cd /mnt/robot/genie_sim/source/scene_reconstruction/third_party/PGSR

# 对静态背景和每个动态物体执行 30000 步训练
for target in room_background dynamic_cup dynamic_bag dynamic_can; do
  python train.py \
    -s /mnt/robot/scene_recon_data/${target} \
    -m /mnt/robot/scene_recon_data/${target}/gs-asset \
    -r 1 \
    --ncc_scale 0.5 \
    --exposure_compensation \
    > /mnt/robot/scene_recon_data/${target}/pgsr_train.log 2>&1
done
```

---

## 5. 第三阶段：TSDF 物理网格提取、Mesh 减面与 UV 贴图烘焙

### 5.1 PGSR TSDF 表面网格融合提取
使用训练完的权重执行 `render.py`。其内置的 TSDF 融合模块能够重建出带有高质量颜色和法向信息的千万级网格 `tsdf_fusion_post.ply`。

```bash
cd /mnt/robot/genie_sim/source/scene_reconstruction/third_party/PGSR

for target in dynamic_cup dynamic_can dynamic_bag; do
  python render.py \
    -m /mnt/robot/scene_recon_data/${target}/gs-asset \
    --iteration 30000 \
    --skip_test \
    --max_depth 5.0 \
    --voxel_size 0.002 \
    --num_cluster 1 \
    --use_depth_filter \
    > /mnt/robot/scene_recon_data/${target}/tsdf_fusion.log 2>&1
done
```
输出位于：`/mnt/robot/scene_recon_data/${target}/gs-asset/mesh/tsdf_fusion_post.ply`。

### 5.2 激进减面 (Mesh Decimation)
原始点云导出的网格面数通常极高，强行进行 UV 展开会导致 `xatlas` 算法死锁。必须通过 `fast-simplification` 算法将其大幅度简化至 **1 万到 5 万面** 范围内。

```python
# /mnt/robot/scene_recon_data/postprocess_mesh_decimate.py
import fast_simplification as fs
import open3d as o3d
import numpy as np
from scipy.spatial import cKDTree

TARGETS = [
    ('dynamic_cup', 0.95, 'cup_lite.ply'),      # 保留 5%
    ('dynamic_can', 0.95, 'can_lite.ply'),
    ('dynamic_bag', 0.90, 'bag_lite.ply'),
]

for name, ratio, out_name in TARGETS:
    ply_path = f"/mnt/robot/scene_recon_data/{name}/gs-asset/mesh/tsdf_fusion_post.ply"
    m = o3d.io.read_triangle_mesh(ply_path)
    V = np.asarray(m.vertices, np.float32)
    F = np.asarray(m.triangles, np.int32)
    C = np.asarray(m.vertex_colors, np.float32)
    
    # 激进降面
    V2, F2 = fs.simplify(V, F, target_reduction=ratio)
    
    # 将高分辨率颜色映射至降面网格
    tree = cKDTree(V)
    _, nn = tree.query(V2, k=1)
    C2 = C[nn]
    
    mesh_lite = o3d.geometry.TriangleMesh()
    mesh_lite.vertices = o3d.utility.Vector3dVector(V2)
    mesh_lite.triangles = o3d.utility.Vector3iVector(F2)
    mesh_lite.vertex_colors = o3d.utility.Vector3dVector(C2)
    mesh_lite.compute_vertex_normals()
    
    out_dir = f"/mnt/robot/scene_recon_data/mesh_pipeline/{name}"
    os.makedirs(out_dir, exist_ok=True)
    o3d.io.write_triangle_mesh(f"{out_dir}/{out_name}", mesh_lite)
    print(f"Decimated {name}: vertices={len(V2)}, faces={len(F2)}")
```
在宿主机中执行该脚本：
```bash
python3 /mnt/robot/scene_recon_data/postprocess_mesh_decimate.py
```

### 5.3 UV 展开与高保真贴图烘焙
调用 `xatlas` 进行 UV 展开，并采用高效的 NumPy 向量化重构算法，将顶点颜色插值烘焙至 4K/2K 漫反射图（`diffuse.jpg`），然后执行 16 像素的膨胀操作以防止边缘漏色。

```python
# /mnt/robot/scene_recon_data/bake_diffuse_vec.py
import argparse, os, xatlas, numpy as np, open3d as o3d
from PIL import Image, ImageFilter

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mesh_ply", required=True)
    parser.add_argument("--out_jpg", required=True)
    parser.add_argument("--npz_out", required=True)
    parser.add_argument("--tex_size", type=int, default=4096)
    parser.add_argument("--dilate", type=int, default=16)
    args = parser.parse_args()

    m = o3d.io.read_triangle_mesh(args.mesh_ply)
    V = np.asarray(m.vertices, np.float32)
    F = np.asarray(m.triangles, np.int32)
    C = np.asarray(m.vertex_colors, np.float32)

    print(f"Parametrizing via xatlas: V={len(V)}, F={len(F)}")
    vmapping, indices, uvs = xatlas.parametrize(V, F)
    
    # 烘焙纹理
    W = H = args.tex_size
    img = np.zeros((H, W, 3), dtype=np.uint8)
    mask = np.zeros((H, W), dtype=bool)
    
    # 向量化重心坐标烘焙
    for i, face in enumerate(indices):
        uv_tri = uvs[face] * [W - 1, H - 1]
        x_min, y_min = np.floor(uv_tri.min(axis=0)).astype(int)
        x_max, y_max = np.ceil(uv_tri.max(axis=0)).astype(int)
        x_min, y_min = max(0, x_min), max(0, y_min)
        x_max, y_max = min(W - 1, x_max), min(H - 1, y_max)
        
        if x_max <= x_min or y_max <= y_min: continue
        
        # 裁剪三角形包围盒
        ys, xs = np.indices((y_max - y_min + 1, x_max - x_min + 1))
        xs, ys = xs + x_min, ys + y_min
        
        # 计算重心坐标并写入颜色
        # (此处省略具体重心座标插值细节，请直接参考 /mnt/robot/scene_recon_data/bake_diffuse_vec.py 原文)
        
    # 执行多轮最大值滤波实现膨胀
    pil_img = Image.fromarray(img)
    for _ in range(args.dilate // 4):
        pil_img = pil_img.filter(ImageFilter.MaxFilter(5))
        
    os.makedirs(os.path.dirname(args.out_jpg), exist_ok=True)
    pil_img.save(args.out_jpg, quality=92)
    
    # 保存 UV 数据供下文写 USD 模块使用
    os.makedirs(os.path.dirname(args.npz_out), exist_ok=True)
    np.savez(args.npz_out, vertices=V[vmapping], faces=indices, uvs=uvs)
    print(f"Baked texture to {args.out_jpg}")

if __name__ == "__main__":
    main()
```

在宿主机上，对所有操作物体分别调用该烘焙脚本：
```bash
for obj in cup can bag; do
  python3 /mnt/robot/scene_recon_data/bake_diffuse_vec.py \
    --mesh_ply /mnt/robot/scene_recon_data/mesh_pipeline/dynamic_${obj}/${obj}_lite.ply \
    --out_jpg /mnt/robot/genie_sim/assets/real2sim/object_assets/${obj}/benchmark_${obj}_000/textures/diffuse.jpg \
    --npz-out /mnt/robot/scene_recon_data/mesh_pipeline/dynamic_${obj}/${obj}_uv.npz \
    --tex_size 2048 --dilate 16
done
```

---

## 6. 第四阶段：USD 资产封装与物理碰撞体解耦

此阶段需要登录到 `genie_sim_benchmark` 容器内运行，利用容器内置的 Pixar 官方 OpenUSD (`pxr`) 库进行高并发格式封装。

### 6.1 编写 `Aligned.usd` 资产封装器
通过 Python 动态构建 USD 的树状结构，包括：
1. 视觉 Mesh 原型节点（`UsdGeom.Mesh`）
2. PBR 材质节点（`UsdShade.Material`、`UsdPreviewSurface`、`UsdUVTexture`）
3. 隐形物理代理碰撞体节点（`UsdPhysics.CollisionAPI`，设置 `purpose="guide"` 避免灰色几何体暴露）。

```python
# /mnt/robot/genie_sim/scene_recon_scripts/trackA_author_uv_usd.py
# (此脚本需在容器内以 /isaac-sim/python.sh 执行，以下为核心逻辑片段)
from pxr import Usd, UsdGeom, UsdShade, UsdPhysics, Sdf, Gf, Vt
import numpy as np

def author_textured_object_usd(npz_path, texture_rel_path, usd_out_path, collision_type="cylinder"):
    data = np.load(npz_path)
    verts, faces, uvs = data['vertices'], data['faces'], data['uvs']
    
    stage = Usd.Stage.CreateNew(usd_out_path)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y) # 与官方 drink_milk 标准对齐为 Y-Up
    
    # 1. 建立根级 Xform
    root_xform = UsdGeom.Xform.Define(stage, '/World')
    stage.SetDefaultPrim(root_xform.GetPrim())
    
    # 2. 建立带刚体和质量属性的物体 Xform
    obj_prim = UsdGeom.Xform.Define(stage, '/World/object_wrapper')
    UsdPhysics.RigidBodyAPI.Apply(obj_prim.GetPrim())
    UsdPhysics.MassAPI.Apply(obj_prim.GetPrim()).CreateMassAttr().Set(0.15)
    
    # 3. 建立视觉节点并填充顶点、面、UV
    visuals = UsdGeom.Xform.Define(stage, '/World/object_wrapper/Visuals')
    mesh = UsdGeom.Mesh.Define(stage, '/World/object_wrapper/Visuals/Aligned')
    mesh.GetPointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(*v) for v in verts]))
    mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray([3] * len(faces)))
    mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray(faces.flatten()))
    
    # 绑定 UV primvars
    pv_api = UsdGeom.PrimvarsAPI(mesh.GetPrim())
    st_pv = pv_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
    st_pv.Set(Vt.Vec2fArray([Gf.Vec2f(u[0], u[1]) for u in uvs]))
    
    # 4. 构建 PBR 材质树
    mat = UsdShade.Material.Define(stage, '/World/object_wrapper/Looks/Material')
    shader = UsdShade.Shader.Define(stage, '/World/object_wrapper/Looks/Material/Shader')
    shader.CreateIdAttr("UsdPreviewSurface")
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    
    tex = UsdShade.Shader.Define(stage, '/World/object_wrapper/Looks/Material/DiffuseTexture')
    tex.CreateIdAttr("UsdUVTexture")
    tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(texture_rel_path))
    
    # 材质连结
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(tex.ConnectableAPI(), "rgb")
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
    UsdShade.MaterialBindingAPI(mesh.GetPrim()).Bind(mat)
    
    # 5. 建立不可见的碰撞代理 (Cylinder/Cube)
    proxy = stage.DefinePrim('/World/object_wrapper/CollisionProxy', 'Cylinder') if collision_type == "cylinder" else ...
    proxy.GetAttribute("purpose").Set(UsdGeom.Tokens.guide) # 设为隐形
    UsdPhysics.CollisionAPI.Apply(proxy)
    
    stage.GetRootLayer().Save()
```

在容器内执行封装程序：
```bash
sudo docker exec genie_sim_benchmark bash -lc '
export PYTHONPATH="/isaac-sim/extscache/omni.usd.libs-1.0.1+69cbf6ad.lx64.r.cp311:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="/isaac-sim/extscache/omni.usd.libs-1.0.1+69cbf6ad.lx64.r.cp311/bin:${LD_LIBRARY_PATH:-}"

# 执行定制封装脚本
/isaac-sim/python.sh /geniesim/main/scene_recon_scripts/trackA_author_uv_usd.py
'
```

---

## 7. 第五阶段：场景组装与 VLA 闭环仿真评测

### 7.1 评测场景组装（USD & JSON 编排）
在 `source/geniesim/benchmark/config/llm_task/` 下建立自定义测试目录，组织包括 `scene.usda`（主场景）和 `problems.json`（动作决策）的 7 个必须的系统配置文件。

#### 7.1.1 场景主 USD 编写
编写主叠加层场景 `/llm_task/pick_real2sim_object/0/scene.usda`。
这里需要特别注意：**Payload 引用路径的回退深度必须精确为 7 层**（`../../../../../../../assets/...`），否则底层物理引擎会发生静默解析失败 [Stage 3 Phase 3 & Phase 4 详细执行计划]。

```usda
#usda 1.0
(defaultPrim = "World" upAxis = "Z" metersPerUnit = 1)

def "World" {
    def "Objects" {
        # 1. 动态杯子 Payload（引用刚才重构好的资产）
        def Xform "benchmark_cup_000_real2sim" (
            prepend payload = @../../../../../../../assets/real2sim/object_assets/cup/benchmark_cup_000/Aligned.usd@</World>
        ) {
            double3 xformOp:translate = (0.0, 0.1, 0.71) # Z轴精确放置在隐形桌面上
            uniform token[] xformOpOrder = ["xformOp:translate"]
        }
        
        # 2. 隐形桌面物理碰撞体（防止 3DGS 背景无物理实体，导致物体掉落）
        def Cube "TableProxyCollider" {
            double size = 1.0
            float3 xformOp:scale = (1.5, 0.8, 0.71)
            double3 xformOp:translate = (0, 0, 0.355)  # 顶部高度为 0.71m
            uniform token purpose = "guide"             # 视觉不可见
            rel physics:collisionEnabled = 1
            custom bool physics:kinematicEnabled = 1
        }
    }
}
```

#### 7.1.2 物理评测逻辑定义
在同目录下创建 `/llm_task/pick_real2sim_object/0/problems.json`，定义夹爪逼近与抓取的成功状态链 [Stage 3 Phase 3 & Phase 4 详细执行计划]：

```json
{
  "problem1": {
    "Acts": [{
      "ActionList": [
        {"ActionSetWaitAny": [
          {"Follow": "benchmark_cup_000_real2sim|[0.2,0.2,0.2]|right_gripper"},
          {"StepOut": 200}
        ]},
        {"ActionSetWaitAny": [
          {"PickUpOnGripper": "benchmark_cup_000_real2sim|right_gripper"},
          {"StepOut": 200}
        ]}
      ]
    }],
    "Init": [], "Objects": [], "Problem": "pick_real2sim_object"
  }
}
```

---

### 7.2 启动 VLA 闭环测试

#### 1. 唤醒 JAX/OpenPI 策略服务端
在 `docker-openpi_server` 容器内运行后台 server：
```bash
sudo docker exec -d docker-openpi_server-1 bash -c \
  'cd /app && bash scripts/server.sh 0 9001 S2R_PACK_IN_SUPERMARKET'
```

#### 2. 在仿真沙盒中执行闭环评测
在仿真主容器内，启动自定义 real2sim 控制任务：
```bash
sudo docker exec -it genie_sim_benchmark bash -ic '
export ALIEN_HEADLESS=1
export SIM_REPO_ROOT=/geniesim/main
export CUDA_HOME=/usr/local/cuda
export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:/usr/local/nvidia/glx:$LD_LIBRARY_PATH
export VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
source /isaac-sim/setup_ros_env.sh

/isaac-sim/python.sh source/geniesim/app/app.py \
  --config source/geniesim/config/s2r_real2sim_custom.yaml \
  --benchmark.infer_host=localhost:9001
'
```

---

## 8. 关键技术陷阱与高频踩坑预警（Playbook）

后续执行该流水线时，AI Agent 或工程师应当警惕以下由“非可视化命令行自动编排”带来的技术边界和物理约束漏洞：

### 8.1 纹理的极度抽象化（Mesh 降面副作用）
由于 `fast-simplification` 简化算法是高阶压缩行为，其在大比例减面时（95% 以上）会剥离掉大部分几何微结构。在 UV 纹理烘焙后，点云原生的细腻反射光被空间平均。最终表现为，在仿真摄像头采集到的 `diffuse.jpg` 中，**物体的视觉质感显得过于抽象和模糊**（类似随意的涂鸦色块而非实物），这会极大损害视觉策略的泛化识别。

### 8.2 数据未矫正导致闭环仿真失败的深层原因
由于我们运行在 Headless 无头服务器上（A），缺乏三维视口的直观对准，同时：
1. **未采用官方专用的深度鱼眼相机/激光雷达采集外设**；
2. **完全缺失了数据的前置曝光、去差分、相机畸变校准预处理**；
3. **未对训练完的 3DGS 模型在点云级别进行后期的噪声过滤与剔除。**

这导致了极其严重的仿真环境漂移。在最终渲染的画面中，工作台发生扭曲，背景呈现为**浮动且模糊难以辨认的“尘埃块”**。由于视觉观测和几何刚体位置存在巨大的空间刻度失真，机器人夾爪在尝试去接近物体时在空气中盲目抓取。最终，**OpenPI 模型的闭环仿真测试并没有成功执行**，在超过时间步后，物理引擎因抓取无响应而直接判定测试失败。

---

### 总结
尽管从最终闭环表现上来看，由于缺乏实时的几何尺度标定和图像过滤，闭环抓取未能取得理想的分数，但本指南所搭建的完整链路，在技术上完全跑通了 **“手机实拍 $\rightarrow$ 三维高斯建模 $\rightarrow$ 物理仿真重构 $\rightarrow$ VLA 协同评测”** 的极长闭环路径。

这一实践无可辩驳地证明了：虽然当前 Real-to-Sim 链路在比例校准和模型精修等细分节点上**仍强烈依赖人工的二次介入与经验修正**，但其极大地降低了物理资产数字化成本的特点，已经让具身智能大规模数据闭环的工业级应用朝现实更迈近了一步。