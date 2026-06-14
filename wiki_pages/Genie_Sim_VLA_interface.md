# Genie Sim 3.0 VLA 接口说明：仿真观测、OpenPI 推理与机器人动作闭环

## 1. 概述

Genie Sim 的 VLA 闭环由 Isaac Sim 仿真端、WebSocket 策略客户端、OpenPI/ACoT-VLA 策略服务器、机器人关节控制端组成；仿真端在每次需要新动作块时把当前 RGB、depth、关节状态、末端位姿、语言指令封装成 msgpack-numpy 字典发送给 OpenPI，OpenPI 返回动作序列，仿真端按 30 Hz 控制循环逐步消费动作并写入 Isaac Sim articulation 的 joint position target。观测端入口是 `PiEnv.get_observation()` 和 `PiPolicy.get_payload()`；推理端入口是 `serve_policy.py` 与 `WebsocketPolicyServer`；动作端入口是 `PiPolicy.act()`、`PiEnv.step()` 或 `AbsPoseEnv.step()`。证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:32`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:67`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:162`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:48`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:102`。

```mermaid
flowchart LR
    A[Isaac Sim / RobotInterface\nRGB + depth annotators\njoint positions] --> B[PiEnv.get_observation\nobs: images/depth/states/eef]
    B --> C[PiPolicy.get_payload\nCHW RGB + uint16 depth\nstate[32] + prompt]
    C --> D[WebsocketClientPolicy\nmsgpack-numpy bytes]
    D --> E[OpenPI WebsocketPolicyServer\nunpack obs]
    E --> F[Policy.infer\ntransforms + model.sample_actions]
    F --> G[msgpack action dict\nactions chunk]
    G --> H[PiPolicy.action_buffer\nFIFO one action per tick]
    H --> I[PiEnv.step / AbsPoseEnv.step\ndecode joint or EEF]
    I --> J[APICore.set_joint_positions]
    J --> K[UIBuilder._move_to\nArticulationAction.apply_action]
```

---

## 2. 整体数据流

```mermaid
sequenceDiagram
    participant Sim as Isaac Sim / RobotInterface
    participant Env as PiEnv / AbsPoseEnv
    participant Pol as PiPolicy
    participant WS as WebsocketClientPolicy
    participant Srv as OpenPI WebsocketPolicyServer
    participant OPI as OpenPI Policy / Pi0.5
    participant Art as Isaac Articulation

    Env->>Sim: get RGB/depth annotators + joint states
    Env->>Env: build obs(images, depth, states, eef)
    Env->>Pol: act(obs, task_instruction, gen_config)
    alt action_buffer empty
        Pol->>Pol: get_payload(obs)
        Pol->>WS: infer(payload)
        WS->>Srv: msgpack(payload)
        Srv->>OPI: policy.infer(obs)
        OPI->>OPI: transforms, normalize, tokenize, sample_actions
        OPI-->>Srv: dict(actions, timing)
        Srv-->>WS: msgpack(action dict)
        WS-->>Pol: action dict
        Pol->>Pol: action_buffer = deque(actions)
    end
    Pol-->>Env: action_buffer.popleft()
    Env->>Env: decode action + gripper relabel / optional IK
    Env->>Art: set_joint_positions(..., is_trajectory=True)
    Art-->>Sim: PhysX joint drives update robot
```

1. Benchmark 主循环在每个 tick 中先调用策略，再把动作交给环境 step：`action = self.policy.act(...)` 后调用 `self.env.step(action)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:395`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:408`。
2. `TaskBenchmark.create_policy()` 在 `model_arc` 为 `pi` 或 `abs_pose` 时实例化 `PiPolicy`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:233`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:242`。
3. `TaskBenchmark.create_env()` 在 `model_arc == "pi"` 时创建 `PiEnv`，在 `model_arc == "abs_pose"` 时创建 `AbsPoseEnv`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:316`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:323`。
4. `PiPolicy.act()` 在 action buffer 为空时调用 `get_payload()` 和 `infer()`，否则直接弹出缓存动作，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:138`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161`。
5. WebSocket 协议是同步的一问一答：client `send(data)` 后立即 `recv()`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:44`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:51`。
6. Server 对每个收到的 WebSocket frame 解包并同步执行 `self._policy.infer(obs)`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:55`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:61`。
7. 控制循环由 `data_courier.sleep()` 限速；ROS 模式下 rate 是 30 Hz，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:420`、`/mnt/robot/genie_sim/source/geniesim/utils/ros_nodes/base_nodes.py:102`。
8. 仿真 physics 默认 120 Hz，rendering 默认 60 Hz，证据：`/mnt/robot/genie_sim/source/geniesim/config/params.py:99`、`/mnt/robot/genie_sim/source/geniesim/config/params.py:100`、`/mnt/robot/genie_sim/source/geniesim/app/app.py:71`、`/mnt/robot/genie_sim/source/geniesim/app/app.py:72`。

---

## 3. 观测端：sim → payload

### 3.1 观测入口

1. VLA 观测的直接生产者是 `PiEnv.get_observation()`，它返回 `images`、`depth`、`states`、`eef` 四类数据，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:32`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:58`。
2. `PiEnv.get_observation()` 最多重试 10 次读取 RGB 与 depth，重试间隔为 0.1 秒，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:33`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:39`。
3. 当前关节状态来自 `self.data_courier.get_joint_state_dict()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:41`。
4. 当前双臂关节 `cur_arm` 由配置中的 `arm_joints` 顺序取出，共 14 个关节，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:43`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:44`。
5. 末端执行器位姿由 `self.ikfk_solver.compute_eef(self.cur_arm)` 计算，而不是直接读取 USD prim world pose，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:56`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:87`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:107`。
6. `compute_eef()` 输出每只手的 `[x,y,z,qw,qx,qy,qz]`，四元数使用 scalar-first，证据：`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:100`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:102`。

### 3.2 RGB 图像来源

1. `DataCourier.get_observation_image()` 根据 robot family 建立 camera name map，再调用 `api_core.get_observation_image()`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:79`、`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:93`。
2. G1 的 `head`、`left_hand`、`right_hand` 分别映射到 `head_camera`、`left_camera`、`right_camera`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:81`、`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:83`。
3. G2 的 `head`、`left_hand`、`right_hand` 分别映射到 `head_front_camera`、`left_camera`、`right_camera`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:84`、`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:91`。
4. `api_core.get_observation_image()` 是转发到 `RobotInterface.get_observation_image()` 的薄封装，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:444`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:445`。
5. `RobotInterface.get_observation_image()` 从 Replicator annotator 读取数据并取 `[..., :3]`，因此去掉 alpha 通道，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:557`。
6. RGB annotator 是 Omni Replicator 的 `rgb` annotator，附着到 camera render product，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:286`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:329`。
7. 因为 RGB annotator 输出 RGBA，`[..., :3]` 后 on-wire 图像是 RGB，而不是 BGR，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:557`。
8. `PiPolicy.get_payload()` 把 `obs["images"]["head"]`、`left_hand`、`right_hand` 分别转置为 channels-first，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:67`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
9. payload 图像 key 被改名为 `top_head`、`hand_left`、`hand_right`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
10. `PiPolicy.get_payload()` 不在 Genie Sim 端做 resize、mean/std normalization 或 JPEG/PNG 编码；它发送原始 numpy array，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。

### 3.3 Depth 来源与编码

1. depth annotator 使用 `distance_to_image_plane`，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:332`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:333`。
2. `RobotInterface.get_observation_depth()` 对 annotator 数据执行 `.squeeze()` 后返回，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:559`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:569`。
3. `PiPolicy._encode_depth()` 先用 `np.nan_to_num()` 清理 NaN/Inf，再 clip 到 uint16 范围，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:54`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:57`。
4. head depth 的 scale 是 1000，手部 depth 的 scale 是 10000，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:83`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:86`。
5. depth payload key 同样改名为 `top_head`、`hand_left`、`hand_right`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:86`。
6. `/World/Camera` 和 Top/Fisheye camera 不注册 depth annotator，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:331`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:333`。

### 3.4 相机分辨率与注册

1. G1 `Head_Camera` 默认 1280×800，左右手相机默认 848×480，证据：`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G1_omnipicker.json:1`、`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G1_omnipicker.json:19`。
2. G2 `head_front_Camera` 默认 640×400，左右手相机默认 1280×1056，证据：`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:1`、`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:21`。
3. camera registration 在 `_init_robot` 中遍历 `robot_cfg.cameras` 并调用 `register_camera()`，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:702`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:712`。
4. `register_camera()` 将路径最后一段转小写作为 camera id，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:286`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:291`。
5. inference 观测直接读取 annotator，而不是 ROS image subscriber buffer，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:557`。

### 3.5 state 向量

1. state 构造顺序是 arm joints、gripper joints、waist joints、extra joints，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:43`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:54`。
2. `relabel_gripper_state(obs, 0.78)` 会改写 gripper state，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:57`。
3. `relabel_gripper_state()` 将 gripper 原始 joint value 映射到 `[0,120]` 量级，证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:11`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:14`。
4. `PiPolicy.get_payload()` 将 `obs["states"]` flatten 后拼接 32 个 0 再截断到 32 维，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:47`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:48`。
5. G1 典型有效 state 长度是 20：14 arm + 2 gripper + 2 waist + 2 head，证据：`/mnt/robot/genie_sim/source/geniesim/utils/name_utils.py:125`、`/mnt/robot/genie_sim/source/geniesim/utils/name_utils.py:160`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:43`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:54`。
6. G2 典型有效 state 长度是 21：14 arm + 2 gripper + 5 waist，证据：`/mnt/robot/genie_sim/source/geniesim/utils/name_utils.py:125`、`/mnt/robot/genie_sim/source/geniesim/utils/name_utils.py:160`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:43`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:54`。
7. `obs_waist_reverse` 为真时会反转 waist joint 顺序，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:49`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:51`。
8. `RobotInterface.get_joint_state_dict()` 从 articulation 的 DOF names 与 joint positions 构造字典，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:571`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:575`。

### 3.6 prompt 和任务字段

1. benchmark 会从 task config 中读取 `instruction`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:100`。
2. 每个 episode 内部会调用 `env.task.get_instruction()`，并把 `single_instruction[0]` 传给 `policy.act()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:394`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:398`。
3. interactive 模式下，instruction 可来自 ROS topic `/sim/instruction`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:381`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:392`、`/mnt/robot/genie_sim/source/geniesim/utils/ros_nodes/pi_node.py:75`、`/mnt/robot/genie_sim/source/geniesim/utils/ros_nodes/pi_node.py:207`。
4. `PiPolicy.get_payload()` 将 prompt 写为 `payload["prompt"]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:87`。
5. `PiPolicy.get_payload()` 将子任务名写为 `payload["task_name"]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:88`。
6. `PiPolicy.get_payload()` 将 episode index 写为 `payload["episode_idx"]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:89`。

### 3.7 payload schema

```python
payload = {
    "state": np.ndarray,       # shape (32,)
    "eef": {"left": list[7], "right": list[7]},
    "images": {
        "top_head": np.ndarray,   # uint8, CHW, RGB
        "hand_left": np.ndarray,
        "hand_right": np.ndarray,
    },
    "depth": {
        "top_head": np.ndarray,   # uint16, HW
        "hand_left": np.ndarray,
        "hand_right": np.ndarray,
    },
    "prompt": str,
    "task_name": str,
    "episode_idx": int,
}
```

1. payload 的 `state`、`eef`、`images`、`depth`、`prompt`、`task_name`、`episode_idx` 在 `PiPolicy.get_payload()` 中组装，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:71`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
2. payload 中图像 shape 随 robot_cfg camera 分辨率变化，证据：`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G1_omnipicker.json:1`、`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:21`。
3. payload 不是 JSON；它通过 msgpack-numpy 封装 numpy array，证据：`/mnt/robot/genie_sim/source/geniesim/utils/msgpack_numpy.py:26`、`/mnt/robot/genie_sim/source/geniesim/utils/msgpack_numpy.py:60`。

---

## 4. 推理端：OpenPI server

### 4.1 启动入口

1. OpenPI 服务端入口是 `/mnt/robot/genie_sim/openpi/scripts/serve_policy.py`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:183`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:185`。
2. 脚本启动前会确保 `XLA_FLAGS` 存在并追加 `--xla_gpu_enable_triton_gemm=false`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:9`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:11`。
3. CLI 参数通过 `tyro.cli(Args)` 解析，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:185`。
4. `Args.host` 默认 `0.0.0.0`，`Args.port` 默认 `8000`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:67`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`。
5. Genie Sim 侧常用 `infer_host=localhost:9001`，因此运行 OpenPI 时通常需要显式设置 port 与客户端一致，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:222`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:228`。
6. `Args.record` 开启时会用 `PolicyRecorder` 包装 policy 并写入 `policy_records`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:166`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:168`。

### 4.2 EnvMode 与默认 checkpoint

1. `EnvMode` 中包含 `S2R_PACK_IN_SUPERMARKET = "s2r_pack_in_supermarket"`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:19`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:36`。
2. 默认 checkpoint 表 `DEFAULT_CHECKPOINT` 从 EnvMode 映射到 `Checkpoint(config, dir)`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:77`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:78`。
3. `S2R_PACK_IN_SUPERMARKET` 的 config 是 `s2r_pack_in_supermarket`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:127`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:128`。
4. `S2R_PACK_IN_SUPERMARKET` 的默认 checkpoint dir 是 `./checkpoints/pack_in_supermarket/`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:127`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:129`。
5. `create_default_policy()` 从 `DEFAULT_CHECKPOINT` 查找 env 对应 checkpoint，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:142`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:144`。
6. `create_default_policy()` 调用 `_policy_config.create_trained_policy(_config.get_config(checkpoint.config), checkpoint.dir, default_prompt=...)`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:145`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:147`。
7. `create_policy()` 支持显式 `Checkpoint()` 与默认 `Default()` 两条路径，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:151`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:159`。
8. `get_config()` 从 `_CONFIGS_DICT` 查找训练配置，找不到时抛 `ValueError` 并提示最接近配置名，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2322`、`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2329`。

### 4.3 WebsocketPolicyServer 生命周期

1. `main()` 创建 policy 后读取 `policy.metadata`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:163`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:164`。
2. `main()` 构造 `WebsocketPolicyServer(policy=policy, host=args.host, port=args.port, metadata=policy_metadata)`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:174`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:179`。
3. `main()` 调用 `server.serve_forever()` 进入常驻服务，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:180`。
4. `WebsocketPolicyServer.__init__()` 保存 policy、host、port、metadata，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:21`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:31`。
5. `serve_forever()` 通过 `asyncio.run(self.run())` 启动异步 server，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:34`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:35`。
6. `run()` 使用 `websockets.asyncio.server.serve()`，handler 是 `self._handler`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:37`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:41`。
7. server 关闭 compression 并设置 `max_size=None`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:42`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:43`。
8. `/healthz` 返回 HTTP 200 和 `OK\n`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:86`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:88`。

### 4.4 create_trained_policy 与 transforms

1. `create_trained_policy()` 接收 `TrainConfig`、checkpoint dir、可选 repack transforms、sample kwargs、default prompt、norm stats，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:15`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:23`。
2. checkpoint 路径先经过 `download.maybe_download(str(checkpoint_dir))`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:37`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:38`。
3. 模型参数从 `checkpoint_dir / "params"` 读取，dtype 使用 `jnp.bfloat16`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:40`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:41`。
4. `train_config.data.create(train_config.assets_dirs, train_config.model)` 生成 data config，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:43`。
5. 输入 transform 顺序是 repack inputs、`InjectDefaultPrompt`、data inputs、`Normalize`、model inputs，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:52`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:59`。
6. 输出 transform 顺序是 model outputs、`Unnormalize`、data outputs、repack outputs，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:61`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:65`。
7. 如果未显式传入 norm stats，推理会从 checkpoint 目录加载 norm stats，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:44`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:50`。
8. `Normalize` 默认执行 z-score `(x - mean) / (std + 1e-6)`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:117`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:142`。
9. `Unnormalize` 默认执行 `x * (std + 1e-6) + mean`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:153`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:177`。

### 4.5 s2r_pack_in_supermarket 模型规格

1. `s2r_pack_in_supermarket` 是 `_CONFIGS` 中的 `TrainConfig`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2237`、`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2238`。
2. 该配置使用 `pi0.Pi0Config(pi05=True)`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2239`。
3. Pi0.5 默认 `action_dim=32`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:68`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:74`。
4. Pi0.5 默认 `action_horizon=50`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:75`。
5. Pi0.5 默认 `max_token_len=200`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:85`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:86`。
6. Pi0.5 默认 `discrete_state_input=True`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:87`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:88`。
7. `s2r_pack_in_supermarket` 的 data config 是 `LerobotGo1DataConfig`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2240`。
8. 该训练配置的默认 prompt 是 `collect and organize table tennis`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2243`。
9. 该训练配置启用 `use_delta_joint_actions=True`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2244`。
10. 该训练配置的训练权重初始化路径是 `gs://openpi-assets/checkpoints/pi05_may21_280k_v1/params`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2247`。

### 4.6 OpenPI 侧期望的 observation

1. WebSocket server 将收到的一帧 bytes 用 `msgpack_numpy.unpackb()` 反序列化为 obs，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:55`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:58`。
2. `Policy.infer()` 会复制 obs 并应用输入 transform，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:41`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:45`。
3. `Go1Inputs` 期望 `images` 包含 `top_head`、`hand_left`、`hand_right`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:53`。
4. `Go1Inputs` 直接读取 `data["state"]`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:80`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:83`。
5. `Go1Inputs` 若发现 image 是 torch tensor 会转为 numpy，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:89`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:91`。
6. `Go1Inputs` 若发现 image 是 floating dtype 会乘 255 并转 uint8，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:92`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:93`。
7. `Go1Inputs` 若发现 image shape 第一维是 3 会从 CHW 转为 HWC，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:94`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:95`。
8. `Go1Inputs` 将 `top_head`、`hand_left`、`hand_right` 重命名为 `base_0_rgb`、`left_wrist_0_rgb`、`right_wrist_0_rgb`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:54`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:58`。
9. `ModelTransformFactory` 对 Pi0.5 输入会 resize 到 224×224，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:133`、`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:138`。
10. `Observation.from_dict()` 会把 uint8 image 转到 `[-1,1]` float32，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/model.py:127`、`/mnt/robot/genie_sim/openpi/src/openpi/models/model.py:130`。
11. `Policy.infer()` 给每个 leaf 增加 batch 维，实际按 batch size 1 推理，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:46`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:47`。
12. `TokenizePrompt` 在没有 prompt 时会抛 `ValueError("Prompt is required")`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:303`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:304`。
13. Pi0.5 `discrete_state_input=True` 时 tokenizer 需要 state 并把 state 传给 tokenizer，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:306`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:315`。

### 4.7 OpenPI 动作输出

1. `Policy.infer()` 调用 `self._sample_actions(sample_rng, Observation.from_dict(inputs), **sample_kwargs)`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:50`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:54`。
2. `Actions` 类型是 `float[*b ah ad]`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/model.py:149`、`/mnt/robot/genie_sim/openpi/src/openpi/models/model.py:151`。
3. Pi0.5 原始动作 spec 是 `[batch_size, action_horizon, action_dim]`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:122`。
4. 对 `s2r_pack_in_supermarket`，原始输出约为 `[1,50,32]`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:74`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:75`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:122`。
5. `Policy.infer()` 将输出从 batch size 1 unbatch 成无 batch 维，再应用 output transforms，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:62`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:66`。
6. `Go1Outputs` 默认只保留前 22 维动作，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:119`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:124`。
7. `AbsoluteActions` 会把 delta 维度加回当前 state，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:238`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:253`。
8. server 返回 dict 中包含 `actions`，并附加 `policy_timing` 与 `server_timing`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:67`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:70`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:64`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:71`。
9. `Policy.post_process()` 如果 obs 带 `task_name` 且不属于 waist 特例任务，会把 `actions` 裁到前 16 维，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:72`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:82`。
10. `Policy.post_process()` 如果 `task_name` 是 `sorting_packages` 或 `sorting_packages_continuous`，会冻结 waist action 16:20 为当前 state 16:20，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:73`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:88`。

---

## 5. WebSocket 协议详解

### 5.1 endpoint 与连接

1. OpenPI client 构造 URI 为 `ws://{host}`，如有 port 则追加 `:{port}`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:18`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:21`。
2. Genie Sim 自己的 WebSocket client 也构造无 path 的 `ws://{host}:{port}`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/comm/websocket_client.py:26`、`/mnt/robot/genie_sim/source/geniesim/utils/comm/websocket_client.py:28`。
3. 协议没有 `/infer` 或 `/ws` path；WebSocket 连接本身就是 inference endpoint，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:18`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:21`。
4. client 连接时关闭 compression 并设置 `max_size=None`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:34`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:35`。
5. client 可选发送 `Authorization: Api-Key <api_key>`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:33`。
6. 当前 `WebsocketPolicyServer` 没有在 `_health_check` 或 `_handler` 中校验 API key，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:48`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:90`。

### 5.2 握手帧

1. server 连接建立后立即发送 msgpack-packed metadata，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:48`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:52`。
2. client 连接成功后立即 `conn.recv()` 并 `msgpack_numpy.unpackb()` metadata，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:29`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:38`。
3. metadata 来自 `policy.metadata`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:163`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:178`。
4. `Policy.metadata` 直接返回初始化时传入的 `_metadata`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:92`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:94`。

### 5.3 请求与响应

1. 每次推理请求由 client 使用 `self._packer.pack(obs)` 序列化，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:22`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:45`。
2. client 通过 `self._ws.send(data)` 发送 request frame，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:46`。
3. server 通过 `await websocket.recv()` 收一帧，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:58`。
4. server 用 `msgpack_numpy.unpackb()` 得到 obs dict，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:58`。
5. server 调用 `self._policy.infer(obs)` 生成 action dict，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:60`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:61`。
6. server 用 `packer.pack(action)` 返回 response frame，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:71`。
7. client 收到 response 后，如果 response 是 bytes，则 `msgpack_numpy.unpackb(response)`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:47`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:51`。
8. server 层没有跨请求 batching；每一帧 obs 对应一次 `policy.infer()`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:55`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:61`。

### 5.4 msgpack-numpy 格式

1. OpenPI 的 `msgpack_numpy.py` 说明它为 msgpack 增加 numpy array 支持，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:1`。
2. numpy array 被编码为 `{b"__ndarray__", b"data", b"dtype", b"shape"}`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:25`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:31`。
3. numpy scalar 被编码为 `{b"__npgeneric__", b"data", b"dtype"}`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:33`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:38`。
4. dtype kind 为 `V`、`O`、`c` 的 numpy array/generic 会抛 `ValueError`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:21`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:23`。
5. 反序列化 array 时用 `np.ndarray(buffer=..., dtype=..., shape=...)` 重建，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:43`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:45`。
6. `Packer`、`packb`、`Unpacker`、`unpackb` 都是绑定自定义 hook 的 partial，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:53`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:57`。
7. Genie Sim 侧也有同样风格的 `msgpack_numpy.py`，array 编码同样使用 `__ndarray__`、`data`、`dtype`、`shape`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/msgpack_numpy.py:26`、`/mnt/robot/genie_sim/source/geniesim/utils/msgpack_numpy.py:46`、`/mnt/robot/genie_sim/source/geniesim/utils/msgpack_numpy.py:60`。

### 5.5 错误处理

1. server 正常连接关闭时捕获 `websockets.ConnectionClosed` 并 break，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:74`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:76`。
2. server 推理异常时先发送 traceback 字符串，再关闭连接，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:77`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:83`。
3. server 异常关闭 code 是 `INTERNAL_ERROR`，reason 表示 traceback 已在上一帧发送，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:79`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:81`。
4. OpenPI client 收到 str response 会抛 `RuntimeError`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:48`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:50`。
5. Genie Sim 的 `PiPolicy.infer()` 会捕获异常、sleep 1 秒并重试，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:125`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:136`。
6. `PiPolicy.act()` 中 inference 失败超过 30 秒会对当前进程发送 SIGINT，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:27`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:155`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:158`。

---

## 6. 动作端：OpenPI → robot

### 6.1 动作块消费

1. `PiPolicy.infer()` 从 server result 中取 `result["actions"]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:127`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
2. `PiPolicy.infer()` 将 actions 放入 `deque(actions, maxlen=n)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:128`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
3. `PiPolicy.act()` 每个 tick 返回 `self.action_buffer.popleft()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161`。
4. action buffer 为空时才触发新一轮 inference，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:140`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:150`。
5. `BasePolicy.need_infer()` 判断条件是 action buffer 长度为 0，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/base.py:17`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/base.py:23`。
6. `TaskBenchmark` 把 `self.policy.need_infer()` 传给 env 的 infer status，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:406`。

### 6.2 pi 模式动作布局

1. `model_arc == "pi"` 使用 `PiEnv`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:316`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:319`。
2. `PiEnv.step()` 收到 `action is None` 时直接 done，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:102`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:105`。
3. `PiEnv.step()` 使用 `process_action(None, self.cur_arm, action, type="abs_joint", smooth_alpha=0.5)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:117`。
4. `filter_abs_joint()` 当前有效行为是立即 `return action`，所以 pi 模式没有实际平滑，证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:42`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:44`。
5. pi 模式 `action[0:7]` 是左臂 7 关节目标，`action[7:14]` 是右臂 7 关节目标，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122`。
6. pi 模式 `action[14:16]` 是双 gripper 命令，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:118`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:123`。
7. G2 若 `len(action) >= 21`，`action[20:21]` 会写入 waist joint，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:126`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。
8. pi 模式实际写给 arm/gripper/waist 的值都会经 `float(v)` 转为 Python float，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:123`。

### 6.3 gripper 解码

1. `PiEnv.step()` 和 `AbsPoseEnv.step()` 都调用 `relabel_gripper_action()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:118`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:44`。
2. `PiEnv.LIMIT_VAL` 是 0.78，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:26`。
3. `relabel_gripper_action()` 执行 `(1 - action[i]) * limit`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:17`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:22`。
4. G2_90d 的 gripper offset 是 -0.8，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:22`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:119`。
5. `PiEnv.step()` 把 gripper target 写入配置中的 `gripper_joints`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:123`。
6. gripper 通过连续 joint position target 控制，不走 parallel gripper demo controller，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:123`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/parallel_gripper.py:1`。

### 6.4 abs_pose 模式与 IK

1. `model_arc == "abs_pose"` 使用 `AbsPoseEnv`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:320`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:323`。
2. abs_pose 模式调用 `process_action(..., type="abs_ee")`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:36`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:40`。
3. `process_action(type="abs_ee")` 会调用 `ikfk_solver.eef_actions_to_joint()`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:25`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:35`。
4. `IKFKSolver.eef_actions_to_joint()` 使用当前 arm joint 同步 IK solver 起点，证据：`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:109`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:112`。
5. abs_pose 左右手动作按 `xyzrpy` 解析并转成 quat，证据：`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:115`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:119`。
6. IK 求解后返回 `[left_joints, right_joints, left_gripper, right_gripper]`，证据：`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:120`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:134`。
7. `ik_solver` 是 `IKFKSolver` 使用的 native SDK，而 Lula solver 不在 VLA pi/abs_pose 主路径上，证据：`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:8`、`/mnt/robot/genie_sim/source/geniesim/utils/ikfk_utils.py:50`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/kinematics_solver.py:7`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:2107`。

### 6.5 写入 Isaac articulation

1. `PiEnv.step()` 对 arms 调用 `api_core.set_joint_positions(..., is_trajectory=True)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122`。
2. `PiEnv.step()` 对 grippers 调用 `api_core.set_joint_positions(..., is_trajectory=True)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:123`。
3. `PiEnv.step()` 对 G2 waist 调用 `api_core.set_joint_positions(..., is_trajectory=True)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:126`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。
4. `AbsPoseEnv.step()` 也通过同一 `api_core.set_joint_positions()` 写入 arm、gripper、waist，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:48`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:52`。
5. `APICore.set_joint_positions()` 将任务投递到 physics loop，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:284`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:285`。
6. `_set_joint_positions()` 做 diff suppression 后调用 `_joint_moveto()`，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:880`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:897`。
7. `_joint_moveto()` 调用 `self.ui_builder._move_to()`，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:1973`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:1975`。
8. `UIBuilder._move_to()` 创建 `ArticulationAction(joint_positions=..., joint_indices=...)`，证据：`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:170`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180`。
9. `is_trajectory=True` 时调用 `self.articulation.apply_action(actions)`，证据：`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:173`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180`。
10. `is_trajectory=False` 时调用 `set_joint_positions()` 硬设置关节状态，证据：`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:171`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:172`。
11. VLA 正常 step 使用 `is_trajectory=True`，因此写入的是 joint position target，而不是 reset 式硬 teleport，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180`。

### 6.6 reset 与 recording

1. 每个 episode 开始时调用 `self.env.reset()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:364`。
2. episode done 后会再次 reset 并清空 policy buffer，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:415`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:418`。
3. `PiEnv.reset()` 用 `is_trajectory=False` 设置初始 arm、waist、head、gripper，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:60`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:77`。
4. `PiEnv.reset()` 在最多 10 次 settle attempt 后调用 `api_core.reset_env()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:71`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:100`。
5. `api_core.reset_env()` 最终恢复由 `collect_init_physics()` 捕获的 physics 初始状态，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:434`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:435`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:651`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:659`。
6. recording 通过 `ros2 bag record` 子进程完成，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:1828`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:1842`。
7. `/joint_states` 由 `RobotInterface.tick()` 发布，证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:344`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:358`。
8. `env.step()` 末尾会发布 image 到 ROS recording fan-out，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:131`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:132`。

---

## 7. 关键接口速查表

| 层级 | 接口 | 作用 | 证据 |
|---|---|---|---|
| App | `TaskBenchmark.evaluate_policy()` | 加载 task config、创建 env/policy、运行 episodes | `/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:90` |
| App | `TaskBenchmark.evaluate_episode()` | 执行 `act → step → sleep` 闭环 | `/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:376`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:420` |
| Policy client | `PiPolicy.get_payload()` | 从 env obs 构造 WebSocket payload | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:67`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90` |
| Policy client | `PiPolicy.infer()` | 调用 WebSocket policy 并填充 action buffer | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:125`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:136` |
| Policy client | `PiPolicy.act()` | 按需推理并每 tick 弹出一个动作 | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:138`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161` |
| Transport | `WebsocketClientPolicy.infer()` | msgpack request/response | `/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:43`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:51` |
| Transport | `msgpack_numpy.pack_array()` | numpy array 自定义编码 | `/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:21`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:40` |
| Server | `serve_policy.main()` | 创建 policy 与 server | `/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:162`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:180` |
| Server | `WebsocketPolicyServer._handler()` | 握手、收 obs、infer、回 action | `/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:48`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:83` |
| OpenPI | `create_trained_policy()` | 加载 checkpoint、norm stats、transforms | `/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:15`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:69` |
| OpenPI | `Policy.infer()` | transforms、batch、sample、output transforms | `/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:41`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:70` |
| OpenPI | `Go1Inputs.__call__()` | Genie/Go1 格式转模型 observation | `/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:80`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:116` |
| OpenPI | `Go1Outputs.__call__()` | 裁剪模型动作到机器人输出维度 | `/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:123`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:124` |
| Model | `Pi0.sample_actions()` | 生成 action chunk | `/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:320`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:380` |
| Env | `PiEnv.get_observation()` | 读取 RGB/depth/state/eef | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:32`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:58` |
| Env | `PiEnv.step()` | joint 动作解码并写入 articulation | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:102`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:132` |
| Env | `AbsPoseEnv.step()` | EEF 动作经 IK 后写入 articulation | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:28`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/abs_pose_env.py:58` |
| Robot | `APICore.set_joint_positions()` | 将 joint target 投递到 physics loop | `/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:284`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:285` |
| Robot | `UIBuilder._move_to()` | 调用 Isaac `apply_action` 或 `set_joint_positions` | `/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:170`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180` |

---

## 8. 配置 / 启动方式

### 8.1 Genie Sim benchmark 启动

1. 项目要求所有仿真在 Docker 容器内运行，证据：`/mnt/robot/CLAUDE.md:24`、`/mnt/robot/CLAUDE.md:31`。
2. headless server 需要 `ALIEN_HEADLESS=1`，证据：`/mnt/robot/CLAUDE.md:13`、`/mnt/robot/CLAUDE.md:71`。
3. 单任务 benchmark 命令形如 `/isaac-sim/python.sh source/geniesim/app/app.py --config s2r_pack_in_supermarket`，证据：`/mnt/robot/CLAUDE.md:37`。
4. 自定义 policy host 可通过 `--benchmark.infer_host=localhost:9001` 覆盖，证据：`/mnt/robot/CLAUDE.md:40`。
5. batch benchmark 可通过 `bash scripts/run_batch_tasks.sh --type s2r --infer-host localhost:9001`，证据：`/mnt/robot/CLAUDE.md:43`。
6. `TaskBenchmark._parse_infer_host()` 负责把 `host:port` 解析为 host 和 port，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:222`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:228`。

### 8.2 OpenPI server 启动

1. OpenPI server 默认 host/port 是 `0.0.0.0:8000`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:67`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`。
2. 若要配合 Genie Sim `localhost:9001`，需要启动 server 时指定 `--port=9001` 或相应 Tyro 参数，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:67`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:222`。
3. 选择 pack_in_supermarket 默认策略时应使用 env `s2r_pack_in_supermarket`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:36`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:127`。
4. 该 env 默认加载 `./checkpoints/pack_in_supermarket/`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:129`。
5. OpenPI Docker compose 启动命令在项目说明中使用 `docker compose -f scripts/docker/compose.yml up -d`，证据：`/mnt/robot/CLAUDE.md:31`、`/mnt/robot/CLAUDE.md:33`。

### 8.3 关键运行参数

1. `--benchmark.preview=True` 会绕过 WebSocket 并把图片写入 debug preview，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:37`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:118`。
2. preview 模式下 `PiEnv.step(action=None)` 会返回 done，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:102`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:105`。
3. `--benchmark.interactive=True` 时 instruction 来自 ROS instruction buffer，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:381`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:392`。
4. `--model_arc=pi` 走 joint target pipeline，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:316`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:319`。
5. `--model_arc=abs_pose` 走 EEF + IK pipeline，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:320`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:323`。
6. `CUDA_HOME` 未设置可能导致 nvcc path 错误，项目说明建议 `export CUDA_HOME=/usr/local/cuda`，证据：`/mnt/robot/CLAUDE.md:72`。

---

## 9. 调试与故障排查

### 9.1 连接与端口

1. 如果 simulation 卡在第一次 inference，先确认 policy server 已经监听 client 配置的 `host:port`，因为 `PiPolicy` 第一次需要动作时才真正连接，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:140`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:150`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:29`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:41`。
2. OpenPI 默认端口 8000 与 Genie Sim 常见端口 9001 不一致，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`、`/mnt/robot/CLAUDE.md:40`。
3. `/healthz` 可用于确认 OpenPI server 已启动，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:86`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:88`。

### 9.2 msgpack 与 dtype

1. 协议不是 JSON；直接用 JSON client 会丢失 numpy dtype/shape 信息，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:25`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:31`。
2. object dtype、void dtype、complex dtype 不支持，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:21`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:23`。
3. server 异常以 str traceback 形式先发给 client；client 收到 str 会抛 `RuntimeError`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:78`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:48`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:50`。

### 9.3 图像与相机

1. payload 图像是 RGB，不是 BGR；debug PNG 代码使用 OpenCV 时可能产生视觉通道混淆，证据：`/mnt/robot/genie_sim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:96`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:115`。
2. OpenPI `Go1Inputs` 要求三路 camera key 都存在；缺失会抛 `ValueError`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:53`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:97`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:98`。
3. Genie Sim payload camera key 是 `top_head`、`hand_left`、`hand_right`，不是 env obs 内部的 `head`、`left_hand`、`right_hand`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
4. camera 分辨率随 robot_cfg 改变，OpenPI 侧 resize 到 224×224，证据：`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G1_omnipicker.json:1`、`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:21`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:202`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:203`。

### 9.4 state、gripper 与动作维度

1. Genie Sim payload `state` 总是 32 维，但有效前缀随 G1/G2 不同，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:47`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:48`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:43`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:54`。
2. gripper observation 被映射到 `[0,120]` 量级，而 gripper action 又通过 `(1-g)*0.78` 映射回 joint command，证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:11`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:22`。
3. OpenPI server 原始 Go1 输出可能是 22 维，但 `Policy.post_process()` 在非 waist 特例任务且有 `task_name` 时会裁剪到 16 维，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:121`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:124`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:80`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:82`。
4. G2 waist action 只有在 action 长度至少 21 时由 `PiEnv.step()` 读取 `action[20:21]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:126`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。

### 9.5 prompt、checkpoint 与 norm stats

1. Pi0.5 tokenization 要求 prompt；缺失会导致 `ValueError("Prompt is required")`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:303`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:304`。
2. `s2r_pack_in_supermarket` 的 data config 默认 prompt 是 `collect and organize table tennis`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2243`。
3. 推理加载 norm stats 时 `create_trained_policy()` 优先从 checkpoint `assets` 下按 `asset_id` 读取，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:44`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:50`。
4. 项目已知某些 checkpoint 缺 `manifest.ocdbt` 会导致 zarr driver 打开失败，证据：`/mnt/robot/CLAUDE.md:69`。

### 9.6 headless 与 runtime

1. headless server 必须使用 `ALIEN_HEADLESS=1`，否则可能触发 Lula IK solver failure，证据：`/mnt/robot/CLAUDE.md:13`、`/mnt/robot/CLAUDE.md:71`。
2. Docker 命令当前通常需要 sudo，证据：`/mnt/robot/CLAUDE.md:75`。
3. 如果 registry 镜像不可达，需要本地 build genie_sim image，证据：`/mnt/robot/CLAUDE.md:73`。

---

## 10. 一页 schema 总结

```text
client → server: msgpack-numpy dict
  state: float array, shape (32,)
  eef.left/right: list[7], xyz + scalar-first quaternion
  images.top_head/hand_left/hand_right: uint8 array, shape (3,H,W), RGB CHW
  depth.top_head: uint16 array, shape (H,W), depth_m * 1000
  depth.hand_left/right: uint16 array, shape (H,W), depth_m * 10000
  prompt: str
  task_name: str
  episode_idx: int

server → client: msgpack-numpy dict
  actions: ndarray/list, action chunk consumed FIFO
  policy_timing.infer_ms: model timing
  server_timing.infer_ms: server-side policy call timing
  server_timing.prev_total_ms: previous round-trip server total timing, optional
```

1. client request schema 的字段由 `PiPolicy.get_payload()` 生成，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:71`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
2. response schema 的 `actions` 由 `Policy.infer()` 和 output transforms 生成，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:56`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:70`。
3. `server_timing` 由 `WebsocketPolicyServer._handler()` 注入，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:64`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:71`。
4. `actions` chunk 由 `PiPolicy.action_buffer` FIFO 消费，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:128`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161`。
5. 单个动作最终写入 `ArticulationAction(joint_positions=..., joint_indices=...)` 并通过 `apply_action()` 作用于 PhysX joint drives，证据：`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:170`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180`。

---

## 11. 端到端字段对照表

| 阶段 | 字段 | 形状 / 类型 | 说明 | 证据 |
|---|---|---|---|---|
| Env obs | `obs["images"]["head"]` | HWC RGB uint8 | Replicator RGB 去 alpha 后的头部相机 | `/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:557` |
| Env obs | `obs["images"]["left_hand"]` | HWC RGB uint8 | 左手相机，G1/G2 name map 不同 | `/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:81`、`/mnt/robot/genie_sim/source/geniesim/utils/data_courier.py:91` |
| Env obs | `obs["images"]["right_hand"]` | HWC RGB uint8 | 右手相机，来自 annotator | `/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:557` |
| Payload | `images.top_head` | CHW RGB uint8 | `head` 转置并改名 | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90` |
| Payload | `images.hand_left` | CHW RGB uint8 | `left_hand` 转置并改名 | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90` |
| Payload | `images.hand_right` | CHW RGB uint8 | `right_hand` 转置并改名 | `/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90` |
| OpenPI input | `image.base_0_rgb` | HWC uint8 → float | `top_head` 被 Go1Inputs 重命名 | `/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:54`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:58` |
| OpenPI input | `image.left_wrist_0_rgb` | HWC uint8 → float | `hand_left` 被 Go1Inputs 重命名 | `/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:54`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:58` |
| OpenPI input | `image.right_wrist_0_rgb` | HWC uint8 → float | `hand_right` 被 Go1Inputs 重命名 | `/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:54`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:58` |
| OpenPI model | `tokenized_prompt` | int32 `[1,200]` | Pi0.5 prompt token ids | `/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:85`、`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:119` |
| OpenPI output | `actions` | `[horizon, dim]` | unbatch 后返回动作块 | `/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:62`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:66` |
| Env action | `action[0:14]` | float list/array | 左右臂 14 个关节目标 | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:117`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122` |
| Env action | `action[14:16]` | float list/array | gripper 命令，先 relabel | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:118`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:17` |
| Env action | `action[20:21]` | float list/array | G2 waist 单关节目标 | `/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:126`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127` |

---

## 12. 时序与缓存细节

1. 每个 episode 的第一帧 observation 来自 `self.env.reset()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:364`。
2. 每个 tick 的 observation 在调用 `policy.act()` 前已经存在，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:395`。
3. 每个 tick 的 action 在调用 `env.step(action)` 后才推动下一帧仿真，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:408`。
4. `PiPolicy.action_buffer` 是动作块缓存，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/base.py:17`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
5. 动作块长度由 server 返回的 `len(actions)` 决定，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:128`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
6. 如果动作块有 50 步，仿真端会在后续 50 个控制 tick 中逐一 `popleft()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:420`。
7. 30 Hz 控制循环下，50 步动作块理论覆盖约 1.67 秒控制时间，频率证据：`/mnt/robot/genie_sim/source/geniesim/utils/ros_nodes/base_nodes.py:102`；horizon 证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:75`。
8. 如果 RTT 超过控制周期，`policy.act()` 会阻塞当前 tick，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:46`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:47`。
9. `data_courier.sleep()` 在 `env.step()` 后执行，因此网络推理耗时会直接影响闭环频率，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:408`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:420`。
10. `api_core.set_joint_positions()` 投递到 physics loop 并等待执行结果，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:154`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:172`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:284`。

---

## 13. 数据格式实现注意事项

1. 如果自己实现非 Python client，必须复现 msgpack-numpy 的 ndarray wrapper，而不是仅发送嵌套 list，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:25`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:31`。
2. ndarray wrapper 中 `dtype` 使用 `obj.dtype.str`，例如 uint8 常见为 `|u1`，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:28`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:30`。
3. ndarray wrapper 中 `data` 是 `obj.tobytes()` 的原始字节，不是 base64，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:26`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:28`。
4. 反序列化依赖 `shape` 与 `dtype` 完整恢复数组，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:43`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/msgpack_numpy.py:45`。
5. OpenPI server 的 `max_size=None` 允许大图像 frame，但也意味着错误 payload 可能造成高内存占用，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:42`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:43`。
6. server 与 client 都关闭 compression，所以传输的是未压缩 WebSocket binary frame，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:42`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:35`。
7. 由于 payload 图像未压缩，G2 双手 1280×1056 图像会显著增加单帧带宽，分辨率证据：`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:1`、`/mnt/robot/genie_sim/source/geniesim/app/robot_cfg/G2_omnipicker.json:21`。

---

## 14. 常见改造点

1. 若要新增相机，需同时修改 Genie payload key、OpenPI `Go1Inputs.EXPECTED_CAMERAS` 与 `rename_map`，现有三相机证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:53`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:58`。
2. 若要使用 depth 参与 OpenPI 模型，需要扩展 OpenPI input transforms；当前 `Go1Inputs` 只读取 `images`、`state`、可选 `actions/prompt`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:80`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:116`。
3. 若要改变 action horizon，需要修改模型 config 的 `action_horizon` 或训练配置；Pi0.5 默认是 50，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:75`。
4. 若要让 G2 waist 全部 5 轴可控，需要修改 server 输出与 `PiEnv.step()` 的 waist slice；当前只读取 `action[20:21]`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:126`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。
5. 若要实现 action smoothing，需要移除 `filter_abs_joint()` 的早返回或另接滤波器；当前早返回证据：`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:42`、`/mnt/robot/genie_sim/source/geniesim/utils/infer_post_process.py:44`。
6. 若要在 preview 中检查真实颜色，应注意 OpenCV 默认 BGR 与 payload RGB 的差异；RGB 来源证据：`/mnt/robot/genie_sim/source/geniesim/app/ros_publisher/robot_interface.py:548`、preview 写图证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:100`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:118`。
7. 若要让 server 识别新任务名的 waist 策略，需要调整 `Policy.post_process()` 中 `task_name_requiring_waist`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:72`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:88`。

---

## 15. 最小端到端检查清单

1. 确认 Genie Sim 容器中设置 `ALIEN_HEADLESS=1`，证据：`/mnt/robot/CLAUDE.md:13`、`/mnt/robot/CLAUDE.md:71`。
2. 确认 OpenPI server env 为 `s2r_pack_in_supermarket`，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:36`、`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:127`。
3. 确认 OpenPI checkpoint dir 存在 `./checkpoints/pack_in_supermarket/`，默认路径证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:129`。
4. 确认 OpenPI server port 与 `--benchmark.infer_host` 一致，server 默认端口证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:69`；benchmark override 证据：`/mnt/robot/CLAUDE.md:40`。
5. 确认 payload 中三路图像 key 为 `top_head`、`hand_left`、`hand_right`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:90`。
6. 确认 payload 中 `state` 是 32 维，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:47`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:48`。
7. 确认 prompt 非空或 OpenPI default prompt 可注入，prompt requirement 证据：`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:303`、`/mnt/robot/genie_sim/openpi/src/openpi/transforms.py:304`。
8. 确认 server 首帧 metadata 可被 client 解包，握手证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:52`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:37`。
9. 确认 response 中存在 `actions`，client 读取证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:127`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
10. 确认 `PiEnv.step()` 能将动作写入 arm/gripper/waist 对应 joint indices，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:122`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。

---

## 16. 逐步 trace 示例：一次新推理如何发生

1. episode 开始时，benchmark 调用 `self.env.reset()` 得到第一帧 observation，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:364`。
2. 进入 while loop 后，benchmark 先判断或更新任务指令，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:381`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:394`。
3. benchmark 把当前 observation、step number、task instruction、camera generalization config 传给 `policy.act()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:395`、`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:400`。
4. `PiPolicy.act()` 如果发现 `action_buffer` 为空，会调用 `get_payload()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:140`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:142`。
5. `get_payload()` 先从 observation 中提取并 pad state，再构造 `eef` 字段，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:47`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:76`。
6. `get_payload()` 随后把三路 RGB 图像转置成 CHW，并把三路 depth 编码成 uint16，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:82`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:86`。
7. `get_payload()` 最后写入 prompt、task_name、episode_idx，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:87`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:89`。
8. `PiPolicy.infer()` 调用 WebSocket policy 的 `infer(payload)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:127`。
9. WebSocket client 把 payload pack 成 bytes 并发送，证据：`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:45`、`/mnt/robot/genie_sim/openpi/packages/openpi-client/src/openpi_client/websocket_client_policy.py:46`。
10. server 收到 bytes 后解包为 obs 并调用 policy inference，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:58`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:61`。
11. OpenPI `Policy.infer()` 对输入应用 transforms 并添加 batch 维，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:45`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:47`。
12. OpenPI `Policy.infer()` 调用模型 `sample_actions()`，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:54`。
13. OpenPI `Policy.infer()` unbatch、output transform、添加 timing 后返回 dict，证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:63`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:70`。
14. server 添加 `server_timing` 并把 action dict pack 回 client，证据：`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:64`、`/mnt/robot/genie_sim/openpi/src/openpi/serving/websocket_policy_server.py:71`。
15. `PiPolicy.infer()` 把 `result["actions"]` 放入 deque，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:128`、`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:130`。
16. `PiPolicy.act()` 返回 deque 的第一个动作，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:161`。
17. benchmark 将该动作传给 `env.step(action)`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:408`。
18. `PiEnv.step()` 将 action 转为 arm、gripper、waist target，并调用 `set_joint_positions()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:117`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:127`。
19. `APICore.set_joint_positions()` 把写关节任务排到 physics loop，证据：`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:284`、`/mnt/robot/genie_sim/source/geniesim/app/controllers/api_core.py:285`。
20. `UIBuilder._move_to()` 在 trajectory 模式下调用 `articulation.apply_action(actions)`，证据：`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:173`、`/mnt/robot/genie_sim/source/geniesim/app/workflow/ui_builder.py:180`。
21. `env.step()` 结束后会再次读取 observation 并发布 image，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:129`、`/mnt/robot/genie_sim/source/geniesim/benchmark/envs/pi_env.py:132`。
22. benchmark 在 loop 尾部执行 `data_courier.sleep()`，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/task_benchmark.py:420`。

---

## 17. 与训练配置对齐时最容易混淆的三点

1. Genie Sim payload 中有 `depth` 和 `eef`，但 `Go1Inputs` 当前只把 `images`、`state`、可选 `actions`、可选 `prompt` 转为模型输入；是否使用 depth/eef 取决于 OpenPI transforms 是否扩展，现状证据：`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:80`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:116`。
2. 训练 config 的 repack transform 用于 dataset 字段映射；推理时 Genie Sim 已直接发送 `images/state/prompt`，现状证据：`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:1214`、`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:1227`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:80`。
3. OpenPI 模型内部 action_dim 为 32，但 `Go1Outputs` 默认输出 22 维，且 `Policy.post_process()` 可能进一步裁剪到 16 维，证据：`/mnt/robot/genie_sim/openpi/src/openpi/models/pi0.py:74`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/go1_policy.py:121`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:82`。
4. `s2r_pack_in_supermarket` 的 server default checkpoint dir 是 `./checkpoints/pack_in_supermarket/`，而 training config 中 `norm_stats_path` 是训练环境路径；推理 norm stats 由 `create_trained_policy()` 从 checkpoint assets 加载，证据：`/mnt/robot/genie_sim/openpi/scripts/serve_policy.py:129`、`/mnt/robot/genie_sim/openpi/src/openpi/training/config.py:2242`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy_config.py:50`。
5. `Policy.post_process()` 依赖 obs 中的 `task_name`，而 Genie Sim payload 确实发送 `task_name`；这会影响最终动作维度，证据：`/mnt/robot/genie_sim/source/geniesim/benchmark/policy/pipolicy.py:88`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:74`、`/mnt/robot/genie_sim/openpi/src/openpi/policies/policy.py:82`。
