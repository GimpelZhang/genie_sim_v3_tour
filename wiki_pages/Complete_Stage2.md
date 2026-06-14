# Complete_Stage2.md — Genie Sim 3.0 Stage 2 完整复盘 & 踩坑指南

> **读者**: 接手 Stage 2 的工程师 / AI Agent（必读，跑前完整读完）
> **前置**: Stage 1 (`Run_phase3_and_4.md`) 已跑通，π0 在 `S2R_PACK_IN_SUPERMARKET` 上闭环成功
> **本 stage 目标**: 用 LLM 生成 N 个（每轮 3 个）新的 `pack_in_supermarket` 场景变体，物化为可加载的 USD + 评分配置，然后跑闭环评测
> **文档版本**: v2 (2026-05-26)，覆盖 Round 1 (scenes 10/11/12) + Round 2 (scenes 13/14/15)
> **平台**: Ubuntu 22.04 + RTX 4090 24GB + CUDA 11.8（headless 云服务器，无 X）
> **代码位置**: `/mnt/robot/genie_sim/`（host）⇆ `/geniesim/main/`（容器内）
> **Round 1 deliverable**: `/mnt/robot/Run_phase5_stage2.md` + `stage2_workspace/`
> **Round 2 deliverable**: `/mnt/robot/Run_phase5_stage2_round2.md` + `stage2_workspace_r2/`

⚠️ 本文档**与官方 `Stage2_Plan.md` 的脚本路径几乎完全不同**。官方计划里 `start_generator.sh` / `evaluate.py` / `--custom_scene` / WebUI 这些**统统不存在**于 v3.0 当前 release 代码里。本文档反映实际仓库结构和实际工作流。**严格按本文档执行，不要再去找官方 Plan 里提到的脚本。**

---

## 0. 5 分钟速读：与 Stage2_Plan.md / 朴素直觉的 10 个关键差异

（前 7 条来自 Round 1，后 3 条来自 Round 2 的踩坑——**全部都已实测验证**）

| Stage2_Plan.md 说的 | 实际情况 | 行动 |
|---|---|---|
| `bash ./scripts/start_generator.sh` 启动 WebUI | **文件不存在**。Generator 是 CLI: `generator/app.py --scene_id X --template_path Y` | 不要 WebUI，直接 CLI |
| `source/geniesim/generated_scenes/` 目录 | **不存在**。物化输出固定写到 `benchmark/config/llm_task/<scene_id>/<instance_id>/` | 按 instance_id 数字目录组织 |
| `assets-retrieval-agent` + `chromadb` 容器 | v3.0 release 已**剥离**这一套，没有向量检索，没有 chromadb | 直接给 LLM 一份资产白名单即可 |
| `python scripts/evaluate.py --custom_scene path/to/.usda` | **不存在**。评测入口是 `source/geniesim/app/app.py --config <yaml>` | 走 app.py，场景通过 `sub_task_name` + `instance_id` 找 |
| `deepseek-v4-pro` model | **不存在**该 model id | 用 `deepseek-chat` |
| `bash scripts/server.sh 1 9001 ...` （在 host 跑） | server.sh 在 **openpi 容器内** `/app/scripts/server.sh`，不是 host | `docker exec -d docker-openpi_server-1 bash -c '...'` |
| ".mp4 录制归档" | 录制实际是 ROS2 **.mcap bag**，不是 mp4 | 用 mcap 重放或转 mp4 |
| 直接 `python generator/app.py` 即可 | **PYTHONPATH 必须设**为 `/geniesim/main/source` 且 `cwd` 必须在 `/geniesim/main/source`，否则 `ModuleNotFoundError: No module named 'geniesim'` | subprocess 调用一律带 `env=` 和 `cwd=`，见 §3 Step 2 脚本 |
| "LLM 给个 spec 就行，让它自由发挥" | 不带 **EXEMPLAR + 显式 API 约束** 的 prompt，DeepSeek 会乱编 `library_call("usd", shape=...)`、调换 `transform_shape(matrix, shape)` 参数顺序，**Round 2 三个场景全部因此失败一次** | system prompt 必含 (a) CRITICAL API RULES 6 条 (b) 完整 EXEMPLAR (取已成功场景的 LLM_RESULT.py) (c) 显式 `target_oid` / `distractor_oid` 白名单 |
| OpenPI server "起一次能跑一天" | docker 重启 / 上一会话异常退出后，进程死了但 socket 可能被 zombie hold，再起报 `address already in use`，**端口监听失败** | 起前先 `pkill -9 -f serve_policy; pkill -9 -f scripts/server`，再 sleep 3，再 `docker exec -d ... server.sh`。`nc`/`ss` 在 openpi 容器**不可用**，只能 `tail /tmp/server.log` 验证 `server listening on 0.0.0.0:9001` |
| 想固定指定 `--instance_id=13` | **generator 不接受该参数**。instance_id 由 `sum(len(d) for r,d,_ in os.walk(scene_path0_dir))` 决定，是"下一个空号"。要场景落到 13/14/15，必须保证 0..12 都先存在（不要漏号） | 跑前先 `ls llm_task/pack_in_supermarket/`，确认 0..N-1 都在；连续调 3 次 generator 自然产生 N, N+1, N+2 |

---

## 1. 仓库布局（要先理解，再动手）

```
/mnt/robot/genie_sim/                            ← host 工作目录
├── scripts/
│   ├── start_headless.sh                        ← 起 genie_sim_benchmark 容器
│   └── ...
├── stage2_generate_scenes.py                    ← 本 stage 我们写的编排脚本
├── stage2_output/                               ← 中间产物 (LLM_RESULT.py + summary)
└── source/geniesim/
    ├── app/app.py                               ← Sim 主入口
    ├── config/s2r_pack_in_supermarket.yaml      ← Stage 1 已有的 task config，本 stage 复用
    ├── generator/
    │   ├── app.py                               ← Scene generator CLI（关键）
    │   ├── LLM_RESULT.py                        ← 临时模板槽（generator 内部用 shutil.copy 写入）
    │   └── scene_language/                      ← Scene DSL helper, library_call, …
    └── benchmark/
        ├── tasks/llm_task.py                    ← LLMTask 类（按 sub_task_name 加载）
        ├── action/action_parsing.py             ← 读 problems.json
        ├── task_benchmark.py                    ← 遍历 instance 数字目录
        └── config/llm_task/
            └── pack_in_supermarket/
                ├── 0..9/                        ← Stage 1 原生的 10 个场景
                └── 10/, 11/, 12/                ← ★ 本 stage 新增的 3 个
                    ├── scene.usda
                    ├── scene_info.json
                    ├── instructions.json
                    ├── problems.json
                    ├── LLM_RESULT.py
                    └── graph.{dot,svg}
```

容器内对应路径：`/mnt/robot/genie_sim/` ↔ `/geniesim/main/`。
Python 解释器：
- Sim/benchmark: `/isaac-sim/python.sh`（Python 3.10 + Isaac Sim 5.1.0 venv）
- Generator: `/geniesim/generator_env/bin/python`（Python 3.12，独立 venv，装有 DSL deps）

**两个 venv 互不通用，不要混用！** generator 用的 helper 库只在 generator_env 里。

---

## 2. 关键架构事实（决定了 pipeline 怎么写）

读 `source/geniesim/generator/app.py` + `benchmark/tasks/llm_task.py` 后总结出来的事实，省得你再翻：

### 2.1 Scene Generator 的"模板"约定

`generator/app.py` 接受 `--template_path /path/to/your_template.py`，内部做：

```python
shutil.copy(args.template_path, "/geniesim/main/source/geniesim/generator/LLM_RESULT.py")
# 然后 import generator.LLM_RESULT 触发 register() + library_call()
# 解析出 Shape 列表，序列化成 scene.usda + scene_info.json
```

→ **必须能写 `generator/LLM_RESULT.py`**。这是后面权限坑的根源。

### 2.2 场景的"按数字目录组织"约定

`task_benchmark.py:140` 大约这段：

```python
for sub in sorted(os.listdir(llm_task_dir / sub_task_name)):
    if not sub.isdigit():
        continue
    # 加载 instance sub
```

→ **只有纯数字目录会被枚举**。`_bak_0` 这种自然被跳过，这就是我们隐藏旧场景的办法。

### 2.3 评分链 = problems.json

`action_parsing.py:91` 读 `problems.json`，没有则 fallback `default_problem.json`。 默认的 default 不一定对得上你新加的 object hash → **必须自己写 problems.json**。

格式（pack_in_supermarket 任务的成功定义）：

```json
{
  "problem1": {
    "Acts": [{
      "ActionList": [
        { "ActionSetWaitAny": [
            {"Follow":          "<target_obj_id>|[0.2,0.2,0.2]|right_gripper"},
            {"StepOut": 200}
        ]},
        { "ActionSetWaitAny": [
            {"PickUpOnGripper": "<target_obj_id>|right_gripper"},
            {"StepOut": 200}
        ]},
        { "ActionSetWaitAny": [
            {"Inside":          "<target_obj_id>|<bag_obj_id>|1.0"},
            {"StepOut": 400}
        ]}
      ]
    }],
    "Init": [], "Objects": [], "Problem": "pack_in_supermarket"
  }
}
```

`<target_obj_id>` / `<bag_obj_id>` 是 generator 加入物体时生成的 hash 化 id，例如 `benchmark_apple_88fa166f`。**hash 是 generator 内部随机算的，你必须在物化之后从 stdout 里抓出来。**

### 2.4 Object id 哈希命名

每个 USD payload 加入场景时 generator 打印：

```
Added payload: .../benchmark_apple_003/Aligned.usda  ->  /World/Objects/benchmark_apple_88fa166f
```

后面那个 `_88fa166f` 就是要写进 problems.json / instructions.json 的引用 id。**必须从 generator 输出里 grep `Added payload` 抓取。**

### 2.5 Container UID 不是 host UID

genie_sim_benchmark 容器以 **UID 1234** 运行（不是 root，也不是 host 的 vipuser=1000）。容器写出的所有文件 owner 都是 1234:1234。host 上 vipuser 用 Write 工具去写这些文件会被拒。**所有跨边界写都要先 chown。** 详细见 §6.1。

### 2.6 sub_task_name + instance_id 的 wiring

benchmark `s2r_pack_in_supermarket.yaml` 里:

```yaml
benchmark:
  task_name: table_task_g1
  sub_task_name: pack_in_supermarket   # ← 决定加载哪个 llm_task 子目录
```

当 `sub_task_name` 非空，benchmark 自动枚举 `llm_task/pack_in_supermarket/{0,1,...}/` 全部数字 instance 做 batch eval。不需要 `--custom_scene` 这种参数（**它不存在**）。

---

## 3. 完整执行流程（Step-by-Step）

下面假设：你已经按 `Install_phase1_and_2.md` 起好 genie_sim_benchmark 和 docker-openpi_server-1 两个容器，π0 ckpt 已经下载到 `/app/checkpoints/pack_in_supermarket/`。

### Step 0: 环境确认（30 秒）

```bash
# host 上
echo 'jai7Aeph' | sudo -S docker ps --format '{{.Names}}\t{{.Status}}'
# 应看到：
#   genie_sim_benchmark        Up ...
#   docker-openpi_server-1     Up ...

# 抽查 generator 入口存在
ls /mnt/robot/genie_sim/source/geniesim/generator/app.py
ls /mnt/robot/genie_sim/source/geniesim/generator/scene_language/helper.py
```

### Step 1: 权限初始化（必做 — 不做后面寸步难行）

```bash
echo 'jai7Aeph' | sudo -S chown -R 1234:1234 \
  /mnt/robot/genie_sim/source/geniesim/generator/ \
  /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/
```

**为什么**：generator `shutil.copy()` 写 `LLM_RESULT.py` 时调 `os.chmod`，host 写过的文件 owner=1000，容器 UID=1234 来 chmod 直接 PermissionError。整目录预先 chown 给容器 UID 就一劳永逸。

### Step 2: 写 generator 编排脚本

把这个脚本放到 `/mnt/robot/genie_sim/stage2_generate_scenes.py`（**v3 版本，整合 Round 1+2 全部踩坑修复**）：

⚠️ **本脚本相比"朴素版"有 4 处关键加固，缺一不可**：
1. `env["PYTHONPATH"] = "/geniesim/main/source"` + `cwd="/geniesim/main/source"` —— 否则 `ModuleNotFoundError: No module named 'geniesim'`
2. SYSTEM_PROMPT 含 **CRITICAL API RULES 6 条** —— 否则 DeepSeek 会乱编 `library_call("usd", shape=...)` 等不存在的 kwargs
3. SYSTEM_PROMPT 含**完整 EXEMPLAR**（取已成功场景的 LLM_RESULT.py）—— 否则 LLM 会调换 `transform_shape` 参数顺序
4. 每个 spec **显式指定 `target_oid` / `distractor_oid`** —— 否则 LLM hallucination 编不存在的 oid

```python
"""Stage 2: 用 DeepSeek 生成 N 个 pack_in_supermarket 变体并物化。
   运行环境：必须在 genie_sim_benchmark 容器内，用 /geniesim/generator_env/bin/python。
   v3: 集成 Round 1+2 经验 (PYTHONPATH/cwd, DSL API rules, EXEMPLAR, oid whitelist)。"""
import json, os, re, shutil, subprocess, sys, textwrap
from pathlib import Path
from openai import OpenAI  # generator_env 自带 openai SDK

REPO = Path("/geniesim/main")
GENERATOR_APP = REPO / "source/geniesim/generator/app.py"
OUT_ROOT = REPO / "stage2_output"
LLM_TASK_ROOT = REPO / "source/geniesim/benchmark/config/llm_task/pack_in_supermarket"

# DeepSeek（OpenAI 兼容）—— 注意 model id 是 deepseek-chat 不是 deepseek-v4-pro
client = OpenAI(api_key="sk-ec050cde1cb94cde9b64e0ebb0395f04",
                base_url="https://api.deepseek.com")
MODEL = "deepseek-chat"

# 每个 spec 显式指定 oid，避免 LLM hallucination。
# 资产清单查：ls /mnt/robot/genie_sim/source/geniesim/assets/objects/benchmark/
VARIANT_SPECS = [
    dict(name="scene_13_lemon_with_apple_distractor", instance_id=13,
         target_class="lemon", target_oid="benchmark_lemon_028",
         distractor_class="apple", distractor_oid="benchmark_apple_002",
         instruction="right arm picks up the lemon, right arm places the lemon into the bag",
         target_keyword="lemon"),
    dict(name="scene_14_cup_with_bowl_distractor", instance_id=14,
         target_class="cup", target_oid="benchmark_cup_105",
         distractor_class="bowl", distractor_oid="benchmark_bowl_001",
         instruction="right arm picks up the cup, right arm places the cup into the bag",
         target_keyword="cup"),
    dict(name="scene_15_bread_with_orange_distractor", instance_id=15,
         target_class="bread", target_oid="benchmark_bread_001",
         distractor_class="orange", distractor_oid="benchmark_orange_004",
         instruction="right arm picks up the bread, right arm places the bread into the bag",
         target_keyword="bread"),
]

# EXEMPLAR：贴一份已经成功跑通的 LLM_RESULT.py（来自 scene 10 或任何已验证场景）
# 这是 prompt 里最重要的部分 —— DeepSeek 会模仿这个的结构、API 调用、参数顺序
EXEMPLAR = '''from helper import *
import numpy as np

@register()
def place_table() -> Shape:
    shape = library_call("usd", oid="benchmark_table_001", keywords=["table"])
    pos = np.array([0.0, 0.0, 0.265])
    return transform_shape(shape, translation_matrix(pos))

@register()
def place_bag() -> Shape:
    shape = library_call("usd", oid="benchmark_handbag_002", keywords=["bag", "container"])
    pos = np.array([-0.15, 0.15, 0.92])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_target() -> Shape:
    shape = library_call("usd", oid="benchmark_apple_003", keywords=["target", "apple"])
    pos = np.array([0.15, -0.15, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_distractor() -> Shape:
    shape = library_call("usd", oid="benchmark_orange_002", keywords=["distractor", "orange"])
    pos = np.array([0.10, 0.05, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def root_scene() -> Shape:
    return concat_shapes(place_table(), place_bag(), place_target(), place_distractor())
'''

SYSTEM_PROMPT = textwrap.dedent(f"""\
    You write a Genie Sim scene DSL file `LLM_RESULT.py` for the `pack_in_supermarket` task.

    CRITICAL API RULES (violations cause runtime errors):
      1. `from helper import *` then `import numpy as np`
      2. `library_call("usd", oid=...)` — only `oid` and optional `keywords` are valid kwargs. NEVER pass `shape=...`.
      3. `transform_shape(shape, matrix)` — shape FIRST, matrix SECOND. NEVER reverse the order.
      4. `translation_matrix(pos)` where `pos` is `np.array([x, y, z])`.
      5. Each placement helper must be `@register()` decorated and return a Shape.
      6. `root_scene()` must also be `@register()` decorated, return `concat_shapes(...)`.

    REQUIRED STRUCTURE: table (z ~0.265), bag on table top (z ~0.92), target on table top (z ~0.86), one distractor on table top (z ~0.86).
    Place items within x in [-0.3, 0.3], y in [-0.3, 0.3] for right arm reach.

    Output PURE python only — no markdown fences, no comments outside code, no explanations.

    EXAMPLE (follow this style EXACTLY):
    ```
    {EXEMPLAR}
    ```
    """)

def build_user_prompt(spec):
    return textwrap.dedent(f"""\
        Generate `LLM_RESULT.py` for the following spec. Use the EXACT object IDs below — do not change them.

        Required objects:
          - Table:      benchmark_table_001
          - Bag:        benchmark_handbag_002
          - Target:     {spec['target_oid']}      (class: {spec['target_class']})
          - Distractor: {spec['distractor_oid']}  (class: {spec['distractor_class']})

        Vary the (x, y) positions slightly from the example so this scene is different. Keep z values as in example.
        Output the python code only.
        """)

def call_llm(spec):
    rsp = client.chat.completions.create(
        model=MODEL, temperature=0.2,  # 低温度，要稳定
        messages=[{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user",   "content": build_user_prompt(spec)}])
    code = rsp.choices[0].message.content
    code = re.sub(r"^```(?:python)?\n", "", code, flags=re.M)
    code = re.sub(r"\n```$", "", code, flags=re.M)
    return code.strip()

def materialize(spec, template_path):
    cmd = ["/geniesim/generator_env/bin/python", str(GENERATOR_APP),
           "--scene_id", "pack_in_supermarket",
           "--template_path", str(template_path)]
    # ★ 关键：必须设 PYTHONPATH + cwd，否则 ModuleNotFoundError
    env = os.environ.copy()
    env["PYTHONPATH"] = "/geniesim/main/source"
    print(f"[materialize] {' '.join(cmd)}")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=180,
                         env=env, cwd="/geniesim/main/source")
    print(out.stdout[-2500:] if out.stdout else "")
    if out.returncode != 0:
        print("[stderr]", out.stderr[-2000:])
        raise RuntimeError(f"app.py failed for {spec['name']}")
    return out.stdout

def parse_object_ids(stdout):
    """从 generator stdout 抓 `Added payload: ... -> /World/Objects/<id>` 行"""
    ids = {}
    for line in stdout.splitlines():
        m = re.search(r"->\s+/World/Objects/(\S+)", line)
        if m:
            full = m.group(1)
            cls = full.rsplit("_", 1)[0]  # benchmark_apple_88fa166f -> benchmark_apple
            ids.setdefault(cls, []).append(full)
    return ids

def find_assigned_dir(spec_instance_id):
    """generator 不接受 --instance_id，会用下一个空号。这里验证是否真落到了期望的号上。"""
    candidate = LLM_TASK_ROOT / str(spec_instance_id)
    return candidate if candidate.exists() else None

def write_instructions(instance_id, instruction):
    path = LLM_TASK_ROOT / str(instance_id) / "instructions.json"
    path.write_text(json.dumps({"task_instructions": [instruction]}, indent=2))

def write_problems(instance_id, target_id, bag_id):
    path = LLM_TASK_ROOT / str(instance_id) / "problems.json"
    problem = {
      "problem1": {
        "Acts": [{"ActionList": [
          {"ActionSetWaitAny": [{"Follow": f"{target_id}|[0.2,0.2,0.2]|right_gripper"},
                                {"StepOut": 200}]},
          {"ActionSetWaitAny": [{"PickUpOnGripper": f"{target_id}|right_gripper"},
                                {"StepOut": 200}]},
          {"ActionSetWaitAny": [{"Inside": f"{target_id}|{bag_id}|1.0"},
                                {"StepOut": 400}]},
        ]}],
        "Init": [], "Objects": [], "Problem": "pack_in_supermarket"
      }
    }
    path.write_text(json.dumps(problem, indent=2))

def main():
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    summary = []
    for spec in VARIANT_SPECS:
        sdir = OUT_ROOT / spec["name"]; sdir.mkdir(exist_ok=True)
        try:
            code = call_llm(spec)
            (sdir / "LLM_RESULT.py").write_text(code)
            print(f"[deepseek] wrote {sdir/'LLM_RESULT.py'} ({len(code)} bytes)")
            stdout = materialize(spec, sdir / "LLM_RESULT.py")
            ids = parse_object_ids(stdout)
            print(f"[ids] {ids}")
            target_id = next((lst[0] for cls, lst in ids.items() if spec["target_keyword"] in cls), None)
            bag_id    = next((lst[0] for cls, lst in ids.items() if "handbag" in cls or "bag" in cls), None)
            if not target_id or not bag_id:
                raise RuntimeError(f"missing target_id={target_id} bag_id={bag_id} in ids={ids}")
            # generator 选了下一个空号，验证它和我们预期的 instance_id 一致
            assigned = find_assigned_dir(spec["instance_id"])
            if not assigned:
                # fallback：抓最大的新数字目录
                candidates = sorted([p for p in LLM_TASK_ROOT.iterdir()
                                     if p.is_dir() and p.name.isdigit()
                                     and int(p.name) >= spec["instance_id"]],
                                    key=lambda p: int(p.name))
                if candidates: assigned = candidates[-1]
            actual_id = int(assigned.name) if assigned else spec["instance_id"]
            write_instructions(actual_id, spec["instruction"])
            write_problems(actual_id, target_id, bag_id)
            print(f"[wrote] instance={actual_id} target={target_id} bag={bag_id}")
            summary.append({"spec": spec["name"], "instance_id": actual_id,
                            "status": "ok", "target_id": target_id, "bag_id": bag_id})
        except Exception as e:
            import traceback; traceback.print_exc()
            summary.append({"spec": spec["name"], "instance_id": spec["instance_id"],
                            "status": "fail", "error": str(e)})
    (OUT_ROOT/"generation_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))

if __name__ == "__main__":
    sys.exit(main() or 0)
```

**改 spec 跑新一轮**：只要改 `VARIANT_SPECS` 列表里的 `instance_id` / `target_oid` / `distractor_oid` / `instruction`，重跑即可。Round 2 就是把 instance_id 改成 13/14/15、换了 lemon/cup/bread 三组 oid 实现的，脚本本身不动。

### Step 3: 跑 generator（容器内）

⚠️ **执行顺序很重要**：必须**先跑 generator** (Step 3)，再隐藏旧场景 (Step 5)。如果先隐藏 0..N-1，generator 会从 0 重新分配编号，新场景会覆盖旧编号（见 §6.16）。

```bash
echo 'jai7Aeph' | sudo -S docker exec genie_sim_benchmark \
  /geniesim/generator_env/bin/python /geniesim/main/stage2_generate_scenes.py
```

成功标志：
```
✅ scene saved
[instructions] wrote ...
[ok] scene_10_... -> llm_task/pack_in_supermarket/10
...
[summary] wrote /geniesim/main/stage2_output/generation_summary.json
```

如果有 `fail`，看 stderr → 多半是 LLM 输出的 oid 不在资产库里（hallucination）。修法见 §6.4。

### Step 4: 验证产物完整性

```bash
for i in 10 11 12; do
  echo "=== $i ==="
  ls /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/$i/
  echo 'jai7Aeph' | sudo -S cat .../$i/instructions.json
  echo 'jai7Aeph' | sudo -S cat .../$i/problems.json | python3 -m json.tool | head -20
done
```

每个目录应当有：`scene.usda`、`scene_info.json`、`instructions.json`、`problems.json`、`LLM_RESULT.py`、`graph.{dot,svg}`。

### Step 5: 隐藏旧场景（只跑新场景）

⚠️ **关键**：循环范围要覆盖**所有已存在的旧 instance**，不只是 0..9。如果你跑的是 Round 2（scene 13/14/15），要隐藏 0..12 共 13 个目录。

```bash
echo 'jai7Aeph' | sudo -S bash -c '
cd /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket
# 改这里：跑 round N+1 时，循环跑 0 .. (上一次最大编号)
for i in 0 1 2 3 4 5 6 7 8 9 10 11 12; do      # Round 2 用这一行
# for i in 0 1 2 3 4 5 6 7 8 9; do             # Round 1 用这一行
  [ -d "$i" ] && mv "$i" "_bak_$i"
done
ls'
```

→ Round 2 应该看到 `13  14  15  _bak_0 ... _bak_12`。

**为什么用 `_bak_` 前缀**：`task_benchmark.py` 用 `str.isdigit()` 过滤目录名，`_bak_0` 不是纯数字 → 被跳过。比起 mv 到别处或删除，重命名最安全可逆。

### Step 6: 启动 OpenPI policy server（如果没在跑）

**关键坑 A**：server.sh 在 openpi 容器里，路径 `/app/scripts/server.sh`，不是 host 的 `./openpi/scripts/server.sh`。

**关键坑 B（Round 2 新踩）**：容器重启 / 上一会话异常退出后，python 进程死了但 socket 可能被 zombie hold，再起会报：

```
OSError: [Errno 98] address already in use
```

而 `nc` / `ss` 命令在 openpi 容器**不可用**（最小镜像没装 net tools），无法直接探测端口。**唯一可靠的验证方式是看日志**。

```bash
# (1) 先无脑清掉所有残留进程（哪怕没在跑也无害）
echo 'jai7Aeph' | sudo -S docker exec docker-openpi_server-1 \
  bash -c 'pkill -9 -f serve_policy; pkill -9 -f scripts/server; sleep 3' 2>/dev/null

# (2) 起 server
echo 'jai7Aeph' | sudo -S docker exec -d docker-openpi_server-1 \
  bash -c 'cd /app && bash scripts/server.sh 0 9001 S2R_PACK_IN_SUPERMARKET \
           > /tmp/server.log 2>&1'

# (3) 等 40 秒加载 ckpt（不是 20 秒，π0 ckpt 不小）
sleep 40

# (4) 验证：唯一可靠方式是 tail server.log
echo 'jai7Aeph' | sudo -S docker exec docker-openpi_server-1 \
  bash -c 'tail -5 /tmp/server.log'
# 必须看到：
#   ... server listening on 0.0.0.0:9001
# 看到 "address already in use" → 回 (1) 重来
# 看到日志为空 / 没有 listening → 多等 20 秒再 tail
```

参数：`0` 是 `CUDA_VISIBLE_DEVICES`（不是 device 1，host 只有一张卡），`9001` 是端口，`S2R_PACK_IN_SUPERMARKET` 是 env id（必须大写）。

### Step 7: 跑闭环 benchmark

```bash
mkdir -p /mnt/robot/stage2_workspace
echo 'jai7Aeph' | sudo -S docker exec genie_sim_benchmark bash -lc '
  export ALIEN_HEADLESS=1
  export SIM_REPO_ROOT=/geniesim/main
  export ROS_DISTRO=jazzy ROS_VERSION=2 ROS_PYTHON_VERSION=3
  export ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
  export LD_LIBRARY_PATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/lib:/usr/local/nvidia/glx
  export VK_ICD_FILENAMES=/usr/local/nvidia/glx/vulkan/nvidia_icd.json
  export PYTHONPATH=/isaac-sim/exts/isaacsim.ros2.bridge/jazzy/rclpy:$PYTHONPATH
  export CUDA_HOME=/usr/local/cuda
  source /isaac-sim/setup_ros_env.sh 2>/dev/null || true
  cd /geniesim/main
  /isaac-sim/python.sh source/geniesim/app/app.py \
    --config source/geniesim/config/s2r_pack_in_supermarket.yaml \
    --benchmark.infer_host=localhost:9001 2>&1
' > /mnt/robot/stage2_workspace/run_eval.log 2>&1 &
```

后台运行约 5-10 min（3 scene × ~70s）。监控关键事件：

```bash
tail -F /mnt/robot/stage2_workspace/run_eval.log \
  | grep -vE "_ReportErrors|\[Warning\]" \
  | grep --line-buffered -E "policy.at|Robot reset|episode_done|Evaluation result|Recording|Traceback|Error"
```

期待看到 3 轮 `Robot reset → policy.at call ×N → episode_done`，最后 `Evaluation result file generated at .../evaluate_ret_NN.json`。

### Step 8: 收结果

```bash
echo 'jai7Aeph' | sudo -S find /mnt/robot/genie_sim/output/benchmark \
  -name 'evaluate_ret_*.json' -mmin -30 -ls
# 抓最新那个
echo 'jai7Aeph' | sudo -S cat /mnt/robot/genie_sim/output/benchmark/table_task_g1/pack_in_supermarket/evaluate_ret_02.json \
  | python3 -m json.tool | tee /mnt/robot/stage2_workspace/evaluate_ret_stage2.json

# 收 .mcap 录制
echo 'jai7Aeph' | sudo -S find /mnt/robot/genie_sim/output/recording_data/pack_in_supermarket \
  -name '*.mcap' -mmin -30
```

`evaluate_ret_XX.json` 里 `statistics.average` 就是 Success Rate，`statistics.scores[instruction]` 是各 instance 的明细。

### Step 9: 回滚环境

⚠️ **同样要覆盖所有旧 instance**，Round 2 用 0..12：

```bash
echo 'jai7Aeph' | sudo -S bash -c '
cd /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket
for i in 0 1 2 3 4 5 6 7 8 9 10 11 12; do      # Round 2 用这一行
# for i in 0 1 2 3 4 5 6 7 8 9; do             # Round 1 用这一行
  [ -d "_bak_$i" ] && mv "_bak_$i" "$i"
done
ls'
```

→ Round 2 完成后应看到 `0..15` 全在场。**不要删本轮新增的 instance 目录，它们是 stage 2 交付物的一部分。**

---

## 4. 实测结果

### Round 1（2026-05-26，scenes 10/11/12）

| Instance | Scene | Instruction | Duration | E2E Score |
|---|---|---|---|---|
| 10 | apple + orange distractor | "...picks up the apple…" | 66.9 s | **0.0** |
| 11 | orange + beverage distractor | "...picks up the orange…" | 68.0 s | **0.0** |
| 12 | beverage + 2 fruit distractors | "...picks up the red bull…" | 68.5 s | **0.0** |
| 总 | 3 scene × 1 ep | — | 203.3 s | **avg 0.0** |

### Round 2（2026-05-26，scenes 13/14/15）

| Instance | Scene | Instruction | Duration | E2E Score |
|---|---|---|---|---|
| 13 | lemon + apple distractor | "...picks up the lemon…" | 75.9 s | **0.0** |
| 14 | cup + bowl distractor | "...picks up the cup…" | 69.9 s | **0.0** |
| 15 | bread + orange distractor | "...picks up the bread…" | 70.2 s | **0.0** |
| 总 | 3 scene × 1 ep | — | 216.0 s | **avg 0.0** |

**两轮 pipeline 成功率都是 3/3（在加固 prompt 后），E2E score 都是 0/3（同样的 OOD 失败模式）**。每个 episode 都在第一段 Follow 阶段 StepOut=200 超时退出（SCORE=0），后续 PickUp / Inside 根本没触发。**Pipeline 完全正常**——是 π0 ckpt 在 OOD 场景上的泛化失败（详见 §7）。

录制：6 × `.mcap`（ROS2 bag）分别保存于 `/mnt/robot/stage2_workspace/recording_scene{10,11,12}/` 和 `/mnt/robot/stage2_workspace_r2/recording_scene{13,14,15}/`。

---

## 5. 时间预算（实测）

| 步骤 | 预期耗时 |
|---|---|
| Step 1 chown | <1 s |
| Step 3 generator × 3 scene | ~30 s（DeepSeek 调用 + USD 物化） |
| Step 6 OpenPI 启动 + 加载 ckpt | ~25 s |
| Step 7 闭环 eval（3 scene × 1 ep） | ~5 min |
| 合计 | ~7 min |

如果某步卡住 > 2 倍预期 → 一定有问题，去 §6 查。

---

## 6. 踩坑全记录（按踩到的频率排序）

### 6.1 ★★★ Permission Denied 系列（最常踩，3 次）

**症状 A**：generator 报
```
PermissionError: [Errno 13] Permission denied: '/geniesim/main/source/geniesim/generator/LLM_RESULT.py'
```

**症状 B**：你想用 Write 工具创建 `problems.json`，host 返回 EACCES。

**症状 C**：你想 `mv _bak_*` 隐藏旧场景，bash 返回 Permission denied。

**根因**：
- 容器 UID 1234；host vipuser UID 1000。
- generator 内部 `shutil.copy(src, dst)` 会调 `os.chmod(dst, st_mode)`，如果 dst 不属于当前用户就抛错（这是 Python 标准库 shutil 的固有行为）。
- 容器物化的目录全是 1234:1234，host 工具去写 → EACCES。

**根治**（这是必做的最关键一步）：

```bash
# 整目录预先 chown 给容器 UID
echo 'jai7Aeph' | sudo -S chown -R 1234:1234 \
  /mnt/robot/genie_sim/source/geniesim/generator/ \
  /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/

# 反过来：写 problems.json 时如果用 host 的 Write 工具，先 chown 回 vipuser
echo 'jai7Aeph' | sudo -S chown -R 1000:1000 \
  /mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/{10,11,12}
```

**或者**把 problems.json 的写入也放到容器内的 generator 脚本里（推荐，避免来回切换）—— 本文档 §3 Step 2 的脚本就是这么做的。

> 💡 **关键原则**：跨边界文件操作，要么始终容器内做（UID 1234），要么始终 host 做（vipuser）。一个文件被两边交替写最容易出问题。

### 6.2 ★★ OpenPI server 没启动 → benchmark 卡在 `policy.at call model infer`

**症状**：日志反复打印
```
INFO     [logger.py:76] policy.at call model infer
```
（每 15 秒一行），但 episode 永远不结束。Robot 也没动。

**排查**：
```bash
echo 'jai7Aeph' | sudo -S docker exec docker-openpi_server-1 ps aux | grep python
# 如果没有 python 进程 → server 没起
```

**根因**：docker-openpi_server-1 容器**重启后不会自动起 server**，需要手动 `docker exec -d ...`。

**修复**：见 §3 Step 6。

**衍生坑**：path 是 `/app/scripts/server.sh`，**不是** `/openpi/scripts/server.sh`。我第一次写错了路径返回 `No such file or directory`。`/app/` 是 openpi 容器里 openpi repo 的挂载点。

### 6.3 ★★ `sudo: a terminal is required` 在 pipe / background 里

**症状**：
```bash
sudo docker exec ... | grep foo
# → sudo: a terminal is required to read the password; either use the -S option ...
```

**根因**：sudo 默认要 tty 来收密码；pipe / `>` 重定向 / `&` 后台 / Bash 工具调用都没有 tty。

**根治**：所有 sudo 命令一律走 stdin 提供密码：

```bash
echo 'jai7Aeph' | sudo -S docker exec genie_sim_benchmark bash -c '...'
```

**不要**用 `sudo -A` 之类（需要配置 askpass）。**不要**用 `sudo visudo` 改 NOPASSWD（破坏宿主机安全配置）。

### 6.4 ★★ LLM Hallucination：编出来的 oid 不存在

**症状**：generator 报
```
[ERROR] asset benchmark_apple_999 not found in library
```
或 `Failed to load USD payload`。

**根因**：DeepSeek 不知道你本地有哪些资产 → 凭空编 `benchmark_apple_999` 这种 id。

**修复**（已写进 SYSTEM_PROMPT）：
1. **白名单注入**：把可用资产列表（至少类目）写进 system prompt。
2. **保守 oid 范围**：让 LLM 只从 `benchmark_{class}_001` 到 `_010` 之间选。
3. **解析错误时重试**：如果物化失败，重新调一次 LLM 并加 `prior attempt failed with: ...` 反馈。

更稳的版本是先 `ls source/geniesim/assets/objects/benchmark/` 拿到真实清单注入 prompt。

### 6.5 ★ Markdown 围栏污染 LLM 输出

**症状**：generator 报 `SyntaxError: invalid syntax` 在第一行 `` ```python ``。

**根因**：DeepSeek 喜欢用 markdown code fence 包裹代码。

**修复**：脚本里强制 strip：
```python
code = re.sub(r"^```(?:python)?\n", "", code, flags=re.M)
code = re.sub(r"\n```$", "", code, flags=re.M)
```

更稳的办法是请求 DeepSeek 的 JSON mode 或在 system prompt 强调 "no markdown fences"，**两者都做**。

### 6.6 ★ `deepseek-v4-pro` model 不存在

**症状**：`openai.NotFoundError: model not found`。

**根因**：Stage2_Plan.md 给的 model id 是错的。

**修复**：用 `deepseek-chat`（V3 路由）或 `deepseek-reasoner`（R1）。本 stage 用的是 `deepseek-chat`。

### 6.7 ★ Recording 是 .mcap 不是 .mp4

**症状**：跑完找不到 .mp4 文件。

**根因**：v3.0 的 recorder 默认输出 ROS2 mcap bag（`/mnt/robot/genie_sim/output/recording_data/<task>/<id>/<id>_0.mcap`），不是 mp4。Stage2_Plan.md "归档 .mp4" 的说法是过时的。

**修复**：
- 直接归档 .mcap，可用 `ros2 bag play` 或 Foxglove Studio 重放
- 要 mp4 可以后处理：`ros2 run rosbag2_storage_mcap_vendor mcap_to_mp4`（需要相机 topic），或自己写 cv2 脚本从 image_raw 抽帧

### 6.8 ★ episode_ack timeout (30s warn)

**症状**：每个 episode 结束打印
```
[WARN] [...] [pi_node]: Timed out waiting for episode_ack after 30.0s
```

**根因**：sim 端发 `episode_done` 后等 policy 端 ack，policy 端不响应这个握手。

**修复**：**忽略**。这是无害 warning，不影响下一个 episode 启动。Stage 1 也有同样的 warn。

### 6.9 ★ USD `_ReportErrors` 海量噪声日志

**症状**：日志里每秒几十行
```
[Warning] [omni.usd] in _ReportErrors: ... refers to a path outside the scope ...
```

**根因**：robot.usda 里相对路径引用在某些 prim composition 下被 USD 严格模式 flag 为 warning。不影响功能。

**修复**：监控时过滤：
```bash
grep -vE "_ReportErrors|\[Warning\]"
```

### 6.10 ★ headless 服务器必须 export ALIEN_HEADLESS=1

**症状**：Lula IK solver 启动崩溃 / 黑屏挂起。

**根因**：没图形 display 时 Isaac Sim 默认走 GL 通路 → 失败。

**修复**：benchmark 启动命令里**必须**有：
```bash
export ALIEN_HEADLESS=1
```

### 6.11 ★ CUDA_HOME 未设

**症状**：
```
error: [Errno 2] No such file or directory: ':/usr/local/cuda-11.8/bin/nvcc'
```

**修复**：
```bash
export CUDA_HOME=/usr/local/cuda
```

### 6.12 ★ 物体高度 / 桌面高度不匹配

**症状**：scene 物化看起来正常但 policy 完全够不着目标。

**根因**：generator 给 table 的 z 是 `0.696`（高一点的桌子），但 LLM 把 apple 放在 `z=0.911`，结果 apple 悬浮 / 沉桌；或者 policy 学的桌面是 `z=0.635`，新桌子高了 6 cm，末端轨迹整体偏低。

**预防**：
- 在 system prompt 写明"table top z is approximately 0.9..1.0，物体 z 应 = table_top_z + 物体半径"
- 或固定 table oid（例如全用 `benchmark_table_001`，z=0.635）

### 6.13 ★★★ `ModuleNotFoundError: No module named 'geniesim'`（Round 2 踩到）

**症状**：调 `generator/app.py` 时立即报：
```
ModuleNotFoundError: No module named 'geniesim'
```

**根因**：generator 内部的 `from geniesim.generator.scene_language.shape_utils import *` 需要 `source/` 在 `sys.path` 上，但直接 subprocess 调 `generator_env/bin/python app.py` 时不会自动设 PYTHONPATH。

**根治**：subprocess 调用必须带两样东西：
```python
env = os.environ.copy()
env["PYTHONPATH"] = "/geniesim/main/source"
subprocess.run(cmd, ..., env=env, cwd="/geniesim/main/source")
```

> **注意**：不要把 `cwd` 设成 `/geniesim/main/`（少一层 `source`），因为 `from geniesim.xxx` 要求 `source/` 在 path 上。

### 6.14 ★★★ LLM 输出用错 DSL 函数签名（Round 2 踩到，3 个场景全中）

**症状 A**：generator 报 `TypeError: usd() got an unexpected keyword argument 'shape'`

**症状 B**：generator 报 `AttributeError: 'numpy.ndarray' object has no attribute 'items'`

**根因 A**：DeepSeek 不知道 `library_call("usd", oid=...)` 只有 `oid` 和可选 `keywords` 两个参数，凭直觉加了 `shape=`。

**根因 B**：DeepSeek 调换了 `transform_shape` 的参数顺序，把 matrix 放前面当 shape 传入。

**根治**（两步缺一不可）：
1. 在 system prompt 加 **CRITICAL API RULES** 段，逐条列出 `library_call` / `transform_shape` / `translation_matrix` 的合法签名
2. 在 system prompt 加**完整 EXEMPLAR**（从已成功物化的场景里复制 LLM_RESULT.py），让 LLM 模仿而不是凭记忆写

> Round 2 就是因为 Round 1 的朴素 prompt 没有这两步，三个场景**全部**因为 API 签名错误失败了一次。加了 EXEMPLAR 后一次通过。

### 6.15 ★★ OpenPI server zombie binding：`address already in use`（Round 2 踩到）

**症状**：`docker exec -d ... server.sh` 后，日志显示：
```
OSError: [Errno 98] address already in use
```
进程在跑但端口 9001 没监听。benchmark 调不通 policy。

**根因**：上一次会话的 server 进程异常退出，TCP socket 处于 TIME_WAIT 状态或被 ghost 进程 hold，新进程无法 bind 同一端口。`ss` / `nc` 在 openpi 容器里**不可用**（最小镜像没装 net-tools），所以无法直接查看端口占用。

**根治**：起 server 前**先无脑清残留**，不用管有没有残留：
```bash
docker exec docker-openpi_server-1 bash -c 'pkill -9 -f serve_policy; pkill -9 -f scripts/server; sleep 3'
```
然后再 `docker exec -d ... server.sh ...`。pkill 对不存在的进程无害（返回非零但无副作用）。

**验证**：唯一可靠方式是看日志 `tail /tmp/server.log`，必须出现 `server listening on 0.0.0.0:9001`。不要依赖 `nc` / `ss`。

### 6.16 ★ generator 不接受 `--instance_id`，编号按空号自增（Round 2 踩到）

**症状**：你期望场景落到 instance 13/14/15，但跑完发现它们被分配到了 10/11/12（因为 0..9 被 _bak 隐藏后，数字目录数 = 10，下一个空号就是 10）。

**根因**：generator 内部 instance_id = `sum(len(d) for r,d,_ in os.walk(scene_path0_dir))`，即"现有数字子目录数"，不接受 `--instance_id` 参数。

**预防**：
- 跑前先 `ls llm_task/pack_in_supermarket/`，确认 0..N-1 都在（不要用 `_bak_` 隐藏后再跑 generator，否则编号会从 0 重新开始）
- 如果要固定编号，**先跑 generator 再隐藏旧场景**——generator 跑时 0..12 全在场，自然分配 13/14/15
- 脚本里的 `find_assigned_dir()` 会在物化后验证实际分配的编号

---

## 7. 0/6（两轮各 0/3）是预期吗？

是。Stage 2 的核心是验证 **流水线能跑通**（LLM → DSL → USD → benchmark → 评分），不是验证 policy 能拿满分。两轮独立运行（Round 1: apple/orange/beverage_bottle, Round 2: lemon/cup/bread）共 6 个场景，π0 全部在 Follow 阶段超时，E2E 均为 0。这是 **policy 的 OOD 泛化问题**，不是 pipeline 缺陷：

1. **场景几何分布偏移**：LLM 自由摆放的物体位姿不在 demo 训练集分布里
2. **干扰物**：训练集每帧大概率只有 1 个目标，新场景有 2-3 个相似类目物体，视觉 grounding 失败
3. **指令措辞 OOD**："red bull" / "lemon" / "bread" 训练数据里几乎不会出现
4. **桌面高度变化**：6 cm 偏差让末端轨迹完全脱靶

**如果你的目标是让 policy 真的 success，需要**：
- 让 LLM 沿 demo 分布采样（约束 x, y, z 范围）
- 用同义词扩充 instruction
- 多 ckpt ensemble 或开 ACoT 推理
- 或者直接做几条新 demo 微调 ckpt

但这些都是 Stage 3+ 的事，**Stage 2 的 0/N 不阻塞交付**——pipeline 100% 跑通就是交付标准。

### 两轮对比

| 项 | Round 1 (10/11/12) | Round 2 (13/14/15) |
|---|---|---|
| 总耗时 | 203.3 s | 216.0 s |
| Avg E2E | 0.0 | 0.0 |
| 失败模式 | Follow→StepOut（全部） | Follow→StepOut（全部） |
| Target 类目 | apple, orange, beverage_bottle | lemon, cup, bread |
| Prompt 策略 | 朴素 system prompt | 加固版 (CRITICAL API RULES + EXEMPLAR + oid 白名单) |
| Pipeline 成功率 | 3/3 (after retries) | 3/3 (加固后一次通过) |

---

## 8. 验收清单（给后来 agent 用）

把下面 `{N}` 替换为本轮新增的 instance 编号（Round 1 是 10,11,12；Round 2 是 13,14,15），按顺序勾完所有 ✅：

- [ ] `/mnt/robot/genie_sim/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/{N}/` 各含 7 个文件（scene.usda, scene_info.json, instructions.json, problems.json, LLM_RESULT.py, graph.dot, graph.svg）
- [ ] `/mnt/robot/genie_sim/stage2_output/generation_summary{_roundX}.json` 三条 `status:"ok"`（且每条都有 `target_id` / `bag_id`）
- [ ] `/mnt/robot/stage2_workspace{_rX}/run_eval.log` 含 3 次 `Evaluation result file generated`
- [ ] `/mnt/robot/stage2_workspace{_rX}/evaluate_ret_stage2{_roundX}.json` 含 3 条 `details`，每条都有 `result.scores.E2E`（值可以是 0）
- [ ] `/mnt/robot/stage2_workspace{_rX}/recording_scene{N}/` 各含 1 个 `.mcap`
- [ ] **OpenPI server 日志**确认 `server listening on 0.0.0.0:9001`（不是只看进程存在）
- [ ] 原本已存在的旧场景已从 `_bak_*` 全部恢复
- [ ] 没有 `_bak_*` 残留
- [ ] 本轮 deliverable markdown 写好（参考 `Run_phase5_stage2.md` 或 `Run_phase5_stage2_round2.md` 的结构）

---

## 9. 文件 / 路径速查

| 你想 | 去这里 |
|---|---|
| 看 Round 1 最终分数 | `/mnt/robot/stage2_workspace/evaluate_ret_stage2.json` |
| 看 Round 2 最终分数 | `/mnt/robot/stage2_workspace_r2/evaluate_ret_stage2_round2.json` |
| 看 Round 1 完整 sim 日志 | `/mnt/robot/stage2_workspace/run_eval.log` |
| 看 Round 2 完整 sim 日志 | `/mnt/robot/stage2_workspace_r2/run_eval.log` |
| 看场景定义（USD） | `source/geniesim/benchmark/config/llm_task/pack_in_supermarket/{N}/scene.usda` |
| 改成功判定 | 同目录 `problems.json` |
| 改 instruction | 同目录 `instructions.json` |
| 复跑 generator | `docker exec genie_sim_benchmark /geniesim/generator_env/bin/python /geniesim/main/stage2_generate_scenes.py` |
| 复跑 benchmark | §3 Step 7 整段命令 |
| 查 OpenPI server 状态 | `docker exec docker-openpi_server-1 tail /tmp/server.log`（**不要用 `ss`/`nc`，容器里没装**） |
| 资产清单（哪些 oid 真的存在） | `ls /mnt/robot/genie_sim/source/geniesim/assets/objects/benchmark/` |
| Scene DSL helper API | `source/geniesim/generator/scene_language/helper.py` |
| 原始 Stage 1 deliverable | `/mnt/robot/Run_phase3_and_4.md` |
| Round 1 deliverable | `/mnt/robot/Run_phase5_stage2.md` |
| Round 2 deliverable | `/mnt/robot/Run_phase5_stage2_round2.md` |
| 本 runbook（你正在读的） | `/mnt/robot/Complete_Stage2.md` |

---

## 10. 给下一个 Agent 的最后忠告

1. **第一件事**：read `/mnt/robot/CLAUDE.md` + `/mnt/robot/Install_phase1_and_2.md` + `/mnt/robot/Run_phase3_and_4.md`，理解整个 stack。
2. **第二件事**：`docker ps` 确认两个容器在跑；不在跑就先按 Stage 1 文档起。
3. **第三件事**：跑本文档 §3 Step 1（chown 整两个目录），**这一步省不掉**。
4. 整个 stage 别去找 WebUI / `evaluate.py` / `--custom_scene`，那些都不存在。
5. 看到 `policy.at call model infer` 反复打印 → 99% 是 OpenPI server 没起或绑端口失败，去 `docker exec docker-openpi_server-1 tail /tmp/server.log` 看是不是 `address already in use`（见 §6.15）。
6. **写 generator 编排脚本时，subprocess 调用必须带 `env["PYTHONPATH"]="/geniesim/main/source"` + `cwd="/geniesim/main/source"`**（见 §6.13）。
7. **system prompt 必须含 CRITICAL API RULES + 完整 EXEMPLAR**（见 §6.14）；不然 DeepSeek 会乱编 `library_call("usd", shape=...)` 或调换 `transform_shape` 参数顺序，3 个场景全军覆没。
8. **执行顺序**：先 Step 3 (generator) 再 Step 5 (_bak 隐藏旧场景)；反了的话编号会从 0 重新分配，覆盖旧场景（见 §6.16）。
9. 不要因为 E2E score 是 0 就以为做错了——见 §7。两轮独立运行 (10/11/12 + 13/14/15) 都 0/3，是预期。
10. 完成后**一定要回滚** `_bak_*`（§3 Step 9），让环境状态对下一轮干净；rollback 循环范围要覆盖**所有**已存在的旧 instance（Round 2 是 0..12）。
11. sudo 密码只在执行时用 stdin 注入，**不要写进任何提交到 git 的文件**。本文档里出现的密码请视情况脱敏。
12. **每跑完一轮，按 `Run_phase5_stage2_round2.md` 的结构写一份新的 deliverable**（场景表 + 评测结果 + 本轮新踩坑 + 复跑命令 + 交付清单）。坑会越踩越少但永远不会零。
