#!/usr/bin/env python3
"""Generate per-trial randomized CUA workspaces and deterministic mock-LLM parameters."""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
from pathlib import Path


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "cua@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "CUA Trial"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)


def make_projects(out_root: Path, mock_llm_port: int = 18890) -> dict[str, str]:
    """Create randomized per-trial workspaces under out_root and return trial parameters."""
    out_root.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(3).upper()
    seed_title = f"Handoff-{token}"
    perm_marker = f"APPROVED_{token}"
    base_cfg = {
        "model": "mock/mock-1",
        "update": False,
        "providers": {
            "mock": {
                "name": "Mock",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{mock_llm_port}/v1", "apiKey": "cua-key"},
                "models": {
                    "mock-1": {
                        "name": "Mock 1",
                        "capabilities": {"tools": True, "reasoning": {"supported": True}},
                        "limit": {"context": 128000, "output": 4096},
                    },
                    "mock-2": {
                        "name": "Mock 2",
                        "capabilities": {"tools": True, "reasoning": {"supported": True}},
                        "limit": {"context": 128000, "output": 4096},
                    },
                },
            }
        },
    }

    # 1. demo_app: basic bugfix & cross-surface workspace
    demo_app = out_root / "demo_app"
    demo_app.mkdir(parents=True, exist_ok=True)
    (demo_app / "app.py").write_text(f"def compute(x):\n    return x - 1  # BUG_{token}\n", encoding="utf-8")
    (demo_app / "README.md").write_text(f"# Demo App {token}\n", encoding="utf-8")
    (demo_app / "opencode.json").write_text(json.dumps(base_cfg, indent=2), encoding="utf-8")
    _init_git(demo_app)

    # 2. demo_perm: workspace with shell permission gated by "ask"
    demo_perm = out_root / "demo_perm"
    demo_perm.mkdir(parents=True, exist_ok=True)
    (demo_perm / "notes.txt").write_text(f"initial-{token}\n", encoding="utf-8")
    perm_cfg = {**base_cfg, "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}]}
    (demo_perm / "opencode.json").write_text(json.dumps(perm_cfg, indent=2), encoding="utf-8")
    _init_git(demo_perm)

    params = {
        "trial_token": token,
        "seed_title": seed_title,
        "perm_marker": perm_marker,
        "mock_llm_port": str(mock_llm_port),
    }
    (out_root / "params.json").write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
    return params


def main() -> int:
    """CLI entrypoint called by cua_stage.sh."""
    if len(sys.argv) < 2:
        print("usage: make_projects.py <out_dir> [mock_llm_port]", file=sys.stderr)
        return 2
    out_dir = Path(sys.argv[1])
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 18890
    params = make_projects(out_dir, port)
    print(json.dumps(params))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
