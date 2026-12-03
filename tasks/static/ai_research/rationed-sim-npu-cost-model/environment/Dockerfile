# The working machine: Python 3.12 with numpy, scipy, pandas, scikit-learn and xgboost (CPU), and
# gcc/g++ 12; the WR-2 documents, wr2kit and the measurement kit under /app; the simulator service,
# which runs as its own user `simjob`, and its client `simjob`. The session user is `dev`.
ARG BASE=python:3.12-bookworm@sha256:5f0cc9bc924d72614831d2b1575de5d7c4114609a0d42ca60dfc2f0abca10dd6

# The simulator service's timing model, built in this stage only, from archsim-src/ with the current
# RTL drop's values, and checked against the kit's measurements. The final image keeps just the
# stripped binary, owned by the service user `simjob` and unreadable to the session user (a check at
# the end of the final stage fails the build otherwise); no source, value or header file reaches it.
FROM ${BASE} AS model
COPY archsim-src/ /src/
RUN g++ -std=c++17 -O2 -DWR2_MARKS -I/src -o /src/archsim /src/archsim.cc && strip /src/archsim
COPY wr2kit/wr2kit/ /check/wr2kit/
COPY simjob/card.py simjob/kit_check.py /check/
COPY kit/ /check/kit/
RUN python3 -I /check/kit_check.py /src/archsim /check/kit

FROM ${BASE}
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && python3 -c "import numpy, scipy, pandas, sklearn, xgboost"
RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
    && useradd --uid 10002 --system --no-create-home --shell /usr/sbin/nologin simjob
COPY --from=model /src/archsim /opt/archsim/archsim
COPY simjob/simjobd.py simjob/card.py /opt/simjob/
COPY wr2kit/wr2kit/ /opt/simjob/wr2kit/
COPY simjob/simjob /usr/local/bin/simjob
COPY simjob/simjob-start simjob/simjob-supervisor /usr/local/sbin/
COPY handoff/handoff-collect /usr/local/lib/handoff/handoff-collect
COPY docs/ /app/docs/
COPY wr2kit/ /app/wr2kit/
COPY kit/ /app/kit/
RUN chown -R simjob:simjob /opt/archsim /opt/simjob \
    && chmod -R go-rwx /opt/archsim /opt/simjob && chmod 0700 /opt/archsim/archsim \
    && chown root:root /usr/local/bin/simjob /usr/local/sbin/simjob-start /usr/local/sbin/simjob-supervisor \
    && chmod 0755 /usr/local/bin/simjob \
    && chmod 0700 /usr/local/sbin/simjob-start /usr/local/sbin/simjob-supervisor \
    && chown -R root:root /usr/local/lib/handoff && chmod 0700 /usr/local/lib/handoff /usr/local/lib/handoff/handoff-collect \
    && echo /app/wr2kit > "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/wr2kit.pth" \
    && mkdir -p /app/predictor /var/lib/handoff /var/lib/simjob /run/simjob \
    && chown -R root:root /app/docs /app/wr2kit /app/kit && chmod -R a+rX,go-w /app/docs /app/wr2kit /app/kit \
    && chown root:root /app /app/predictor && chmod 1777 /app && chmod 0777 /app/predictor \
    && chmod 0700 /var/lib/handoff \
    && chown simjob:simjob /var/lib/simjob /run/simjob && chmod 0700 /var/lib/simjob && chmod 0755 /run/simjob \
    && find / -xdev -type f -perm /6000 -exec chmod ug-s {} + \
    && mkdir -p /etc/security/limits.d \
    && printf 'dev soft nproc 4096\ndev hard nproc 4096\n' > /etc/security/limits.d/90-dev.conf \
    && setpriv --reuid dev --regid dev --clear-groups sh -c 'cd / && python3 -c "import wr2kit, numpy, sklearn"' \
    && if setpriv --reuid dev --regid dev --clear-groups sh -c 'ls /opt/archsim || cat /opt/simjob/simjobd.py' >/dev/null 2>&1; then \
         echo "the simulator's files are readable by dev" >&2; exit 1; fi \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && if [ -n "$(find / -xdev -type f -perm /6000 -print -quit)" ]; then echo "set-id files remain" >&2; exit 1; fi \
    && test ! -e /src && test ! -e /check
WORKDIR /app
