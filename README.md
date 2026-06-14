# GENIE SIM V3 TOUR

---

> **GENIE SIM V3 TOUR** 是一个记录具身智能（Embodied AI）高仿真平台 **Genie Sim 3.0** 与多模态端到端 VLA 模型（**OpenPI $\pi_0$ 系列模型**）闭环评测与二次开发的实践探索仓库。本仓库系统整理了在一台无图形界面（Headless）的云服务器上，从零搭建基线闭环考场，到利用大语言模型（LLM）自动化生成场景，再到依靠人工实采视频进行三维高斯辐射场（3DGS）重建并导入仿真的完整演进过程。

---

## 🚀 项目主题与概览

![GENIE SIM V3 TOUR Theme Image](images/theme_placeholder.jpg) 

本项目旨在打通并拓展具身智能的“感知-决策-控制”完整物理闭环。整个项目的探索和演进路线分为以下三个核心阶段（Stages）：

*   **Stage 1（闭环仿真基线搭建）**：在 Headless 宿主机上完成 Genie Sim 3.0 与 OpenPI ($\pi_0$) 推理服务的容器化部署，解决 Vulkan/OpenGL 离屏渲染难题，实现标准的具身智能任务闭环评测并输出控制轨迹。
*   **Stage 2（大模型驱动场景生成）**：绕过官方 WebUI，利用 AI Agent（Claude Code）与大语言模型（DeepSeek-chat）通信构建 CLI 自动化场景生成流水线，生成自定义障碍物场景，并探索无约束条件下的物理碰撞失效边界。
*   **Stage 3（实采视频重建与导入）**：通过手机拍摄现实世界中的静态桌面与小物体，利用 COLMAP + 3DGS / PGSR 算法生成三维高斯渲染外壳，并在 Isaac Sim 中注入解耦的隐形物理碰撞代理，尝试将物理世界直接映射回仿真世界（Real-to-Sim）进行策略测试。

---

## 📦 1. Stage 1：具身智能 VLA 闭环仿真测试

在这一阶段，我们首先将高保真具身智能仿真器 Genie Sim 3.0 与 OpenPI ($\pi_0$) VLA 控制策略网络在 Ubuntu 22.04 (带24GB显存以上显卡) 服务器上完成了部署，并成功打通了基线任务的端到端闭环评测。

为了绕过无显示器 Headless 云环境下的渲染瓶颈，我们手动提取并挂载了宿主机的显卡 Vulkan 驱动至容器内，强制欺骗 Isaac Sim 开启离屏物理计算。同时，我们通过调整底层仿真循环的线程锁和取消注释代码，恢复了在仿真推进时自动记录 ROS 2 的 `.mcap` 控制包的功能。

*   **操作手册与避坑指南**：有关 Stage 1 基础镜像本地构建、代理配置、Vulkan 共享库挂载以及基线评测的详细步骤，请参阅：
    👉 [Wiki: Stage 1 基础运行与踩坑指南](https://github.com/GimpelZhang/genie_sim_v3_tour/wiki/Stage-1-Setup-and-Run) 

*   **补充信息 1（ROS2 Jazzy 部署）**：为了方便后续查看、解包和重放仿真运行后落盘的 `.mcap` 文件，需要在宿主机配置 ROS 2 环境。我们在 Ubuntu 22.04 (Jammy) 上编译并部署最新版 ROS 2 Jazzy 的实战指南，请参阅：
    👉 [Wiki: Ubuntu 22.04 安装 ROS2 Jazzy 踩坑实战](https://github.com/GimpelZhang/genie_sim_v3_tour/wiki/Ubuntu-22.04-ROS2-Jazzy-Installation-Guide) 

*   **补充信息 2（底层控制机制剖析）**：具身大模型每次推理需要耗费数十毫秒，无法满足物理引擎 30 Hz 的高频控制周期。本仓库详细剖析了 VLA 模型如何高效抽取 RGB-D 与本体感知数据，以及利用 **Action Chunking（动作块）** 缓存机制下发 50 步轨迹，通过 PhysX 阻尼关节逼近目标的底层回路，请参阅：
    👉 [Wiki: VLA 模型与仿真沙盒的底层通信及控制回路深度剖析](https://github.com/GimpelZhang/genie_sim_v3_tour/wiki/VLA-Simulation-Interface-and-Control-Loop) 

---
![OpenPI (π0) 模型在多仿真任务中的闭环测试录像](images/stage1_openpi_testing.gif)

---

---

## 🤖 2. Stage 2：大模型驱动场景自动化生成

Genie Sim 3.0 的一大飞跃是支持大语言模型直接输出 Scene DSL 代码来布局三维考场。在这一阶段，由于在无头服务器上无法运行官方指定的 Gradio 浏览器前端，且我们采用 Claude Code 自动化 Agent 编写代码，因此我们开发了一套全自动的命令行（CLI）场景生成方案。

通过编写特定的 Prompt 并附带 Exemplar 约束，`stage2_generate_scenes.py` 驱动 DeepSeek-chat 生成三维模型摆放代码（`LLM_RESULT.py`），并由主物理生成器进行实例化，在 `/llm_task` 下自动写入问题的触发逻辑。

我们在自动化中探索出了不少技术局限：由于完全依靠大模型进行数字坐标推算且无法在 Viewport 中人工对齐，大模型生成的障碍物和桌面高度经常与真实的碰撞盒产生冲突。在仿真物理引擎初始化的一瞬间，剧烈的物理碰撞重合力会导致**物体穿模，甚至在第一帧便直接像炮弹一样爆飞出视野范围**。

*   **操作手册与避坑指南**：关于 CLI 重组管线、解决容器 UID 1234 权限冲突、防止大模型函数签名幻觉以及物理失效案例的详细分析，请参阅：
    👉 [Wiki: Stage 2 场景自动化生成与物理约束剖析](https://github.com/GimpelZhang/genie_sim_v3_tour/wiki/Stage-2-Automated-Scene-Generation) 

---
![Stage 2 自动化场景中物体穿模与爆飞的异常仿真画面](images/stage2_anomaly_physics.gif)

---

---

## 📷 3. Stage 3：真实场景重建与导入测试（Real-to-Sim）

Stage 3 代表了我们将具身智能推向现实的最重要尝试：用普通智能手机拍摄现实生活中的静态桌面背景与小操作物体，通过 COLMAP 进行三维 SfM 匹配、`gsplat`/`PGSR` 训练重构出三维高斯辐射场。

为了能让这团“视觉全息投影”具备真实的刚体反馈，我们执行了 PGSR TSDF 网格提取与 **`fast-simplification` 激进减面算法**（将千万顶点的 Mesh 压缩到 3-5 万面左右），并利用 `xatlas` 进行 UV 重展、烘焙出 diffuse 贴图。然而，这也带了极大的局限性：激进的减面导致烘焙出的 **`textures/diffuse.jpg` 贴图纹理显得过于抽象和失真**，丢失了大部分物体的精致纹理。

随后，我们将背景转化为 house_2 风格的 Z-Up 独立点云 USDZ，并通过在仿真中注入不可见（`purpose = "guide"`）的标准 Cylinder 和 Cube 作为物理碰撞代理。

由于在 Headless 环境下缺乏人眼直接在图形界面（GUI）中拖拽、对齐的可能，且我们没有使用官方指定的专业鱼眼/激光采集硬件，也缺失了模型前置曝光校准与后期裁剪，空间内产生了严重的比例尺漂移和变形。从导出的 MCAP 中看，**仿真背景极其模糊且难以辨认**。由于视觉特征偏离了模型的神经网络先验，**OpenPI 的闭环仿真测试并没有成功执行**，右臂夹爪在虚空中偏离目标并最终超时报错。但这作为一次端到端的 Real-to-Sim 尝试，彻底验证了高维物理注入与组装的全部可行路径。

*   **操作手册与避坑指南**：关于 COLMAP 位姿、`images_2` 降采样、PGSR 编译与训练、3DGS 模型训练以及物理碰撞体分离式 USD 编写的完整步骤，请参阅：
    👉 [Wiki: Stage 3 真实场景 3DGS 重建与物理注入操作指南](https://github.com/GimpelZhang/genie_sim_v3_tour/wiki/Stage-3-Real-to-Sim-Reconstruction) 

---
![实采静态背景与动态操作物体的实际照片](images/stage3_real_photos.png)

---

### 🌟 3DGS 扫描渲染效果

![Room Background / Dynamic Cup 3DGS Model Visual Show](images/stage3_3dgs_viewer.gif)


---
### 🌟 3DGS Scene运行效果

![实采场景转化出的仿真场景闭环测试异常现象](images/stage3_real2sim_scene.gif)

![实采场景转化出的仿真场景闭环测试异常现象](images/stage3_real2sim_test.gif)

---

---

## 📌 总结

尽管 Stage 3 的实采闭环最终因为场景模型训练和对齐问题未能取得高分，但这套流水线的走通依然证明了**将轻量级三维扫描低成本转化为具备物理碰撞特性的仿真环境**的工业级可能。由于目前算法对人工几何标定仍有依赖，我们距离大规模全自动化数据闭环虽然还有一段技术路要走，但也已然更迈近了一步。

如果您对本项目或 VLA 模型的仿真评估感兴趣，欢迎阅读并在 Github 上提出 Issue 或共同贡献 Wiki！


