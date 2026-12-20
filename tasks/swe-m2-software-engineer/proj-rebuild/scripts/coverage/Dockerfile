# Line coverage of PROJ 9.9.0's own code by the recorded tests, and by PROJ's test suite for
# comparison. A throwaway image: PROJ built with --coverage from the same tag as the gold and
# installed over it, the recorded dataset, gcovr. Build context: the task folder.
#   docker build -f scripts/coverage/Dockerfile --build-arg TESTS_IMAGE=... -t proj-cov .
ARG TESTS_IMAGE=proj-tests-final4
FROM ${TESTS_IMAGE} AS dataset
FROM proj-rebuild-env:v2
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libcurl4-openssl-dev libgtest-dev python3-yaml \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /venv && /venv/bin/pip install -q gcovr==8.3 pyyaml
# provenance-okay (measurement only)
RUN git clone --depth 1 --branch 9.9.0 https://github.com/OSGeo/PROJ /src \
    && test "$(git -C /src rev-parse HEAD)" = 1df2be61c0e4732aa1326126113776b291ae7657
RUN F="--coverage -O0 -g" && cmake -S /src -B /b -G Ninja -DCMAKE_BUILD_TYPE=Debug \
        -DCMAKE_C_FLAGS="$F" -DCMAKE_CXX_FLAGS="$F" -DCMAKE_EXE_LINKER_FLAGS=--coverage \
        -DCMAKE_SHARED_LINKER_FLAGS=--coverage -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DBUILD_TESTING=ON -DTESTING_USE_NETWORK=OFF -DRUN_NETWORK_DEPENDENT_TESTS=OFF -DENABLE_CURL=ON -DBUILD_PROJSYNC=ON \
    && cmake --build /b -j"$(nproc)" && cmake --install /b && ldconfig \
    && gcc --coverage -O0 -x c /dev/null -c -o /dev/null
COPY environment/proj-api/proj-api.c /proj-api.c
RUN gcc --coverage -O0 -x c /proj-api.c -o /usr/local/bin/proj-api -I/usr/local/include -L/usr/local/lib -lproj -lm
COPY --from=dataset /data/proj-tests /data/proj-tests
COPY steps/01-rebuild-proj/tests /tests
COPY scripts/harvest/record.py scripts/coverage/replay_all.py scripts/coverage/run.sh /cov/
WORKDIR /cov
