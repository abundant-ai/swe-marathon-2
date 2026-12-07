FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

COPY --from=ghcr.io/astral-sh/uv@sha256:ba4857bf2a068e9bc0e64eed8563b065908a4cd6bfb66b531a9c424c8e25e142 /uv /uvx /usr/local/bin/

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates gcc git jq less libc6-dev procps vim-tiny \
    && rm -rf /var/lib/apt/lists/*

ENV KEV_COMMIT=556167b5b151152cb4101629e25d883e9ead5094 \
    QWEN_BASE_REVISION=dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68 \
    KEV_08B_REVISION=bf75a6a8848ea6960ff2ed108d9ed44c2941174f \
    HF_HOME=/opt/hf \
    UV_PROJECT_ENVIRONMENT=/opt/kev/.venv \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

# provenance-okay
RUN git clone --quiet --filter=blob:none --no-checkout https://github.com/jaredpalmer/kev.git /tmp/kev-src \
    && cd /tmp/kev-src \
    && paths="kev pyproject.toml uv.lock LICENSE README.md \
              skills/kev-finetune scripts/calibrate_checkpoint.py" \
    && git checkout --quiet "$KEV_COMMIT" -- $paths \
    && mkdir -p /opt/kev \
    && for p in $paths; do mkdir -p "/opt/kev/$(dirname "$p")" && cp -R "$p" "/opt/kev/$p"; done \
    && rm -f /opt/kev/kev/study_v3.py /opt/kev/kev/transfer_v9.py \
    && printf '%s\n' \
        'import ast, re, sys' \
        'from pathlib import Path' \
        'root = Path(sys.argv[1])' \
        'kev = root / "kev"' \
        'dq = chr(34)' \
        'held_shapes = ("held_and_or", "held_or_not", "held_conditional", "final_combination", "final_negation", "final_exception")' \
        'held_families = ("authorization", "deadline")' \
        'def swap(text, old, new):' \
        '    if text.count(old) != 1:' \
        '        sys.exit(f"expected one copy of {old!r}")' \
        '    return text.replace(old, new)' \
        'comp = kev / "composition.py"' \
        'text = comp.read_text()' \
        'for shape in held_shapes:' \
        '    text, n = re.subn(rf"^    {dq}{shape}{dq}: .*\n", "", text, flags=re.MULTILINE)' \
        '    if n != 1:' \
        '        sys.exit(f"shape {shape} not found once")' \
        'text = swap(text, "DEV_SHAPES = tuple(list(SHAPES)[8:11])", "DEV_SHAPES = ()")' \
        'text = swap(text, "TEST_SHAPES = tuple(list(SHAPES)[11:])", "TEST_SHAPES = ()")' \
        'text = swap(text, "HELD_OUT_KEYS = set().union(*(structure_keys(SHAPES[s]) for s in DEV_SHAPES + TEST_SHAPES))", "HELD_OUT_KEYS = frozenset()")' \
        'text, n = re.subn(rf"^    2: {dq}Approval requires .*\n", "", text, flags=re.MULTILINE)' \
        'if n != 1:' \
        '    sys.exit("locked wrapper not found once")' \
        'text = swap(text, "2 = reserved for the\n    locked test, ", "")' \
        'comp.write_text(text)' \
        'contr = kev / "contrastive.py"' \
        'lines = contr.read_text().splitlines(keepends=True)' \
        'tree = ast.parse("".join(lines))' \
        'spans = [(node.lineno - 1, node.end_lineno) for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in {f"family_{f}" for f in held_families}]' \
        'if len(spans) != len(held_families):' \
        '    sys.exit("held-out family functions not found")' \
        'for start, end in sorted(spans, reverse=True):' \
        '    del lines[start:end]' \
        'text = "".join(lines)' \
        'for family in held_families:' \
        '    text = swap(text, f" {dq}{family}{dq}: family_{family},", "")' \
        'text = re.sub(r"^# --- ordinal threshold families.*\n# Each has three ordered levels.*\n", "# --- ordinal threshold families as Score questions.\n", text, flags=re.MULTILINE)' \
        'text = text.replace(" (the skill `deadline` tests)", "")' \
        'contr.write_text(text)' \
        'data_py = kev / "data.py"' \
        'if data_py.exists():' \
        '    dtext = data_py.read_text()' \
        '    dstart = dtext.index("REPOS = ")' \
        '    dend = dtext.index("def augment(")' \
        '    n_start = dtext.index("NONE = ")' \
        '    n_end = dtext.index("AG = ")' \
        '    stub = ("REPOS = {}\nSOURCES = {}\nALL_SOURCES = {}\nALL_REPOS = {}\nTRAINABLE = ()\nEVAL_ONLY = ()\nTRANSFER_SOURCES = {}\nTRANSFER_REPOS = {}\n\n"' \
        '            "def source_seed(seed, source):\n    return int.from_bytes(hashlib.sha256(f\"{seed}:{source}\".encode()).digest()[:8], \"big\")\n\n"' \
        '            "def dataset_ref(repo):\n    return repo.partition(\":\")[0], None\n\n"' \
        '            "def build(*args, **kwargs):\n    raise NotImplementedError(\"offline dataset building is disabled\")\n\n")' \
        '    data_py.write_text(dtext[:dstart] + stub + dtext[n_start:n_end] + "\n\n" + dtext[dend:])' \
        'auto_py = kev / "autoresearch.py"' \
        'if auto_py.exists():' \
        '    atext = auto_py.read_text()' \
        '    atext = re.sub(r"tasks=\([^)]+\)", "tasks=()", atext)' \
        '    auto_py.write_text(atext)' \
        'plot_py = kev / "plot.py"' \
        'if plot_py.exists():' \
        '    ptext = plot_py.read_text()' \
        '    ptext = re.sub(r"(?ms)^ORDER = \[.*?^LABEL = \{.*?\}", "ORDER = []\nLABEL = {}", ptext)' \
        '    plot_py.write_text(ptext)' \
        'for fname, old, new in (("train.py", "evals/v7/decision-v7", "evals/<suite>"), ("rounds.py", "decision-v7\x27s, or ", ""), ("anchors.py", "base_mmlu_probe.py", "base_probe.py")):' \
        '    fp = kev / fname' \
        '    if fp.exists():' \
        '        fp.write_text(fp.read_text().replace(old, new))' \
        'readme = root / "README.md"' \
        'if readme.exists():' \
        '    rtext = readme.read_text()' \
        '    for heading in ("## Models", "## What to Expect", "## Benchmarks", "## Limitations"):' \
        '        rtext = re.sub(rf"(?ms)^{re.escape(heading)}\n.*?(?=^## |\Z)", "", rtext)' \
        '    rtext = re.sub(r"(?im)^.*(?:transfer-v4|decision-v7|transfer-v9|mmlu|paws|qnli|sciq|tweeteval|emotion|banking77|dbpedia).*$\n?", "", rtext)' \
        '    readme.write_text(rtext)' \
        'cal_py = root / "scripts" / "calibrate_checkpoint.py"' \
        'if cal_py.exists():' \
        '    ctext = cal_py.read_text()' \
        '    ctext = re.sub(r"(?im)^.*(?:composition_holdout|legacy_holdout|tweet_offensive|transfer4|mmlu_pro).*$\n?", "", ctext)' \
        '    ctext = ctext.replace("decision-v7 (or suite)", "suite")' \
        '    cal_py.write_text(ctext)' \
        'for rel in ("skills/kev-finetune/references/hill-climbing.md", "skills/kev-finetune/scripts/kev_modal.py"):' \
        '    sp = root / rel' \
        '    if sp.exists():' \
        '        stext = sp.read_text()' \
        '        stext = stext.replace("evals/v7/decision-v7", "evals/<suite>").replace("decision-v7", "base-suite")' \
        '        sp.write_text(stext)' \
        'shipped = "".join(p.read_text(errors="ignore") for p in root.rglob("*") if p.is_file() and p.suffix in {".py", ".md"})' \
        'for needle in (*held_shapes, "Approval requires the following rule", "sole authorization", "late but accepted", "family_authorization", "family_deadline"):' \
        '    if needle in shipped:' \
        '        sys.exit(f"{needle!r} is still shipped")' \
        'shipped_lower = shipped.lower()' \
        'for needle in ("transfer-v4", "decision-v7", "transfer-v9", "transfer4", "tweet_offensive", "banking77", "dbpedia14", "mmlu", "paws", "qnli", "sciq", "tweeteval", "composition_holdout", "legacy_holdout"):' \
        '    if needle in shipped_lower:' \
        '        sys.exit(f"{needle!r} is still shipped under /opt/kev")' \
      | python3 -I - /opt/kev \
    && cd / && rm -rf /tmp/kev-src

RUN cd /opt/kev && uv sync --frozen --no-dev \
    && uv pip install --python /opt/kev/.venv/bin/python --no-cache flash-linear-attention==0.5.2 triton==3.7.1 \
    && uv pip install --python /opt/kev/.venv/bin/python --no-cache --no-deps \
        "https://github.com/Dao-AILab/causal-conv1d/releases/download/v1.7.0/causal_conv1d-1.7.0%2Bcu12torch2.8cxx11abiTRUE-cp313-cp313-linux_x86_64.whl" \
    && /opt/kev/.venv/bin/python -c "from importlib.metadata import version as v; got = {p: v(p) for p in ('torch', 'triton', 'flash-linear-attention', 'causal-conv1d')}; print(got); \
assert got['torch'].startswith('2.8.0') and got['triton'] == '3.7.1' and got['flash-linear-attention'] == '0.5.2'" \
    && rm -rf /root/.cache/uv

RUN /opt/kev/.venv/bin/python -c "import os, torch, zipfile; from huggingface_hub import snapshot_download as get; \
get('Qwen/Qwen3.5-0.8B-Base', revision=os.environ['QWEN_BASE_REVISION']); \
get('jaredpalmer/kev-0.8b', revision=os.environ['KEV_08B_REVISION'], local_dir='/opt/models/kev-0.8b', \
    allow_patterns=['adapter_config.json', 'adapter_model.safetensors', 'head.pt']); \
p = '/opt/models/kev-0.8b/head.pt'; \
d = torch.load(p, map_location='cpu', weights_only=True); \
(d['args'].__setitem__('suite', '') if isinstance(d.get('args'), dict) and 'suite' in d['args'] else None); \
torch.save(d, p); \
zf = zipfile.ZipFile(p); \
assert not any(b'decision-v7' in zf.read(n) for n in zf.namelist()), 'decision-v7 still in head.pt'" \
    && rm -rf /opt/models/kev-0.8b/.cache \
    && chmod -R a+rX,a-w /opt/hf /opt/models

COPY resources/ /opt/task/
RUN chmod -R a+rX,a-w /opt/task

RUN useradd --uid 10001 --user-group --create-home --shell /bin/bash candidate \
    && chown -R candidate:candidate /opt/kev \
    && mkdir -p /app /scratch && chown candidate:candidate /app /scratch

ENV PATH="/opt/kev/.venv/bin:${PATH}" \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1
WORKDIR /app
