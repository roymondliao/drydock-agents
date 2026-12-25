# Credential-free integration fixtures only.
ARG BASE=alexgshaw/cancel-async-tasks@sha256:84c7fae6b256dcc56a350790e2a9715eefc7dad662a9d8e8a472363aa71ef18d
FROM python:3.14.8-slim-bookworm AS runtime
COPY *.whl /tmp/
RUN python -m venv --copies /opt/eval && /opt/eval/bin/pip install --no-cache-dir /tmp/*.whl
FROM ${BASE}
COPY --from=runtime /usr/local /opt/python
COPY --from=runtime /opt/eval /opt/eval
RUN sed -i 's|/usr/local|/opt/python|g' /opt/eval/pyvenv.cfg && mkdir -m 700 -p /root/.drydock-agents/claude && chmod 700 /root/.drydock-agents && printf 'enabled_backends = ["claude"]\n' >/root/.drydock-agents/config.toml
COPY measure.py /opt/measure.py
COPY --chmod=755 claude /opt/eval/bin/claude
RUN mkdir /opt/tools && for tool in claude dry-worker; do printf '#!/bin/sh\nexport LD_LIBRARY_PATH=/opt/python/lib\nexec /opt/eval/bin/%s "$@"\n' "$tool" > "/opt/tools/$tool" && chmod +x "/opt/tools/$tool"; done
ENV PATH="/opt/tools:${PATH}"
RUN dry-worker --help >/dev/null && claude --version
