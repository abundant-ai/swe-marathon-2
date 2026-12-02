# Native Modal sidecars

This directory owns the task's Harbor adapter source. It runs in the trusted
Harbor controller and starts a GPU application sandbox with isolated CPU
services. Nothing in this directory belongs in the uploaded task bundle or
candidate and verifier images.

`modal_sidecars/` contains configuration validation and service lifecycle code.
`harbor.patch` connects it to Harbor's existing Modal provider. `tests/` contains
the unit regressions and opt-in live smoke test. `prepare.py` applies all of them
to a clean checkout at the exact commit in `base-revision.txt`.

## Prepare a Harbor build

Run these commands from the SWE-Marathon repository root. The checkout is a
generated build input under the task's ignored `experiment/` directory; edit
the maintained source in this directory when changing the adapter.

```bash
TASK=tasks/static/ai_research/harness_optimization/orange
HARBOR_CHECKOUT="$TASK/experiment/harbor-modal-build"
git clone https://github.com/abundant-ai/harbor-mainline "$HARBOR_CHECKOUT"
git -C "$HARBOR_CHECKOUT" checkout --detach "$(cat "$TASK/scripts/harbor_modal/base-revision.txt")"
uv run --frozen python "$TASK/scripts/harbor_modal/prepare.py" --checkout "$HARBOR_CHECKOUT"
```

The base is `ef7f1b6ad82cda5b99c0b0efe4a489402105b31f`. Preparation refuses a
different revision or an edited checkout. It checks the complete patch before
applying it, makes no commit, and does not install or replace the repository's
Harbor dependency.

Oddish's existing Harbor `source` and `ref` settings can select a published
Harbor commit containing this adapter. Keeping the source here does not make
Oddish load it from a task archive. Publishing that build and testing the hosted
integration remain separate steps; Oddish source changes are not required.

## Select the native route

In a task using the patched controller, set
`environment.kwargs.modal_sidecars_file = "modal-sidecars.yaml"` and set the same
option under `verifier.environment.kwargs` for separate evaluation. Each YAML
file must be present in its environment's Docker build directory. This source
move does not enable those options in Orange's current task configuration.

The YAML declares `main_environment` and a `sidecars` mapping. Each service needs
an `image` or a relative `build` directory and a command-based `healthcheck`.
Use `allowed_hosts: []` to block external connections while retaining the private
service network. Main follows the task's own network policy. Changing main's
policy does not change the service policy.

For a non-root service, provide `user: "10002:10002"` and an explicit `command`.
The image must contain `setpriv` from `util-linux` and give that identity access
to its data directory. The adapter sets the UID and GID, clears supplementary
groups, and enables `no_new_privs`. The live test showed that Dockerfile `USER`
alone did not select the service's execution identity.

All images build before runtime creation. Startup waits for service health
checks within the task's build timeout. Cleanup has a bounded timeout and keeps
resource handles if termination fails so the caller can retry.

## Isolation and limits

Services have private ephemeral filesystems and do not receive main's environment
variables or credentials. Candidate processes have no Modal control handles.
A fresh evaluation creates a new main sandbox and new services; transfer only
the declared application artifacts, then rebuild the database through the CLI.

Native services share the main sandbox's CPU and memory budget and cannot use
its GPU. This adapter rejects Docker-specific resource limits, capability
settings, persistent volumes, shared mounts, and Compose overlays. Selecting
the native route replaces Compose for Modal; Compose settings do not apply to it.
Modal DNS resolution remains available even with an empty external allowlist.
The service still needs its own API validation and retrieval caps.

## Run the packaged oracle

The task packager now stages `common/modal-sidecars.yaml` and the protected
Chroma service into both build contexts. After corpus preparation and packaging,
the author launcher below runs Harbor's oracle and separate verifier. Pass the
packaged task directory reported by `scripts/package_step.py`.

```bash
MODAL_ENVIRONMENT=testing PYTHONPATH="$HARBOR_CHECKOUT/src" \
  uv run --frozen \
  --with-requirements "$TASK/scripts/harbor_modal/test-requirements.txt" \
  python "$TASK/scripts/run_modal_oracle.py" \
  --task /absolute/path/to/packaged-task \
  --output "$TASK/experiment/modal-oracle" --env-file .env
```

The launcher selects native sidecars for that run without changing the task's
default provider configuration. It loads only `OPENAI_API_KEY` from the optional
dotenv file into the controller process. Harbor resolves the existing task
aliases and injects the needed values at runtime; the file and its contents do
not enter the bundle or build layers. Before creating GPU resources, the launcher
sends a short Responses request to each configured model. Billing, authentication,
or model-access failures stop launch without retries; listing available models
alone would miss an exhausted credit balance. Successful preflight response IDs
are saved beside the job directory. Completed logs and results stay under the
chosen output directory. This creates real GPU resources and makes model calls.

## Validation

The original implementation passed 323 focused tests with 21 skips. Its live
smoke passed on 2026-11-26 using A100-80GB and Modal SDK 1.6.2 in the `testing`
environment, taking 54.80 seconds. It checked GPU matrix multiplication, an
isolated HTTP service running as UID/GID 10002 with `no_new_privs`, separate
filesystems and environment variables, allowed and blocked outbound connections,
and application transfer to a fresh pair with empty service storage. Both pairs
were terminated afterward.

That smoke used a small HTTP store. It did not run Chroma, Jina, full ingestion,
the judges, or a hosted Oddish trial. Moving these sources does not establish
those untested behaviors.

After relocation, a clean checkout prepared from these files passed 319
regression checks with 21 optional-provider skips, including all 28 adapter
checks. The task's 11 packaging checks passed. The root environment's newer
Tenacity 9.2.1 failed upstream registry-image retry tests; the overlay below
retains Harbor's original 9.1.2. No live test was repeated for the source move.

To run the maintained unit checks against a prepared checkout from the repository
root, use the pinned test dependency overlay. It leaves the root environment and
lockfile unchanged. It includes Harbor's framework client and async test plugin,
plus the Modal SDK and retry-library versions from the original passing checkout.

```bash
PYTHONPATH="$HARBOR_CHECKOUT/src" uv run --frozen \
  --with-requirements "$TASK/scripts/harbor_modal/test-requirements.txt" pytest \
  -c "$HARBOR_CHECKOUT/pyproject.toml" \
  "$HARBOR_CHECKOUT/tests/unit/environments/test_modal.py" \
  "$HARBOR_CHECKOUT/tests/unit/environments/test_modal_sidecars.py" \
  "$HARBOR_CHECKOUT/tests/unit/environments/test_compose_contract.py" \
  "$HARBOR_CHECKOUT/tests/unit/test_verifier_factory.py" -q
```

The live test is opt-in because it creates GPU resources. Use configured Modal
credentials and an existing Modal environment:

```bash
MODAL_ENVIRONMENT=testing HARBOR_RUN_MODAL_SIDECAR_SMOKE=1 \
  HARBOR_MODAL_SIDECAR_GPU=A100-80GB PYTHONPATH="$HARBOR_CHECKOUT/src" \
  uv run --frozen \
  --with-requirements "$TASK/scripts/harbor_modal/test-requirements.txt" pytest \
  -c "$HARBOR_CHECKOUT/pyproject.toml" \
  "$HARBOR_CHECKOUT/tests/integration/environments/test_modal_sidecars_live.py" -q -s
```
