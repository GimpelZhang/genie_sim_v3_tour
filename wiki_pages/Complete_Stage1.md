# Genie Sim 3.0 Phase 1 & Phase 2 安装实录

> 本文档记录了在一台无图形界面的云服务器（Ubuntu 22.04, RTX 4090 24GB, CUDA 11.8）上完成 Genie Sim 3.0 闭环仿真环境搭建的 Phase 1（基础环境与依赖初始化）和 Phase 2（下载资产与模型权重）的全过程。
>
> **重点标注了原计划中未提及但实际必须完成的额外工作**，以便其他人员或 AI Agent 遵照执行时少踩坑。

---

## 前置条件

| 项目 | 要求 |
|------|------|
| OS | Ubuntu 22.04 (Jammy) |
| GPU | NVIDIA RTX 4090 (24GB VRAM)，Server 驱动 |
| CUDA | 11.8 (`nvcc --version`) |
| 工作目录 | 所有操作在 `/mnt/robot/` 下进行 |
| 网络 | 需要代理访问 GitHub / nvcr.io / PyPI NVIDIA |
| sudo 权限 | 需要 sudo 密码 |

---

## Phase 1: 基础环境与依赖初始化

### Step 1.1: 克隆主仓库代码

```bash
cd /mnt/robot
git clone https://github.com/AgibotTech/genie_sim.git
cd genie_sim
```

> 无额外工作，按原计划执行即可。

### Step 1.2: 执行推理环境初始化脚本

原计划运行 `bash ./scripts/infer_setup.sh`，但该脚本含 `read -p` 交互式提示，在非交互环境下会卡住。

**实际执行：** 直接手动运行等价的 git clone 命令：

```bash
cd /mnt/robot/genie_sim
git clone -b genie_sim -c http.postBuffer=524288000 https://github.com/AgibotTech/ACoT-VLA.git ./openpi
```

> **额外工作 #1：** 跳过交互式脚本，手动 clone。如果网络不佳，可多次重试或配置 git 代理。

### Step 1.3: 构建与启动 Docker 环境

这是最复杂的步骤，原计划简单地 `docker compose up`，但实际上需要大量的额外工作。

#### 额外工作 #2：安装 Docker Engine

系统上未预装 Docker。需先安装 Docker Engine、Docker Compose 插件、NVIDIA Container Toolkit：

```bash
# 1. 添加 Docker 官方 GPG key 和仓库
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# 2. 安装 Docker
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# 3. 添加当前用户到 docker 组（之后需重新登录生效）
sudo usermod -aG docker $USER

# 4. 安装 NVIDIA Container Toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
  sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
  sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update
sudo apt-get install -y nvidia-container-toolkit

# 5. 配置 Docker 使用 NVIDIA runtime
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

#### 额外工作 #3：配置 Docker 代理

云服务器需要通过代理访问 `nvcr.io`、`github.com`、`pypi.nvidia.com` 等。Docker daemon 和构建过程都必须配置代理。

**3a. 配置 Docker daemon 代理（拉取镜像用）：**

```bash
sudo mkdir -p /etc/systemd/system/docker.service.d
sudo tee /etc/systemd/system/docker.service.d/proxy.conf > /dev/null << 'EOF'
[Service]
Environment="HTTP_PROXY=http://127.0.0.1:10900/"
Environment="HTTPS_PROXY=http://127.0.0.1:10900/"
Environment="NO_PROXY=localhost,127.0.0.1,10.0.0.0/8,192.168.0.0/16,172.16.0.0/12"
EOF
sudo systemctl daemon-reload
sudo systemctl restart docker
```

> 将 `127.0.0.1:10900` 替换为实际代理地址。

**3b. 配置 Docker daemon.json（镜像加速 + NVIDIA runtime）：**

```bash
sudo tee /etc/docker/daemon.json > /dev/null << 'EOF'
{
    "runtimes": {
        "nvidia": {
            "path": "nvidia-container-runtime",
            "runtimeArgs": []
        }
    },
    "registry-mirrors": [
        "https://docker.1ms.run",
        "https://docker.xuanyuan.me"
    ]
}
EOF
sudo systemctl restart docker
```

**3c. 配置 Docker 客户端代理（容器内进程使用）：**

```bash
sudo mkdir -p /etc/docker
sudo tee /etc/docker/config.json > /dev/null << 'EOF'
{
  "proxies": {
    "default": {
      "httpProxy": "http://127.0.0.1:10900/",
      "httpsProxy": "http://127.0.0.1:10900/",
      "noProxy": "localhost,127.0.0.1,10.0.0.0/8,192.168.0.0/16,172.16.0.0/12"
    }
  }
}
EOF
```

#### 额外工作 #4：原计划 `registry.agibot.com` 不可达

原计划的 `docker compose -f scripts/docker/compose.yml up --build -d` 指向 `openpi/scripts/docker/compose.yml`，而 genie_sim 主镜像原计划从 `registry.agibot.com/genie-sim/open_source:latest` 拉取，但该仓库从云服务器无法访问（连接超时）。

**解决方案：本地构建所有 Docker 镜像。**

需要构建的镜像有 3 个：

| 镜像 | 基础镜像 | 大小 | 说明 |
|------|----------|------|------|
| `nvcr.io/nvidia/isaac-sim:5.1.0` | — | 22.9GB | Isaac Sim 基础镜像（从 NGC 拉取） |
| `openpi_server` | `nvcr.io/nvidia/cuda` | 19.1GB | VLA Policy Server（本地构建） |
| `registry.agibot.com/genie-sim/open_source` | `isaac-sim:5.1.0` | 38.2GB | genie_sim 主镜像（本地构建） |

**拉取 Isaac Sim 基础镜像（需要代理 + 很长时间）：**

```bash
sudo docker pull nvcr.io/nvidia/isaac-sim:5.1.0
# 7.5GB 的层 + 解压，约需 30-60 分钟
```

**构建 openpi_server 镜像：**

```bash
cd /mnt/robot/genie_sim/openpi
# 必须传入代理环境变量，否则 uv sync 中的 git fetch 会失败
sudo http_proxy=http://127.0.0.1:10900/ \
      https_proxy=http://127.0.0.1:10900/ \
      all_proxy=http://127.0.0.1:10900/ \
      docker compose -f scripts/docker/compose.yml build
```

**构建 genie_sim 主镜像：**

```bash
cd /mnt/robot/genie_sim
# 必须使用 --network=host，否则 ROS2 apt-get 和 curl 无法访问外网
sudo docker build --network=host \
    --build-arg http_proxy=http://127.0.0.1:10900/ \
    --build-arg https_proxy=http://127.0.0.1:10900/ \
    -f ./scripts/dockerfile \
    -t registry.agibot.com/genie-sim/open_source:latest .
```

#### 额外工作 #5：修改 Dockerfile 解决构建失败

openpi 和 genie_sim 的 Dockerfile 在默认配置下都会因网络问题构建失败。需做以下修改：

**5a. `openpi/scripts/docker/serve_policy.Dockerfile` 修改：**

```diff
 ARG http_proxy
 ARG https_proxy
 ARG all_proxy
+ENV http_proxy=${http_proxy} \
+    https_proxy=${https_proxy} \
+    all_proxy=${all_proxy}
 ENV UV_LINK_MODE=copy \
     UV_PROJECT_ENVIRONMENT=/.venv \
     UV_PYTHON_DOWNLOADS=never \
     UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
     UV_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cu126 \
     UV_INDEX_STRATEGY=unsafe-best-match \
-    UV_HTTP_TIMEOUT=600 \
+    UV_HTTP_TIMEOUT=1800 \
     HF_ENDPOINT=https://hf-mirror.com
```

**改动说明：**
1. 将 `ARG` 转为 `ENV`：使 `git` 和 `curl` 等子进程能读取代理设置，否则 `uv sync` 中 `git fetch lerobot` 会超时失败
2. `UV_HTTP_TIMEOUT` 从 600s 增至 1800s：nvidia-cusparse 等大包下载慢，600s 不够

**5b. `scripts/dockerfile` 修改：**

在 `USER 1234:1234` 行之前，ROS2 安装步骤之前，插入代理配置：

```diff
 RUN usermod -aG sudo isaac-sim
 RUN echo "isaac-sim ALL=(ALL) NOPASSWD:ALL" >> /etc/sudoers.d/isaac-sim && chmod 0440 /etc/sudoers.d/isaac-sim
+
+# Proxy for network access
+ARG http_proxy
+ARG https_proxy
+ENV http_proxy=${http_proxy} \
+    https_proxy=${https_proxy}
+
 USER 1234:1234

 # install jazzy-ros
```

**改动说明：** `ros-jazzy-desktop` 包含 1000+ 个 deb 包，apt-get 无法直连 `packages.ros.org`，必须通过代理。将代理 ENV 设在 `USER` 切换之前、`apt-get install` 之后，可复用之前步骤的缓存层。

**重要：** 构建 genie_sim 主镜像时必须同时使用 `--network=host` 和 `--build-arg` 传入代理，缺一不可：
- `--network=host`：让 apt-get 能通过宿主机网络访问 ROS2 仓库
- `--build-arg http_proxy=...`：让 Dockerfile 中的 ENV 生效，curl/gitsubprocess 可使用代理

---

## Phase 2: 下载资产与模型权重

### Step 2.1: 下载 Genie Sim 仿真资产

```bash
cd /mnt/robot/genie_sim
git lfs install
git clone https://huggingface.co/datasets/agibot-world/GenieSimAssets ./assets
```

#### 额外工作 #6：安装 git-lfs

系统未预装 git-lfs，需手动安装：

```bash
sudo apt-get install -y git-lfs
```

> 注意：安装 git-lfs 时机需避开 Docker 安装进程（apt 锁冲突），若遇到 `dpkg lock` 错误，等 Docker 安装完成后再执行。

### Step 2.2: 下载 VLA 模型 Checkpoint

```bash
cd /mnt/robot/genie_sim
bash scripts/download_checkpoint.sh pack_in_supermarket
```

#### 额外工作 #7：安装 modelscope

下载脚本依赖 `modelscope` Python 包：

```bash
pip install modelscope
```

下载完成后，验证检查点目录：

```bash
ls ./openpi/checkpoints/pack_in_supermarket/
# 应包含：params/  train_state/  assets/  _CHECKPOINT_METADATA
```

> **已知问题：** `params/` 目录可能缺少 `manifest.ocdbt` 文件（Issue 中有报告）。若后续加载时报 `NOT_FOUND: Error opening "zarr" driver`，需手动从 ModelScope 网页端补下载 `manifest.ocdbt` 和 `_METADATA` 文件。

---

## 构建耗时参考

在 RTX 4090 云服务器上（代理带宽约 5-10 MB/s），各步骤的实测耗时：

| 步骤 | 耗时 | 说明 |
|------|------|------|
| Docker Engine + NVIDIA Toolkit 安装 | ~5 min | |
| Isaac Sim 镜像拉取 | ~40 min | 7.62GB 压缩 / 22.9GB 解压 |
| openpi_server 镜像构建 | ~60 min | CUDA 基础层 + uv sync (281 packages) |
| genie_sim 主镜像构建 | ~90 min | ROS2 desktop (1000+ deb) + pip 依赖 |
| HuggingFace Assets 克隆 | ~5 min | 15,520 文件 |
| Checkpoint 下载 | ~30 min | ~24GB 数据 |

**总耗时约 4-5 小时**（不含失败的重复构建）。

---

## 完整命令序列（从零开始）

以下为可按顺序执行的完整命令列表，假设代理地址为 `http://127.0.0.1:10900/`：

```bash
# ===== Phase 1: 环境搭建 =====

# 0. 设置 CUDA 环境变量
export CUDA_HOME=/usr/local/cuda

# 1.1 克隆 genie_sim
cd /mnt/robot
git clone https://github.com/AgibotTech/genie_sim.git
cd genie_sim

# 1.2 克隆 ACoT-VLA
git clone -b genie_sim -c http.postBuffer=524288000 https://github.com/AgibotTech/ACoT-VLA.git ./openpi

# --- 额外工作：安装 Docker ---
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER

# --- 额外工作：安装 NVIDIA Container Toolkit ---
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update
sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker

# --- 额外工作：配置 Docker 代理 ---
sudo mkdir -p /etc/systemd/system/docker.service.d
sudo tee /etc/systemd/system/docker.service.d/proxy.conf > /dev/null << 'EOF'
[Service]
Environment="HTTP_PROXY=http://127.0.0.1:10900/"
Environment="HTTPS_PROXY=http://127.0.0.1:10900/"
Environment="NO_PROXY=localhost,127.0.0.1,10.0.0.0/8,192.168.0.0/16,172.16.0.0/12"
EOF

sudo tee /etc/docker/daemon.json > /dev/null << 'EOF'
{
    "runtimes": {
        "nvidia": { "path": "nvidia-container-runtime", "runtimeArgs": [] }
    },
    "registry-mirrors": ["https://docker.1ms.run", "https://docker.xuanyuan.me"]
}
EOF

sudo tee /etc/docker/config.json > /dev/null << 'EOF'
{
  "proxies": {
    "default": {
      "httpProxy": "http://127.0.0.1:10900/",
      "httpsProxy": "http://127.0.0.1:10900/",
      "noProxy": "localhost,127.0.0.1,10.0.0.0/8,192.168.0.0/16,172.16.0.0/12"
    }
  }
}
EOF

sudo systemctl daemon-reload
sudo systemctl restart docker

# --- 额外工作：修改 Dockerfile ---
# 见上方 "额外工作 #5" 中的两处修改

# 1.3a 拉取 Isaac Sim 基础镜像
sudo docker pull nvcr.io/nvidia/isaac-sim:5.1.0

# 1.3b 构建 openpi_server
cd /mnt/robot/genie_sim/openpi
sudo http_proxy=http://127.0.0.1:10900/ https_proxy=http://127.0.0.1:10900/ all_proxy=http://127.0.0.1:10900/ \
    docker compose -f scripts/docker/compose.yml build

# 1.3c 构建 genie_sim 主镜像
cd /mnt/robot/genie_sim
sudo docker build --network=host \
    --build-arg http_proxy=http://127.0.0.1:10900/ \
    --build-arg https_proxy=http://127.0.0.1:10900/ \
    -f ./scripts/dockerfile \
    -t registry.agibot.com/genie-sim/open_source:latest .

# ===== Phase 2: 资产与权重下载 =====

# --- 额外工作：安装 git-lfs 和 modelscope ---
sudo apt-get install -y git-lfs
pip install modelscope

# 2.1 下载仿真资产
cd /mnt/robot/genie_sim
git lfs install
git clone https://huggingface.co/datasets/agibot-world/GenieSimAssets ./assets

# 2.2 下载模型 Checkpoint
bash scripts/download_checkpoint.sh pack_in_supermarket
```

---

## 故障排除补充

以下问题在原 Troubleshooting 指南之外，是本次实测中遇到的新问题：

### 1. Docker 构建中 `uv sync` 失败：`Failed to download nvidia-cusparse-cu12`

**症状：** `uv sync` 报 `Failed to download distribution due to network timeout`

**对策：** 将 `UV_HTTP_TIMEOUT` 从 600 增至 1800（修改 `serve_policy.Dockerfile`）

### 2. Docker 构建中 `git fetch lerobot` 失败：`GnuTLS recv error (-9)`

**症状：** `uv sync` 依赖的 lerobot 从 GitHub clone 超时

**对策：**
- 在 Dockerfile 中将 `ARG http_proxy/https_proxy` 转为 `ENV`，使 git 子进程能继承代理
- 构建时显式传入代理环境变量：`sudo http_proxy=... https_proxy=... docker compose build`

### 3. Docker 构建中 `apt-get install ros-jazzy-desktop` 失败：`Connection timed out`

**症状：** ROS2 仓库的 deb 包下载超时

**对策：** 使用 `--network=host` 构建，并在 Dockerfile 中配置代理 ENV

### 4. apt 锁冲突

**症状：** `E: 无法获得锁 /var/lib/dpkg/lock-frontend`

**对策：** 等待其他 apt 进程（如 Docker 安装）完成后再执行 apt 命令。可用 `ps aux | grep apt` 检查。

### 5. `registry.agibot.com` 不可达

**症状：** `docker pull registry.agibot.com/...` 超时

**对策：** 改为本地构建：`docker build -f ./scripts/dockerfile -t registry.agibot.com/genie-sim/open_source:latest .`

---

## 验证清单

Phase 1 和 Phase 2 完成后，应确认以下内容：

```bash
# 1. Docker 镜像齐全
sudo docker images
# 应包含：
#   nvcr.io/nvidia/isaac-sim:5.1.0
#   openpi_server:latest
#   registry.agibot.com/genie-sim/open_source:latest

# 2. HuggingFace Assets
ls /mnt/robot/genie_sim/assets/
# 应包含：background/ external/ interaction/ mujoco/ objects/ real2sim/ robot/ tools/

# 3. VLA Checkpoint
ls /mnt/robot/genie_sim/openpi/checkpoints/pack_in_supermarket/
# 应包含：params/ train_state/ assets/ _CHECKPOINT_METADATA
```

完成后可继续执行 Stage 1 计划中的 Phase 3（启动闭环仿真测试）和 Phase 4（结果验证）。

# Genie Sim 3.0 — Phase 3 & 4 实施指南（含踩坑调试）

> 本文档记录了在无头云服务器上完成 Genie Sim 3.0 Stage1 Phase 3（启动闭环仿真）和 Phase 4（结果验证）的全过程，重点记录调试中遇到的每一个坑及其解决方案，以便他人或其他 Agent 直接参照执行。
>
> **环境前提**：Ubuntu 22.04, NVIDIA A800-SXM4-40GB, CUDA 11.8, 无图形界面，sudo 密码需要时使用。

---

## 前置条件（Phase 1 & 2 已完成）

- genie_sim 源码已克隆到 `/mnt/robot/genie_sim/`
- Docker 镜像已构建：`registry.agibot.com/genie-sim/open_source:latest`（genie_sim）和 `openpi_server`（策略服务器）
- Assets 已下载到 `/mnt/robot/genie_sim/assets/`
- Checkpoint 已下载到 `/mnt/robot/genie_sim/openpi/checkpoints/pack_in_supermarket/`
- **关键**：checkpoint 中的 `manifest.ocdbt` 和 `_METADATA` 文件可能缺失，需从 ModelScope 网页端手动下载补齐，否则推理时会报 `NOT_FOUND: Error opening "zarr" driver`

---

## Phase 3: 启动闭环仿真测试

### Step 3.1: 启动 VLA Policy Server

**目标**：在 Docker 容器中启动 OpenPI π0 推理服务，监听端口 9001。

```bash
cd /mnt/robot/genie_sim/openpi

# 启动 openpi_server 容器（需要代理时加上 proxy 环境变量）
sudo http_proxy=http://127.0.0.1:10900/ https_proxy=http://127.0.0.1:10900/ \
    docker compose -f scripts/docker/compose.yml up -d
```

#### 坑 1: CUDA_VISIBLE_DEVICES 错误

`scripts/server.sh` 的第一个参数是 GPU 编号（`cart_num`），默认会设为 `CUDA_VISIBLE_DEVICES=1`。如果服务器只有一块 GPU（GPU 0），推理会失败。

**解决方案**：确保 `CUDA_VISIBLE_DEVICES=0`。修改 `server.sh` 或在启动后手动设置环境变量。我们的环境中只有 GPU 0，所以必须确保策略服务器使用 GPU 0。

#### 验证 Policy Server 启动

```bash
# 检查容器运行状态
sudo docker ps | grep openpi

# 检查端口监听
sudo docker exec docker-openpi_server-1 bash -c 'ss -tlnp | grep 9001'
# 应看到 0.0.0.0:9001 被监听
```

### Step 3.2: 准备宿主机环境

在启动 genie_sim 容器之前，需要在宿主机上完成以下准备工作：

```bash
# 1. 创建必要的目录（entrypoint.sh 有 set -e，目录不存在会导致 setfacl 失败）
sudo mkdir -p /mnt/robot/genie_sim/source/geniesim/benchmark/saved_task/table_task_g1

# 2. 创建 NVIDIA GL/Vulkan 库的临时目录
mkdir -p /tmp/nvidia-libs

# 3. 从宿主机复制 NVIDIA GL 库到临时目录
# 这些库需要挂载到容器内，因为 Docker NVIDIA toolkit 不会自动注入 GL/Vulkan 库
cp /usr/lib/x86_64-linux-gnu/libGLX_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libEGL_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libGLESv2_nvidia.so.2 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libnvidia-glcore.so.* /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libnvidia-egl-wayland.so.1 /tmp/nvidia-libs/ 2>/dev/null || true
cp /usr/lib/x86_64-linux-gnu/libnvidia-egl-gbm.so.1 /tmp/nvidia-libs/ 2>/dev/null || true

# 复制 Vulkan ICD 文件
mkdir -p /tmp/nvidia-libs/vulkan
cp /usr/share/vulkan/icd.d/nvidia_icd.json /tmp/nvidia-libs/vulkan/
```

#### 坑 2: 容器内缺少 NVIDIA GL/Vulkan 库

Docker NVIDIA runtime 会注入计算库（CUDA、cuBLAS 等），但**不会注入 GL/Vulkan 渲染库**。Isaac Sim 的 RTX 渲染器需要这些库才能在无头模式下工作。

**症状**：Isaac Sim 启动时报 Vulkan `ERROR_INCOMPATIBLE_DRIVER`，相机图像返回空数组（shape=(0,)）。

**解决方案**：从宿主机复制匹配的 GL 库，挂载到容器的 `/usr/local/nvidia/glx`。

#### 坑 3: NVIDIA 驱动版本不匹配导致 RTX 渲染失败

这是一个非常隐蔽的坑。NVIDIA 的 Vulkan `driverVersion` 字段使用打包编码而非实际版本号。例如：
- 驱动 535.288.01 → Vulkan 报告 driverVersion = 535.32
- Isaac Sim 检查 driverVersion >= 535.129 → 读到 535.32，**误判为过旧**

**症状**：`RTX driver verification failed`，即使驱动版本远超要求。

**解决方案**：升级到 NVIDIA 驱动 580+，其版本编码无歧义：
```bash
# 添加 NVIDIA 驱动 PPA
sudo add-apt-repository ppa:graphics-drivers/ppa
sudo apt update

# 安装驱动 580（通过 apt 而非手动 runfile，确保 GL 库正确安装）
sudo apt install nvidia-driver-580

# 重启
sudo reboot

# 重启后验证
nvidia-smi  # 应显示 Driver Version: 580.x
```

**重要**：必须通过 `apt install` 安装驱动，而非手动 `.run` 文件安装。手动安装的驱动可能导致 GL 库版本与内核模块不一致。

### Step 3.3: 启动 genie_sim 容器

修改 `scripts/start_headless.sh`，在 `docker run` 命令中添加 NVIDIA GL 库挂载：

```bash
# 在 docker run 命令中添加以下挂载参数：
-v /tmp/nvidia-libs:/usr/local/nvidia/glx:ro \
-e VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json \
```

或者直接用 `docker exec` 的方式运行（推荐，更容易调试）：

```bash
# 启动容器（原方式）
cd /mnt/robot/genie_sim
sudo bash scripts/start_headless.sh
```

#### 坑 4: Assets 软链接路径错误

在宿主机上创建 assets 软链接时，必须使用**容器内路径**而非宿主机路径：

```bash
# 错误！（在宿主机执行时创建的是宿主机绝对路径）
ln -s /mnt/robot/genie_sim/assets /mnt/robot/genie_sim/source/geniesim/assets

# 正确！（容器内的代码路径是 /geniesim/main/）
# 在容器内执行：
ln -s /geniesim/main/assets /geniesim/main/source/geniesim/assets
```

#### 坑 5: entrypoint.sh 中 setfacl 失败导致容器退出

`entrypoint.sh` 开头有 `set -e`，如果 `setfacl` 的目标目录不存在，脚本会直接退出，容器无法启动。

**解决方案**：在启动容器前，在宿主机上预创建所有需要的目录：
```bash
sudo mkdir -p /mnt/robot/genie_sim/source/geniesim/benchmark/saved_task/table_task_g1
```

### Step 3.4: 在容器内运行基准测试

容器启动后，通过 `docker exec` 运行基准测试：

```bash
sudo docker exec genie_sim_benchmark bash -c '
export ALIEN_HEADLESS=1
export SIM_REPO_ROOT=/geniesim/main
export ROS_DISTRO=jazzy
export ROS_VERSION=2
export ROS_PYTHON_VERSION=3
export ROS_LOCALHOST_ONLY=1
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:/usr/local/nvidia/glx
export VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
source /isaac-sim/setup_ros_env.sh

/isaac-sim/python.sh source/geniesim/app/app.py \
  --config source/geniesim/config/s2r_pack_in_supermarket.yaml \
  --benchmark.infer_host=localhost:9001
'
```

#### 坑 6: ALIEN_HEADLESS=1 缺失导致 IK 求解器失败

在无图形界面的云服务器上，必须设置 `ALIEN_HEADLESS=1`，否则 Lula IK 逆运动学求解器会报错。

#### 坑 7: rclpy ModuleNotFoundError

Isaac Sim 的 ROS2 bridge 扩展自带的 `rclpy` 库不在默认 Python 路径中。需要手动设置：

```bash
export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:$LD_LIBRARY_PATH
```

#### 坑 8: CUDA_HOME 未设置

如果遇到 `No such file or directory: ':/usr/local/cuda-11.8/bin/nvcc'` 错误：

```bash
export CUDA_HOME=/usr/local/cuda
```

#### 坑 9: --config 参数格式

`--config` 参数需要传递 YAML 配置文件的路径，而不是任务名称：

```bash
# 错误
--config s2r_pack_in_supermarket

# 正确
--config source/geniesim/config/s2r_pack_in_supermarket.yaml
```

### Step 3.5: 验证仿真正常运行

运行后观察日志，确认以下关键节点：

1. **Isaac Sim 加载**：约 28-35 秒，应看到 `app ready`
2. **RTX 驱动检查通过**：不应有 `RTX driver verification failed`
3. **rclpy 加载成功**：`rclpy.init()` 不报错
4. **场景加载**：G1 机器人模型和场景物体加载
5. **相机图像正常**：`DEBUG image shapes: head=(800, 1280, 3), left=(480, 848, 3), right=(480, 848, 3)`
   - 如果形状为 `(0,)` 或空，说明 RTX 渲染失败，检查驱动和 GL 库
6. **策略推理成功**：`policy.at call model infer` 后正常返回动作
7. **物理仿真运行**：`[Physics Callback] ~23 Hz`

---

## Phase 4: 结果验证与记录

### Step 4.1: 监控控制循环

基准测试运行时，观察以下指标：

| 指标 | 期望值 |
|------|--------|
| 物理仿真频率 | ~23 Hz |
| 策略推理间隔 | 每 50 步（~2.2 秒） |
| 头部相机 | (800, 1280, 3) |
| 手部相机 | (480, 848, 3) |
| 深度图 | uint16 编码 |
| 本体感知 | 32 维状态 + 6DOF EEF |
| 动作输出 | 21 维关节目标 |

### Step 4.2: 提取评估结果

基准测试完成后，评估结果自动保存到：

```
/geniesim/main/output/benchmark/table_task_g1/pack_in_supermarket/evaluate_ret_00.json
```

从容器复制到宿主机：

```bash
mkdir -p /mnt/robot/benchmark_results
sudo docker cp genie_sim_benchmark:/geniesim/main/output/benchmark/table_task_g1/pack_in_supermarket/evaluate_ret_00.json /mnt/robot/benchmark_results/
```

#### 结果解读

评估 JSON 结构：
```json
{
  "details": [
    {
      "task_instruction": "right arm picks up the X, right arm places the X into the bag",
      "result": {
        "scores": {
          "STEPS": [
            {"step": 0, "name": "Inside", "score": 1.0}  // 最终放置步骤
          ],
          "E2E": 1  // 端到端分数：1=成功，0=失败
        }
      },
      "duration": 63.7  // 该 episode 耗时（秒）
    }
  ],
  "statistics": {
    "average": 0.9  // 所有 episode 平均成功率
  }
}
```

**我们的实测结果**：10 个 episode，9 成功，**成功率 90%**。

#### 坑 10: 录制需要 ROS2，且 `record_rosbag()` 在源码中被注释掉了

`benchmark.record=true` 不会直接生成 `.mp4` 视频。录制功能依赖 ROS2 bag 记录（需要 `enable_ros: true`），并且需要修复源码中被注释掉的 `record_rosbag()` 调用。

**完整修复步骤**（缺一不可，否则不会有任何 rosbag 文件落盘）：

1. **配置文件**：在 `source/geniesim/config/<task>.yaml` 中同时设置：
   ```yaml
   app:
     enable_ros: true
   benchmark:
     record: true
   ```

2. **源码补丁**：仓库默认状态下，`source/geniesim/app/controllers/api_core.py` 在 `set_record_topics()` 内部把 `self.record_rosbag()` 调用注释掉了（约第 1315 行）。必须取消注释：
   ```python
   self.record_topic_list = record_topic_list
   self.record_rosbag()   # 仓库默认是注释掉的，必须打开
   ```

3. **运行后输出**：`.mcap` 文件（ROS2 Jazzy 默认 bag 格式）保存在：
   ```
   /geniesim/main/output/recording_data/<sub_task_name>/<N>/<N>_0.mcap
   /geniesim/main/output/recording_data/<sub_task_name>/<N>/metadata.yaml
   ```
   `<N>` 由 `process_recording_path()` 从 1 开始自增（注意：episode 编号在评估 JSON 里是 0–9，但 rosbag 目录是 1–10）。

录制的主题（G1 机器人）：`/tf`、`/joint_states`、`/record/camera_rgb`、`/record/head_camera_rgb`、`/record/left_camera_rgb`、`/record/right_camera_rgb`、`/record/static_info`。每集 rosbag 约 180–365 MB，10 集共约 2 GB。

#### 坑 11: 开启 `enable_ros: true` 后 `_collect_init_physics` 120s 超时导致工作线程崩溃，但 Isaac 渲染线程仍在 99% CPU 空转（看起来像挂死）

**这是踩 ROS 录制功能时最隐蔽的坑**。`api_core.py` 中所有走 `run_on_render_loop()` 的同步调用默认超时是 120 秒。当 `enable_ros: false` 时，渲染循环只跑 RTX 渲染，120 秒足以完成场景物理收集 (`_collect_init_physics`)；但当 `enable_ros: true` 时，渲染循环要额外做 ROS 主题发布，工作量增加 20–25%，最终导致 `_collect_init_physics` 在 120 秒内完不成。

**症状**：
- 日志最后一行卡在 `[Physics Callback] xx.xx Hz` 并以 ~18 Hz 持续刷屏（看起来仿真在跑）
- Python 进程 99% CPU、内存稳定增长
- 但 `policy server` 端永远不会收到第一次 `infer` 请求
- 没有任何 `EPISODE FILE` 标记
- 在 log 中向上找会发现：
  ```
  ERROR    [logger.py:76] run_on_render_loop timed out after 120s for _collect_init_physics
  TimeoutError: run_on_render_loop: _collect_init_physics did not complete within 120s
  Exception in thread Thread-2 (worker):
    File ".../task_benchmark.py", line 153, in evaluate_policy
      self.api_core.collect_init_physics()
  ```
- Worker 线程（跑 benchmark 主循环的那个）已经挂掉，但 Isaac kit 主线程仍在跑渲染循环，所以进程不会退出

**根因**：`api_core.py` 第 428–429 行：
```python
def collect_init_physics(self):
    self.run_on_render_loop(self._collect_init_physics)   # 默认 timeout=120
```

**解决方案**：把 `_collect_init_physics` 的超时显式提升到 600 秒（其他 `run_on_render_loop` 调用 120 秒够用）：
```python
def collect_init_physics(self):
    self.run_on_render_loop(self._collect_init_physics, timeout=600)
```

#### 坑 12: openpi compose 容器不会自动启动 policy server

`openpi/scripts/docker/compose.yml` 没有定义 `command` 字段，所以 `docker compose up -d` 只会让容器以 `/bin/bash` 进入空闲状态，**不会**自动运行 `serve_policy.py`。需要在 compose up 之后手动启动：

```bash
sudo docker exec -d docker-openpi_server-1 bash -c \
  'cd /openpi && bash scripts/server.sh 0 9001 S2R_PACK_IN_SUPERMARKET'
```

注意：
- 第三个参数 `env` 必须是**大写**：`S2R_PACK_IN_SUPERMARKET`，不是 `s2r_pack_in_supermarket`。小写会报 `Argument --env: invalid choice`
- 验证启动成功：`sudo docker exec docker-openpi_server-1 ps aux | grep serve_policy`
- 模型加载约 30–60 秒，期间日志会输出 `INFO:websockets.server:server listening on 0.0.0.0:9001`

#### 坑 13: 重启宿主机后 `/tmp/nvidia-libs/` 全部丢失

`/tmp` 在多数发行版上是 `tmpfs`（重启后清空）。每次宿主机重启后必须重新执行 Step 3.2 中的 `cp` 命令把 NVIDIA GL 库重新放进去，否则启动容器 Isaac Sim 会立刻报 Vulkan 错误。

**永久解决方案**（推荐）：把 GL 库放在 `/tmp` 之外，比如 `/opt/nvidia-libs/`，并在 `start_headless.sh` 中相应改挂载路径。

---

## 完整踩坑清单速查表

| # | 问题 | 症状 | 解决方案 |
|---|------|------|----------|
| 1 | CUDA_VISIBLE_DEVICES 错误 | 推理失败 | 确保 `CUDA_VISIBLE_DEVICES=0` |
| 2 | 容器缺少 NVIDIA GL 库 | Vulkan ERROR_INCOMPATIBLE_DRIVER | 挂载宿主机 GL 库到 `/usr/local/nvidia/glx` |
| 3 | 驱动版本编码导致 RTX 检查失败 | RTX driver verification failed | 升级到驱动 580+（通过 apt install） |
| 4 | Assets 软链接路径错误 | 找不到资产文件 | 用容器内路径 `/geniesim/main/assets` |
| 5 | entrypoint.sh setfacl 失败 | 容器启动即退出 | 预创建所有目标目录 |
| 6 | ALIEN_HEADLESS 未设置 | IK 求解器报错 | `export ALIEN_HEADLESS=1` |
| 7 | rclpy 找不到 | ModuleNotFoundError | 设置 PYTHONPATH 和 LD_LIBRARY_PATH |
| 8 | CUDA_HOME 未设置 | nvcc 路径错误 | `export CUDA_HOME=/usr/local/cuda` |
| 9 | --config 参数格式错误 | 任务配置找不到 | 传递 YAML 文件路径 |
| 10 | 录制无 .mcap 输出 | recording_data 目录为空 | enable_ros=true + record=true + 取消注释 `record_rosbag()` (api_core.py:1315) |
| 11 | 开启 ROS 后 benchmark 挂死（physics 卡 18Hz，policy 无 infer 调用） | `_collect_init_physics` 120s 超时杀掉 worker 线程，渲染线程继续空转 | 把 `collect_init_physics` 的 `run_on_render_loop` timeout 改为 600s (api_core.py:429) |
| 12 | openpi 容器 Up 但端口 9001 不监听 | compose.yml 没定义 command | 手动 `docker exec -d` 启动 server.sh，env 参数必须大写 |
| 13 | 宿主机重启后 Vulkan 立刻失败 | `/tmp/nvidia-libs/` 被清空 | 重新 cp GL 库；或永久迁到 `/opt/nvidia-libs/` |

---

## 最小可执行命令序列

以下是从零开始运行 Phase 3 & 4 的最小命令集（假设 Phase 1 & 2 已完成，驱动已升级到 580）：

```bash
# === 宿主机准备 ===

# 1. 创建必要目录
sudo mkdir -p /mnt/robot/genie_sim/source/geniesim/benchmark/saved_task/table_task_g1
mkdir -p /tmp/nvidia-libs/vulkan

# 2. 复制 NVIDIA GL 库（路径可能因系统而异）
cp /usr/lib/x86_64-linux-gnu/libGLX_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libEGL_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libGLESv2_nvidia.so.2 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libnvidia-glcore.so.* /tmp/nvidia-libs/
cp /usr/share/vulkan/icd.d/nvidia_icd.json /tmp/nvidia-libs/vulkan/

# 3. 启动 Policy Server
cd /mnt/robot/genie_sim/openpi
sudo docker compose -f scripts/docker/compose.yml up -d

# 4. 等待 Policy Server 就绪（约 30-60 秒加载模型）
# 验证：sudo docker exec docker-openpi_server-1 ss -tlnp | grep 9001

# 5. 启动 genie_sim 容器（需修改 start_headless.sh 添加 GL 库挂载）
cd /mnt/robot/genie_sim
# 编辑 scripts/start_headless.sh，在 docker run 中添加：
#   -v /tmp/nvidia-libs:/usr/local/nvidia/glx:ro
#   -e VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
sudo bash scripts/start_headless.sh

# === 容器内执行 ===

# 6. 在容器内创建 assets 软链接
sudo docker exec genie_sim_benchmark bash -c \
  'ln -sf /geniesim/main/assets /geniesim/main/source/geniesim/assets'

# 7. 运行基准测试
sudo docker exec genie_sim_benchmark bash -c '
export ALIEN_HEADLESS=1
export SIM_REPO_ROOT=/geniesim/main
export ROS_DISTRO=jazzy
export ROS_VERSION=2
export ROS_PYTHON_VERSION=3
export ROS_LOCALHOST_ONLY=1
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:/usr/local/nvidia/glx
export VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
export CUDA_HOME=/usr/local/cuda
source /isaac-sim/setup_ros_env.sh

/isaac-sim/python.sh source/geniesim/app/app.py \
  --config source/geniesim/config/s2r_pack_in_supermarket.yaml \
  --benchmark.infer_host=localhost:9001
'

# === 结果收集 ===

# 8. 复制评估结果到宿主机
mkdir -p /mnt/robot/benchmark_results
sudo docker cp genie_sim_benchmark:/geniesim/main/output/benchmark/table_task_g1/pack_in_supermarket/evaluate_ret_00.json /mnt/robot/benchmark_results/
```

---

## 附录：关键文件路径映射

| 宿主机路径 | 容器内路径 | 用途 |
|-----------|-----------|------|
| `/mnt/robot/genie_sim/` | `/geniesim/main/` | 项目根目录 |
| `/mnt/robot/genie_sim/assets/` | `/geniesim/main/assets/` | 仿真资产 |
| `/mnt/robot/genie_sim/source/` | `/geniesim/main/source/` | 源代码 |
| `/mnt/robot/genie_sim/openpi/` | 容器内不可见 | 策略服务器（独立容器） |
| `/tmp/nvidia-libs/` | `/usr/local/nvidia/glx/` | NVIDIA GL 库 |
| `~/docker/isaac-sim/` | Isaac Sim 缓存目录 | 渲染缓存 |

## 附录：benchmark 的 10 个任务变体

`pack_in_supermarket` 任务包含 10 个变体（0-9），每个变体要求机器人拿起不同物体放入袋中：

| 变体 | 物体 | 指令 |
|------|------|------|
| 0 | green apple | right arm picks up the green apple, right arm places the green apple into the bag |
| 1 | red bull | right arm picks up the red bull, right arm places the red bull into the bag |
| 2 | apple | right arm picks up the apple, right arm places the apple into the bag |
| 3 | orange | right arm picks up the orange, right arm places the orange into the bag |
| 4-9 | 随机重复上述物体 | 同上 |

每个 episode 约 60-130 秒（`enable_ros: false`）或 115-265 秒（`enable_ros: true` 时 ROS 发布拉低物理频率），10 个变体总计 15-40 分钟。

---

## 附录：开启 ROS Bag 录制的完整可执行流程（Run #2 实测验证）

本节是 Run #2（2026-05-24）实测验证后的最小可执行流程，专门针对**需要 ROS bag 录制**的场景。如果只需要评估 JSON 不需要 rosbag，沿用上面 Phase 3 主流程即可。

### Step A: 配置文件改动

`source/geniesim/config/<task>.yaml`（以 `s2r_pack_in_supermarket.yaml` 为例）：
```yaml
app:
  enable_rate_limit: true
  enable_ros: true        # 必须 true
benchmark:
  task_name: table_task_g1
  sub_task_name: pack_in_supermarket
  seed: 1
  model_arc: pi
  num_episode: 1
  record: true            # 必须 true
```

### Step B: 源码补丁（必做）

```bash
# 在宿主机直接编辑 source/geniesim/app/controllers/api_core.py
# 修改 1：取消注释 record_rosbag 调用（约第 1315 行）
#   self.record_topic_list = record_topic_list
# - # self.record_rosbag()
# + self.record_rosbag()

# 修改 2：提高 collect_init_physics 超时到 600s（约第 428–429 行）
# - def collect_init_physics(self):
# -     self.run_on_render_loop(self._collect_init_physics)
# + def collect_init_physics(self):
# +     self.run_on_render_loop(self._collect_init_physics, timeout=600)
```

源码挂载在容器内（`-v $CURRENT_DIR:/geniesim/main:rw`），所以宿主机改完容器内立即生效，无需重启容器。

### Step C: 启动策略服务器（手动启动 server.sh）

```bash
cd /mnt/robot/genie_sim/openpi
sudo docker compose -f scripts/docker/compose.yml up -d

# compose.yml 没定义 command，必须手动启动 server（env 大写！）
sudo docker exec -d docker-openpi_server-1 bash -c \
  'cd /openpi && bash scripts/server.sh 0 9001 S2R_PACK_IN_SUPERMARKET'

# 等待约 60s，验证：
sudo docker exec docker-openpi_server-1 ps aux | grep serve_policy | grep -v grep
# 应看到：python3 scripts/serve_policy.py --env S2R_PACK_IN_SUPERMARKET --port 9001
```

### Step D: 启动 genie_sim 容器

```bash
# 宿主机重启过的话先重建 nvidia-libs（坑 13）
mkdir -p /tmp/nvidia-libs/vulkan
cp /usr/lib/x86_64-linux-gnu/libGLX_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libEGL_nvidia.so.0 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libGLESv2_nvidia.so.2 /tmp/nvidia-libs/
cp /usr/lib/x86_64-linux-gnu/libnvidia-glcore.so.* /tmp/nvidia-libs/
cp /usr/share/vulkan/icd.d/nvidia_icd.json /tmp/nvidia-libs/vulkan/

# 确保旧容器清掉
sudo docker rm -f genie_sim_benchmark 2>/dev/null || true

cd /mnt/robot/genie_sim
sudo bash scripts/start_headless.sh   # 注意此脚本应已含 GL 挂载和 -d 参数

# 容器内确保 assets 软链接
sudo docker exec genie_sim_benchmark bash -c \
  'ln -sf /geniesim/main/assets /geniesim/main/source/geniesim/assets'
```

### Step E: 启动 benchmark（后台运行 + 日志到 /tmp/benchmark.log）

```bash
sudo docker exec -d genie_sim_benchmark bash -c '
export ALIEN_HEADLESS=1
export SIM_REPO_ROOT=/geniesim/main
export ROS_DISTRO=jazzy
export ROS_VERSION=2
export ROS_PYTHON_VERSION=3
export ROS_LOCALHOST_ONLY=1
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:/usr/local/nvidia/glx
export VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
export CUDA_HOME=/usr/local/cuda
source /isaac-sim/setup_ros_env.sh
cd /geniesim/main
/isaac-sim/python.sh source/geniesim/app/app.py \
  --config source/geniesim/config/s2r_pack_in_supermarket.yaml \
  --benchmark.infer_host=localhost:9001 \
  > /tmp/benchmark.log 2>&1
'
```

### Step F: 监控进度（关键标记）

```bash
sudo docker exec genie_sim_benchmark tail -F /tmp/benchmark.log | \
  grep --line-buffered -E \
  "app ready|EPISODE FILE|started record|policy.at call model infer|Action \[Inside\]|Evaluation result file generated|TimeoutError|^Traceback"
```

关键事件顺序：
1. `[xx.xs] app ready` —— Isaac Sim 启动完成（~14s，比 `enable_ros: false` 时的 28-35s 还快）
2. `EPISODE FILE: ...table_task_g1_0.json` —— 加载某 episode 配置
3. `started record (pid=XXXX)` —— rosbag 子进程启动
4. `policy.at call model infer` —— 每 ~25s 一次 inference 调用
5. `Action [Inside] active_obj: ..., evt: 0` —— 到达最难的"放进袋子"步骤
6. `Action [Inside] active_obj: ..., evt: 3` —— Inside 步骤完成中
7. `Evaluation result file generated at .../evaluate_ret_00.json` —— 单集完成
8. 回到 2 进入下一集

如果 30+ 秒看不到 `policy.at call model infer`，且日志只刷 `[Physics Callback] xx Hz`，立刻 `kill` 后向上找 `TimeoutError`（坑 11）。

### Step G: 验证 rosbag 落盘

```bash
sudo docker exec genie_sim_benchmark bash -c '
echo "=== Rosbag 目录 ==="
ls -la /geniesim/main/output/recording_data/pack_in_supermarket/
echo "=== 总大小 ==="
du -sh /geniesim/main/output/recording_data/pack_in_supermarket/
echo "=== 任一集详细 ==="
ls -la /geniesim/main/output/recording_data/pack_in_supermarket/1/
'
```

每集应得到：
- `<N>_0.mcap` —— 约 180–365 MB，ROS2 Jazzy 默认 mcap 格式
- `metadata.yaml` —— 主题列表、消息数、时间戳

### Step H: 提取交付物

```bash
mkdir -p /mnt/robot/benchmark_results_v2/rosbags
sudo docker cp genie_sim_benchmark:/geniesim/main/output/benchmark/table_task_g1/pack_in_supermarket/evaluate_ret_00.json \
  /mnt/robot/benchmark_results_v2/

# rosbag metadata（小文件全部拷出来）
for i in 1 2 3 4 5 6 7 8 9 10; do
  mkdir -p /mnt/robot/benchmark_results_v2/rosbags/$i
  sudo docker cp genie_sim_benchmark:/geniesim/main/output/recording_data/pack_in_supermarket/$i/metadata.yaml \
    /mnt/robot/benchmark_results_v2/rosbags/$i/
done

# .mcap 文件 2GB+，按需单独拷
sudo docker cp genie_sim_benchmark:/geniesim/main/output/recording_data/pack_in_supermarket/1/1_0.mcap \
  /mnt/robot/benchmark_results_v2/rosbags/1/
```

### Run #2 实测结果（2026-05-24, ROS-enabled）

| 指标 | Run #1 (ros off) | Run #2 (ros on) |
|------|------------------|------------------|
| 成功率 | 9/10 = 90% | 9/10 = 90% |
| 物理频率 | ~23 Hz | 14–19 Hz（ROS 占用 ~25%） |
| 单集耗时 | 63–134s | 115–265s |
| 总耗时 | ~15 min | ~36 min |
| 录制输出 | 无 | 10 个 mcap，共 2.1 GB |
| 失败的 episode | ep0 green apple | ep0 green apple（同一变体） |

Run #2 完整摘要见 `/mnt/robot/benchmark_results_v2/RESULTS_SUMMARY.md`。

### Run #2 新增的"陷阱排序"经验

排查 rosbag 不落盘问题时，请按以下优先级检查（高频→低频）：

1. **配置**：`enable_ros: true` ✓ + `record: true` ✓
2. **源码**：`api_core.py:1315` 的 `self.record_rosbag()` 没被注释 ✓
3. **超时**：`api_core.py:429` 的 timeout >= 600 ✓
4. **ROS 环境**：容器内 `ls /opt/ros/jazzy/setup.bash` 应存在
5. **运行时**：`ps aux | grep "ros2 bag record"` 在每集应该看到一个进程

如果跑了几分钟 `recording_data` 目录还是空的，先看上面 1–3；如果跑了几分钟 log 没有 `EPISODE FILE` 标记，看坑 11；如果只是某一集的 mcap 大小异常，看主题列表是否齐全。
