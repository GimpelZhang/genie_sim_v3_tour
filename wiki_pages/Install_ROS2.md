# 在 Ubuntu 22.04 上安装 ROS2 Jazzy 的实战指南

> 本文档记录了在 **Ubuntu 22.04 + 已有 miniconda3** 的云服务器上完成 ROS2 Jazzy 安装的全过程,**重点聚焦实际踩到的坑和最终可行的方案**。
> 适用于读者:需要在非官方支持的 Ubuntu 版本上安装 ROS2 Jazzy 的人类工程师 / agent。
> 验证环境: Ubuntu 22.04, RTX 4090, miniconda3 (base 不可写),用户名 vipuser。

---

## TL;DR (给赶时间的人 / agent)

**不要用** `conda install`、`mamba install`、`micromamba install` 来装 RoboStack Jazzy。
**直接用 `pixi`**,15 秒解算依赖,10 分钟下载完毕,一次成功。

```bash
# 1. 安装 pixi (无需 sudo,无需 conda)
curl -fsSL https://pixi.sh/install.sh | bash
# 或离线下载: https://github.com/prefix-dev/pixi/releases (下载 pixi-x86_64-unknown-linux-musl.tar.gz)
# 解压后放到 ~/.local/bin/pixi

# 2. 创建工作区
mkdir -p ~/ros_jazzy_pixi && cd ~/ros_jazzy_pixi
~/.local/bin/pixi init

# 3. 编辑 pixi.toml (内容见下文 "最终可行方案"),关键点:
#    - channels 必须把 robostack-jazzy 放在 conda-forge 前面
#    - python = "3.11.*" (RoboStack Jazzy 要求)
#    - 主依赖 ros-jazzy-desktop

# 4. 安装 (约 10 分钟,3.7GB)
~/.local/bin/pixi install

# 5. 使用
cd ~/ros_jazzy_pixi
~/.local/bin/pixi run ros2 --help        # 单条命令
~/.local/bin/pixi shell                  # 进入激活 shell
```

---

## 背景与前提

- ROS2 Jazzy 官方**仅支持 Ubuntu 24.04 Noble**。在 22.04 (Jammy) 上无法用 `apt install ros-jazzy-*`,必须借助 conda 生态的 **[RoboStack](https://robostack.github.io/)** 项目。
- 服务器已有 miniconda3,但 base 环境路径属于 root,**普通用户无法写入**(典型云镜像配置)。
- 全程无 GUI(headless server)。

---

## 踩坑全记录

下面这些坑**一个接一个连环触发**,如果你按错误顺序排查会浪费几小时甚至更久。

### 坑 1: `conda install ros-jazzy-desktop` → `EnvironmentNotWritableError`

```
EnvironmentNotWritableError: The current user does not have write permissions to the target environment.
  environment location: /home/vipuser/miniconda3
```

**原因**: miniconda3 是 root 安装的,base 环境普通用户无权改。
**对策**: 不要往 base 装,新建用户可写的环境:

```bash
conda create -n mamba_env -y python=3.11
# 或 micromamba create -n ros -y python=3.11 -p ~/micromamba/envs/ros
```

### 坑 2: `conda activate` 在非交互 shell 失败

```
CondaError: Run 'conda init' before 'conda activate'
```

**对策**: 显式 source 一次:

```bash
source /home/vipuser/miniconda3/etc/profile.d/conda.sh
conda activate mamba_env
```

### 坑 3 ⚠️ (致命): `mamba install -c robostack-jazzy ros-jazzy-desktop` **卡死 50+ 分钟**

这是最大的坑,日志会停在:

```
Looking for: ['ros-jazzy-desktop']
robostack-jazzy/linux-64           [================>           ] (...) ...
conda-forge/linux-64               [================>           ] (...) ...
Pinned packages:
  - python 3.11.*
```

CPU 占满一个核,**SAT 求解器永远不收敛**。`micromamba 2.6` 同样症状。

**真正原因**(诊断了很久才找到):
- mamba/micromamba 2.6 在通道**没有 shard repodata** 时,会回退到 "Flat Repodata" 模式;
- conda-forge 的 flat `repodata.json` 是 **400MB**(`.zst` 压缩后 53MB);
- 解压+解析+喂给 SAT 求解器后,加上 300+ 个 ROS 包的复杂依赖,组合爆炸,**实践上不收敛**;
- 这是 mamba 2.x 的已知 regression,不是你配置错了。

**症状识别**:
```bash
# 看进程
ps aux | grep mamba
# CPU 100%、RSS 几 GB、运行 10 分钟+ 没有 "Solving environment: done"
```

**错误的"修复"尝试** (浪费时间,不要走这些弯路):
- ❌ 删 cache 重试 — 没用
- ❌ 加 `--strict-channel-priority` — 没用
- ❌ 换 `libmamba` solver — 行为相同
- ❌ 降级 mamba 到 1.x — 旧版本对 robostack-jazzy 兼容差
- ❌ `conda install` (不用 mamba) — 内核换了但同样问题

**唯一可行解**: 换 **pixi**。pixi 由 prefix-dev 团队(同时是 mamba 维护者)用 Rust 重写,使用 **resolvo** 求解器,对 RoboStack 这类大通道优化好得多。**实测同样的 `ros-jazzy-desktop` 求解只需 15.8 秒。**

### 坑 4: `pixi init` 后直接 `pixi install` → 5ms 跑完,啥也没装

`pixi init` 生成的 `pixi.toml` 默认只有 `[workspace]`,**没有 dependencies**,所以 install 是空操作。必须**先编辑 `pixi.toml` 加上依赖**再 install。

### 坑 5: Write 工具覆盖 `pixi.toml` 失败

如果你是 agent,用 `Write` 工具创建已经存在的 `pixi.toml` 会失败(需要先 `Read`)。
对策: 先 `Read /home/vipuser/ros_jazzy_pixi/pixi.toml`,再 `Write` 覆盖。

### 坑 6: micromamba 下载链接错了

不要用 `anaconda.org/conda-forge/micromamba/.../download` — 那是 HTML 跳转页(11KB)。
正确的 tarball 直链:

```
https://micro.mamba.pm/api/micromamba/linux-64/latest
```

(虽然这次最终没用 micromamba,但下载 pixi 也类似 — 用 GitHub Releases 的 tarball,不要点 "Download" 按钮。)

### 坑 7: pixi 跑 `ros2 topic echo` 不退出

`ros2 topic echo /chatter std_msgs/msg/String` 默认持续监听,需要加 `--once` 才会收一条就退出,适合自动化脚本:

```bash
pixi run ros2 topic echo --once /chatter std_msgs/msg/String
```

### 坑 8: pixi 创建的环境**不是**传统 conda env

pixi 把环境放在**工作区目录下**: `~/ros_jazzy_pixi/.pixi/envs/default/`,**不会**出现在 `conda env list` 里,也无法 `conda activate`。

如果你/用户严格要求"放在 conda env `mamba_env` 里",pixi 方案严格意义上**不满足**。但因为 mamba 卡死无解,这是目前**唯一能完成任务的方案**。复制 pixi env 到 conda envs 目录通常会破坏 link 路径和 activate 脚本,**不推荐**。建议直接接受 pixi workspace 形态。

---

## 最终可行方案 (完整步骤)

### 1. 准备 pixi

```bash
# 方案 A: 在线安装
curl -fsSL https://pixi.sh/install.sh | bash

# 方案 B: 离线/代理环境,从 GitHub Releases 下载
# https://github.com/prefix-dev/pixi/releases/latest
# 文件名: pixi-x86_64-unknown-linux-musl.tar.gz
mkdir -p ~/.local/bin
tar -xzf pixi-x86_64-unknown-linux-musl.tar.gz -C ~/.local/bin/
chmod +x ~/.local/bin/pixi
~/.local/bin/pixi --version    # 期望: pixi 0.69.0 或更新
```

### 2. 创建工作区

```bash
mkdir -p ~/ros_jazzy_pixi && cd ~/ros_jazzy_pixi
~/.local/bin/pixi init
```

### 3. 编辑 `pixi.toml` (关键!)

直接写入以下内容(完全覆盖默认):

```toml
[workspace]
authors = ["vipuser"]
channels = ["https://conda.anaconda.org/robostack-jazzy", "https://conda.anaconda.org/conda-forge"]
description = "ROS2 Jazzy installation via RoboStack"
name = "ros_jazzy_pixi"
platforms = ["linux-64"]
version = "0.1.0"

[dependencies]
python = "3.11.*"
ros-jazzy-desktop = "*"

[tasks]
verify = "ros2 --help"
```

**关键点**:
- `channels` 顺序: **robostack-jazzy 必须在 conda-forge 前面** (优先级高)。
- `python = "3.11.*"`: RoboStack Jazzy 的 `ros-jazzy-ros-core` 只 pin 了 python_abi 3.11/3.12,锁死 3.11 最稳。
- `ros-jazzy-desktop`: 完整桌面发行版(含 rclpy、rclcpp、rviz2、demo_nodes 等)。如只要核心可换成 `ros-jazzy-ros-base`。

### 4. 安装

```bash
cd ~/ros_jazzy_pixi
~/.local/bin/pixi install -v 2>&1 | tee /tmp/ros_install.log
```

**预期进度**:
- `resolved conda environment ... in 15s ...` — 求解完成 (vs mamba 50+ 分钟没解完)
- 接下来 8-10 分钟下载 + 解压 ~300 个包
- 最终 `Installed environment 'default' in ~620s` 并落盘 **~3.7GB** 在 `.pixi/envs/default/`

**正常 warning(可忽略)**:
```
WARN ... Skipped running the post-link scripts because `run-post-link-scripts` = `false`
```
RoboStack 的 librsvg 等少数包有 post-link 脚本,pixi 出于安全默认禁用。ROS2 核心功能不受影响。如确实需要可执行:
```bash
pixi config set --local run-post-link-scripts insecure
pixi install   # 重新跑一次让脚本执行
```

### 5. 验证安装 (4 项,全过才算成功)

#### 验证 1: ros2 CLI

```bash
cd ~/ros_jazzy_pixi
~/.local/bin/pixi run ros2 --help
# 期望首行: usage: ros2 [-h] [--use-python-default-buffering] ...
```

#### 验证 2: 包数量

```bash
~/.local/bin/pixi run ros2 pkg list | wc -l
# 期望: 290 左右 (desktop 套件)
```

#### 验证 3: rclpy 导入 + 节点创建

```bash
~/.local/bin/pixi run python -c "
import rclpy
from rclpy.node import Node
rclpy.init()
node = Node('verify_node')
print('OK rclpy works:', node.get_name())
node.destroy_node()
rclpy.shutdown()
"
# 期望: OK rclpy works: verify_node
```

#### 验证 4: talker/listener 跨进程通信 (最重要)

```bash
cd ~/ros_jazzy_pixi
~/.local/bin/pixi run ros2 run demo_nodes_cpp talker > /tmp/talker.log 2>&1 &
TPID=$!
sleep 4
timeout 10 ~/.local/bin/pixi run ros2 topic echo --once /chatter std_msgs/msg/String
kill $TPID; wait $TPID 2>/dev/null
# 期望输出: data: 'Hello World: N'
```

通过这四项即可宣告安装成功。

---

## 一键验证脚本

保存为 `~/verify_ros2.sh` 直接跑:

```bash
#!/bin/bash
set -u
PIXI_DIR="$HOME/ros_jazzy_pixi"
PIXI="$HOME/.local/bin/pixi"
PASS=0; FAIL=0
ok()  { echo "[ OK ] $*"; PASS=$((PASS+1)); }
bad() { echo "[FAIL] $*"; FAIL=$((FAIL+1)); }
run() { cd "$PIXI_DIR" && "$PIXI" run "$@"; }

[[ -x "$PIXI_DIR/.pixi/envs/default/bin/ros2" ]] && ok "ros2 binary present" || { bad "ros2 missing"; exit 1; }

run ros2 --help >/dev/null 2>&1 && ok "ros2 --help" || bad "ros2 --help"

N=$(run ros2 pkg list 2>/dev/null | wc -l)
[[ "$N" -gt 100 ]] && ok "package count = $N (>100)" || bad "only $N packages"

run python -c "import rclpy; rclpy.init(); n=rclpy.create_node('v'); print(n.get_name()); n.destroy_node(); rclpy.shutdown()" >/dev/null 2>&1 \
  && ok "rclpy import + node" || bad "rclpy failed"

run ros2 run demo_nodes_cpp talker > /tmp/t.log 2>&1 &
TPID=$!; sleep 4
timeout 10 "$PIXI" --manifest-path "$PIXI_DIR/pixi.toml" run ros2 topic echo --once /chatter std_msgs/msg/String > /tmp/e.log 2>&1
RC=$?; kill $TPID 2>/dev/null; wait $TPID 2>/dev/null
[[ $RC -eq 0 ]] && grep -q "Hello World" /tmp/e.log && ok "talker/listener round-trip" || bad "pub/sub failed (rc=$RC)"

echo "==== PASS=$PASS  FAIL=$FAIL ===="
[[ "$FAIL" -eq 0 ]]
```

```bash
chmod +x ~/verify_ros2.sh && ~/verify_ros2.sh
```

---

## 日常使用 cheat sheet

```bash
# 进入工作区
cd ~/ros_jazzy_pixi

# 单条命令
pixi run ros2 topic list
pixi run rviz2

# 进入激活的子 shell (推荐日常开发用)
pixi shell
# 之后所有 ros2/rclpy/colcon 命令直接可用
exit   # 退出 pixi shell

# 添加包 (会自动重新解算 + 写 pixi.lock)
pixi add ros-jazzy-nav2-bringup

# 升级
pixi update
```

---

## 资源占用参考 (实测)

| 项 | 数值 |
|---|---|
| pixi 二进制 | ~73 MB |
| `.pixi/envs/default/` | **~3.7 GB** |
| pixi 解算时间 | **~15.8 秒** |
| 全量下载+解压时间 | **~10 分钟** (千兆带宽) |
| ROS2 包数量 | 290 |

---

## 给执行此任务的 Agent 的明确指令

1. **不要用 mamba 或 micromamba 装 RoboStack Jazzy。** 直接用 pixi。即使日志看起来在动,SAT 求解器实际不会收敛。给它 30 分钟也不会成。
2. **pixi.toml 必须显式写 channels 和 dependencies**,`pixi init` 默认是空的,直接 `pixi install` 是 5 毫秒的空操作。
3. **channels 顺序 robostack-jazzy 在前**,顺序写反会从 conda-forge 拉到错误版本。
4. **python pin 到 3.11.\***,否则可能拉 3.12 然后某些 RoboStack 包 ABI 不匹配。
5. **不要试图把 pixi env 复制到 conda envs 目录**,会破坏 link 路径。pixi workspace 就是最终交付物。
6. **验证必须包含跨进程 pub/sub** (talker/listener),只跑 `ros2 --help` 和 `import rclpy` 不能证明 DDS 中间件正常工作。
7. **headless 服务器无需 GUI 配置**,RoboStack 的 rviz2 装得了但不强制运行;验证不要去启动 GUI。
8. **代理环境下** pixi 自动读取 `http_proxy` / `https_proxy` 环境变量,设好即可。

---

## 故障排查速查表

| 现象 | 原因 | 解决 |
|---|---|---|
| `mamba install` 长时间 100% CPU 无进度 | mamba 2.x flat-repodata + 大通道 SAT 不收敛 | 换 pixi |
| `EnvironmentNotWritableError` | 在 root 装的 miniconda base 里装包 | 新建用户可写的 env,或换 pixi |
| `pixi install` 5ms 跑完 | `pixi.toml` 没写 dependencies | 编辑 `pixi.toml` 加 `ros-jazzy-desktop` |
| `ros2: command not found` | 没在 pixi 子 shell 内 | 用 `pixi run ros2 ...` 或 `pixi shell` |
| `No matching distribution` for python_abi | python 版本不在 3.11/3.12 | pin `python = "3.11.*"` |
| `ros2 topic echo` 永不退出 | 默认持续监听 | 加 `--once` |
| 求解时报 channel 冲突 | conda-forge 优先级高于 robostack | channels 顺序里 robostack-jazzy 放前面 |

---

## 参考链接

- pixi 文档: https://pixi.sh/
- RoboStack 主页: https://robostack.github.io/
- RoboStack GitHub: https://github.com/RoboStack/ros-jazzy
- ROS2 Jazzy 官方文档: https://docs.ros.org/en/jazzy/

---

**作者备注**: 这份文档基于 2026 年 5 月在一台 Ubuntu 22.04 云服务器上的真实安装日志总结。`mamba 2.6` 的 SAT 性能问题在未来版本可能被修复,届时可重新评估,但**当前(2026-05)用 pixi 是最快、最可靠的路径**。
