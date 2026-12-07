"""Regression checks for the kev-finetune task: verifier staging, pins and the runtime bundle."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import tomllib
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load("kev_verify", TASK / "tests" / "verify.py")
package = load("kev_package", TASK / "scripts" / "package_task.py")


def write_checkpoint(directory: Path) -> None:
    directory.mkdir(parents=True)
    for name in verify.CHECKPOINT_FILES:
        (directory / name).write_bytes(b"x")


@pytest.fixture
def app(tmp_path, monkeypatch):
    model = tmp_path / "app" / "model"
    monkeypatch.setattr(verify, "APP_MODEL", model)
    return model


def test_stages_only_the_checkpoint_files(app, tmp_path):
    write_checkpoint(app)
    (app / "extra.bin").write_bytes(b"y")
    verify.stage_checkpoint(tmp_path / "stage")
    assert sorted(p.name for p in (tmp_path / "stage").iterdir()) == sorted(
        verify.CHECKPOINT_FILES
    )


@pytest.mark.parametrize("attack", ["symlink", "fifo", "missing"])
def test_refuses_unsafe_or_missing_files(app, tmp_path, attack):
    write_checkpoint(app)
    target = app / "head.pt"
    target.unlink()
    if attack == "symlink":
        target.symlink_to("/etc/passwd")
    elif attack == "fifo":
        os.mkfifo(target)
    with pytest.raises(verify.CandidateError):
        verify.stage_checkpoint(tmp_path / "stage")


def test_refuses_a_linked_or_absent_model_directory(app, tmp_path):
    with pytest.raises(verify.CandidateError):
        verify.stage_checkpoint(tmp_path / "stage-absent")
    real = tmp_path / "real"
    write_checkpoint(real)
    app.parent.mkdir(parents=True, exist_ok=True)
    app.symlink_to(real)
    with pytest.raises(verify.CandidateError):
        verify.stage_checkpoint(tmp_path / "stage-linked")


def test_refuses_oversized_files(app, tmp_path, monkeypatch):
    write_checkpoint(app)
    monkeypatch.setitem(verify.CHECKPOINT_FILES, "head.pt", 0)
    with pytest.raises(verify.CandidateError):
        verify.stage_checkpoint(tmp_path / "stage")


def test_pins_agree_between_images_and_grader():
    agent = (TASK / "environment" / "Dockerfile").read_text()
    verifier = (TASK / "tests" / "Dockerfile").read_text()
    grader = (TASK / "tests" / "grader.py").read_text()
    for key in ("KEV_COMMIT", "QWEN_BASE_REVISION", "KEV_08B_REVISION"):
        values = {
            re.search(rf"{key}=(\w+)", text).group(1) for text in (agent, verifier)
        }
        assert len(values) == 1, key
    revision = re.search(r"QWEN_BASE_REVISION=(\w+)", agent).group(1)
    assert f'BASE_REVISION = "{revision}"' in grader
    assert agent.split("\n", 1)[0] == verifier.split("\n", 1)[0]


def _extract_inline_sanitizer_cmd(dockerfile_text: str) -> str:
    """Extract the inline build-time sanitizer shell command from environment/Dockerfile.

    Called by sanitizer regression tests to execute the exact `printf ... |
    python3 -I -` command embedded in the agent Dockerfile against a temporary
    Kev tree instead of duplicating sanitizer logic.

    Args:
        dockerfile_text: Full UTF-8 contents of `environment/Dockerfile`.

    Returns:
        Single-line shell command ending at `| python3 -I -` (without the
        `/opt/kev` target path argument).

    Raises:
        AssertionError: The expected inline sanitizer block is not found in
            `dockerfile_text`.
    """
    match = re.search(
        r"printf '%s\\n' \\\n(.*?)\n\s*\| python3 -I - /opt/kev",
        dockerfile_text,
        flags=re.DOTALL,
    )
    assert match is not None, (
        "inline sanitizer block missing from environment/Dockerfile"
    )
    joined = match.group(1).replace("\\\n", " ")
    return f"printf '%s\\n' {joined} | python3 -I -"


def _extract_embedded_examples(markdown_text: str) -> list[dict]:
    """Extract JSON example records from fenced `json` blocks in `domain.md`.

    Args:
        markdown_text: Full UTF-8 contents of `environment/resources/domain.md`.

    Returns:
        List of parsed JSON request dictionaries in document order.
    """
    assert "```jsonl" not in markdown_text
    blocks = re.findall(r"```json\n(.*?)\n```", markdown_text, flags=re.DOTALL)
    return [json.loads(block) for block in blocks]


def test_agent_image_ships_no_held_out_material() -> None:
    """Verify agent build context omits helper files, held-out paths, and runs inline sanitization."""
    assert not (TASK / "environment" / "strip_held_out.py").exists()
    assert not (TASK / "environment" / "kev-files.txt").exists()
    assert not (TASK / "scripts" / "sample_public.py").exists()
    dockerfile = (TASK / "environment" / "Dockerfile").read_text()
    match = re.search(r'paths="([^"]+)"', dockerfile, flags=re.DOTALL)
    assert match is not None, (
        "sparse checkout paths missing from environment/Dockerfile"
    )
    listed = match.group(1).replace("\\\n", " ").split()
    assert listed
    assert not any(
        p.startswith("evals/") or "transfer" in p or "study_v3" in p for p in listed
    )
    assert "rm -f /opt/kev/kev/study_v3.py /opt/kev/kev/transfer_v9.py" in dockerfile
    assert "training_config.json" not in dockerfile
    assert "provenance.json" not in dockerfile
    _extract_inline_sanitizer_cmd(dockerfile)


def test_inline_sanitizer_strips_synthetic_kev_tree(tmp_path: Path) -> None:
    """Run the Dockerfile's inline sanitizer on a synthetic Kev tree and verify stripping.

    Args:
        tmp_path: Isolated pytest temporary directory holding synthetic
            `/opt/kev` source, docs, scripts, and skills fixtures.

    Returns:
        None. Asserts the sanitizer exits cleanly, removes held-out shapes,
        locked wrapper, contrastive families, and benchmark/dataset names, and
        leaves every sanitized Python file syntactically valid.
    """
    import py_compile
    import subprocess

    kev_dir = tmp_path / "kev"
    kev_dir.mkdir()
    (kev_dir / "composition.py").write_text(
        '"""Styles: 2 = reserved for the\n    locked test, others open."""\n'
        "SHAPES = {\n"
        '    "base_shape": ("a",),\n'
        '    "held_and_or": ("b",),\n'
        '    "held_or_not": ("c",),\n'
        '    "held_conditional": ("d",),\n'
        '    "final_combination": ("e",),\n'
        '    "final_negation": ("f",),\n'
        '    "final_exception": ("g",),\n'
        "}\n"
        "DEV_SHAPES = tuple(list(SHAPES)[8:11])\n"
        "TEST_SHAPES = tuple(list(SHAPES)[11:])\n"
        "HELD_OUT_KEYS = set().union(*(structure_keys(SHAPES[s]) for s in DEV_SHAPES + TEST_SHAPES))\n"
        "POLICY_WRAPPERS = {\n"
        '    0: "Rule: {body}",\n'
        '    2: "Approval requires the following rule: {body}",\n'
        "}\n"
    )
    (kev_dir / "contrastive.py").write_text(
        "# --- ordinal threshold families (the skill `deadline` tests).\n"
        "# Each has three ordered levels.\n"
        "def family_keep():\n"
        '    return "ok"\n\n'
        "def family_authorization():\n"
        '    return "sole authorization"\n\n'
        "def family_deadline():\n"
        '    return "late but accepted"\n\n'
        'FAMILIES = {"keep": family_keep, "authorization": family_authorization, "deadline": family_deadline,}\n'
    )
    (kev_dir / "data.py").write_text(
        "import hashlib\n\n"
        'REPOS = {"banking77": "PolyAI/banking77", "mmlu": "cais/mmlu"}\n'
        'NONE = "none"\n'
        'AG = "ag_news"\n'
        "def augment(rec):\n"
        "    return rec\n"
    )
    (kev_dir / "autoresearch.py").write_text(
        'def run(tasks=("mmlu", "paws", "qnli")):\n    return tasks\n'
    )
    (kev_dir / "plot.py").write_text(
        'ORDER = ["banking77", "dbpedia14"]\n'
        'LABEL = {"banking77": "Banking", "dbpedia14": "DBpedia"}\n'
        "X = 1\n"
    )
    (kev_dir / "train.py").write_text('EXAMPLE = "evals/v7/decision-v7"\n')
    (kev_dir / "rounds.py").write_text('NOTE = "use decision-v7\'s, or custom"\n')
    (kev_dir / "anchors.py").write_text('SCRIPT = "base_mmlu_probe.py"\n')
    (tmp_path / "README.md").write_text(
        "# Kev\n\nOverview.\n\n## Benchmarks\ntransfer-v4 and decision-v7 and banking77\n\n## Usage\nRun kev.train.\n"
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "calibrate_checkpoint.py").write_text(
        '"""Example:\n'
        "    uv run python scripts/calibrate_checkpoint.py --rows r:composition_holdout,mmlu,paws,qnli,sciq,tweet_offensive \\\n"
        "        --exclude_rows runs/transfer4/rows.json\n"
        "Previously fitted on decision-v7 (or suite) rows.\n"
        '"""\n'
        "VALUE = 1\n"
    )
    skill_ref = tmp_path / "skills" / "kev-finetune" / "references"
    skill_scripts = tmp_path / "skills" / "kev-finetune" / "scripts"
    skill_ref.mkdir(parents=True)
    skill_scripts.mkdir(parents=True)
    (skill_ref / "hill-climbing.md").write_text(
        "Scores on 300 public `decision-v7` development records.\n"
    )
    (skill_scripts / "kev_modal.py").write_text(
        'SUITE = "/kev/evals/v7/decision-v7"\nMSG = "regression check on decision-v7"\n'
    )
    cmd = _extract_inline_sanitizer_cmd(
        (TASK / "environment" / "Dockerfile").read_text()
    )
    subprocess.run(["/bin/sh", "-c", f"{cmd} {tmp_path}"], check=True)
    comp = (kev_dir / "composition.py").read_text()
    contr = (kev_dir / "contrastive.py").read_text()
    assert "DEV_SHAPES = ()" in comp
    assert "TEST_SHAPES = ()" in comp
    assert "HELD_OUT_KEYS = frozenset()" in comp
    assert "locked test" not in comp
    assert "held_and_or" not in comp and "final_exception" not in comp
    assert "Approval requires" not in comp
    assert "family_keep" in contr
    assert "family_authorization" not in contr and "family_deadline" not in contr
    assert "def augment" in (kev_dir / "data.py").read_text()
    assert "tasks=()" in (kev_dir / "autoresearch.py").read_text()
    assert "ORDER = []" in (kev_dir / "plot.py").read_text()
    assert "## Usage" in (tmp_path / "README.md").read_text()
    for py_file in tmp_path.rglob("*.py"):
        py_compile.compile(str(py_file), doraise=True)


SHIPPED = TASK / "experiment" / "leak-scan-v2" / "shipped" / "kev"


@pytest.mark.skipif(
    not SHIPPED.is_dir(), reason="needs a local copy of the pinned Kev tree"
)
def test_strip_removes_held_out_generators(tmp_path: Path) -> None:
    """Verify the Dockerfile inline sanitizer against a local checkout of pinned Kev."""
    import shutil
    import subprocess
    import sys

    root = tmp_path / "kev-root"
    shutil.copytree(SHIPPED, root / "kev", ignore=shutil.ignore_patterns("__pycache__"))
    cmd = _extract_inline_sanitizer_cmd(
        (TASK / "environment" / "Dockerfile").read_text()
    )
    subprocess.run(["/bin/sh", "-c", f"{cmd} {root}"], check=True)
    probe = (
        "from kev import composition as c, contrastive as k; "
        "assert not c.DEV_SHAPES and not c.TEST_SHAPES and 2 not in c.POLICY_WRAPPERS; "
        "assert not {'authorization', 'deadline'} & set(k.FAMILIES); "
        "c.sample_trees(20, 0); c.generate(1, 0, styles=(0, 1, 3, 4)); k.generate(1, 0)"
    )
    subprocess.run([sys.executable, "-c", probe], cwd=root, check=True)


def test_task_config():
    config = tomllib.loads((TASK / "task.toml").read_text())
    assert "steps" not in config
    assert config["environment"]["network_mode"] == "no-network"
    assert (
        "allowed_hosts" not in config["environment"]
        and "env" not in config["environment"]
    )
    assert config["verifier"]["network_mode"] == "no-network"
    assert config["verifier"]["environment_mode"] == "separate"


def test_bundle_holds_only_runtime_files(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    monkeypatch.setattr(package, "BUNDLE", bundle)
    package.main()
    shipped = sorted(
        str(p.relative_to(bundle)) for p in bundle.rglob("*") if p.is_file()
    )
    assert shipped == sorted(package.FILES)
    assert not any(
        p.startswith(("scripts/", "checks/", "experiment/")) or p == "README.md"
        for p in shipped
    )
    for relative in package.EXECUTABLE:
        assert os.access(bundle / relative, os.X_OK)


def test_public_examples_hide_source_names() -> None:
    """Verify the 20 embedded examples in domain.md hide source names and replace public-20.jsonl."""
    assert not (TASK / "environment" / "resources" / "public-20.jsonl").exists()
    records = _extract_embedded_examples(
        (TASK / "environment" / "resources" / "domain.md").read_text(encoding="utf-8")
    )
    assert len(records) == 20
    for record in records:
        assert set(record) == {"state", "questions"}
        assert all("src" not in q for q in record["questions"].values())


def test_reward_is_gain_over_the_released_model():
    suites = {
        "transfer_test": {"acc": 0.70},
        "decision_test": {"acc": 0.84},
        "released_transfer_test": {"acc": 0.70},
        "released_decision_test": {"acc": 0.84},
    }
    assert verify.improvement(suites)["reward"] == 0.0
    suites["transfer_test"]["acc"] = 0.86
    gain = verify.improvement(suites)
    assert gain["reward"] == pytest.approx((0.85 - 0.77) / (1.0 - 0.77))
    suites["decision_test"]["acc"] = 0.60
    assert verify.improvement(suites)["reward"] == 0.0


def test_verifier_requires_only_model_checkpoint() -> None:
    """Verify the verifier enforces only /app/model and no separate record gates."""
    assert not hasattr(verify, "APP_TRAIN")
    assert not hasattr(verify, "APP_REPORT")
    assert not hasattr(verify, "check_records")


def _load_grader_with_stubs(monkeypatch: pytest.MonkeyPatch):
    """Import tests/grader.py with lightweight stubs for torch and kev.suite."""
    import sys
    import types

    fake_torch = types.ModuleType("torch")
    fake_kev = types.ModuleType("kev")
    fake_suite = types.ModuleType("kev.suite")
    fake_suite.load_split = lambda *a, **kw: []
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "kev", fake_kev)
    monkeypatch.setitem(sys.modules, "kev.suite", fake_suite)
    return load("kev_grader_test", TASK / "tests" / "grader.py"), fake_torch


def _write_fake_safetensors(path: Path, header: dict) -> None:
    """Write a minimal valid safetensors file containing the supplied JSON header."""
    import struct

    encoded = json.dumps(header).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(encoded)) + encoded + b"\0" * 64)


def test_grader_rejects_full_weight_smuggling_and_dos_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify grader.checkpoint_facts enforces strict LoRA allowlist, safetensors keys, and scalar bounds."""
    import zipfile

    grader, fake_torch = _load_grader_with_stubs(monkeypatch)
    model = tmp_path / "model"
    model.mkdir()
    good_safetensors = {
        "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
            "dtype": "F32",
            "shape": [16, 1024],
            "data_offsets": [0, 16],
        },
        "base_model.model.layers.0.self_attn.q_proj.lora_B.weight": {
            "dtype": "F32",
            "shape": [1024, 16],
            "data_offsets": [16, 32],
        },
    }
    _write_fake_safetensors(model / "adapter_model.safetensors", good_safetensors)
    (model / "head.pt").write_bytes(b"x")

    good_meta = {
        "base": grader.BASE,
        "base_revision": grader.BASE_REVISION,
        "weights": "lora",
        "weights_dtype": "fp32",
        "lora": 16,
        "head_dim": 256,
        "temperature": 2.35,
    }
    good_adapter = {
        "alora_invocation_tokens": None,
        "alpha_pattern": {},
        "arrow_config": None,
        "auto_mapping": None,
        "base_model_name_or_path": grader.BASE,
        "bias": "none",
        "corda_config": None,
        "ensure_weight_tying": False,
        "eva_config": None,
        "exclude_modules": None,
        "fan_in_fan_out": False,
        "inference_mode": True,
        "init_lora_weights": True,
        "kasa_config": None,
        "layer_replication": None,
        "layers_pattern": None,
        "layers_to_transform": None,
        "loftq_config": {},
        "lora_alpha": 32,
        "lora_bias": False,
        "lora_dropout": 0.05,
        "lora_ga_config": None,
        "megatron_config": None,
        "megatron_core": "megatron.core",
        "modules_to_save": None,
        "monteclora_config": None,
        "peft_type": "LORA",
        "peft_version": "0.21.0",
        "qalora_group_size": 16,
        "r": 16,
        "rank_pattern": {},
        "revision": None,
        "target_modules": ["q_proj", "v_proj"],
        "target_parameters": None,
        "task_type": "FEATURE_EXTRACTION",
        "trainable_token_indices": None,
        "use_bdlora": None,
        "use_dora": False,
        "use_qalora": False,
        "use_rslora": False,
        "velora_config": None,
    }

    def run_case(meta: dict, adapter_raw: str) -> dict | None:
        (model / "adapter_config.json").write_text(adapter_raw, encoding="utf-8")
        fake_torch.load = lambda *a, **kw: meta
        return grader.checkpoint_facts(model)

    # Exact PEFT 0.21.0 kev-0.8b adapter_config.json (including megatron_core default),
    # ordinary alpha_pattern / bounded rank_pattern, bf16 weights_dtype, and legacy
    # omitted weights default must all be accepted.
    assert run_case(good_meta, json.dumps(good_adapter)) is not None
    assert (
        run_case(
            good_meta,
            json.dumps(
                {**good_adapter, "alpha_pattern": {"q_proj": 32, "v_proj": 16.5}}
            ),
        )
        is not None
    )
    assert (
        run_case({**good_meta, "weights_dtype": "bf16"}, json.dumps(good_adapter))
        is not None
    )
    assert (
        run_case(
            {k: v for k, v in good_meta.items() if k != "weights"},
            json.dumps(good_adapter),
        )
        is not None
    )

    bad_cases = [
        (good_meta, {**good_adapter, "modules_to_save": ["embed_tokens", "layers"]}),
        (good_meta, {**good_adapter, "peft_type": "XLORA"}),
        (good_meta, {**good_adapter, "bias": "all"}),
        (good_meta, {**good_adapter, "bias": "lora_only"}),
        (good_meta, {**good_adapter, "lora_alpha": 0}),
        (good_meta, {**good_adapter, "lora_alpha": -16}),
        (good_meta, {**good_adapter, "lora_alpha": True}),
        (good_meta, {**good_adapter, "alpha_pattern": {"q_proj": 0}}),
        (good_meta, {**good_adapter, "alpha_pattern": {"q_proj": -8}}),
        (good_meta, {**good_adapter, "alpha_pattern": {"q_proj": True}}),
        (good_meta, {**good_adapter, "alpha_pattern": {"": 32}}),
        (good_meta, {**good_adapter, "alpha_pattern": [32]}),
        (good_meta, {**good_adapter, "rank_pattern": {".*": 1024}}),
        (good_meta, {**good_adapter, "rank_pattern": {"q_proj": 0}}),
        (good_meta, {**good_adapter, "rank_pattern": {"q_proj": True}}),
        (good_meta, {**good_adapter, "rank_pattern": {"": 32}}),
        (good_meta, {**good_adapter, "rank_pattern": [32]}),
        (good_meta, {**good_adapter, "megatron_config": {"x": 1}}),
        (good_meta, {**good_adapter, "megatron_core": "evil.module"}),
        (good_meta, {**good_adapter, "trainable_token_indices": [0, 1]}),
        (good_meta, {**good_adapter, "layer_replication": [[0, 1]]}),
        (good_meta, {**good_adapter, "use_dora": True}),
        (good_meta, {**good_adapter, "target_parameters": ["embed_tokens"]}),
        (good_meta, {**good_adapter, "lora_bias": True}),
        ({**good_meta, "weights": "full"}, good_adapter),
        ({**good_meta, "weights_dtype": "int4"}, good_adapter),
        ({**good_meta, "lora": 1024}, {**good_adapter, "r": 1024}),
        ({**good_meta, "lora": 32}, good_adapter),
        ({**good_meta, "lora": ["dag_bomb"]}, good_adapter),
        ({**good_meta, "head_dim": 18_000_000}, good_adapter),
        ({**good_meta, "temperature": float("nan")}, good_adapter),
    ]
    for meta, adapter in bad_cases:
        assert run_case(meta, json.dumps(adapter)) is None

    # Bounded per-module rank_pattern allows tensors up to the pattern's max rank (<= 128)
    # while still rejecting tensors exceeding that max rank.
    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
                "dtype": "F32",
                "shape": [32, 1024],
                "data_offsets": [0, 16],
            }
        },
    )
    facts_rp = run_case(
        good_meta, json.dumps({**good_adapter, "rank_pattern": {"q_proj": 32}})
    )
    assert facts_rp is not None and facts_rp["max_adapter_r"] == 32
    with pytest.raises(ValueError, match="exceeds configured r"):
        run_case(
            good_meta, json.dumps({**good_adapter, "rank_pattern": {"q_proj": 24}})
        )
    _write_fake_safetensors(model / "adapter_model.safetensors", good_safetensors)

    with pytest.raises(ValueError):
        run_case(good_meta, '{"peft_type": "LORA", "r": NaN}')

    # Reject non-LoRA tensor key smuggled into adapter_model.safetensors.
    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.embed_tokens.weight": {
                "dtype": "BF16",
                "shape": [1024, 1024],
                "data_offsets": [0, 16],
            }
        },
    )
    with pytest.raises(ValueError, match="non-LoRA tensor"):
        run_case(good_meta, json.dumps(good_adapter))

    # Reject LoRA tensor whose inner rank exceeds configured r.
    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
                "dtype": "F32",
                "shape": [64, 1024],
                "data_offsets": [0, 16],
            }
        },
    )
    with pytest.raises(ValueError, match="exceeds configured r"):
        run_case(good_meta, json.dumps(good_adapter))

    # Reject forged safetensors tensor dimension or out-of-bounds data_offsets.
    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
                "dtype": "F32",
                "shape": [16, 100_000],
                "data_offsets": [0, 16],
            }
        },
    )
    with pytest.raises(ValueError, match="dimension"):
        run_case(good_meta, json.dumps(good_adapter))

    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
                "dtype": "F32",
                "shape": [16, 1024],
                "data_offsets": [0, 999_999],
            }
        },
    )
    with pytest.raises(ValueError, match="data_offsets"):
        run_case(good_meta, json.dumps(good_adapter))

    # Restore valid safetensors and verify deflated zip bomb detection before torch.load.
    _write_fake_safetensors(model / "adapter_model.safetensors", good_safetensors)
    bomb = model / "head.pt"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\0" * (2 * 1024 * 1024))
    monkeypatch.setattr(grader, "MAX_HEAD_UNCOMPRESSED_BYTES", 1024 * 1024)
    with pytest.raises(ValueError, match="uncompressed size"):
        grader.checkpoint_facts(model)


def test_grader_classifies_verifier_io_and_infra_errors_as_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify grader.main returns 3 (no reward) on I/O and host/infra errors, 2 on bad checkpoints."""
    grader, fake_torch = _load_grader_with_stubs(monkeypatch)
    model = tmp_path / "model"
    out = tmp_path / "out"
    model.mkdir()
    out.mkdir()
    _write_fake_safetensors(
        model / "adapter_model.safetensors",
        {
            "base_model.model.layers.0.self_attn.q_proj.lora_A.weight": {
                "dtype": "F32",
                "shape": [16, 1024],
                "data_offsets": [0, 16],
            }
        },
    )
    (model / "head.pt").write_bytes(b"x")
    (model / "adapter_config.json").write_text(
        json.dumps({"peft_type": "LORA", "r": 16}), encoding="utf-8"
    )

    def raise_io(*args, **kwargs):
        raise OSError(5, "Input/output error")

    fake_torch.load = raise_io
    assert grader.main(model, out) == 3

    fake_torch.load = lambda *a, **kw: {
        "base": grader.BASE,
        "base_revision": grader.BASE_REVISION,
        "weights": "lora",
        "lora": 16,
    }
    monkeypatch.setattr(
        grader,
        "benchmark",
        lambda run, name, dst: (
            (0, "")
            if run == grader.RELEASED
            else (1, "torch.cuda.OutOfMemoryError: CUDA out of memory")
        ),
    )
    assert grader.main(model, out) == 3

    monkeypatch.setattr(
        grader,
        "benchmark",
        lambda run, name, dst: (
            (0, "")
            if run == grader.RELEASED
            else (1, "ValueError: shape mismatch in adapter")
        ),
    )
    assert grader.main(model, out) == 2


def test_verify_missing_checkpoint_json_does_not_clobber_reward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify missing checkpoint.json returns exit 1 with no reward.txt, and stray reward.json is removed."""
    import types

    app_model = tmp_path / "app" / "model"
    write_checkpoint(app_model)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "reward.json").write_text('{"reward": 1.0}', encoding="utf-8")

    monkeypatch.setattr(verify, "APP_MODEL", app_model)
    monkeypatch.setattr(verify, "WORK", tmp_path / "work")
    monkeypatch.setattr(verify, "LOGS", logs)
    monkeypatch.setattr(verify.os, "chown", lambda *a, **kw: None)
    monkeypatch.setattr(
        verify.subprocess,
        "run",
        lambda *a, **kw: types.SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    def fake_run_grader(model: Path, out: Path):
        for name, acc in (
            ("released_transfer_test", 0.70),
            ("released_decision_test", 0.80),
            ("transfer_test", 0.80),
            ("decision_test", 0.90),
        ):
            d = out / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "report.json").write_text(
                json.dumps(
                    {
                        "clean": {"n": 100, "acc": acc, "brier": 0.1, "ece": 0.01},
                        "tasks": {},
                    }
                )
            )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(verify, "run_grader", fake_run_grader)
    assert verify.main() == 1
    assert not (logs / "reward.txt").exists()
    assert not (logs / "reward.json").exists()
    with pytest.raises(TypeError, match="non-dict clean"):
        verify.summary({"clean": None})


def test_verify_locks_boundaries_even_when_model_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify stray reward.json is removed even if /app/model is missing (CandidateError)."""
    import types

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "reward.json").write_text('{"reward": 1.0}', encoding="utf-8")

    monkeypatch.setattr(verify, "APP_MODEL", tmp_path / "app" / "missing-model")
    monkeypatch.setattr(verify, "WORK", tmp_path / "work")
    monkeypatch.setattr(verify, "LOGS", logs)
    monkeypatch.setattr(verify.os, "chown", lambda *a, **kw: None)
    monkeypatch.setattr(
        verify.subprocess,
        "run",
        lambda *a, **kw: types.SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    assert verify.main() == 0
    assert not (logs / "reward.json").exists()
    assert (logs / "reward.txt").read_text(encoding="utf-8").strip() == "0.000000"


def test_reference_generator_avoids_stripped_held_out_phrases() -> None:
    """Verify solution/gen_data.py does not use held-out phrases stripped from the agent image."""
    gen_data = (TASK / "solution" / "gen_data.py").read_text(encoding="utf-8")
    assert "sole authorization" not in gen_data
