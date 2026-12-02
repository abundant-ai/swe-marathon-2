# Grader image. Harbor builds it from tests/ alone, so everything it needs is
# in this build context: the entry points, the verifier package, the trusted
# harness copy staged by the packager under harness/, and the private inputs
# under private/. Nothing here is ever visible to the solver.
#
# The base image, the apt toolchain and the Python packages are the agent
# image's: the packager stages environment/pyproject.toml and uv.lock beside
# the harness copy, so submitted code meets the same runtime in both images.
FROM nvidia/cuda:12.9.1-devel-ubuntu24.04

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

# util-linux supplies setpriv, unshare, prlimit and ipcrm; procps supplies
# process tools.
# python3-dev and build-essential serve learners that compile their step.
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-dev python3-venv build-essential ca-certificates \
        util-linux procps xz-utils \
    && rm -rf /var/lib/apt/lists/*

COPY harness/pyproject.toml harness/uv.lock /opt/runtime-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/runtime uv sync --project /opt/runtime-project --frozen --no-dev --no-cache

# One account per device slot: slot i runs its learner process as uid 2001 + i,
# so the sweep after one seed cannot touch a seed running on another device.
RUN groupadd --gid 2001 learner \
    && useradd --uid 2001 --gid 2001 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin learner \
    && for slot in 2 3 4 5 6 7 8; do \
        uid=$((2000 + slot)); \
        groupadd --gid "$uid" "learner$slot" \
        && useradd --uid "$uid" --gid "$uid" --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin "learner$slot" || exit 1; \
    done

# The trusted harness copy. The learner process imports incremental_cifar.worker
# from here, so it is world-readable and writable by root only.
COPY harness/incremental_cifar/ /opt/harness/incremental_cifar/

# Private inputs and grader code, root only.
COPY private/ /tests/private/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/

RUN mkdir -p /app /logs/verifier /work \
    && chown -R root:root /tests /opt/harness /opt/runtime /opt/runtime-project /app /logs /work \
    && chmod -R a+rX,go-w /opt/harness /opt/runtime \
    && chmod -R go-rwx /tests /logs/verifier /app \
    && chmod 0700 /tests /tests/test.sh /app /logs/verifier \
    && chmod 0711 /work \
    # No setuid programs and no place every user can write: a learner process
    # can neither gain privileges nor leave files for the next one.
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
    && find / -xdev \( -type d -o -type f \) -perm -0002 -exec chmod o-w {} + \
    # The CIFAR-100 images exist only under /tests/private.
    && test ! -e /opt/data \
    && test -f /tests/private/config.json \
    && test -f /tests/private/data/cifar-100-python/train \
    && test -f /tests/private/data/cifar-100-python/test \
    && test -f /opt/harness/incremental_cifar/worker.py

# Build-time self-checks under the learner user: the harness and PyTorch are
# importable, and the grader's directories cannot be listed.
RUN setpriv --reuid=2001 --regid=2001 --clear-groups --no-new-privs \
        env -i PYTHONPATH=/opt/harness /opt/runtime/bin/python -c \
        "import torch, numpy, incremental_cifar.worker, incremental_cifar.baselines" \
    && ! setpriv --reuid=2001 --regid=2001 --clear-groups ls /tests >/dev/null 2>&1 \
    && ! setpriv --reuid=2001 --regid=2001 --clear-groups ls /logs/verifier >/dev/null 2>&1 \
    && ! setpriv --reuid=2001 --regid=2001 --clear-groups ls /app >/dev/null 2>&1 \
    && ! setpriv --reuid=2001 --regid=2001 --clear-groups \
        cat /tests/private/data/cifar-100-python/test >/dev/null 2>&1 \
    && /opt/runtime/bin/python -I -B -c "import sys; sys.path.insert(0, '/tests'); import verifier.runner"

ENV PATH="/opt/runtime/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /
