"""Stage 2 Round 2: Generate scenes 13, 14, 15 via DeepSeek and materialize.
   v3: Uses scene 10/11/12 as exemplars in system prompt, fixes DSL API misuse."""
import json, os, re, shutil, subprocess, sys, textwrap
from pathlib import Path
from openai import OpenAI

REPO = Path("/geniesim/main")
GENERATOR_APP = REPO / "source/geniesim/generator/app.py"
OUT_ROOT = REPO / "stage2_output"
LLM_TASK_ROOT = REPO / "source/geniesim/benchmark/config/llm_task/pack_in_supermarket"

client = OpenAI(api_key="sk-ec050cde1cb94cde9b64e0ebb0395f04",
                base_url="https://api.deepseek.com")
MODEL = "deepseek-chat"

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
        model=MODEL, temperature=0.2,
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
    env = os.environ.copy()
    env["PYTHONPATH"] = "/geniesim/main/source"
    print(f"[materialize] {' '.join(cmd)}")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env,
                         cwd="/geniesim/main/source")
    print(out.stdout[-2500:] if out.stdout else "")
    if out.returncode != 0:
        print("[stderr]", out.stderr[-2000:])
        raise RuntimeError(f"app.py failed for {spec['name']}")
    return out.stdout

def parse_object_ids(stdout):
    ids = {}
    for line in stdout.splitlines():
        m = re.search(r"->\s+/World/Objects/(\S+)", line)
        if m:
            full = m.group(1)
            cls = full.rsplit("_", 1)[0]
            ids.setdefault(cls, []).append(full)
    return ids

def find_assigned_dir(spec_instance_id):
    """generator uses next-available numeric dir. Find which one matches our spec."""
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
            target_id = None
            for cls, lst in ids.items():
                if spec["target_keyword"] in cls:
                    target_id = lst[0]; break
            bag_id = None
            for cls, lst in ids.items():
                if "handbag" in cls or "bag" in cls:
                    bag_id = lst[0]; break
            if not target_id or not bag_id:
                raise RuntimeError(f"Could not find target_id={target_id} or bag_id={bag_id} in ids={ids}")
            # generator chose the next-available dir; find it
            assigned = find_assigned_dir(spec["instance_id"])
            if not assigned:
                # generator may have used a different number; pick the newest with matching scene.usda
                candidates = sorted([p for p in LLM_TASK_ROOT.iterdir() if p.is_dir() and p.name.isdigit() and int(p.name) >= 13],
                                    key=lambda p: int(p.name))
                if candidates:
                    assigned = candidates[-1]
            actual_id = int(assigned.name) if assigned else spec["instance_id"]
            write_instructions(actual_id, spec["instruction"])
            write_problems(actual_id, target_id, bag_id)
            print(f"[instructions+problems] wrote for instance {actual_id}: target={target_id} bag={bag_id}")
            summary.append({"spec": spec["name"], "instance_id": actual_id,
                            "status": "ok", "target_id": target_id, "bag_id": bag_id})
        except Exception as e:
            import traceback; traceback.print_exc()
            summary.append({"spec": spec["name"], "instance_id": spec["instance_id"],
                            "status": "fail", "error": str(e)})
    (OUT_ROOT/"generation_summary_round2.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))

if __name__ == "__main__":
    sys.exit(main() or 0)
