#!/usr/bin/env python3
"""
Stage 2 orchestrator: ask DeepSeek-chat to write LLM_RESULT.py scene-DSL files
for the pack_in_supermarket task, then materialize them via generator/app.py.

Designed to run INSIDE the genie_sim_benchmark container with
PYTHONPATH=/geniesim/main/source and /geniesim/generator_env python.

Inputs:
  env API_KEY                 DeepSeek key
  env BASE_URL                e.g. https://api.deepseek.com
  env MODEL                   e.g. deepseek-chat

Output:
  /mnt/stage2/scene_{NN}/LLM_RESULT.py      (LLM authored)
  invokes app.py which writes
  /geniesim/main/source/geniesim/benchmark/config/llm_task/pack_in_supermarket/{ID}/
      scene.usda, scene_info.json, graph.dot, graph.svg, LLM_RESULT.py
  /mnt/stage2/scene_{NN}/instructions.json  (deterministic, follows existing pattern)

It does NOT call generator/app.py with --task_gen, since we want to write the
short pack_in_supermarket instructions in the exact existing format.
"""

import os
import sys
import json
import time
import textwrap
import subprocess
from pathlib import Path

from openai import OpenAI


REPO_ROOT = Path("/geniesim/main")
GENERATOR_DIR = REPO_ROOT / "source" / "geniesim" / "generator"
LLM_TASK_DIR = REPO_ROOT / "source" / "geniesim" / "benchmark" / "config" / "llm_task" / "pack_in_supermarket"
HOST_OUT = Path("/geniesim/main/stage2_output")
HOST_OUT.mkdir(parents=True, exist_ok=True)


SYSTEM_PROMPT = textwrap.dedent(
    """
    You are a scene-generation expert for Genie Sim 3.0 (an Isaac Sim 5.1.0 robotics simulator).
    Your job is to write a Python file LLM_RESULT.py that defines a `root_scene()` function
    returning a Shape object that describes a supermarket pack-in-bag scene.

    The DSL is custom. You MUST follow this exact pattern (study the reference below carefully):

      from helper import *
      import numpy as np
      import math

      @register()
      def root_scene() -> Shape:
          # Build per-object Shapes via library_call("usd", oid="<asset_id>", keywords=[...])
          # Apply translation_matrix / rotation_matrix to position them
          # Concatenate with concat_shapes(...)
          return concat_shapes(table_shape, bag_shape, target_shape, [optional distractors])

    Rules:
      - You MAY ONLY reference asset IDs from the provided ALLOWED_ASSETS list.
        Hallucinated IDs will crash the generator.
      - Exactly one table, exactly one handbag (the packing bag), exactly one target
        product (apple / green_apple / orange / beverage_bottle).
      - You MAY include up to 2 additional distractor objects on the table top
        from the same product categories.
      - All object Z coordinates should put them resting on the table top.
        The reference scenes use table top Z near 0.86 m for products and 0.92 m for
        handbag, with the table placed at translate (0,0,0.265) and benchmark_table_019
        having an upper surface at z ≈ 0.85 in world coordinates.
        Use those Z values as a starting point.
      - X range on the table surface: roughly [-0.30, 0.30].
      - Y range on the table surface: roughly [-0.40, 0.40].
        Place the bag near one side and the product on the opposite side so the robot
        can pick + place.
      - Do not import anything outside `helper`, `numpy`, `math`.
      - Output ONLY the Python file body (no markdown, no commentary).
    """
).strip()


REFERENCE_LLM_RESULT = textwrap.dedent(
    '''
    # Reference LLM_RESULT.py from another llm_task in this codebase. Imitate the structure.

    from helper import *
    import numpy as np
    import math

    @register()
    def place_bag() -> Shape:
        shape = library_call("usd", oid="benchmark_handbag_004", keywords=["bag", "container"])
        pos = np.array([0.04, 0.13, 0.925])
        shape = transform_shape(shape, translation_matrix(pos))
        center = compute_shape_center(shape)
        shape = transform_shape(shape, rotation_matrix(angle=0.25, direction=(0,0,1), point=center))
        return shape

    @register()
    def place_target() -> Shape:
        shape = library_call("usd", oid="benchmark_green_apple_000", keywords=["target","green_apple"])
        pos = np.array([-0.08, -0.16, 0.86])
        shape = transform_shape(shape, translation_matrix(pos))
        return shape

    @register()
    def place_table() -> Shape:
        shape = library_call("usd", oid="benchmark_table_019", keywords=["table"])
        pos = np.array([0.0, 0.0, 0.265])
        return transform_shape(shape, translation_matrix(pos))

    @register()
    def root_scene() -> Shape:
        return concat_shapes(place_table(), place_bag(), place_target())
    '''
).strip()


VARIANT_SPECS = [
    {
        "name": "scene_10_red_apple_with_orange_distractor",
        "intent": (
            "Use benchmark_table_001 (a different table). Use benchmark_handbag_002 as the bag, "
            "placed on the LEFT side near (-0.15, 0.15, 0.92). "
            "Use benchmark_apple_003 as the TARGET product on the RIGHT side near (0.15, -0.15, 0.86). "
            "Add ONE distractor benchmark_orange_002 near (0.10, 0.05, 0.86)."
        ),
        "instruction": "right arm picks up the apple, right arm places the apple into the bag",
    },
    {
        "name": "scene_11_orange_with_beverage_distractor",
        "intent": (
            "Use benchmark_table_002. Use benchmark_handbag_003 as the bag, "
            "placed at (0.12, 0.18, 0.92) with a small rotation. "
            "Use benchmark_orange_004 as the TARGET, placed at (-0.10, -0.20, 0.86). "
            "Add ONE distractor benchmark_beverage_bottle_004 at (0.05, -0.05, 0.88)."
        ),
        "instruction": "right arm picks up the orange, right arm places the orange into the bag",
    },
    {
        "name": "scene_12_beverage_bottle_two_distractors",
        "intent": (
            "Use benchmark_table_006. Use benchmark_handbag_000 as the bag, "
            "placed at (-0.18, 0.20, 0.92). "
            "Use benchmark_beverage_bottle_001 (the Coca-Cola can) as the TARGET, "
            "placed at (0.20, -0.18, 0.88). "
            "Add TWO distractors: benchmark_apple_001 near (0.05, 0.10, 0.86) "
            "and benchmark_green_apple_001 near (-0.05, -0.10, 0.86)."
        ),
        "instruction": "right arm picks up the red bull, right arm places the red bull into the bag",
    },
]


def filtered_assets():
    """Return whitelisted assets the LLM may use."""
    from geniesim.assets import ASSETS_INDEX
    keys = sorted(
        k for k in ASSETS_INDEX
        if any(
            k.startswith(p) for p in
            [
                "benchmark_apple_",
                "benchmark_green_apple_",
                "benchmark_orange_",
                "benchmark_beverage_bottle_",
                "benchmark_handbag_",
                "benchmark_table_",
            ]
        )
    )
    out = {}
    for k in keys:
        desc = ASSETS_INDEX[k].get("description", {})
        sn = desc.get("semantic_name") or [""]
        if isinstance(sn, list):
            sn = sn[0] if sn else ""
        out[k] = sn
    return out


def ask_deepseek(assets_pool: dict, spec: dict) -> str:
    client = OpenAI(
        api_key=os.environ["API_KEY"],
        base_url=os.environ.get("BASE_URL", "https://api.deepseek.com"),
    )
    model = os.environ.get("MODEL", "deepseek-chat")

    allowed = "\n".join(f"  - {k}: {v}" for k, v in assets_pool.items())
    user_msg = textwrap.dedent(
        f"""
        ALLOWED_ASSETS (asset_id : semantic_name):
        {allowed}

        REFERENCE LLM_RESULT.py:
        ```python
        {REFERENCE_LLM_RESULT}
        ```

        Now write a NEW LLM_RESULT.py that satisfies this variant spec:
        {spec['intent']}

        Constraints reminder:
          - Output only valid Python code, no fences, no markdown.
          - Every oid you reference MUST be in ALLOWED_ASSETS above.
          - Use the same DSL functions (library_call, transform_shape, translation_matrix,
            rotation_matrix, compute_shape_center, concat_shapes, register).
          - Include `from helper import *`, `import numpy as np`, `import math`.
          - The final @register()-decorated `root_scene()` must call concat_shapes(...)
            of all object Shapes.
        """
    ).strip()

    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.4,
    )
    text = resp.choices[0].message.content.strip()

    # Strip accidental markdown fences.
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    return text


def materialize_scene(template_path: Path) -> int:
    """Invoke generator/app.py with the LLM template; returns the new instance id."""
    cmd = [
        "/geniesim/generator_env/bin/python",
        str(GENERATOR_DIR / "app.py"),
        "--scene_id", "pack_in_supermarket",
        "--template_path", str(template_path),
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = "/geniesim/main/source"
    before = set(p.name for p in LLM_TASK_DIR.iterdir() if p.is_dir() and p.name.isdigit())
    print("[materialize]", " ".join(cmd))
    proc = subprocess.run(cmd, env=env, cwd="/geniesim/main", capture_output=True, text=True, timeout=300)
    print(proc.stdout[-2000:] if proc.stdout else "")
    if proc.returncode != 0:
        print("STDERR:", proc.stderr[-4000:])
        raise RuntimeError(f"generator/app.py failed with code {proc.returncode}")
    after = set(p.name for p in LLM_TASK_DIR.iterdir() if p.is_dir() and p.name.isdigit())
    new_ids = sorted(int(x) for x in (after - before))
    if not new_ids:
        raise RuntimeError("generator/app.py succeeded but produced no new instance dir")
    return new_ids[-1]


def write_instructions(scene_instance_id: int, spec: dict):
    path = LLM_TASK_DIR / str(scene_instance_id) / "instructions.json"
    data = {
        "instructions": [{"instruction": spec["instruction"]}],
        "task_id": f"pack_in_supermarket_{scene_instance_id}",
    }
    path.write_text(json.dumps(data, indent=2))
    print(f"[instructions] wrote {path}")


def main():
    if "API_KEY" not in os.environ:
        sys.exit("API_KEY env var required")
    pool = filtered_assets()
    print(f"[assets] {len(pool)} whitelisted assets")

    results = []
    for spec in VARIANT_SPECS:
        print(f"\n========== {spec['name']} ==========")
        body = ask_deepseek(pool, spec)
        out_dir = HOST_OUT / spec["name"]
        out_dir.mkdir(parents=True, exist_ok=True)
        tpl = out_dir / "LLM_RESULT.py"
        tpl.write_text(body)
        print(f"[deepseek] wrote {tpl} ({len(body)} bytes)")

        # Validate by trying to materialize
        try:
            new_id = materialize_scene(tpl)
            write_instructions(new_id, spec)
            results.append({"spec": spec["name"], "instance_id": new_id, "status": "ok"})
            print(f"[ok] {spec['name']} -> llm_task/pack_in_supermarket/{new_id}")
        except Exception as e:
            print(f"[FAIL] {spec['name']}: {e}")
            results.append({"spec": spec["name"], "status": "fail", "error": str(e)})

    summary_path = HOST_OUT / "generation_summary.json"
    summary_path.write_text(json.dumps(results, indent=2))
    print(f"\n[summary] wrote {summary_path}")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
