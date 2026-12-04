"""Cache invalidation and oracle-only packaging boundaries."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_cached_oracle as cache
from oracle_cache_package import installed_application_hashes


def test_packaged_identity_matches_oracle_installation(tmp_path: Path) -> None:
    """Accept the real installed launcher while detecting subsequent modifications.

    Args:
        tmp_path: Isolated destination for the trusted oracle installer.
    """
    inputs = {
        str(p.relative_to(ROOT)): p
        for p in (ROOT / "solution/app").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    expected = installed_application_hashes(ROOT, inputs)
    installer = runpy.run_path(str(ROOT / "solution/oracle.py"))
    app = tmp_path / "app"
    context = installer["OracleContext"](
        app, Path("/data/corpus.json"), Path("/opt/application/bin/python")
    )
    installer["install_application"](context)
    assert all(cache.digest(app / name) == value for name, value in expected.items())
    assert expected["orange"] != cache.digest(ROOT / "solution/app/orange")
    (app / "orange").write_text("modified launcher")
    assert cache.digest(app / "orange") != expected["orange"]


@pytest.fixture
def task(tmp_path: Path) -> Path:
    """Create minimal source inputs for deterministic cache identity checks.

    Args:
        tmp_path: Isolated author-test filesystem.

    Returns:
        Task-shaped directory with no model calls or corpus download.
    """
    names = [
        "tests/private/corpus.json",
        "environment/uv.lock",
        "environment/application/uv.lock",
        "environment/resources/jina.py",
        "environment/resources/orange_runtime/__init__.py",
        "solution/app/main.py",
        "solution/app/cli.py",
        "environment/resources/prepare_model.py",
        "tests/chroma-service/uv.lock",
    ]
    names += [
        "solution/app/orange_core/" + n + ".py"
        for n in ("storage", "corpus", "retrieval", "config")
    ]
    for name in names:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("fixture")
    (tmp_path / "solution/app/oracle-config.json").write_text(
        json.dumps(
            {
                "chunk_tokens": 500,
                "chunk_overlap_tokens": 50,
                "tokenizer_encoding": "cl100k_base",
                "reasoning_effort": "medium",
            }
        )
    )
    return tmp_path


def test_generation_settings_do_not_invalidate_index(task: Path) -> None:
    """Allow generation-only experiments to reuse unchanged indexing artifacts.

    Args:
        task: Minimal source tree used to compare cache fingerprints.
    """
    before = cache.cache_identity(task)
    p = task / "solution/app/oracle-config.json"
    config = json.loads(p.read_text())
    config["reasoning_effort"] = "high"
    p.write_text(json.dumps(config))
    assert cache.cache_identity(task) == before


@pytest.mark.parametrize(
    "path",
    [
        "tests/private/corpus.json",
        "solution/app/orange_core/storage.py",
        "environment/resources/prepare_model.py",
        "tests/chroma-service/uv.lock",
    ],
)
def test_changed_index_inputs_invalidate_cache(task: Path, path: str) -> None:
    """Reject reuse after corpus, indexing code, model, or database changes.

    Args:
        task: Minimal packaged task.
        path: One dependency whose changed bytes must alter the identity.
    """
    before = cache.cache_identity(task)
    (task / path).write_text("changed")
    assert cache.cache_identity(task)["key"] != before["key"]


def test_changed_chunking_invalidates_cache(task: Path) -> None:
    """Reject a snapshot with chunk boundaries different from current settings.

    Args:
        task: Minimal task with a mutable chunk-token configuration.
    """
    before = cache.cache_identity(task)
    p = task / "solution/app/oracle-config.json"
    config = json.loads(p.read_text())
    config["chunk_tokens"] = 600
    p.write_text(json.dumps(config))
    assert cache.cache_identity(task)["key"] != before["key"]


def test_archive_integrity_and_pairing(task: Path, tmp_path: Path) -> None:
    """Detect archive corruption and an identity from another corpus.

    Args:
        task: Source input fixture.
        tmp_path: Isolated archive destination.
    """
    identity = cache.cache_identity(task)
    for name in ("state.tar.gz", "chroma.tar.gz"):
        (tmp_path / name).write_bytes(b"archive")
    manifest = {
        "identity": identity,
        "archives": {
            n: cache.digest(tmp_path / n) for n in ("state.tar.gz", "chroma.tar.gz")
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert cache.validate_cache(tmp_path, identity) == manifest
    with pytest.raises(ValueError, match="identity"):
        cache.validate_cache(tmp_path, {})
    (tmp_path / "state.tar.gz").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="integrity"):
        cache.validate_cache(tmp_path, identity)


def test_candidate_bundle_excludes_cached_entrypoint() -> None:
    """Keep oracle cache state and driver out of normal candidate/verifier bundles."""
    import package_step

    files = package_step.selected_files(ROOT)
    assert ROOT / "common/oracle-cache/driver.py" not in files
    production = (ROOT / "tests/verifier/checks/test_accuracy.py").read_text()
    assert '"--refresh"' in production and "app.cli(" in production
    assert "oracle-cache" not in (ROOT / "tests/verify.py").read_text()


def test_image_identity_tracks_code_but_not_runtime_policy(task: Path) -> None:
    """Reuse image layers for retry policy, while invalidating changed oracle code.

    Args:
        task: Minimal prepared source tree without cloud resources.
    """
    identity = cache.cache_identity(task)
    original = cache.image_source_key(task, identity)
    path = task / "solution/app/oracle-config.json"
    policy = json.loads(path.read_text())
    policy["transport_retries"] = 8
    path.write_text(json.dumps(policy))
    assert cache.image_source_key(task, identity) == original
    (task / "solution/app/orange_core/agent.py").write_text("changed generation code")
    assert cache.image_source_key(task, identity) != original


def test_cached_context_repairs_modified_files(task: Path, tmp_path: Path) -> None:
    """Reuse intact contexts and regenerate a context whose runtime file changed.

    Args:
        task: Minimal source tree; the archive bytes are inert local fixtures.
        tmp_path: Isolated cache and output directory, never sent to a builder.
    """
    (task / "tests/Dockerfile").write_text("# runtime fixture\n")
    (task / "tests/chroma-service/Dockerfile").write_text("# service fixture\n")
    identity = cache.cache_identity(task)
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    for name in ("state.tar.gz", "chroma.tar.gz"):
        (snapshots / name).write_bytes(b"inert archive fixture")
    (snapshots / "manifest.json").write_text(
        json.dumps(
            {
                "identity": identity,
                "archives": {
                    name: cache.digest(snapshots / name)
                    for name in ("state.tar.gz", "chroma.tar.gz")
                },
            }
        )
    )
    output = tmp_path / "run"
    output.mkdir()
    context = cache.cached_image_context(task, output, identity, snapshots)
    before = cache.file_fingerprints(context)
    policy_path = task / "solution/app/oracle-config.json"
    policy = json.loads(policy_path.read_text())
    policy["transport_retries"] = 8
    policy_path.write_text(json.dumps(policy))
    assert cache.cached_image_context(task, output, identity, snapshots) == context
    assert cache.file_fingerprints(context) == before
    (context / "cache_driver.py").write_text("corrupted")
    cache.cached_image_context(task, output, identity, snapshots)
    assert (context / "cache_driver.py").read_bytes() == (
        ROOT / "common/oracle-cache/driver.py"
    ).read_bytes()
